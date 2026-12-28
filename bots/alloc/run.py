# -*- coding: utf-8 -*-
"""자산배분 화면을 매달 마지막 거래일 종가로 갱신한다. 평일 18:50 tools/alloc_update.bat 이 실행한다.

월말이 아니면 아무것도 바꾸지 않는다. PC가 꺼져 월말을 놓치면 다음 실행 때 그 월말 값으로 갱신한다.
월말 갱신:       .venv\\Scripts\\python.exe -m bots.alloc.run [--send]   (--send: 텔레그램 알림)
최근 종가로 보기: .venv\\Scripts\\python.exe -m bots.alloc.run --latest   (미확정으로 표시)
"""
import argparse
import json
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import requests

from bots.market.notifier import send_telegram
from bots.pref import kis

logger = logging.getLogger(__name__)

TEMPLATE = Path(__file__).with_name("template.html")
OUTPUT = Path(__file__).resolve().parents[2] / "data" / "samples" / "alloc.html"
CONFIRMED_HOUR = 18   # 이 시각 전의 당일 일봉은 쓰지 않는다
FETCH_DAYS = 500      # 달력일. 월말 종가 13개 이상
MONTHS = 10           # 추세 판단에 쓰는 월말 종가 수
MARK = "const X="
SAFE = "채3"           # 남는 몫을 두는 자산
PAGE_URL = "http://127.0.0.1:8777/alloc.html"


def split_page(page: str):
    """(앞부분, 화면 자료 dict, 뒷부분)"""
    begin = page.index(MARK) + len(MARK)
    data, size = json.JSONDecoder().raw_decode(page[begin:])
    return page[:begin], data, page[begin + size:]


def next_open_day(client, day: str):
    """day 다음 거래일 'YYYYMMDD'. 조회에 실패하면 None"""
    try:
        body = client.session.get(
            kis.BASE_URL + "/uapi/domestic-stock/v1/quotations/chk-holiday", timeout=kis.TIMEOUT,
            headers={"tr_id": "CTCA0903R"}, params={"BASS_DT": day, "CTX_AREA_NK": "", "CTX_AREA_FK": ""}).json()
    except (requests.RequestException, ValueError) as e:
        logger.warning("휴장일 조회 실패 %s", type(e).__name__)
        return None
    days = [r["bass_dt"] for r in body.get("output") or [] if r.get("opnd_yn") == "Y" and r["bass_dt"] > day]
    return min(days) if days else None


def month_end(days: list, next_day):
    """확정된 가장 최근 월말 거래일. next_day(마지막 날의 다음 거래일)를 모르면 지난달 말을 쓴다"""
    last = days[-1]
    if next_day and next_day[:6] != last[:6]:
        return last
    before = [d for d in days if d[:6] < last[:6]]
    return before[-1] if before else None


def measure(closes: dict, day: str) -> dict:
    """한 종목의 day 기준 화면 값. closes: {'YYYYMMDD': 종가}"""
    if not closes.get(day):
        raise kis.KisError(f"{day} 종가 없음")
    ends = {}
    for d in sorted(closes):
        if d <= day:
            ends[d[:6]] = closes[d]
    months = list(ends.values())
    begin = [v for m, v in ends.items() if m[:4] < day[:4]]
    if len(months) < 13 or not begin:
        raise kis.KisError("월말 종가가 13개보다 적음")
    price, avg = months[-1], sum(months[-MONTHS:]) / MONTHS
    return {"p": price, "avg": round(avg, 1), "gap": round((price / avg - 1) * 100, 2), "on": price > avg,
            "start": begin[-1], "sp": months[-13:]}


def half_targets(on: dict) -> dict:
    """반반 목표(%): 밴드 목표와 추세 목표의 평균. on: {자산: 10개월 평균 위인지}"""
    out = {k: 20 if up else 10 for k, up in on.items() if k != SAFE}
    out[SAFE] = 100 - sum(out.values())
    return out


def message(assets: list, before: dict, day: str, trade_day) -> str:
    """월말 알림 글. before: 지난 월말의 {자산: 평균 위인지}"""
    now = half_targets({a["k"]: a["on"] for a in assets})
    old = half_targets(before)
    short = lambda d: f"{int(d[4:6])}/{int(d[6:])}"
    lines = [f"📊 자산배분 {int(day[4:6])}월 확정 ({short(day)} 종가)", "", "[반반 목표 비율]"]
    for a in assets:
        k = a["k"]
        mark = f"  {'▲' if now[k] > old[k] else '▼'} 지난달 {old[k]}%" if now[k] != old[k] else ""
        lines.append(f"{a['n'].split(' (')[0]} ({a['c']}) {now[k]}%{mark}")
    up = [a["n"].split(" (")[0] for a in assets if a["on"] and a["k"] != SAFE]
    lines += ["", f"10개월 평균 위: {', '.join(up) or '없음'}", "", "[할 일]",
              "한 자산이라도 목표에서 ±25% 넘게 벗어났으면 "
              f"{short(trade_day) if trade_day else '다음 거래일'}에 전부 맞추고, 아니면 그대로 두세요.",
              "(목표 10%는 7.5~12.5%, 20%는 15~25%)",
              "", f"금액 계산(PC에서만 열림): {PAGE_URL}"]
    return "\n".join(lines)


def write_page(page: str):
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    temp = OUTPUT.with_suffix(".tmp")
    with open(temp, "w", encoding="utf-8", newline="") as f:
        f.write(page)
    os.replace(temp, OUTPUT)


def current() -> dict:
    """지금 화면의 자료. 없거나 읽을 수 없으면 빈 dict"""
    try:
        return split_page(OUTPUT.read_text(encoding="utf-8"))[1]
    except (OSError, ValueError):
        return {}


def run(latest: bool = False, now: datetime = None, client=None, send_fn=None) -> int:
    """send_fn 이 있으면 월말 확정 때 알림을 보낸다. 발송에 실패하면 다음 실행에서 다시. 반환값은 종료 코드"""
    now = now or datetime.now()
    until = now.date() if now.hour >= CONFIRMED_HOUR else now.date() - timedelta(days=1)
    try:
        head, data, tail = split_page(TEMPLATE.read_text(encoding="utf-8"))
        client = client or kis.Client()
        first = client.daily(data["assets"][0]["c"], until, FETCH_DAYS)
        if not first:
            raise kis.KisError("일봉 수집 실패")
        days = sorted(first)
        next_day = next_open_day(client, days[-1])
        final_day = month_end(days, next_day)
        day = days[-1] if latest else final_day
        old = current()
        done = old.get("asof") == day and old.get("final") and (old.get("sent") or not send_fn)
        if not latest and (not day or old.get("asof", "") > day or done):
            logger.info("갱신할 월말 없음 (최근 거래일 %s, 화면 %s)", days[-1], old.get("asof"))
            return 0
        prev_ends = [d for d in days if day and d[:6] < day[:6]]
        before = {}
        for i, asset in enumerate(data["assets"]):
            bars = first if i == 0 else client.daily(asset["c"], until, FETCH_DAYS)
            if not bars:
                raise kis.KisError(f"{asset['c']} 일봉 수집 실패")
            closes = {d: r[1] for d, r in bars.items()}
            before[asset["k"]] = measure(closes, prev_ends[-1])["on"]
            asset.update(measure(closes, day))
        data["asof"], data["final"] = day, day == final_day
        data["sent"] = bool(data["final"] and old.get("asof") == day and old.get("sent"))
        write_page(head + json.dumps(data, ensure_ascii=False) + tail)
        logger.info("갱신 %s %s, 평균 위: %s", day, "확정" if data["final"] else "미확정",
                    ", ".join(a["n"] for a in data["assets"] if a["on"]) or "없음")
        if send_fn and data["final"] and not data["sent"]:
            if send_fn(message(data["assets"], before, day, next_day)) is False:
                logger.error("텔레그램 발송 실패")
                return 1
            data["sent"] = True
            write_page(head + json.dumps(data, ensure_ascii=False) + tail)
        return 0
    except Exception as e:  # 실패하면 화면은 그대로 두고 다음 실행에서 다시
        logger.error("자산배분 갱신 실패: %s: %s", type(e).__name__, e if isinstance(e, kis.KisError) else "")
        if send_fn and (now.day >= 25 or now.day <= 5):  # 월말 무렵에만 알린다
            send_fn(f"⚠️ 자산배분 월말 갱신 실패: {type(e).__name__}. 다음 평일 저녁에 다시 시도합니다.")
        return 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--latest", action="store_true", help="월말이 아니어도 최근 종가로 만든다")
    parser.add_argument("--send", action="store_true", help="월말 확정 때 텔레그램으로 알린다")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return run(args.latest, send_fn=send_telegram if args.send else None)


if __name__ == "__main__":
    sys.exit(main())
