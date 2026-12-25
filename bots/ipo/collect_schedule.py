# -*- coding: utf-8 -*-
"""KIND 공모기업현황의 상장예정일 → ipo_prediction.listing_date. 매일 다시 읽어 바뀐 날짜를 반영한다.

직접 등록한 날짜(notify --listing)는 바꾸지 않는다.
실행:  .venv\\Scripts\\python.exe -m bots.ipo.collect_schedule
"""
import logging
import re
import sys
from datetime import date, timedelta

import requests
from bs4 import BeautifulSoup

from bots.ipo import db

logger = logging.getLogger(__name__)

URL = "https://kind.krx.co.kr/listinvstg/pubofrprogcom.do"
MAIN_URL = URL + "?method=searchPubofrProgComMain"
TIMEOUT = 20
DAYS = 365          # 조회 기간은 신고서 제출일 기준. 정정이 길어지면 제출 후 몇 달 뒤에 상장한다
PAGE_SIZE = 3000
HEADERS = ("회사명", "신고서제출일", "상장예정일")


def fetch(today: date) -> bytes:
    data = {"method": "searchPubofrProgComSub", "forward": "pubofrprogcom_down",
            "currentPageSize": str(PAGE_SIZE), "pageIndex": "1", "orderMode": "1", "orderStat": "D", "marketType": "",
            "fromDate": (today - timedelta(DAYS)).isoformat(), "toDate": today.isoformat()}
    with requests.Session() as session:
        session.headers["User-Agent"] = "Mozilla/5.0"
        session.get(MAIN_URL, timeout=TIMEOUT).raise_for_status()  # 쿠키
        res = session.post(URL, data=data, headers={"Referer": MAIN_URL}, timeout=TIMEOUT)
        res.raise_for_status()
        return res.content


def key(name: str) -> str:
    """DART와 KIND의 회사명 표기 차이(공백, 주식회사)를 없앤다"""
    return re.sub(r"\s+|\(주\)|㈜|주식회사", "", name)


def parse(content: bytes) -> dict:
    """{회사명: 상장예정일}. 날짜가 '-' 이면 None. 형식이 다르면 ValueError"""
    trs = BeautifulSoup(content.decode("cp949"), "html.parser").find_all("tr")
    table = [[" ".join(c.get_text(" ").split()) for c in tr.find_all(["th", "td"])] for tr in trs]
    if not table or not set(HEADERS) <= set(table[0]):
        raise ValueError(f"KIND 공모기업현황 열이 다릅니다: {table[0] if table else '표 없음'}")
    if not 1 <= len(table) - 1 < PAGE_SIZE:
        raise ValueError(f"KIND 공모기업현황 {len(table) - 1}건. 목록이 비었거나 잘렸습니다")
    index = [table[0].index(h) for h in HEADERS]
    found = {}
    for cells in table[1:]:
        if len(cells) != len(table[0]):
            raise ValueError(f"KIND 공모기업현황 열 개수 {len(cells)}")
        name, filed, listing = (cells[i] for i in index)
        listing = None if listing in ("", "-") else date.fromisoformat(listing).isoformat()
        filed = date.fromisoformat(filed).isoformat()
        if key(name) not in found or filed > found[key(name)][0]:  # 다시 신고한 회사는 나중 것
            found[key(name)] = (filed, listing)
    return {name: listing for name, (_, listing) in found.items()}


def update(conn, schedule: dict, today: date) -> int:
    """아직 상장하지 않은 예측 종목의 상장 예정일을 맞춘다. 바꾼 종목 수"""
    changed = 0
    for r in conn.execute("SELECT DISTINCT p.corp_code, p.name, p.sub_start, p.listing_date, p.listing_manual "
                          "FROM ipo_prediction p WHERE NOT EXISTS (SELECT 1 FROM ipo_master m "
                          "WHERE m.corp_code = p.corp_code AND m.listing_date <= ?)", (today.isoformat(),)).fetchall():
        if key(r["name"]) not in schedule:
            logger.warning("%s: KIND 공모기업현황에 없음. 상장 예정일을 그대로 둠", r["name"])
            continue
        new, old = schedule[key(r["name"])], r["listing_date"]
        if new == old:
            continue
        if r["listing_manual"]:
            logger.warning("%s: 직접 등록한 상장 예정일 %s 사용 (KIND %s)", r["name"], old, new)
            continue
        if new and (new <= r["sub_start"] or date.fromisoformat(new).weekday() >= 5):
            logger.warning("%s: KIND 상장 예정일 %s 이 청약 전이거나 주말이라 쓰지 않음", r["name"], new)
            continue
        # 일정이 바뀌면 전날 알림도 새 날짜로 다시 보낸다. '-' 로 바뀌면 옛 날짜로 알리지 않게 지운다
        conn.execute("UPDATE ipo_prediction SET listing_date=?, listing_sent_at=NULL WHERE corp_code=?",
                     (new, r["corp_code"]))
        logger.info("%s 상장 예정일 %s → %s", r["name"], old, new)
        changed += 1
    return changed


def run():
    today = date.today()
    schedule = parse(fetch(today))
    with db.get_conn() as conn:
        db.init_schema(conn)
        changed = update(conn, schedule, today)
    logger.info("KIND 공모기업현황 %d종목, 상장 예정일 변경 %d건", len(schedule), changed)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        run()
    except Exception:
        logger.exception("상장 예정일 수집 실패")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
