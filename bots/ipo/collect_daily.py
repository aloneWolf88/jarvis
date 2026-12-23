# -*- coding: utf-8 -*-
"""T4: 상장일부터 며칠간의 일봉(네이버, 수정주가) → ipo_daily, 공모가 대비 결과(%) → ipo_result.

최종 확인 구간(2026-01~08 상장)의 가격·수익률은 로그에 남기지 않는다 (설계 10장).
실행:  .venv\\Scripts\\python.exe -m bots.ipo.collect_daily [--all]
"""
import argparse
import logging
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import requests
from bs4 import BeautifulSoup

from bots.ipo import config, db

logger = logging.getLogger(__name__)

NAVER_URL = "https://fchart.stock.naver.com/sise.nhn"
KIND_URL = "https://kind.krx.co.kr/listinvstg/pubprcCmpStkprcByIssue.do"
FROM_DATE = "2023-06-26"
TIMEOUT = 30
WORKERS = 4
KEEP_DAYS = 6          # 저장할 거래일 수
TOLERANCE = 1.0        # 두 출처의 시초가 수익률 허용 차이(%p)


def kind_prices(to_date: str) -> dict:
    """{(종목명, 상장일): (수정공모가, 상장일 시가, 상장일 종가)}"""
    with requests.Session() as session:
        session.headers["User-Agent"] = "Mozilla/5.0"
        main = KIND_URL + "?method=pubprcCmpStkprcByIssueMain"
        session.get(main, timeout=TIMEOUT).raise_for_status()
        res = session.post(KIND_URL, headers={"Referer": main}, timeout=TIMEOUT, data={
            "method": "pubprcCmpStkprcByIssueSub", "forward": "pubprcCmpStkprcByIssue_down",
            "currentPageSize": "3000", "pageIndex": "1", "marketType": "",
            "fromDate": FROM_DATE, "toDate": to_date})
        res.raise_for_status()
    return parse_kind(res.content)


def parse_kind(content: bytes) -> dict:
    trs = BeautifulSoup(content.decode("cp949"), "html.parser").find_all("tr")
    table = [[" ".join(c.get_text(" ").split()) for c in tr.find_all(["th", "td"])] for tr in trs]
    head = table[0] if table else []
    if head[:6] != ["회사명", "주관사", "상장일", "공모가", "(수정)공모가", "상장일"] or table[1][:3] != ["시가", "등락률", "종가"]:
        raise ValueError(f"KIND 가격표 열이 다릅니다: {head}")
    found = {}
    for r in table[2:]:
        if len(r) < 9 or not re.fullmatch(r"\d{4}-\d\d-\d\d", r[2]):
            raise ValueError(f"KIND 가격표 행 오류: {r[:3]}")
        nums = [float(v.replace(",", "")) if re.fullmatch(r"[\d,]+(\.\d+)?", v) else 0 for v in (r[4], r[5], r[7])]
        found[(r[0], r[2])] = tuple(nums)
    return found


def daily(code: str, listing_date: str, until: date) -> list:
    """[(날짜, 시, 고, 저, 종, 거래량)] 상장일부터 KEEP_DAYS 거래일.
    pykrx 와 같은 네이버 주소지만 pykrx 는 timeout 이 없어 멈출 수 있으므로 직접 부른다."""
    begin = date.fromisoformat(listing_date)
    res = requests.get(NAVER_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=TIMEOUT, params={
        "symbol": code, "timeframe": "day", "count": (date.today() - begin).days + 5, "requestType": "0"})
    res.raise_for_status()
    return parse_naver(res.text, listing_date, until)


def parse_naver(xml: str, listing_date: str, until: date) -> list:
    rows = []
    for item in re.findall(r'<item data="(\d{8}(?:\|\d+){5})"', xml):
        day, *values = item.split("|")
        day = f"{day[:4]}-{day[4:6]}-{day[6:]}"
        if listing_date <= day <= until.isoformat() and int(values[0]) > 0:  # 거래정지일은 시가 0
            rows.append((day, *map(int, values)))
    return sorted(rows)[:KEEP_DAYS]


def result(offer_price: int, listing_date: str, days: list, kind) -> dict:
    """공모가 대비 %. 네이버 주가는 수정주가이므로 공모가도 KIND 수정공모가로 맞춘다"""
    if not days or days[0][0] != listing_date:
        return {"open_ret": None, "close_ret": None, "next_open_ret": None, "basis": None, "note": "상장일 일봉 없음"}
    first_open, first_close = days[0][1], days[0][4]
    kind_offer, kind_open = (kind[0], kind[1]) if kind else (0, 0)
    note = None
    if kind_offer and kind_open:
        base, basis = kind_offer, "KIND 수정공모가"
        kind_ret = (kind_open / kind_offer - 1) * 100
        if abs((first_open / base - 1) * 100 - kind_ret) > TOLERANCE:
            # 두 출처의 수정 시점이 다르다. 같은 출처 안의 비율(KIND 시가/공모가)을 시초가 수익률로 쓴다
            base, note = first_open / (kind_open / kind_offer), "시가 차이: KIND 비율 사용"
    else:
        base, basis = offer_price, "확정공모가"
    pct = lambda price: round((price / base - 1) * 100, 2)  # noqa: E731
    return {"open_ret": pct(first_open), "close_ret": pct(first_close),
            "next_open_ret": pct(days[1][1]) if len(days) > 1 else None, "basis": basis, "note": note}


def save(conn, code: str, days: list, values: dict):
    if days:
        conn.execute("DELETE FROM ipo_daily WHERE code=?", (code,))
        conn.executemany("INSERT INTO ipo_daily (code, trade_date, open, high, low, close, volume) "
                         "VALUES (?,?,?,?,?,?,?)", [(code, *d) for d in days])
    conn.execute("INSERT OR REPLACE INTO ipo_result (code, open_ret, close_ret, next_open_ret, basis, note) "
                 "VALUES (:code, :open_ret, :close_ret, :next_open_ret, :basis, :note)", {"code": code, **values})


def report(conn, until: date) -> bool:
    """누락과 기준 CSV 대조. 최종 확인 구간은 건수만"""
    ok = True
    rows = conn.execute("SELECT m.code, m.name, m.listing_date, r.* FROM ipo_master m LEFT JOIN ipo_result r USING (code) "
                        "WHERE exclude_reason IS NULL AND listing_date < ?", (until.isoformat(),)).fetchall()
    missing = [r["name"] for r in rows if r["open_ret"] is None]
    no_next = [r["name"] for r in rows if r["open_ret"] is not None and r["next_open_ret"] is None]
    ok &= not missing
    logger.info("상장일 결과 %d/%d, 다음 날 없음 %d", len(rows) - len(missing), len(rows), len(no_next))
    if missing or no_next:
        logger.warning("상장일 누락 %s / 다음 날 누락 %s", missing, no_next)
    logger.info("출처별 시가가 달라 KIND 비율을 쓴 종목 %d", sum(bool(r["note"]) for r in rows))
    odd = [r["name"] for r in rows if r["open_ret"] is not None and not -40.5 <= r["open_ret"] <= 300.5]
    if odd:  # 상장일 가격 범위는 공모가의 60~400%
        ok = False
        logger.error("가격 범위(60~400%%)를 벗어난 종목: %s", odd)
    for r in conn.execute("SELECT s.*, r.open_ret, r.close_ret FROM ipo_seed s JOIN ipo_master m USING (code) "
                          "LEFT JOIN ipo_result r USING (code) WHERE m.exclude_reason IS NULL"):
        seed = [(r[c] / r["offer_price"] - 1) * 100 for c in ("open_price", "first_close")]
        got = [r["open_ret"], r["close_ret"]]
        if None in got or any(abs(a - b) > 0.1 for a, b in zip(seed, got)):
            logger.warning("기준 CSV 차이 %s: 기준 %s / 수집 %s", r["name"], [round(v, 1) for v in seed], got)
    return ok


def run(db_path=None, everything=False, until=None) -> bool:
    until = until or date.today()
    with db.get_conn(db_path) as conn:
        db.init_schema(conn)
        rows = conn.execute(
            "SELECT code, name, listing_date, offer_price FROM ipo_master m WHERE exclude_reason IS NULL "
            "AND listing_date <= ? AND (? OR (SELECT count(*) FROM ipo_daily d WHERE d.code = m.code) < ?)",
            (until.isoformat(), 1 if everything else 0, KEEP_DAYS)).fetchall()
    kind = kind_prices(until.isoformat())
    logger.info("일봉 대상 %d종목, KIND 가격표 %d건", len(rows), len(kind))

    def work(r):
        try:
            return r, daily(r["code"], r["listing_date"], until), None
        except Exception as e:
            return r, None, f"{type(e).__name__}: {e}"

    with ThreadPoolExecutor(WORKERS) as pool:
        for r, days, error in pool.map(work, rows):
            if error:
                logger.error("%s %s 일봉 실패: %s", r["code"], r["name"], error)
                continue
            with db.get_conn(db_path) as conn:
                save(conn, r["code"], days,
                     result(r["offer_price"], r["listing_date"], days, kind.get((r["name"], r["listing_date"]))))
    with db.get_conn(db_path) as conn:
        return report(conn, until)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--all", action="store_true", help="이미 받은 종목도 다시")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        ok = run(everything=args.all)
    except Exception:
        logger.exception("일봉 수집 실패")
        return 1
    logger.info("T4 %s: %s", "완료" if ok else "확인 필요", config.DB_PATH)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
