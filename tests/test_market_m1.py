# -*- coding: utf-8 -*-
"""시장 수급 봇 M1 테스트: DB 경로·저장, 신용잔고 수집, 분기말/만기일 규칙.

실행:  .venv\\Scripts\\python.exe -m unittest tests.test_market_m1 -v
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from bots.market import collector, config, db, rules

ROWS = {"ds1": [{"TMPV1": "20261222", "TMPV3": 19656945}, {"TMPV1": "20261221", "TMPV3": 19578136}]}


def response(payload=None, error=None):
    res = mock.Mock()
    res.raise_for_status.return_value = None
    if error:
        res.json.side_effect = error
    else:
        res.json.return_value = payload
    return res


class EventDayTest(unittest.TestCase):
    def check(self, expected: bool, *days):
        for day in days:
            with self.subTest(day=day):
                self.assertIs(rules.s5_event_day(day), expected)

    def test_expiry(self):
        self.check(True, "2026-12-09", "2026-12-10", "2026-12-11")
        self.check(False, "2026-12-08", "2026-12-14")

    def test_expiry_next_day_is_holiday(self):
        # 만기 10-08(목), 10-09 한글날 → 다음 영업일은 10-12(월)
        self.check(True, "2026-10-07", "2026-10-08", "2026-10-12")
        self.check(False, "2026-10-13")

    def test_expiry_on_holiday_moves_earlier(self):
        # 2025-10-09(둘째 목요일)은 한글날 → 만기 10-08
        self.check(True, "2025-10-08", "2025-10-10")

    def test_quarter_end_next_month(self):
        # 이전 코드는 다음 달 첫 영업일을 놓쳤다
        self.check(True, "2026-03-30", "2026-03-31", "2026-04-01")
        self.check(False, "2026-03-27", "2026-04-02")

    def test_quarter_end_on_weekend(self):
        # 2027-02 는 분기말이 아님, 2024-06-30 은 일요일 → 마지막 영업일 06-28(금)
        self.check(True, "2024-06-27", "2024-06-28", "2024-07-01")
        self.check(False, "2024-06-26", "2024-07-02", "2027-02-26")

    def test_year_end(self):
        # 12-31, 01-01 은 휴장 → 마지막 거래일 12-30, 다음 영업일 2027-01-04
        self.check(True, "2026-12-29", "2026-12-30", "2027-01-04")
        self.check(False, "2026-12-28", "2027-01-05")


class ConfigTest(unittest.TestCase):
    def test_path_is_absolute(self):
        self.assertTrue(config.DB_PATH.is_absolute())
        self.assertEqual(config.DB_PATH.parts[-2:], ("data", "market.db"))


class MarginTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sub" / "market.db"
        for patch in (mock.patch.object(config, "DB_PATH", self.path),
                      mock.patch.object(collector.time, "sleep")):
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(collector.requests, "Session")
        self.session = patch.start().return_value.__enter__.return_value
        self.addCleanup(patch.stop)

    def test_fetch_converts_to_won(self):
        self.session.post.return_value = response(ROWS)
        rows = collector.fetch_margin_balance("20261210", "20261224")
        self.assertEqual(rows[0], {"trade_date": "20261222", "margin_balance": 19_656_945_000_000})
        self.assertIn("OBJ_NM", self.session.post.call_args.kwargs["data"])

    def test_retry_after_empty_body(self):
        self.session.post.side_effect = [response(error=ValueError("empty")), response(ROWS)]
        self.assertEqual(len(collector.fetch_margin_balance("20261210", "20261224")), 2)

    def test_fails_after_retry(self):
        self.session.post.side_effect = requests.Timeout()
        with self.assertRaises(collector.CollectError):
            collector.fetch_margin_balance("20261210", "20261224")
        self.assertEqual(self.session.post.call_count, 2)

    def test_changed_format_is_error(self):
        self.session.post.return_value = response({"ds1": [{"X": 1}]})
        with self.assertRaises(collector.CollectError):
            collector.fetch_margin_balance("20261210", "20261224")

    def test_collect_twice_no_duplicates(self):
        self.session.post.return_value = response(ROWS)
        self.assertEqual(collector.collect_margin("2026-12-24"), 2)
        collector.collect_margin("2026-12-24")
        body = self.session.post.call_args.kwargs["data"]
        self.assertIn("20261204", body)  # 20일 전부터 조회
        rows = db.get_recent_margin_flow("2026-12-24", 10)
        self.assertEqual([r["trade_date"] for r in rows], ["2026-12-22", "2026-12-21"])


if __name__ == "__main__":
    unittest.main()
