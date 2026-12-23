# -*- coding: utf-8 -*-
import os
import sys
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests  # noqa: E402

from bots.ipo import collect_daily, dart, dart_parse as dp  # noqa: E402


def table(*rows):
    return "<TABLE>" + "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in r) + "</TR>" for r in rows) + "</TABLE>"


class DartTest(unittest.TestCase):
    def test_key_never_appears_in_errors(self):
        secret = "f" * 40
        error = requests.ConnectionError(f"https://x/?crtfc_key={secret}")
        with mock.patch.dict(os.environ, {"DART_API_KEY": secret}), mock.patch.object(dart.time, "sleep"), \
                mock.patch.object(dart.requests, "get", side_effect=error):
            with self.assertRaises(dart.DartError) as caught:
                dart._get("list.json")
        self.assertNotIn(secret, str(caught.exception))
        self.assertNotIn(secret, repr(caught.exception.__cause__))

    def test_grid_expands_spans_and_ignores_nested_table(self):
        xml = ('<TABLE><TR><TD ROWSPAN="2">a</TD><TD COLSPAN="2">b</TD></TR>'
               "<TR><TD>c</TD><TD><TABLE><TR><TD>x</TD></TR></TABLE></TD></TR></TABLE>")
        self.assertEqual([["a", "b", "b"], ["a", "c", "x"]], dart.grid(dart.soup(xml).find("table")))

    def test_amendment_part_is_ignored(self):
        self.assertNotIn("옛값", dp.body("<CORRECTION>옛값</CORRECTION><BODY>새값</BODY>"))

    def test_lockup_total_must_match(self):
        def rows(total):
            return dp.tables(table(("구분", "합계", "합계"), ("구분", "건수", "수량"), ("6개월 확약", "1", "100"),
                                   ("1. 미확약", "2", "900"), ("총 합계", "3", total)))
        self.assertEqual({"6개월": 100, "미확약": 900}, dp.lockup_table(rows("1,000")))
        self.assertEqual({}, dp.lockup_table(rows("5,000")))
        self.assertEqual({}, dp.lockup_table(rows("1,000"), expected=2000))

    def test_float_prefers_value_confirmed_by_table(self):
        text = "<P>제외한 주식수 1,522,883주(공모 후 23.84%)는 상장 직후 시장에서 유통가능한 물량</P>"
        grids = dp.tables(table(("구분", "유통가능물량", "유통가능물량"), ("구분", "주식수", "비율"),
                                ("합계", "3,522,883", "23.84%")))
        self.assertEqual((3522883, 23.84), dp.float_shares(text, grids, 14776110)[:2])
        self.assertIsNone(dp.float_shares("<P>유통가능 1,000,000주(50%)</P>", [], 14776110)[0])

    def test_subscription_dates(self):
        grids = dp.tables(table(("3. 청약기간 :", "2023년 07월 17일(월) ~ 2023년 07월 18일(화)")))
        self.assertEqual(("2023-07-17", "2023-07-18"), dp.subscription_dates("", grids))

    def test_limits(self):
        grids = dp.tables(table(("구분", "청약한도", "증거금율"), ("일반", "200%", "50%")))
        self.assertEqual((None, .5), dp.limits("", grids))
        text = "□ 우대그룹의 청약한도 : 14,000주(200%) □ 일반그룹의 청약한도 : 7,000주(100%)"
        self.assertEqual(7000, dp.limits(text, grids)[0])


class DailyTest(unittest.TestCase):
    DAYS = [("2024-01-02", 200, 250, 150, 180, 1), ("2024-01-03", 190, 1, 1, 1, 1)]

    def test_naver_skips_suspended_days(self):
        xml = '<item data="20240101|0|0|0|5|0" /><item data="20240102|200|250|150|180|9" />'
        self.assertEqual([("2024-01-02", 200, 250, 150, 180, 9)],
                         collect_daily.parse_naver(xml, "2024-01-01", date(2024, 1, 5)))

    def test_returns_use_adjusted_offer_price(self):
        r = collect_daily.result(400, "2024-01-02", self.DAYS, (100.0, 200.0, 180.0))
        self.assertEqual((100.0, 80.0, 90.0), (r["open_ret"], r["close_ret"], r["next_open_ret"]))
        r = collect_daily.result(100, "2024-01-02", self.DAYS, None)
        self.assertEqual((100.0, "확정공모가"), (r["open_ret"], r["basis"]))

    def test_missing_listing_day(self):
        self.assertIsNone(collect_daily.result(100, "2024-01-01", self.DAYS, None)["open_ret"])


if __name__ == "__main__":
    unittest.main()
