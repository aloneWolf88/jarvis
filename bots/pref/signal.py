# -*- coding: utf-8 -*-
"""괴리 z 계산, 신호 기록, 결과 채점, 메시지. 계산식은 검증 때와 같다(규칙 변경 금지)."""
from statistics import mean, stdev

Z_MIN = 2.0           # 2배 신호
WINDOW = 250          # 가격비 평균·표준편차 기간(거래일)
MIN_DAYS = 300        # 함께 거래한 날이 이보다 적으면 제외
LIQ_DAYS = 20
LIQ_MIN = 1e8         # 20일 평균 거래대금(원)
HOLD = 20             # 신호일부터 매도일까지 거래일
COST = 0.006          # 왕복 비용


def series(pref: dict, common: dict) -> list:
    """두 종목 모두 거래한 날 [(날짜, 우선주 시가, 우선주 종가, 거래대금, 보통주 종가)]"""
    days = sorted(d for d in pref.keys() & common.keys()
                  if pref[d][2] > 0 and common[d][2] > 0 and pref[d][1] > 0 and common[d][1] > 0)
    return [(d, pref[d][0], pref[d][1], pref[d][3], common[d][1]) for d in days]


def measure(rows: list, i: int):
    """i 번째 날의 {z, liq, premium}. 자료가 모자라면 None"""
    if i + 1 < MIN_DAYS:
        return None
    ratios = [r[2] / r[4] for r in rows[i - WINDOW + 1:i + 1]]
    spread = stdev(ratios)
    if spread == 0:
        return None
    return {"z": (mean(ratios) - ratios[-1]) / spread,
            "liq": mean(r[3] for r in rows[i - LIQ_DAYS + 1:i + 1]),
            "premium": ratios[-1] - 1}  # 음수면 우선주가 보통주보다 쌈


def trade(rows: list, day: str):
    """day 신호의 (매수가, 지난 거래일 수, 끝났는지, 수익률). 다음날 시가 매수, HOLD 일째 종가 매도"""
    index = next((i for i, r in enumerate(rows) if r[0] == day), None)
    if index is None or index + 1 >= len(rows) or rows[index + 1][1] <= 0:
        return None
    last = min(index + HOLD, len(rows) - 1)
    entry = rows[index + 1][1]
    return entry, last - index, last == index + HOLD, rows[last][2] / entry - 1 - COST


def eligible(data: dict, day: str) -> dict:
    """{우선주 코드: 지표} — day 에 거래했고 거래대금 기준을 넘는 것"""
    found = {}
    for code, rows in data.items():
        i = next((i for i in range(len(rows) - 1, -1, -1) if rows[i][0] <= day), None)
        if i is None or rows[i][0] != day:
            continue
        m = measure(rows, i)
        if m and m["liq"] >= LIQ_MIN:
            found[code] = m
    return found


def update(state: dict, data: dict, names: dict, days: list) -> dict:
    """days(오래된 순)의 신호를 state 에 기록하고 끝난 매매를 채점한다.
    한 종목은 보유 중이면 다시 사지 않는다(검증 모의와 같음)."""
    positions = state.setdefault("positions", [])
    today, new, closed = [], [], []
    for day in days:
        _close(positions, data, day, closed)
        found = eligible(data, day)
        today = sorted(({"code": c, "name": names[c], **m} for c, m in found.items() if m["z"] >= Z_MIN),
                       key=lambda s: -s["z"])
        held = {p["code"] for p in positions if not p.get("done")}
        for s in today:
            if s["code"] not in held:
                position = {"code": s["code"], "name": s["name"], "signal_date": day,
                            "z": round(s["z"], 2), "premium": round(s["premium"], 4)}
                positions.append(position)
                new.append(position)
        state["last_date"] = day
    return {"today": today, "new": new, "closed": closed}


def _close(positions: list, data: dict, day: str, closed: list):
    """day 까지의 자료로 끝난 매매에 수익률과 비교값(같은 날 살 수 있던 우선주 평균)을 적는다"""
    for p in positions:
        if p.get("done"):
            continue
        rows = [r for r in data.get(p["code"], []) if r[0] <= day]
        result = trade(rows, p["signal_date"])
        if not result or not result[2]:
            continue
        peers = [t[3] for c in eligible(data, p["signal_date"])
                 if (t := trade(data[c], p["signal_date"])) and t[2]]
        p.update(done=True, ret=round(result[3], 4), bench=round(mean(peers), 4) if peers else None)
        closed.append(p)


def _label(premium: float) -> str:
    return f"보통주보다 {premium:.0%} 비쌈 ⚠️" if premium > 0 else f"보통주보다 {-premium:.0%} 쌈"


def message(state: dict, data: dict, result: dict, day: str) -> str:
    lines = [f"📌 우선주 괴리 2배 신호 ({day[:4]}-{day[4:6]}-{day[6:]})", "관찰 기록용이며 매수 추천이 아닙니다.", ""]
    new = {p["code"] for p in result["new"]}
    if result["today"]:
        lines.append(f"오늘 신호 {len(result['today'])}종목")
        lines += [f"{'🆕' if s['code'] in new else '·'} {s['name']}({s['code']}) z {s['z']:.1f} · {_label(s['premium'])}"
                  f" · 거래대금 {s['liq'] / 1e8:.1f}억" for s in result["today"]]
    else:
        lines.append("오늘 신호 없음")
    holding = [p for p in state["positions"] if not p.get("done")]
    if holding:
        lines += ["", f"보유 중(기록상) {len(holding)}종목 — 다음날 시가 매수, {HOLD}거래일째 종가 매도"]
        for p in holding:
            t = trade(data.get(p["code"], []), p["signal_date"])
            lines.append(f"· {p['name']} {t[1]}/{HOLD}일 {t[3]:+.1%}" if t else f"· {p['name']} 매수 전(또는 거래 없음)")
    if result["closed"]:
        lines += ["", "이번에 끝난 기록"]
        lines += [f"· {p['name']} {p['ret']:+.1%}" + (f" (우선주 평균 {p['bench']:+.1%})" if p["bench"] is not None else "")
                  for p in result["closed"]]
    done = [p for p in state["positions"] if p.get("done")]
    if done:
        both = [p for p in done if p["bench"] is not None]
        lines += ["", f"누적 {len(done)}건: 평균 {mean(p['ret'] for p in done):+.1%}, "
                      f"이익 {sum(p['ret'] > 0 for p in done)}건"
                      + (f", 우선주 평균 대비 {mean(p['ret'] - p['bench'] for p in both):+.1%}p" if both else "")]
    return "\n".join(lines)
