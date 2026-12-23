# -*- coding: utf-8 -*-
"""실행: .venv\\Scripts\\python.exe -m unittest discover -s tests -p "test_ipo*.py" -t tests  (프로젝트 루트에서)"""
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bots.ipo import collect_master as cm, db  # noqa: E402

ROW = ("다비오", "0012G0", "2026-12-18", "신규상장", "주권", "10,000", "8,500,000", "8,401,071")


def page(*rows, headers=cm.HEADERS):
    cells = lambda tag, r: "<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in r) + "</tr>"  # noqa: E731
    return ("<table>" + cells("th", headers) + "".join(cells("td", r) for r in rows) + "</table>").encode("cp949")


class MasterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "ipo.db")

    def _save(self, rows):
        with db.get_conn(self.db) as conn:
            db.init_schema(conn)
            cm.save(conn, cm.latest(rows))

    def _one(self, sql):
        with db.get_conn(self.db) as conn:
            return tuple(conn.execute(sql).fetchone())

    def test_parse_converts_amount_and_dash(self):
        a, b = cm.parse(page(ROW, ("가", "123456", "2025-01-02", "신규상장", "주권", "-", "-", "100")), "코스닥")
        self.assertEqual(("0012G0", 10000, 8_500_000_000, 8401071, None),
                         (a["code"], a["offer_price"], a["offer_amount"], a["listed_shares"], a["exclude_reason"]))
        self.assertEqual((None, None), (b["offer_price"], b["offer_amount"]))

    def test_parse_rejects_changed_format(self):
        for bad in (page(ROW, headers=("회사명",) * 8), b"<html></html>", page(ROW[:7]),
                    page(("가", "12345") + ROW[2:]), page(ROW[:5] + ("만원",) + ROW[6:])):
            with self.subTest(bad), self.assertRaises(ValueError):
                cm.parse(bad, "코스닥")

    def test_exclude_reason(self):
        for args, expected in ((("가스팩", "코스닥", "신규상장", "주권"), "스팩"),
                               (("가", "코넥스", "신규상장", "주권"), "코넥스"),
                               (("가", "코스닥", "이전상장", "주권"), "이전상장"),
                               (("가", "유가증권", "재상장", "주권"), "재상장"),
                               (("가", "코스닥", "신규상장", "주식예탁증권"), "DR"),
                               (("가", "유가증권", "신규상장", "부동산투자회사"), "리츠·인프라"),
                               (("가", "코스닥", "신규상장", "주권"), None)):
            with self.subTest(args):
                self.assertEqual(expected, cm.exclude_reason(*args))

    def test_resave_updates_kind_values_only(self):
        rows = cm.parse(page(ROW), "코스닥")
        self._save(rows)
        with db.get_conn(self.db) as conn:
            conn.execute("UPDATE ipo_master SET inst_competition=74.28, offer_price=1")
        self._save(rows)
        self.assertEqual((1, 74.28, 10000),
                         self._one("SELECT count(*), max(inst_competition), max(offer_price) FROM ipo_master"))

    def test_latest_listing_wins(self):
        old = cm.parse(page(("가", "448900", "2023-08-30") + ROW[3:]), "코넥스")
        new = cm.parse(page(("가", "448900", "2025-04-04", "이전상장") + ROW[4:]), "코스닥")
        self._save(new + old)
        self.assertEqual((1, "2025-04-04"), self._one("SELECT count(*), max(listing_date) FROM ipo_master"))

    def test_incomplete_response_changes_nothing(self):
        self._save(cm.parse(page(ROW), "코스닥"))
        with self.assertRaises(ValueError):
            self._save(cm.parse(page(("나", "123456") + ROW[2:]), "코스닥"))
        self.assertEqual((1, "0012G0"), self._one("SELECT count(*), max(code) FROM ipo_master"))

    def test_columns_added_to_existing_t1_database(self):
        conn = sqlite3.connect(self.db)
        conn.executescript(db.SCHEMA)
        conn.close()
        self._save(cm.parse(page(ROW), "코스닥"))
        self.assertEqual(("신규상장", 8_500_000_000), self._one("SELECT listing_type, offer_amount FROM ipo_master"))


if __name__ == "__main__":
    unittest.main()
