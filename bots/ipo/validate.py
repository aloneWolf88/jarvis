# -*- coding: utf-8 -*-
"""T5: 점수 규칙 확정(--fit)과 최종 확인(--final, 한 번만).

규칙 확정 방법 (결과를 보기 전에 정함):
  - 2025년까지 상장한 종목만 사용
  - 구간은 값의 3등분 지점. 공모금액÷시총은 이미 같은 방법으로 정한 14 / 20 을 그대로 사용
  - 항목은 시초가 수익률과의 순위상관이 기대한 방향으로 0.1 이상이고, 3개 연도 중 2개 이상에서
    기대한 방향일 때만 남긴다. 남은 배점은 합계 100으로 환산한다.
실행:  .venv\\Scripts\\python.exe -m bots.ipo.validate --fit | --final
"""
import argparse
import json
import logging
import statistics
import sys
from datetime import datetime

from bots.ipo import db, score

logger = logging.getLogger(__name__)

DEV_END = "2025-12-31"
FINAL = ("2026-01-01", "2026-08-31")
MIN_RHO, MIN_YEARS = 0.1, 2
MIN_GROUP = 5                 # 설계 11장: 등급 묶음이 이보다 적으면 판단 불가
COVER = (70, 90)              # 80% 범위에 들어와야 하는 비율
WEIGHTS = {"ratio": 30, "lockup": 20, "float": 20, "competition": 20, "mood": 10}
HIGH_IS_GOOD = {"ratio": True, "lockup": True, "float": False, "competition": True, "mood": True}
FIXED_BINS = {"ratio": (20.0, 14.0)}


def ranks(values: list) -> list:
    order = sorted(range(len(values)), key=lambda i: values[i])
    out, i = [0.0] * len(values), 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2
        i = j + 1
    return out


def rho(pairs: list):
    if len(pairs) < 10 or len({a for a, _ in pairs}) < 2:
        return None
    return statistics.correlation(ranks([a for a, _ in pairs]), ranks([b for _, b in pairs]))


def fit(dev: list) -> dict:
    items = {}
    for key, weight in WEIGHTS.items():
        sign = 1 if HIGH_IS_GOOD[key] else -1
        rows = [s for s in dev if s[key] is not None and s["open_ret"] is not None]
        total = rho([(s[key], s["open_ret"]) for s in rows])
        years = {y: rho([(s[key], s["open_ret"]) for s in rows if s["listing_date"][:4] == y])
                 for y in sorted({s["listing_date"][:4] for s in rows})}
        keep = total is not None and total * sign >= MIN_RHO and \
            sum(r is not None and r * sign > 0 for r in years.values()) >= MIN_YEARS
        third = [round(score.percentile([s[key] for s in rows], p), 1) for p in (100 / 3, 200 / 3)]
        full, half = FIXED_BINS.get(key) or ((third[1], third[0]) if sign > 0 else (third[0], third[1]))
        rule = {"weight": weight, "full": full, "half": half, "high_is_good": sign > 0}
        logger.info("%s: n=%d 순위상관 %.2f, 연도별 %s, 구간 %s / %s → %s", score.ITEMS[key], len(rows), total or 0,
                    {y: None if r is None else round(r, 2) for y, r in years.items()}, full, half,
                    "사용" if keep else "제외")
        for name, share in (("만점", 1), ("절반", 0.5), ("0점", 0)):
            g = [s["open_ret"] for s in rows if score.points(s[key], rule) == weight * share]
            if g:
                logger.info("    %s n=%d 중앙값 %+.0f%% 하회 %.0f%%", name, len(g), statistics.median(g),
                            100 * sum(r < 0 for r in g) / len(g))
        if keep:
            items[key] = rule
    scale = 100 / sum(r["weight"] for r in items.values()) if items else 0
    for r in items.values():
        r["weight"] = round(r["weight"] * scale, 1)
    return items


def evaluate(targets: list, stocks: list, rules: dict) -> dict:
    """각 종목을 자기 청약일 전 자료만으로 예측해 실제와 비교"""
    rows = [(t, score.predict(t, stocks, rules)) for t in targets if t["open_ret"] is not None]
    known = [(t, p) for t, p in rows if p["grade"] != score.SHORT]
    out = {"targets": len(rows), "graded": len(known), "grades": {}}
    for name, *_ in score.GRADES:
        g = [t["open_ret"] for t, p in known if p["grade"] == name]
        out["grades"][name] = {"n": len(g), "median": round(statistics.median(g), 1) if g else None,
                               "below": round(100 * sum(r < 0 for r in g) / len(g), 1) if g else None}
    if not known:
        return {**out, "cover": None, "good": None, "bad": None, "range_ok": False, "grade_ok": False}
    out["cover"] = round(100 * sum(p["low"] <= t["open_ret"] <= p["high"] for t, p in known) / len(known), 1)
    good = [t["open_ret"] for t, p in known if p["grade"] in ("강추", "양호")]
    bad = [t["open_ret"] for t, p in known if p["grade"] in ("보통", "주의")]
    out["good"], out["bad"] = ({"n": len(g), "median": round(statistics.median(g), 1) if g else None} for g in (good, bad))
    out["range_ok"] = COVER[0] <= out["cover"] <= COVER[1]
    # None = 판단 불가 (표본 부족)
    out["grade_ok"] = statistics.median(good) > statistics.median(bad) if min(len(good), len(bad)) >= MIN_GROUP else None
    return out


def show(title: str, r: dict):
    logger.info("%s: 대상 %d, 등급 부여 %d, 80%% 범위 포함 %s%%", title, r["targets"], r["graded"], r["cover"])
    for name, g in r["grades"].items():
        logger.info("    %s n=%d 시초가 중앙값 %s%% 하회 %s%%", name, g["n"], g["median"], g["below"])
    logger.info("    강추·양호 %s / 보통·주의 %s", r["good"], r["bad"])


def run_fit(conn, path=None):
    path = path or score.RULES_PATH
    if path.exists() and score.load_rules(path).get("final"):
        raise RuntimeError("최종 확인을 마친 규칙은 다시 만들지 않습니다 (설계 10장)")
    stocks = [s for s in score.load_stocks(conn) if s["listing_date"] <= DEV_END]
    rules = {"version": "v1", "made_at": datetime.now().isoformat(timespec="seconds"),
             "dev_end": DEV_END, "items": fit(stocks), "final": None}
    if not rules["items"]:
        raise RuntimeError("남은 항목이 없어 점수를 만들 수 없습니다")
    rules["dev"] = evaluate(stocks, stocks, rules)
    show("개발 구간(참고)", rules["dev"])
    write(path, rules)


def run_final(conn, path=None):
    path = path or score.RULES_PATH
    rules = score.load_rules(path)
    if rules["final"]:
        raise RuntimeError("최종 확인은 이미 실행했습니다. 한 번만 사용합니다 (설계 10장)")
    stocks = [s for s in score.load_stocks(conn) if s["listing_date"] <= FINAL[1]]
    result = evaluate([s for s in stocks if s["listing_date"] >= FINAL[0]], stocks, rules)
    result["run_at"] = datetime.now().isoformat(timespec="seconds")
    # 설계 10장: 둘 다 충족해야 등급과 범위를 쓴다. 판단 불가면 등급은 쓰지 않는다
    result["use_grade"] = bool(result["range_ok"] and result["grade_ok"])
    rules["final"] = result
    write(path, rules)
    show("최종 확인(2026-01~08)", result)
    logger.info("합격 조건 1(범위 70~90%%): %s, 조건 2(등급 순서): %s → 등급 %s", result["range_ok"],
                {True: "충족", False: "미달", None: "판단 불가"}[result["grade_ok"]],
                "사용" if result["use_grade"] else "사용 안 함 (자료만 알림)")


def write(path, rules: dict):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(rules, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--fit", action="store_true")
    group.add_argument("--final", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        with db.get_conn() as conn:
            run_fit(conn) if args.fit else run_final(conn)
    except Exception:
        logger.exception("검증 실패")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
