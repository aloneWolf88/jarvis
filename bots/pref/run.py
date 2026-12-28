# -*- coding: utf-8 -*-
"""우선주 괴리 2배 신호: 수집 → 기록 → 텔레그램. 평일 18:40 tools/pref_signal.bat 이 실행한다.

미리보기:  .venv\\Scripts\\python.exe -m bots.pref.run           (기록·발송 없음)
발송:      .venv\\Scripts\\python.exe -m bots.pref.run --send [--force]
"""
import argparse
import json
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

from bots.market.notifier import send_telegram

from . import kis, signal

logger = logging.getLogger(__name__)

STATE_PATH = Path(__file__).resolve().parents[2] / "data" / "pref" / "state.json"
CONFIRMED_HOUR = 18   # 이 시각 전의 당일 일봉은 쓰지 않는다
FETCH_DAYS = 500      # 달력일. 거래일 300일 이상 확보
FAIL_LIMIT = 0.1      # 수집 실패 비율이 이보다 크면 중단
MAX_CATCH_UP = 10     # 빠진 날을 뒤늦게 기록하는 최대 거래일


def load_state() -> dict:
    if not STATE_PATH.exists():
        return {}
    with open(STATE_PATH, encoding="utf-8") as f:
        return json.load(f)


def save_state(state: dict):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = STATE_PATH.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(temp, STATE_PATH)


def collect(now: datetime):
    """({우선주 코드: 공통 거래일 자료}, {코드: 이름})"""
    pair_list = kis.load_pairs()
    until = now.date() if now.hour >= CONFIRMED_HOUR else now.date() - timedelta(days=1)
    client = kis.Client()
    cache, data, names, failed = {}, {}, {}, 0
    for n, (pref, common, name) in enumerate(pair_list, 1):
        for code in (pref, common):
            if code not in cache:
                cache[code] = client.daily(code, until, FETCH_DAYS)
        if cache[pref] is None or cache[common] is None:
            failed += 1
            logger.warning("수집 실패 %s %s", pref, name)
            if failed > len(pair_list) * FAIL_LIMIT:
                raise kis.KisError(f"수집 실패 {failed}건으로 중단")
            continue
        data[pref], names[pref] = signal.series(cache[pref], cache[common]), name
        if n % 25 == 0:
            logger.info("수집 %d/%d", n, len(pair_list))
    return data, names


def pending_days(data: dict, last_date) -> list:
    """아직 기록하지 않은 거래일. 처음 실행하면 가장 최근 하루만"""
    days = sorted({r[0] for rows in data.values() for r in rows})
    if not days:
        raise kis.KisError("일봉이 하나도 없음")
    if not last_date:
        return days[-1:]
    return [d for d in days if d > last_date][-MAX_CATCH_UP:]


def run(send_fn=None, force: bool = False, now: datetime = None) -> int:
    """send_fn 이 없으면 화면에만 출력하고 기록하지 않는다. 반환값은 종료 코드."""
    try:
        data, names = collect(now or datetime.now())
        state = load_state()
        days = pending_days(data, state.get("last_date"))
        if not days and force:
            days = [state["last_date"]]
        if not days:
            logger.info("새 거래일 없음 (마지막 기록 %s)", state["last_date"])
            return 0
        result = signal.update(state, data, names, days)
        text = signal.message(state, data, result, days[-1])
        if not send_fn:
            print(text)
            return 0
        if send_fn(text) is False:  # 발송에 실패하면 기록하지 않고 다음 실행에서 다시
            logger.error("텔레그램 발송 실패")
            return 1
        save_state(state)
        return 0
    except Exception as e:
        logger.error("우선주 신호 처리 실패: %s: %s", type(e).__name__, e if isinstance(e, kis.KisError) else "")
        if send_fn:
            send_fn(f"⚠️ 우선주 괴리 신호 처리 실패: {type(e).__name__}")
        return 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true", help="텔레그램으로 발송하고 기록")
    parser.add_argument("--force", action="store_true", help="새 거래일이 없어도 마지막 날을 다시")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return run(send_telegram if args.send else None, args.force)


if __name__ == "__main__":
    sys.exit(main())
