# -*- coding: utf-8 -*-
import unittest
from datetime import date, timedelta

from bots.pref import kis, run, signal


def day(i):
    return (date(2025, 1, 1) + timedelta(i)).strftime("%Y%m%d")


def rows(n, drop_at=None, turnover=2e8):
    """보통주 100원 고정, 우선주는 50원 근처. drop_at 날만 40원"""
    out = []
    for i in range(n):
        price = 40 if i == drop_at else 50 + (i % 2)
        out.append((day(i), price, price, turnover, 100))
    return out


class PrefTest(unittest.TestCase):
    def test_pairs(self):
        codes = {"005930": "삼성전자", "005935": "삼성전자우", "000007": "짝없음"}
        self.assertEqual(kis.pairs(codes), [("005935", "005930", "삼성전자우")])

    def test_series_skips_halted_days(self):
        pref = {"20260101": (10, 10, 0, 0), "20260102": (10, 11, 5, 100)}
        common = {"20260101": (20, 20, 1, 1), "20260102": (20, 22, 1, 1)}
        self.assertEqual(signal.series(pref, common), [("20260102", 10, 11, 100, 22)])

    def test_measure(self):
        data = rows(300, drop_at=299)
        self.assertGreater(signal.measure(data, 299)["z"], signal.Z_MIN)
        self.assertLess(signal.measure(data, 299)["premium"], 0)
        self.assertIsNone(signal.measure(data, 298))

    def test_trade_entry_next_open_exit_20th_day(self):
        data = rows(330)
        entry, held, done, ret = signal.trade(data, day(300))
        self.assertEqual((entry, held, done), (data[301][1], 20, True))
        self.assertAlmostEqual(ret, data[320][2] / entry - 1 - signal.COST)
        self.assertFalse(signal.trade(data[:310], day(300))[2])
        self.assertIsNone(signal.trade(data[:301], day(300)))

    def test_update_records_once_then_scores(self):
        data, names, state = {"A": rows(330, drop_at=300)}, {"A": "가우"}, {}
        first = signal.update(state, data, names, [day(300)])
        self.assertEqual(len(first["new"]), 1)
        later = signal.update(state, data, names, [day(i) for i in range(301, 321)])
        self.assertEqual(len(later["closed"]), 1)
        self.assertEqual(state["last_date"], day(320))
        self.assertIn("누적 1건", signal.message(state, data, later, day(320)))

    def test_low_turnover_excluded(self):
        data = {"A": rows(300, drop_at=299, turnover=1e7)}
        self.assertEqual(signal.eligible(data, day(299)), {})

    def test_pending_days(self):
        data = {"A": rows(5)}
        self.assertEqual(run.pending_days(data, None), [day(4)])
        self.assertEqual(run.pending_days(data, day(2)), [day(3), day(4)])
        self.assertEqual(run.pending_days(data, day(4)), [])


if __name__ == "__main__":
    unittest.main()
