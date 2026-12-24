# -*- coding: utf-8 -*-
"""batch1: 일별 시장/업종/종목/신용잔고 수집 (design.md 4장)

수집원 (design.md 7장 실측 확정):
  - 투자자별 순매수 (1/3층): pykrx
  - 프로그램 차익/비차익 (1층): KRX JSON API (직접 호출)
  - 신용잔고 (1층): KOFIA JSON API (직접 호출, T+1~2 지연)
  - 업종 (2층): 종목별(3층) 수집분을 업종 매핑표로 집계 (별도 크롤링 없음)

주의: pykrx 미설치/네트워크 미연결 환경에서는 import 시점에 실패할 수 있음.
실제 실행 환경(Windows, D:\\workspace\\jarvis)에서 `pip install pykrx requests` 필요.
"""
import contextlib  # 추가
import datetime
import functools  # 추가
import io  # 추가
import json
import logging  # 추가
import time

import requests

from . import config, db

# 삭제: import 만 해도 KRX 로그인이 실행되고 로그인 ID 가 출력됨 → _krx() 에서 필요할 때 불러옴
# try:
#     from pykrx import stock as pykrx_stock
# except ImportError:
#     pykrx_stock = None  # 실행 환경에 pykrx 미설치 시 명시적으로 에러 내기 위해 None 유지
pykrx_stock = None  # 추가: _krx() 가 채운다

logger = logging.getLogger(__name__)  # 추가


class CollectError(Exception):
    """수집 실패 시 fail-close 용 예외 (design.md 9장 검증 정책)."""


class NoTradingData(CollectError):  # 추가
    """해당 날짜 자료가 없음 (휴장 또는 미공표)."""


# 추가
def _krx():
    """pykrx 를 불러오고 로그인된 세션을 돌려준다. 로그인 ID 출력은 버린다."""
    global pykrx_stock
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            from pykrx import stock
            from pykrx.website.comm import webio
            session = webio.get_auth_session()
    except ImportError as e:
        raise CollectError("pykrx 미설치") from e
    except (requests.RequestException, ValueError) as e:
        raise CollectError(f"KRX 로그인 실패: {type(e).__name__}") from None
    if session is None:
        raise CollectError("KRX 로그인 실패 - KRX_ID/KRX_PW 환경변수 확인 필요")
    pykrx_stock = stock
    if not isinstance(session.session.request, functools.partial):  # pykrx 는 timeout 없이 호출하므로 기본값을 넣는다
        session.session.request = functools.partial(session.session.request, timeout=config.KRX_TIMEOUT)
    return session


def _today_str(fmt="%Y%m%d") -> str:
    return datetime.date.today().strftime(fmt)


# ---------------- 1층: 투자자별 순매수 (pykrx) ----------------

# design.md 7.4 실측 확정 (2026-07-20): 컬럼은 개인/외국인 + 기관 세부 7종
# ('금융투자','보험','투신','사모','은행','기타금융','연기금') 이며 '기관합계' 컬럼은 없음 -> 직접 합산
_INST_SUB_COLS = ["금융투자", "보험", "투신", "사모", "은행", "기타금융", "연기금"]


# 삭제: 하루치만 받고, 열 이름이 바뀌면 0 으로 저장됨 → fetch_investor_range 로 대체
# def fetch_investor_flow(trade_date: str) -> dict:
#     """trade_date: YYYYMMDD. 개인/외국인/기관(합산) 순매수 반환.
#     사전 조건: 환경변수 KRX_ID, KRX_PW 설정 필요 (pykrx가 내부적으로 KRX 로그인 세션 사용,
#     design.md 7.4: 2026-12-27 KRX Data Marketplace 개편으로 로그인 필수화됨).
#     """
#     if pykrx_stock is None:
#         raise CollectError("pykrx 미설치 - pip install pykrx 필요")
#     df = pykrx_stock.get_market_trading_value_by_date(
#         trade_date, trade_date, "KOSPI", detail=True
#     )
#     if df is None or df.empty:
#         raise CollectError(f"투자자별 순매수 데이터 없음: {trade_date}")
#     row = df.iloc[0]
#     inst_net = sum(int(row.get(col, 0)) for col in _INST_SUB_COLS)
#     return {
#         "indiv_net": int(row.get("개인", 0)),
#         "foreign_net": int(row.get("외국인", 0)),
#         "inst_net": inst_net,
#     }


# 추가
def fetch_investor_range(start_date: str, end_date: str, market: str = "KOSPI") -> dict:  # 수정: market 추가
    """YYYYMMDD 기간의 {YYYY-MM-DD: {indiv_net, foreign_net, inst_net}} (market: KOSPI/KOSDAQ, 원)"""
    _krx()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            df = pykrx_stock.get_market_trading_value_by_date(start_date, end_date, market, detail=True)  # 수정
    except Exception as e:  # pykrx 는 응답이 이상하면 여러 종류의 예외를 낸다
        raise CollectError(f"투자자별 순매수 조회 실패: {type(e).__name__}") from e
    if df is None or df.empty:
        raise CollectError(f"투자자별 순매수 데이터 없음: {start_date}~{end_date}")
    missing = [c for c in ["개인", "외국인", *_INST_SUB_COLS] if c not in df.columns]
    if missing:
        raise CollectError(f"투자자별 순매수 열이 다름: {missing} 없음")
    return {
        day.strftime("%Y-%m-%d"): {
            "indiv_net": int(row["개인"]),
            "foreign_net": int(row["외국인"]),
            "inst_net": sum(int(row[c]) for c in _INST_SUB_COLS),
        }
        for day, row in df.iterrows()
    }


# ---------------- 1층: 프로그램 차익/비차익 (KRX JSON API) ----------------

def fetch_program_trading(trade_date: str, mkt_id: str = config.KRX_MKT_ID) -> dict:  # 수정: mkt_id 추가
    """trade_date: YYYYMMDD. design.md 7.2/7.4 확정 스펙.

    2026-12-27 KRX Data Marketplace 개편으로 로그인 필수화됨 (design.md 7.4 실측).
    pykrx가 KRX_ID/KRX_PW로 확보한 로그인 세션을 재사용한다 (2026-07-20 실측 확인,
    webio.get_auth_session()). 반드시 pykrx 함수를 먼저 1회 호출해 로그인을 트리거한 뒤 호출할 것
    (본 함수 단독 호출 시 로그인 미트리거로 LOGOUT 응답 가능 - run() 오케스트레이션에서
    fetch_investor_flow를 먼저 호출하는 순서로 보장됨).
    """
    # 삭제: from pykrx.website.comm import webio
    # 삭제: session = webio.get_auth_session()
    session = _krx()  # 추가: 로그인 실패 확인, 시간 제한 포함

    payload = {
        "bld": config.KRX_BLD_PROGRAM,
        "locale": "ko_KR",
        # 삭제: "mktId": config.KRX_MKT_ID,
        "mktId": mkt_id,  # 수정: STK = KOSPI, KSQ = KOSDAQ
        "strtDd": trade_date,
        "endDd": trade_date,
        "share": "2",
        "money": "3",
        "csvxls_isNo": "false",
    }
    try:  # 추가
        resp = session.post(
            config.KRX_URL, data=payload, headers=config.KRX_HEADERS, timeout=config.KRX_TIMEOUT  # 수정: 10 → 설정값
        )
        resp.raise_for_status()
    except requests.RequestException as e:  # 추가
        raise CollectError(f"프로그램매매 조회 실패: {type(e).__name__}") from e
    if resp.text.strip().upper() == "LOGOUT":
        raise CollectError(
            f"KRX 세션 만료/로그인 실패: {trade_date} - KRX_ID/KRX_PW 환경변수 확인 필요"
        )
    try:  # 추가
        data = resp.json()
    except ValueError as e:
        raise CollectError("프로그램매매 응답이 JSON 이 아님") from e
    output = data.get("output", [])
    if not output:
        raise CollectError(f"프로그램매매 데이터 없음: {trade_date}")

    def _to_int(v):
        return int(str(v).replace(",", ""))

    arb_net, nonarb_net = None, None
    try:  # 추가
        for item in output:
            if item.get("ITM_TP_NM") == "차익":
                arb_net = _to_int(item["NETBID_TRDVAL"])
            elif item.get("ITM_TP_NM") == "비차익":
                nonarb_net = _to_int(item["NETBID_TRDVAL"])
    except (KeyError, ValueError) as e:  # 추가
        raise CollectError(f"프로그램매매 응답 형식이 다름: {type(e).__name__}") from e

    if arb_net is None or nonarb_net is None:
        raise CollectError(f"프로그램매매 차익/비차익 파싱 실패: {trade_date}")

    return {"prog_arb_net": arb_net, "prog_nonarb_net": nonarb_net}


# ---------------- 1층: 신용잔고 (KOFIA JSON API) ----------------

# 추가
def _post_kofia(body: dict) -> dict:
    """첫 화면에서 쿠키를 받은 뒤 조회한다. 실패하면 1회 재시도."""
    for attempt in (1, 2):
        try:
            with requests.Session() as session:
                session.get(config.KOFIA_HOME, headers={"User-Agent": config.KOFIA_HEADERS["User-Agent"]},
                            timeout=config.KOFIA_TIMEOUT).raise_for_status()
                resp = session.post(config.KOFIA_URL, data=json.dumps(body),
                                    headers=config.KOFIA_HEADERS, timeout=config.KOFIA_TIMEOUT)
                resp.raise_for_status()
                return resp.json()
        except (requests.RequestException, ValueError) as e:  # ValueError: 빈 응답
            logger.warning("신용잔고 조회 실패 (%d/2): %s", attempt, type(e).__name__)
            if attempt == 2:
                raise CollectError(f"신용잔고 조회 실패: {type(e).__name__}") from e
            time.sleep(3)


# 추가
def collect_margin(trade_date: str) -> int:
    """trade_date 까지 최근 MARGIN_DAYS 일의 신용잔고를 저장하고 건수를 돌려준다. KRX 로그인 불필요."""
    end = datetime.date.fromisoformat(db.normalize_date(trade_date))
    start = end - datetime.timedelta(days=config.MARGIN_DAYS)
    rows = fetch_margin_balance(start.strftime("%Y%m%d"), end.strftime("%Y%m%d"))
    db.init_schema()
    now = datetime.datetime.now().isoformat(timespec="seconds")
    for row in rows:
        db.upsert_margin_flow(row["trade_date"], row["margin_balance"], now)
        if row.get("kosdaq_balance") is not None:  # 추가
            db.upsert_kosdaq_margin(row["trade_date"], row["kosdaq_balance"], now)
    logger.info("신용잔고 %d건 저장", len(rows))
    return len(rows)


def fetch_margin_balance(start_date: str, end_date: str) -> list:
    """start/end_date: YYYYMMDD. design.md 7.3 확정 스펙.
    T+1~2 지연 공표이므로 범위 조회로 지연분 자동 보충.
    반환: [{trade_date, margin_balance(원 단위)}, ...]
    """
    body = {
        "dmSearch": {
            "tmpV40": config.KOFIA_UNIT,
            "tmpV41": "1",
            "tmpV1": "D",
            "tmpV45": start_date,
            "tmpV46": end_date,
            "OBJ_NM": config.KOFIA_OBJ_NM,  # 추가
        }
    }
    # 삭제: 쿠키 없이 10초 제한으로 1회 호출 → 빈 응답·시간 초과
    # resp = requests.post(
    #     config.KOFIA_URL, data=json.dumps(body), headers=config.KOFIA_HEADERS, timeout=10
    # )
    # resp.raise_for_status()
    # data = resp.json()
    # ds1 = data.get("ds1", [])
    data = _post_kofia(body)  # 추가
    ds1 = data.get("ds1") or []  # 수정
    if not ds1:
        raise CollectError(f"신용잔고 데이터 없음: {start_date}~{end_date}")

    results = []
    for item in ds1:
        try:  # 추가: 응답 구조가 바뀌면 잘못 저장하지 않고 중단
            raw_date = datetime.datetime.strptime(str(item["TMPV1"]), "%Y%m%d").strftime("%Y%m%d")  # 수정: 날짜 형식 확인
            margin_balance = int(item["TMPV3"]) * 1_000_000  # 백만 원 -> 원 환산
        except (KeyError, TypeError, ValueError) as e:
            raise CollectError(f"신용잔고 응답 형식이 다름: {type(e).__name__}") from e
        row = {"trade_date": raw_date, "margin_balance": margin_balance}
        if str(item.get("TMPV4", "")).isdigit():  # 추가: 코스닥 신용융자 (TMPV2 = TMPV3 + TMPV4)
            row["kosdaq_balance"] = int(item["TMPV4"]) * 1_000_000
        results.append(row)
    return results


# ---------------- 3층: 종목별 (pykrx) ----------------

def fetch_stock_flow(trade_date: str, tickers: list) -> list:
    """유니버스 종목별 외국인/기관 순매수 + 거래량. sleep 1초 (design.md 7.1)."""
    if pykrx_stock is None:
        raise CollectError("pykrx 미설치")
    results = []
    for ticker in tickers:
        df = pykrx_stock.get_market_trading_value_by_date(trade_date, trade_date, ticker)
        time.sleep(1)
        if df is None or df.empty:
            continue
        row = df.iloc[0]
        ohlcv = pykrx_stock.get_market_ohlcv_by_date(trade_date, trade_date, ticker)
        volume = int(ohlcv.iloc[0]["거래량"]) if ohlcv is not None and not ohlcv.empty else None
        results.append(
            {
                "trade_date": trade_date,
                "ticker": ticker,
                "name": pykrx_stock.get_market_ticker_name(ticker),
                # 주의: 종목 단위 조회는 1층(시장/detail=True)과 컬럼 체계가 다름.
                # README 2.1.1.9 예시 기준 '외국인합계'/'기관합계' 컬럼이 그대로 존재.
                "foreign_net": int(row.get("외국인합계", row.get("외국인", 0))),
                "inst_net": int(row.get("기관합계", 0)),
                "volume": volume,
                "vol_ma20": None,  # signal.py 단계 또는 별도 배치에서 20일 평균 계산 후 갱신
            }
        )
    return results


def get_universe(trade_date: str, size: int = config.UNIVERSE_SIZE) -> list:
    """KOSPI200 시가총액 상위 size 종목 티커 리스트."""
    if pykrx_stock is None:
        raise CollectError("pykrx 미설치")
    cap_df = pykrx_stock.get_market_cap_by_ticker(trade_date, market="KOSPI")
    cap_df = cap_df.sort_values("시가총액", ascending=False)
    return list(cap_df.index[:size])


# ---------------- 2층: 업종 (3층 데이터 재활용) ----------------

def aggregate_sector_flow(trade_date: str, stock_rows: list, sector_map: dict) -> list:
    """sector_map: {ticker: (sector_code, sector_name)}. 별도 크롤링 없이 3층 집계."""
    agg = {}
    for r in stock_rows:
        sec = sector_map.get(r["ticker"])
        if not sec:
            continue
        code, name = sec
        if code not in agg:
            agg[code] = {"sector_code": code, "sector_name": name, "foreign_net": 0, "inst_net": 0}
        agg[code]["foreign_net"] += r.get("foreign_net") or 0
        agg[code]["inst_net"] += r.get("inst_net") or 0
    for v in agg.values():
        v["trade_date"] = trade_date
    return list(agg.values())


# ---------------- 오케스트레이션 ----------------

# 삭제: 하루치 수집 + 종목 50개 수집(1차 범위 제외) → 아래 collect_market / run 으로 대체
# def run(trade_date: str = None):
#     """일별 배치 진입점. 실패 시 fail-close (예외 전파 -> 상위에서 텔레그램 에러 알림).
#     trade_date: YYYY-MM-DD (signal.py 등 하위 모듈과 공유하는 공통 포맷). 생략 시 오늘 날짜.
#     """
#     # 수정: 반환/저장용 trade_date는 YYYY-MM-DD로 통일
#     # (기존 trade_date = trade_date or _today_str() 는 YYYYMMDD를 그대로 반환해
#     #  signal.process(result["trade_date"]) 호출 시 포맷 불일치로 항상 실패하는 버그가 있었음)
#     trade_date = db.normalize_date(trade_date) if trade_date else _today_str("%Y-%m-%d")
#     api_date = trade_date.replace("-", "")  # 추가: pykrx/KRX/KOFIA API는 YYYYMMDD(대시 없음) 필요
#
#     investor = fetch_investor_flow(api_date)
#     program = fetch_program_trading(api_date)
#
#     db.upsert_market_flow(
#         {
#             "trade_date": trade_date,
#             **investor,
#             **program,
#             "kospi_close": None,  # 필요 시 pykrx get_index_ohlcv로 보강
#             "kospi_volume": None,
#             "status": "collected",
#             "created_at": datetime.datetime.now().isoformat(),
#         }
#     )
#
#     # 삭제: 최근 7일 조회로는 5거래일 비교에 필요한 6건이 안 됨
#     # start = (datetime.date.today() - datetime.timedelta(days=7)).strftime("%Y%m%d")
#     # margin_rows = fetch_margin_balance(start, api_date)
#     # for m in margin_rows:
#     #     db.upsert_margin_flow(m["trade_date"], m["margin_balance"], datetime.datetime.now().isoformat())
#     collect_margin(trade_date)  # 추가
#
#     universe = get_universe(api_date)
#     stock_rows = fetch_stock_flow(api_date, universe)
#     db.bulk_insert_stock_flow(stock_rows)
#
#     # 업종 집계는 sector_map 준비 후 별도 호출 (섹터 매핑표는 config 또는 정적 파일로 관리 예정)
#
#     return {"trade_date": trade_date, "stock_count": len(stock_rows)}


# 추가
def collect_market(trade_date: str) -> int:
    """최근 MARKET_DAYS 일을 대조해 trade_date 와 빠진 날을 저장한다. 저장한 날짜 수를 돌려준다."""
    end = datetime.date.fromisoformat(db.normalize_date(trade_date))
    start = end - datetime.timedelta(days=config.MARKET_DAYS)
    investors = fetch_investor_range(start.strftime("%Y%m%d"), end.strftime("%Y%m%d"))
    today = end.isoformat()
    if today not in investors:
        raise NoTradingData(f"{today} 자료 없음 (휴장 또는 미공표)")
    db.init_schema()
    stored = {r["trade_date"] for r in db.get_recent_market_flow(today, config.MARKET_DAYS)}
    targets = [d for d in sorted(investors) if d == today or d not in stored]
    for i, day in enumerate(targets):
        if i:
            time.sleep(1)
        program = fetch_program_trading(day.replace("-", ""))
        db.upsert_market_flow({
            "trade_date": day, **investors[day], **program, "kospi_close": None, "kospi_volume": None,
            "status": "collected", "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        })
    logger.info("시장 수급 %d일 저장", len(targets))
    return len(targets)


# 추가
# 추가
def collect_kosdaq(trade_date: str) -> int:
    """코스닥의 trade_date 와 빠진 날을 저장한다. 저장한 날짜 수를 돌려준다."""
    end = datetime.date.fromisoformat(db.normalize_date(trade_date))
    start = end - datetime.timedelta(days=config.MARKET_DAYS)
    investors = fetch_investor_range(start.strftime("%Y%m%d"), end.strftime("%Y%m%d"), "KOSDAQ")
    today = end.isoformat()
    if today not in investors:
        raise NoTradingData(f"코스닥 {today} 자료 없음")
    db.init_schema()
    stored = {r["trade_date"] for r in db.get_recent_kosdaq_flow(today, config.MARKET_DAYS)}
    targets = [d for d in sorted(investors) if d == today or d not in stored]
    for i, day in enumerate(targets):
        if i:
            time.sleep(1)
        program = fetch_program_trading(day.replace("-", ""), config.KRX_MKT_ID_KOSDAQ)
        db.upsert_kosdaq_flow({"trade_date": day, **investors[day], **program,
                               "created_at": datetime.datetime.now().isoformat(timespec="seconds")})
    logger.info("코스닥 수급 %d일 저장", len(targets))
    return len(targets)


def run(trade_date: str) -> None:
    """시장 수급은 실패하면 중단, 신용잔고는 실패해도 저장된 값으로 계속한다."""
    collect_market(trade_date)
    try:  # 추가: 코스닥이 실패해도 코스피 브리핑은 보낸다
        collect_kosdaq(trade_date)
    except CollectError as e:
        logger.warning("코스닥 없이 계속: %s", e)
    try:
        collect_margin(trade_date)
    except CollectError as e:
        logger.warning("신용잔고 없이 계속: %s", e)
