# -*- coding: utf-8 -*-
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bots.ipo import score, validate  # noqa: E402

RULES = {"items": {"ratio": {"weight": 60, "full": 20, "half": 14, "high_is_good": True},
                   "float": {"weight": 40, "full": 25, "half": 35, "high_is_good": False}}}


def stock(i, **kw):
    listed = date(2024, 1, 1) + timedelta(i * 3)
    base = {"code": f"{i:06d}", "name": f"s{i}", "listing_date": listed.isoformat(),
            "sub_start": (listed - timedelta(10)).isoformat(), "sub_end": None, "offer_price": 10000,
            "offer_amount": 10_000_000_000, "listed_shares": 5_000_000, "competition": 500.0, "lockup": 5.0,
            "float": 30.0, "sub_limit": None, "deposit_rate": .5, "open_ret": float(i), "close_ret": 0.0,
            "next_open_ret": 0.0}
    return {**base, **kw}


class ScoreTest(unittest.TestCase):
    def test_points_boundaries(self):
        up, down = RULES["items"]["ratio"], RULES["items"]["float"]
        self.assertEqual([60, 30, 30, 0], [score.points(v, up) for v in (20, 19.9, 14, 13.9)])
        self.assertEqual([40, 20, 20, 0], [score.points(v, down) for v in (25, 25.1, 35, 35.1)])

    def test_missing_item_gives_no_total(self):
        self.assertIsNone(score.score({"ratio": 20, "float": None}, RULES)[0])
        self.assertEqual(100, score.score({"ratio": 20, "float": 25}, RULES)[0])

    def test_grades(self):
        for args, name in (((5, 80), "강추"), ((5, 79), "양호"), ((10, 50), "양호"), ((10, 49), "보통"),
                           ((20, -5), "보통"), ((25, 200), "주의")):
            self.assertEqual(name, score.grade_of(*args), args)

    def test_only_results_known_before_subscription_are_used(self):
        stocks = score.add_features([stock(i) for i in range(40)])
        target = stocks[30]
        used = score.before(stocks, target)
        self.assertTrue(used and all(p["listing_date"] < target["sub_start"] for p in used))
        first = score.predict(target, stocks, RULES)
        # 청약일 이후에 상장한 종목과 자기 자신의 결과를 바꿔도 예측은 같아야 한다
        changed = [dict(s, open_ret=-40.0) if s["listing_date"] >= target["sub_start"] else dict(s) for s in stocks]
        changed = score.add_features(changed)
        second = score.predict(changed[30], changed, RULES)
        for key in ("score", "grade", "median", "low", "high"):
            self.assertEqual(first[key], second[key])
        self.assertNotEqual(score.SHORT, first["grade"])

    def test_too_few_past_stocks(self):
        stocks = score.add_features([stock(i) for i in range(15)])
        self.assertEqual(score.SHORT, score.predict(stocks[-1], stocks, RULES)["grade"])

    def test_range_uses_sample_size(self):
        low, high = score.next_value_range(list(range(1, 21)))  # 순위 2.1, 18.9
        self.assertAlmostEqual(2.1, low)
        self.assertAlmostEqual(18.9, high)


class ValidateTest(unittest.TestCase):
    def test_final_runs_once_and_blocks_refit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rules.json"
            path.write_text(json.dumps({**RULES, "final": {"cover": 80}}), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                validate.run_final(None, path)
            with self.assertRaises(RuntimeError):
                validate.run_fit(None, path)

    def test_small_groups_are_undecided(self):
        stocks = score.add_features([stock(i) for i in range(40)])
        r = validate.evaluate(stocks[36:], stocks, RULES)
        self.assertIsNone(r["grade_ok"])

    def test_wrong_direction_item_is_dropped(self):
        rows = score.add_features([stock(i, ratio=0, float=10.0 + i, listing_date=f"202{3 + i % 3}-01-{i % 28 + 1:02d}")
                                   for i in range(60)])
        for s in rows:  # 유통비율이 높을수록 수익률이 높게 = 기대와 반대
            s.update(ratio=s["open_ret"], mood=s["open_ret"], lockup=s["open_ret"], competition=s["open_ret"])
        items = validate.fit(rows)
        self.assertNotIn("float", items)
        self.assertAlmostEqual(100, sum(r["weight"] for r in items.values()), delta=0.3)


if __name__ == "__main__":
    unittest.main()
