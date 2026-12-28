# -*- coding: utf-8 -*-
"""T5: 점수(100점)와 등급. 청약 시작일 전에 알 수 있는 값만 쓴다 (설계 5·6장)."""
import json
import math
import statistics

from bots.ipo import config

RULES_PATH = config.ROOT / "bots" / "ipo" / "rules.json"

NEIGHBORS = 20
SIMILAR = 5
MOOD_COUNT = 10
SHORT = "자료 부족"
# 위에서부터 적용: (등급, 공모가 하회 비율 상한 %, 시초가 중앙값 하한 %)
GRADES = (("강추", 5, 80), ("양호", 10, 50), ("보통", 20, None), ("주의", 100, None))

# 추가(2026-12-28): 등급 → 청약 판단. "신중"도 오른 종목이 많아 "하지 말 것"으로 쓰지 않는다
GOOD, CAREFUL = "청약 추천", "신중"
ADVICE = {"강추": GOOD, "양호": GOOD, "보통": CAREFUL, "주의": CAREFUL}
NO_ADVICE = "판정 불가"
TRACK_FROM = "2026-09-01"     # 그 전(2026-01~08)은 rules.json 의 최종 확인 결과를 그대로 쓴다

ITEMS = {"ratio": "공모금액÷시총", "lockup": "기관 확약 신청", "float": "유통비율",
         "competition": "기관 경쟁률", "mood": "최근 10종목"}

QUERY = """
SELECT m.code, m.name, m.listing_date, m.sub_start, m.sub_end, m.offer_price, m.offer_amount, m.listed_shares,
       m.inst_competition AS competition, m.sub_limit, m.deposit_rate, f.gross_float_pct AS float,
       (SELECT 100.0 * sum(CASE WHEN period <> '미확약' THEN shares ELSE 0 END) / sum(shares)
          FROM ipo_demand d WHERE d.code = m.code) AS lockup,
       r.open_ret, r.close_ret, r.next_open_ret
FROM ipo_master m LEFT JOIN ipo_float f USING (code) LEFT JOIN ipo_result r USING (code)
WHERE m.exclude_reason IS NULL ORDER BY m.listing_date, m.code
"""


def load_rules(path=None) -> dict:
    with open(path or RULES_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_stocks(conn) -> list:
    return add_features([dict(r) for r in conn.execute(QUERY)])


def add_features(stocks: list) -> list:
    """시총(억원), 공모금액÷시총(%), 최근 10종목 시초가 중앙값(%)"""
    for s in stocks:
        cap = s["offer_price"] * s["listed_shares"] if s["offer_price"] and s["listed_shares"] else None
        s["cap"] = cap / 1e8 if cap else None
        s["ratio"] = s["offer_amount"] / cap * 100 if cap and s["offer_amount"] else None
        recent = [p["open_ret"] for p in before(stocks, s)][-MOOD_COUNT:]
        s["mood"] = statistics.median(recent) if len(recent) == MOOD_COUNT else None
    return stocks


def before(stocks: list, target: dict) -> list:
    """target 의 청약 시작일 전에 상장해 시초가가 이미 나온 종목 (상장일 순)"""
    if not target["sub_start"]:
        return []
    return sorted((p for p in stocks if p["open_ret"] is not None and p["listing_date"]
                   and p["listing_date"] < target["sub_start"] and p["code"] != target["code"]),
                  key=lambda p: (p["listing_date"], p["code"]))


def points(value: float, rule: dict) -> float:
    """만점 / 절반 / 0점"""
    full, half = rule["full"], rule["half"]
    if rule["high_is_good"]:
        return rule["weight"] * (1 if value >= full else 0.5 if value >= half else 0)
    return rule["weight"] * (1 if value <= full else 0.5 if value <= half else 0)


def score(stock: dict, rules: dict):
    """(합계, {항목: 점수}). 하나라도 없으면 합계는 None"""
    parts = {k: None if stock.get(k) is None else points(stock[k], r) for k, r in rules["items"].items()}
    return (None if None in parts.values() else round(sum(parts.values()), 1)), parts


def percentile(values: list, p: float) -> float:
    """선형 보간 백분위 (p: 0~100)"""
    v = sorted(values)
    pos = (len(v) - 1) * p / 100
    low = math.floor(pos)
    high = min(low + 1, len(v) - 1)
    return v[low] + (v[high] - v[low]) * (pos - low)


def next_value_range(values: list, coverage: float = 80) -> tuple:
    """다음 값이 coverage% 확률로 들어올 범위. 표본이 작으면 단순 10~90% 지점은 너무 좁아(20개에서 약 72%)
    순위 r = p(n+1) 을 쓴다."""
    v = sorted(values)
    def at(p):
        pos = min(max(p * (len(v) + 1) - 1, 0), len(v) - 1)
        low = math.floor(pos)
        high = min(low + 1, len(v) - 1)
        return v[low] + (v[high] - v[low]) * (pos - low)
    tail = (100 - coverage) / 200
    return at(tail), at(1 - tail)


def grade_of(below: float, median: float) -> str:
    for name, limit, floor in GRADES:
        if below <= limit and (floor is None or median >= floor):
            return name
    return GRADES[-1][0]


def predict(target: dict, stocks: list, rules: dict) -> dict:
    total, parts = score(target, rules)
    out = {"code": target["code"], "score": total, "parts": parts, "grade": SHORT, "below": None,
           "median": None, "low": None, "high": None, "similar": similar(target, stocks)}
    if total is None or not target["cap"]:
        return out
    pool = [(p, score(p, rules)[0]) for p in before(stocks, target)]
    pool = [(p, s) for p, s in pool if s is not None]
    if len(pool) < NEIGHBORS:
        return out
    pool.sort(key=lambda x: (abs(x[1] - total), abs(math.log(x[0]["cap"] / target["cap"])), x[0]["code"]))
    rets = [p["open_ret"] for p, _ in pool[:NEIGHBORS]]
    below, median = 100 * sum(r < 0 for r in rets) / len(rets), statistics.median(rets)
    low, high = next_value_range(rets)
    out.update(below=below, median=median, low=low, high=high,
               grade=grade_of(below, median))
    return out


# 추가(2026-12-28)
def advice(grade: str) -> str:
    return ADVICE.get(grade, NO_ADVICE)


def track(stocks: list, rules: dict) -> tuple:
    """규칙을 만들 때 쓰지 않은 2026년 이후 상장 종목의 판단별 성적(시초가 기준).
    ({판단: [종목 수, 손해 종목 수]}, {종목코드: 판단})"""
    counts = {GOOD: [0, 0], CAREFUL: [0, 0]}
    for grade, g in ((rules.get("final") or {}).get("grades") or {}).items():
        if g["n"]:
            counts[ADVICE[grade]][0] += g["n"]
            counts[ADVICE[grade]][1] += round(g["n"] * g["below"] / 100)
    each = {}
    for s in stocks:
        if s["listing_date"] and s["listing_date"] >= TRACK_FROM and s["open_ret"] is not None:
            each[s["code"]] = name = advice(predict(s, stocks, rules)["grade"])
            if name in counts:
                counts[name][0] += 1
                counts[name][1] += s["open_ret"] < 0
    return counts, each


def similar(target: dict, stocks: list) -> list:
    """시총과 공모금액÷시총이 가까운 과거 종목. 참고용이며 등급에 쓰지 않는다"""
    pool = [p for p in before(stocks, target) if p["cap"] and p["ratio"]]
    if not target["cap"] or not target["ratio"] or len(pool) < NEIGHBORS:
        return []
    spread = {k: statistics.pstdev(math.log(p[k]) for p in pool) or 1 for k in ("cap", "ratio")}
    pool.sort(key=lambda p: (sum((math.log(p[k] / target[k]) / spread[k]) ** 2 for k in spread), p["code"]))
    return pool[:SIMILAR]
