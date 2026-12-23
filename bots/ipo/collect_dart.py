# -*- coding: utf-8 -*-
"""T3: DART 투자설명서·증권발행실적보고서 → 청약일, 경쟁률, 확약 신청, 유통물량, 배정 확약.

종목마다 저장하므로 중간에 끊겨도 이어서 받는다. 이미 읽은 종목은 건너뛴다.
실행:  .venv\\Scripts\\python.exe -m bots.ipo.collect_dart [--all] [종목코드 ...]
"""
import argparse
import logging
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, timedelta

from bots.ipo import dart, dart_parse, db

logger = logging.getLogger(__name__)

WORKERS = 8   # 원문은 저장해 두므로 두 번째부터는 읽기 작업만 한다
LOOKBACK_DAYS = 200
MIN_RATE = 80.0        # 설계 9장: 항목별 성공률 하한(%)
SEED_TOLERANCE = 0.5   # 설계 9장: 기준 CSV 유통비율과의 허용 차이(%p)


def _day(iso: str, days: int = 0) -> str:
    return (date.fromisoformat(iso) + timedelta(days)).strftime("%Y%m%d")


def read_stock(code: str, corp_code: str, listing_date: str, listed_shares: int) -> dict:
    """한 종목의 공시를 받아 읽는다 (작업 프로세스에서 실행)"""
    docs = dart.filings(corp_code, _day(listing_date, -LOOKBACK_DAYS), _day(listing_date, 10))
    result = {"code": code, "corp_code": corp_code, "notes": []}
    for doc in reversed([d for d in docs if "투자설명서" in d["report_nm"]]):
        values = dart_parse.prospectus(dart.document(doc["rcept_no"]), listed_shares)
        if values["sub_start"] and doc["rcept_dt"] > values["sub_start"].replace("-", ""):
            continue  # 청약 시작 뒤에 고친 문서는 청약 전에 알 수 없던 값이다
        result.update(values, prospectus_no=doc["rcept_no"], url=dart.viewer_url(doc["rcept_no"]))
        break
    else:
        result["notes"].append("투자설명서 없음")
        return result
    if not values["sub_start"]:
        result["notes"].append("청약일")
    elif not values["sub_start"] < listing_date:
        result["notes"].append(f"청약일 이상 {values['sub_start']}")
        result["sub_start"] = result["sub_end"] = None
    if values["inst_competition"] is None:
        result["notes"].append("경쟁률")
    if not values["demand"]:
        result["notes"].append("확약 신청")
    if values["float_shares"] is None:
        result["notes"].append(f"유통물량({values['float_how']})")

    reports = [d for d in docs if "발행실적보고서" in d["report_nm"] and d["rcept_no"] > result["prospectus_no"]]
    if reports:
        result["alloc"] = dart_parse.performance(dart.document(reports[-1]["rcept_no"]))
    if not result.get("alloc"):
        result["notes"].append("배정 확약")
    return result


def save(conn, r: dict):
    conn.execute("UPDATE ipo_master SET corp_code=?, sub_start=?, sub_end=?, inst_competition=?, sub_limit=?, "
                 "deposit_rate=?, prospectus_no=?, dart_note=? WHERE code=?",
                 (r["corp_code"], r.get("sub_start"), r.get("sub_end"), r.get("inst_competition"),
                  r.get("sub_limit"), r.get("deposit_rate"), r.get("prospectus_no"),
                  ", ".join(r["notes"]) or None, r["code"]))
    conn.execute("DELETE FROM ipo_demand WHERE code=?", (r["code"],))
    counts = r.get("demand_counts") or {}
    conn.executemany("INSERT INTO ipo_demand (code, period, requests, shares, source_url) VALUES (?,?,?,?,?)",
                     [(r["code"], p, counts.get(p), s, r["url"]) for p, s in (r.get("demand") or {}).items()])
    gross, alloc = r.get("float_shares"), r.get("alloc")
    locked = sum(v for p, v in alloc.items() if p != "미확약") if alloc else None
    net = gross - locked if gross is not None and locked is not None else None
    net_pct = round(net / gross * r["float_pct"], 2) if net is not None and gross else None
    conn.execute("INSERT OR REPLACE INTO ipo_float (code, gross_float_shares, gross_float_pct, alloc_lockup_shares, "
                 "net_float_shares, net_float_pct, source_url) VALUES (?,?,?,?,?,?,?)",
                 (r["code"], gross, r.get("float_pct"), locked, net, net_pct, r.get("url")))


def report(conn) -> bool:
    """항목별 성공률과 기준 14종목 대조"""
    ok = True
    total, *found = conn.execute(
        "SELECT count(*), sum(sub_start IS NOT NULL), sum(inst_competition IS NOT NULL), "
        "sum(EXISTS(SELECT 1 FROM ipo_demand d WHERE d.code = m.code)), sum(gross_float_pct IS NOT NULL), "
        "sum(net_float_pct IS NOT NULL), sum(sub_limit IS NOT NULL) "
        "FROM ipo_master m LEFT JOIN ipo_float f USING (code) WHERE exclude_reason IS NULL").fetchone()
    for name, n in zip(("청약일", "경쟁률", "확약 신청", "유통비율", "배정 확약 반영", "청약한도"), found):
        rate = 100 * (n or 0) / total if total else 0
        good = rate >= MIN_RATE or name in ("배정 확약 반영", "청약한도")  # 점수에 쓰지 않는 항목은 보고만
        ok &= good
        logger.log(logging.INFO if good else logging.ERROR, "%s: %d/%d (%.1f%%)", name, n or 0, total, rate)
    for r in conn.execute("SELECT s.code, s.name, s.net_float_pct seed, f.gross_float_pct gross, f.net_float_pct net "
                          "FROM ipo_seed s LEFT JOIN ipo_float f USING (code) WHERE s.net_float_pct IS NOT NULL"):
        close = r["net"] is not None and abs(r["net"] - r["seed"]) <= SEED_TOLERANCE
        logger.log(logging.INFO if close else logging.WARNING, "기준 CSV %s %s %s: 기준 %s / DART 확약 전 %s, 후 %s",
                   "일치" if close else "차이", r["code"], r["name"], r["seed"], r["gross"], r["net"])
    return ok


def run(db_path=None, codes=None, everything=False) -> bool:
    with db.get_conn(db_path) as conn:
        db.init_schema(conn)
        rows = conn.execute("SELECT code, name, listing_date, listed_shares FROM ipo_master "
                            "WHERE exclude_reason IS NULL AND (? OR prospectus_no IS NULL) ORDER BY listing_date",
                            (1 if everything or codes else 0,)).fetchall()
    corp = dart.corp_codes()
    rows = [r for r in rows if not codes or r["code"] in codes]
    for r in rows:
        if r["code"] not in corp:
            logger.warning("DART 고유번호 없음 (상장 직후에는 다음 날 등록됨): %s %s", r["code"], r["name"])
    rows = [r for r in rows if r["code"] in corp]
    logger.info("대상 %d종목", len(rows))
    with ProcessPoolExecutor(WORKERS) as pool:
        jobs = {pool.submit(read_stock, r["code"], corp[r["code"]], r["listing_date"], r["listed_shares"]): r
                for r in rows}
        for n, job in enumerate(as_completed(jobs), 1):
            r = jobs[job]
            try:
                result = job.result()
            except Exception as e:  # 한 종목 실패로 전체를 멈추지 않는다. 저장하지 않아 다음 실행에서 다시 받는다
                logger.error("%s %s 실패: %s %s", r["code"], r["name"], type(e).__name__, e)
                continue
            with db.get_conn(db_path) as conn:
                save(conn, result)
            if result["notes"]:
                logger.warning("%s %s 못 읽음: %s", r["code"], r["name"], ", ".join(result["notes"]))
            if n % 25 == 0:
                logger.info("%d/%d", n, len(rows))
    with db.get_conn(db_path) as conn:
        return report(conn)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("codes", nargs="*")
    parser.add_argument("--all", action="store_true", help="이미 읽은 종목도 다시")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        ok = run(codes=set(args.codes), everything=args.all)
    except Exception:
        logger.exception("DART 수집 실패")
        return 1
    logger.info("T3 %s", "완료" if ok else "성공률 미달")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
