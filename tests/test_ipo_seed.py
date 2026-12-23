# -*- coding: utf-8 -*-
"""실행: .venv\\Scripts\\python.exe -m unittest discover -s tests -p "test_ipo*.py" -t tests  (프로젝트 루트에서)"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bots.ipo import db, load_seed  # noqa: E402

HEADER = ",".join(load_seed.COLUMNS)
ROW = "0053F0,가나다,2026-10-29,100,200,150,,,"


class SeedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "ipo.db")

    def _csv(self, *lines):
        path = os.path.join(self.tmp.name, "seed.csv")
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            f.write("\n".join((HEADER,) + lines) + "\n")
        return path

    def _load(self, path):
        with db.get_conn(self.db) as conn:
            db.init_schema(conn)
            load_seed.load(conn, load_seed.read_seed(path))

    def test_code_stays_text_and_blank_is_null(self):
        self._load(self._csv(ROW))
        with db.get_conn(self.db) as conn:
            r = conn.execute("SELECT code, typeof(code) t, price_20261222 p, net_float_pct n FROM ipo_seed").fetchone()
        self.assertEqual(("0053F0", "text", None, None), tuple(r))

    def test_reload_keeps_count_and_collected_master_values(self):
        path = self._csv(ROW)
        self._load(path)
        with db.get_conn(self.db) as conn:
            conn.execute("UPDATE ipo_master SET listed_shares=1000, offer_price=101")
        self._load(path)
        with db.get_conn(self.db) as conn:
            self.assertEqual(1, conn.execute("SELECT count(*) FROM ipo_seed").fetchone()[0])
            rows = conn.execute("SELECT listed_shares, offer_price FROM ipo_master").fetchall()
        self.assertEqual([(1000, 101)], [tuple(r) for r in rows])

    def test_invalid_rows_are_rejected(self):
        for bad in ("53,가,2026-10-29,100,200,150,,,",          # 엑셀이 바꾼 코드
                    "0053F0,가,2026-13-01,100,200,150,,,",      # 날짜
                    "0053F0,가,2026-10-29,,200,150,,,"):        # 필수 가격 누락
            with self.subTest(bad), self.assertRaises(ValueError):
                load_seed.read_seed(self._csv(bad))
        with self.assertRaises(ValueError):
            load_seed.read_seed(self._csv(ROW, ROW))

    def test_failure_rolls_back(self):
        with self.assertRaises(RuntimeError):
            with db.get_conn(self.db) as conn:
                db.init_schema(conn)
                load_seed.load(conn, load_seed.read_seed(self._csv(ROW)))
                raise RuntimeError
        with db.get_conn(self.db) as conn:
            self.assertEqual(0, conn.execute("SELECT count(*) FROM ipo_seed").fetchone()[0])


if __name__ == "__main__":
    unittest.main()
