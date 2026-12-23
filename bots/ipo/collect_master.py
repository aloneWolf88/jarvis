# -*- coding: utf-8 -*-
"""T2: KIND 신규상장 목록(공모가·공모금액·상장주식수) → ipo_master. 여러 번 실행해도 결과가 같다.

실행:  .venv\\Scripts\\python.exe -m bots.ipo.collect_master
"""
import logging
import re
import sys
from collections import Counter
from datetime import date

import requests
from bs4 import BeautifulSoup

from bots.ipo import config, db

logger = logging.getLogger(__name__)

URL = "https://kind.krx.co.kr/listinvstg/listingcompany.do"
MAIN_URL = URL + "?method=searchListingTypeMain"
TIMEOUT = 30
FROM_DATE = "2023-06-26"  # 상장일 가격제한폭 60~400% 적용 시작
PAGE_SIZE = 3000
MARKETS = {"1": "유가증권", "2": "코스닥", "6": "코넥스"}

HEADERS = ("회사명", "종목코드", "상장일", "상장유형", "증권구분",
           "공모가 (원)", "공모금액 (천원)", "최초상장주식수 (주)")
COLUMNS = ("code", "name", "market", "listing_date", "listing_type",
           "offer_price", "offer_amount", "listed_shares", "exclude_reason")

# 설계 9장 T2 확인 수치. 이후 상장이 늘어도 비교할 수 있게 기준일까지만 센다.
CHECK_UNTIL = "2026-12-22"
EXPECTED_ROWS, EXPECTED_CODES = 414, 413
EXPECTED_EXCLUDED = {"스팩": 105, "코넥스": 26, "이전상장": 14, "재상장": 11, "리츠·인프라": 3, "DR": 2}
EXPECTED_TARGETS = {"2023": 50, "2024": 74, "2025": 73, "2026": 56}


def fetch(session, market_type: str, to_date: str) -> bytes:
    data = {"method": "searchListingTypeSub", "forward": "listingtype_down",
            "currentPageSize": str(PAGE_SIZE), "pageIndex": "1", "orderMode": "1", "orderStat": "D",
            "marketType": market_type, "secuGrpArrStr": "0|ST|FS|MF|SC|RT|IF|DR|",
            "listTypeArrStr": "01|02|03|04|05|", "choicTypeArrStr": "02|03|05|",
            "fromDate": FROM_DATE, "toDate": to_date}
    res = session.post(URL, data=data, headers={"Referer": MAIN_URL}, timeout=TIMEOUT)
    res.raise_for_status()
    return res.content


def _num(value: str):
    """'-' 와 빈 값은 0이 아니라 NULL. 그 밖의 형식은 ValueError"""
    value = value.replace(",", "").strip()
    return None if value in ("", "-") else int(value)


def exclude_reason(name: str, market: str, listing_type: str, security: str):
    """분석 대상이면 None"""
    if "스팩" in name or "기업인수목적" in name:
        return "스팩"
    if market == "코넥스":
        return "코넥스"
    if listing_type != "신규상장":
        return listing_type
    if security == "주식예탁증권":
        return "DR"
    if security in ("부동산투자회사", "사회간접자본투융자회사"):
        return "리츠·인프라"
    if security != "주권":
        return f"증권구분: {security}"
    return None


def parse(content: bytes, market: str) -> list:
    """확장자만 xls 인 HTML 표(cp949) → dict 목록. 형식이 다르면 ValueError"""
    trs = BeautifulSoup(content.decode("cp949"), "html.parser").find_all("tr")
    table = [[" ".join(c.get_text(" ").split()) for c in tr.find_all(["th", "td"])] for tr in trs]
    if not table or not set(HEADERS) <= set(table[0]):
        raise ValueError(f"{market}: KIND 표 열이 다릅니다: {table[0] if table else '표 없음'}")
    if len(table) - 1 >= PAGE_SIZE:
        raise ValueError(f"{market}: {PAGE_SIZE}건 이상이라 목록이 잘렸을 수 있습니다")
    index = [table[0].index(h) for h in HEADERS]
    rows = []
    for line, cells in enumerate(table[1:], 2):
        try:
            if len(cells) != len(table[0]):
                raise ValueError(f"열 개수 {len(cells)}")
            name, code, listed, listing_type, security, price, amount, shares = (cells[i] for i in index)
            if not name or not re.fullmatch(r"[0-9A-Z]{6}", code):
                raise ValueError(f"종목명·코드 오류 {name!r} {code!r}")
            amount = _num(amount)
            rows.append({"code": code, "name": name, "market": market,
                         "listing_date": date.fromisoformat(listed).isoformat(),
                         "listing_type": listing_type, "offer_price": _num(price),
                         "offer_amount": None if amount is None else amount * 1000,  # 천원 → 원
                         "listed_shares": _num(shares),
                         "exclude_reason": exclude_reason(name, market, listing_type, security)})
        except ValueError as e:
            raise ValueError(f"{market} {line}번째 줄: {e}") from e
    return rows


def collect(to_date: str) -> list:
    rows = []
    with requests.Session() as session:
        session.headers["User-Agent"] = "Mozilla/5.0"
        session.get(MAIN_URL, timeout=TIMEOUT).raise_for_status()  # 쿠키
        for market_type, market in MARKETS.items():
            part = parse(fetch(session, market_type, to_date), market)
            if not part:
                raise ValueError(f"{market}: 0건 응답")
            logger.info("%s: %d행", market, len(part))
            rows += part
    return rows


def latest(rows: list) -> list:
    """같은 코드가 여러 번 나오면(코넥스 → 코스닥 이전 등) 나중 상장 건만"""
    return list({r["code"]: r for r in sorted(rows, key=lambda r: r["listing_date"])}.values())


def save(conn, rows: list):
    """KIND 값으로 갱신. inst_competition 등 다른 단계의 열은 건드리지 않는다."""
    known = {r[0] for r in conn.execute("SELECT code FROM ipo_master")}
    missing = known - {r["code"] for r in rows}
    if missing:  # 폐지 종목도 목록에 남으므로 줄었다면 응답이 불완전한 것
        raise ValueError(f"기존 종목이 KIND 응답에 없음 {len(missing)}건: {sorted(missing)[:10]}")
    updates = ", ".join(f"{c}=excluded.{c}" for c in COLUMNS[1:])
    conn.executemany(
        f"INSERT INTO ipo_master ({', '.join(COLUMNS)}) VALUES ({', '.join(':' + c for c in COLUMNS)}) "
        f"ON CONFLICT(code) DO UPDATE SET {updates}", rows)


def verify(conn, raw: list) -> bool:
    """설계 9장 T2 수치, 기준 CSV 대조, 대상 종목의 빈 값 보고"""
    ok = True

    def check(name, actual, expected):
        nonlocal ok
        match = actual == expected
        ok &= match
        logger.log(logging.INFO if match else logging.ERROR, "%s %s: 수집 %s / 설계 %s",
                   "일치" if match else "불일치", name, actual, expected)

    old = [r for r in raw if r["listing_date"] <= CHECK_UNTIL]
    check("전체 행", len(old), EXPECTED_ROWS)
    check("제외(행 기준)", dict(Counter(r["exclude_reason"] for r in old if r["exclude_reason"])), EXPECTED_EXCLUDED)
    check("종목", conn.execute("SELECT count(*) FROM ipo_master WHERE listing_date <= ?",
                             (CHECK_UNTIL,)).fetchone()[0], EXPECTED_CODES)
    check("연도별 대상", dict(conn.execute(
        "SELECT substr(listing_date, 1, 4) y, count(*) FROM ipo_master "
        "WHERE exclude_reason IS NULL AND listing_date <= ? GROUP BY y ORDER BY y",
        (CHECK_UNTIL,)).fetchall()), EXPECTED_TARGETS)

    seed_count = conn.execute("SELECT count(*) FROM ipo_seed").fetchone()[0]
    same = conn.execute("SELECT count(*) FROM ipo_seed s JOIN ipo_master m USING (code) "
                        "WHERE s.offer_price = m.offer_price AND s.listing_date = m.listing_date").fetchone()[0]
    check("기준 CSV 공모가·상장일", (same, seed_count), (29, 29))

    for r in conn.execute("SELECT code, name, listing_date, offer_price, offer_amount, listed_shares FROM ipo_master "
                          "WHERE exclude_reason IS NULL AND (offer_price IS NULL OR offer_amount IS NULL "
                          "OR listed_shares IS NULL)"):
        logger.warning("대상 종목 빈 값: %s", dict(r))
    return ok


def run(db_path=None, to_date=None) -> bool:
    raw = collect(to_date or date.today().isoformat())
    with db.get_conn(db_path) as conn:
        db.init_schema(conn)
        save(conn, latest(raw))
    with db.get_conn(db_path) as conn:
        return verify(conn, raw)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        ok = run()
    except Exception:
        logger.exception("KIND 목록 수집 실패")
        return 1
    logger.info("T2 %s: %s", "완료" if ok else "검증 실패", config.DB_PATH)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
