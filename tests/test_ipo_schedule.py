# -*- coding: utf-8 -*-
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from bots.ipo import collect_schedule as cs, config, db, notify, score

TODAY = date(2026, 12, 15)
HEAD = ("시장구분", "회사명", "신고서제출일", "상장예정일")


def page(*rows, head=HEAD):
    line = lambda tag, cells: "<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in cells) + "</tr>"
    return ("<table>" + line("th", head) + "".join(line("td", ("코스닥", *r)) for r in rows) + "</table>").encode("cp949")


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(config, "DB_PATH", Path(tmp.name) / "ipo.db")
        patcher.start()
        self.addCleanup(patcher.stop)
        with db.get_conn() as conn:
            db.init_schema(conn)
            conn.execute("INSERT INTO ipo_prediction (corp_code, rule_version, name, sub_start, offer_price, features_json, "
                         "grade, grade_shown, created_at) VALUES ('C1','v','(주)가나 다','2026-12-09',8000,'{}','주의',1,'x')")

    def update(self, day):
        with db.get_conn() as conn:
            return cs.update(conn, {"가나다": day}, TODAY)

    def row(self):
        with db.get_conn() as conn:
            return tuple(conn.execute("SELECT listing_date, listing_sent_at FROM ipo_prediction").fetchone())

    def sent(self):
        with db.get_conn() as conn:
            conn.execute("UPDATE ipo_prediction SET listing_sent_at='보냄'")

    def test_parse(self):
        found = cs.parse(page(("가나 다", "2026-10-01", "2026-12-18"), ("가나다", "2026-05-01", "2026-06-01"),
                              ("라마", "2026-11-01", "-")))
        self.assertEqual({"가나다": "2026-12-18", "라마": None}, found)

    def test_parse_rejects_changed_or_empty_page(self):
        for bad in (b"<html>error</html>", page(), page(("가", "2026-10-01", "12/18")),
                    page(("가", "2026-10-01", "2026-12-18"), head=("시장구분", "회사명", "신고서제출일", "상장일"))):
            with self.assertRaises(ValueError):
                cs.parse(bad)

    def test_changed_date_is_alerted_again(self):
        self.assertEqual(1, self.update("2026-12-16"))
        self.sent()
        self.assertEqual(0, self.update("2026-12-16"))
        self.assertEqual(("2026-12-16", "보냄"), self.row())
        self.assertEqual(1, self.update("2026-12-18"))
        self.assertEqual(("2026-12-18", None), self.row())
        self.assertEqual(1, self.update(None))  # 일정이 취소되면 지운다
        self.assertEqual((None, None), self.row())

    def test_bad_dates_and_missing_company_keep_old_date(self):
        self.update("2026-12-18")
        for bad in ("2026-12-19", "2026-12-08"):  # 토요일, 청약 전
            self.assertEqual(0, self.update(bad))
        with db.get_conn() as conn:
            self.assertEqual(0, cs.update(conn, {"다른회사": "2026-12-21"}, TODAY))
        self.assertEqual("2026-12-18", self.row()[0])

    def test_manual_date_wins(self):
        notify.set_listing("(주)가나 다", "2026-12-17")
        self.assertEqual(0, self.update("2026-12-18"))
        self.assertEqual("2026-12-17", self.row()[0])

    def test_listed_stock_is_not_touched(self):
        self.update("2026-12-14")
        with db.get_conn() as conn:
            conn.execute("INSERT INTO ipo_master (code, name, listing_date, corp_code) VALUES ('1','가나다','2026-12-14','C1')")
        self.assertEqual(0, self.update("2026-12-16"))

    def test_day_before_alert_shows_failed_update(self):
        self.update("2026-12-16")
        with db.get_conn() as conn:
            conn.execute("UPDATE ipo_prediction SET rule_version=?", (score.load_rules()["version"],))
        with mock.patch.object(notify, "find_upcoming", return_value=[]), \
                mock.patch.object(notify, "allocation", return_value={}), \
                mock.patch.object(notify, "refresh", return_value=["상장 예정일"]), mock.patch("builtins.print") as out:
            self.assertEqual(1, notify.run(TODAY, False, update=True))
        self.assertIn("갱신 실패: 상장 예정일", out.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
