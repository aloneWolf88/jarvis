# -*- coding: utf-8 -*-
"""T1: 테이블 생성 + 기준 CSV 적재 + 설계 3장 수치 대조. 여러 번 실행해도 결과가 같다.

실행:  .venv\\Scripts\\python.exe -m bots.ipo.load_seed
"""
import csv
import logging
import re
import statistics
import sys
from datetime import date

from bots.ipo import config, db

logger = logging.getLogger(__name__)

EXPECTED_ROWS = 29
MARKET = "코스닥"  # 29종목 모두 KRX KIND 목록에서 확인 (2026-12-22)
COLUMNS = ("code", "name", "listing_date", "offer_price", "open_price", "first_close",
           "price_20261222", "net_float_pct", "alloc_lockup_pct")

# 설계 3장: (종목 수, 플러스 종목 수, 평균 %, 중앙값 %)
EXPECTED_STATS = {
    "공모가→시초가": (29, 21, 75.8, 77.7),
    "공모가→첫날 종가": (29, 18, 48.2, 26.5),
    "시초가→첫날 종가": (29, 6, -16.6, -28.4),
    "보유(공모가 미만)": (10, 4, 2.8, -6.5),
    "보유(공모가 초과)": (18, 4, -37.3, -52.1),
}


def _num(value, cast):
    """빈 값은 0이 아니라 NULL"""
    value = (value or "").strip()
    return cast(value) if value else None


def read_seed(path=None) -> list:
    """CSV 검증 후 dict 목록. 잘못된 행이 있으면 ValueError (일부만 적재하지 않음)"""
    with open(path or config.SEED_CSV, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError(f"CSV 열이 다릅니다: {reader.fieldnames}")
        raw = list(reader)
    rows, seen = [], set()
    for line, r in enumerate(raw, 2):
        try:
            code = r["code"].strip()
            if not re.fullmatch(r"[0-9A-Z]{6}", code):
                raise ValueError(f"종목코드 형식 오류 {code!r} (엑셀 저장으로 변형됐는지 확인)")
            if code in seen:
                raise ValueError(f"종목코드 중복 {code}")
            seen.add(code)
            row = {"code": code, "name": r["name"].strip(),
                   "listing_date": date.fromisoformat(r["listing_date"].strip()).isoformat()}
            for col in ("offer_price", "open_price", "first_close"):
                row[col] = int(r[col])
            row["price_20261222"] = _num(r["price_20261222"], int)
            row["net_float_pct"] = _num(r["net_float_pct"], float)
            row["alloc_lockup_pct"] = _num(r["alloc_lockup_pct"], float)
        except (ValueError, TypeError, AttributeError) as e:
            raise ValueError(f"CSV {line}번째 줄: {e}") from e
        rows.append(row)
    return rows


def load(conn, rows: list):
    """ipo_seed 는 CSV 기준으로 갱신, ipo_master 는 없는 종목만 추가 (이후 수집값 보존)"""
    marks = ", ".join(f":{c}" for c in COLUMNS)
    updates = ", ".join(f"{c}=excluded.{c}" for c in COLUMNS[1:])
    conn.executemany(
        f"INSERT INTO ipo_seed ({', '.join(COLUMNS)}) VALUES ({marks}) "
        f"ON CONFLICT(code) DO UPDATE SET {updates}", rows)
    conn.executemany(
        "INSERT INTO ipo_master (code, name, market, listing_date, offer_price) "
        "VALUES (:code, :name, :market, :listing_date, :offer_price) ON CONFLICT(code) DO NOTHING",
        [{**r, "market": MARKET} for r in rows])


def stats(conn) -> dict:
    """DB 값으로 설계 3장 수치 재계산. 현재가가 없는 종목은 보유 수익률에서 제외"""
    rows = conn.execute("SELECT * FROM ipo_seed").fetchall()

    def summary(pairs):
        rets = [(sell / buy - 1) * 100 for buy, sell in pairs]
        if not rets:
            return 0, 0, None, None
        return (len(rets), sum(x > 0 for x in rets),
                round(statistics.mean(rets), 1), round(statistics.median(rets), 1))

    held = [r for r in rows if r["price_20261222"] is not None]
    return {
        "공모가→시초가": summary([(r["offer_price"], r["open_price"]) for r in rows]),
        "공모가→첫날 종가": summary([(r["offer_price"], r["first_close"]) for r in rows]),
        "시초가→첫날 종가": summary([(r["open_price"], r["first_close"]) for r in rows]),
        "보유(공모가 미만)": summary([(r["first_close"], r["price_20261222"]) for r in held
                              if r["first_close"] < r["offer_price"]]),
        "보유(공모가 초과)": summary([(r["first_close"], r["price_20261222"]) for r in held
                              if r["first_close"] > r["offer_price"]]),
    }


def run(db_path=None, csv_path=None) -> bool:
    """적재 후 건수와 3장 수치가 모두 맞으면 True"""
    rows = read_seed(csv_path)
    with db.get_conn(db_path) as conn:
        db.init_schema(conn)
        load(conn, rows)
    with db.get_conn(db_path) as conn:
        ok = True
        for table in ("ipo_seed", "ipo_master"):
            count = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            # ipo_master 는 T2 이후 종목이 늘어나므로 기준 종목이 모두 있는지만 본다
            match = count == EXPECTED_ROWS if table == "ipo_seed" else count >= EXPECTED_ROWS
            ok &= match
            logger.log(logging.INFO if match else logging.ERROR, "%s: %d건", table, count)
        for name, actual in stats(conn).items():
            match = actual == EXPECTED_STATS[name]
            ok &= match
            logger.log(logging.INFO if match else logging.ERROR, "%s %s: 계산 %s / 설계 %s",
                       "일치" if match else "불일치", name, actual, EXPECTED_STATS[name])
    return ok


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        ok = run()
    except Exception:
        logger.exception("기준 CSV 적재 실패")
        return 1
    logger.info("T1 %s: %s", "완료" if ok else "검증 실패", config.DB_PATH)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
