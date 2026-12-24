# -*- coding: utf-8 -*-
"""신호 규칙 S1~S6 (design.md 5장). 전부 순수 함수 -> 단위 테스트는 design.md 기준으로 작성.

입력 rows는 db.py의 dict 리스트 형태를 그대로 받는다 (최신순 정렬 가정).
"""
import datetime
from . import config


# ---------------- S1: 기관 연속 순매수 ----------------

def s1_inst_streak(rows: list, n: int = config.STREAK_N) -> bool:
    """최근 n일 inst_net 연속 양(+) AND 오늘이 어제보다 증가.
    rows: get_recent_market_flow(...) 결과, 최신순(rows[0]=오늘).
    """
    if len(rows) < n + 1:
        return False
    recent_n = rows[:n]
    if not all(r["inst_net"] is not None and r["inst_net"] > 0 for r in recent_n):
        return False
    today, yesterday = rows[0], rows[1]
    if today["inst_net"] is None or yesterday["inst_net"] is None:
        return False
    return today["inst_net"] > yesterday["inst_net"]


# ---------------- S2: 외국인 + 비차익 동시 방향성 ----------------

def s2_foreign_direction(row: dict) -> bool:
    foreign_net = row.get("foreign_net")
    prog_nonarb_net = row.get("prog_nonarb_net")
    if foreign_net is None or prog_nonarb_net is None:
        return False
    return foreign_net > 0 and prog_nonarb_net > 0


# ---------------- S3: 종목별 외국인+기관 동반 순매수 ----------------

def s3_dual_buy(stock_rows: list) -> list:
    """외국인·기관 동시 순매수 종목의 ticker 리스트 반환."""
    result = []
    for r in stock_rows:
        f, i = r.get("foreign_net"), r.get("inst_net")
        if f is not None and i is not None and f > 0 and i > 0:
            result.append(r["ticker"])
    return result


# ---------------- S4: 신용잔고 급증 (최신 공표일 기준) ----------------

def s4_margin_surge(margin_rows: list, x: float = config.MARGIN_SURGE_X) -> bool:
    """margin_rows: get_recent_margin_flow(...) 결과, 최신순.
    design.md: 당일 데이터 없음이 정상(T+1~2 지연) -> 최신 공표일 기준으로 5거래일 비교.
    """
    if len(margin_rows) < 6:
        return False
    latest = margin_rows[0]["margin_balance"]
    base = margin_rows[5]["margin_balance"]
    if not latest or not base or base == 0:
        return False
    return (latest / base - 1) >= x


# ---------------- S5: 이벤트일 (만기일/분기말) ----------------

def _second_thursday(year: int, month: int) -> datetime.date:
    d = datetime.date(year, month, 1)
    thursdays = 0
    while True:
        if d.weekday() == 3:  # Thursday
            thursdays += 1
            if thursdays == 2:
                return d
        d += datetime.timedelta(days=1)


def _quarter_end_date(year: int, month: int) -> datetime.date:
    if month == 12:
        next_month = datetime.date(year + 1, 1, 1)
    else:
        next_month = datetime.date(year, month + 1, 1)
    return next_month - datetime.timedelta(days=1)


# 추가: 날짜가 고정된 휴장일. 설·추석·대체공휴일·임시공휴일은 반영하지 않는다
_FIXED_HOLIDAYS = {(1, 1), (3, 1), (5, 1), (5, 5), (6, 6), (8, 15), (10, 3), (10, 9), (12, 25), (12, 31)}


# 추가
def _business_day(d: datetime.date, step: int) -> datetime.date:
    """d 가 영업일이면 그대로, 아니면 step(+1/-1) 방향의 가장 가까운 영업일."""
    while d.weekday() >= 5 or (d.month, d.day) in _FIXED_HOLIDAYS:
        d += datetime.timedelta(days=step)
    return d


def s5_event_day(trade_date: str) -> bool:
    """trade_date: YYYY-MM-DD. 만기일(매월 둘째 목요일) 또는 분기말 ±1영업일이면 True."""
    d = datetime.date.fromisoformat(trade_date)
    # 삭제: 달력 날짜 기준이라 주말·연말을 건너뛰지 못하고, 분기 다음 달 첫 영업일을 놓침
    # window = {d - datetime.timedelta(days=1), d, d + datetime.timedelta(days=1)}
    #
    # expiry = _second_thursday(d.year, d.month)
    # if expiry in window:
    #     return True
    #
    # if d.month in config.QUARTER_END_MONTHS:
    #     q_end = _quarter_end_date(d.year, d.month)
    #     if q_end in window:
    #         return True
    # return False
    # 추가: 이벤트일(휴장이면 앞 영업일)과 그 앞뒤 영업일을 비교
    last_month = d.replace(day=1) - datetime.timedelta(days=1)
    events = [_second_thursday(d.year, d.month)]
    events += [_quarter_end_date(m.year, m.month) for m in (d, last_month) if m.month in config.QUARTER_END_MONTHS]
    one = datetime.timedelta(days=1)
    for event in events:
        day = _business_day(event, -1)
        if d in (_business_day(day - one, -1), day, _business_day(day + one, 1)):
            return True
    return False


# ---------------- S6: 거래량 필터 ----------------

def s6_volume_filter(stock_row: dict) -> bool:
    v, ma20 = stock_row.get("volume"), stock_row.get("vol_ma20")
    if v is None or ma20 is None:
        return False
    return v >= ma20


# ---------------- verdict 판정 (design.md 5장 우선순위) ----------------

def compute_verdict(s1: bool, s2: bool, s4: bool, s5: bool) -> str:
    if s5:
        return "NEUTRAL"       # 이벤트일 -> 신호 무효화 (F6)
    if s4:
        return "CAUTION"       # 신용 과열 -> 매수신호 감쇠
    if s1 and s2:
        return "BUY_BIAS"
    return "NEUTRAL"           # s1 xor s2 포함, 그 외 전부


def compute_top_stocks(stock_rows: list, max_n: int = config.TOP_STOCKS_MAX) -> list:
    """S3 ∩ S6 통과 종목을 foreign_net+inst_net 합산 내림차순 최대 max_n개."""
    dual = set(s3_dual_buy(stock_rows))
    candidates = [
        r for r in stock_rows
        if r["ticker"] in dual and s6_volume_filter(r)
    ]
    candidates.sort(key=lambda r: (r["foreign_net"] or 0) + (r["inst_net"] or 0), reverse=True)
    return [
        {
            "ticker": r["ticker"],
            "name": r.get("name"),
            "foreign_net": r["foreign_net"],
            "inst_net": r["inst_net"],
        }
        for r in candidates[:max_n]
    ]
