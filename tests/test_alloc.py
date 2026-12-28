# -*- coding: utf-8 -*-
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from bots.alloc import run


def closes(until, price=lambda i: 100.0 + i % 3, days=500):
    out, d = {}, until - timedelta(days)
    while d <= until:
        if d.weekday() < 5 and (d.month, d.day) not in {(12, 25), (12, 31), (1, 1)}:
            out[d.strftime("%Y%m%d")] = price((until - d).days)
        d += timedelta(1)
    return out


class FakeClient:
    def __init__(self, next_day, missing=None):
        self.next_day, self.missing, self.calls = next_day, missing, 0

    def daily(self, code, until, days):
        self.calls += 1
        return None if code == self.missing else {d: (v, v, 1, 1) for d, v in closes(until).items()}


class AllocTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        for p in (mock.patch.object(run, "OUTPUT", Path(self.dir.name) / "alloc.html"),
                  mock.patch.object(run, "next_open_day", lambda c, d: c.next_day)):
            p.start()
            self.addCleanup(p.stop)

    def page(self):
        return run.current()

    def test_month_end(self):
        days = ["20261127", "20261130", "20261229", "20261230"]
        self.assertEqual(run.month_end(days, "20270104"), "20261230")
        self.assertEqual(run.month_end(days[:3], "20261230"), "20261130")
        self.assertEqual(run.month_end(days, None), "20261130")

    def test_measure(self):
        c = closes(date(2026, 12, 30), lambda i: 200.0 if i == 0 else 100.0)
        m = run.measure(c, "20261230")
        self.assertEqual((m["p"], m["avg"], m["on"], m["start"], len(m["sp"])), (200.0, 110.0, True, 100.0, 13))
        self.assertFalse(run.measure(closes(date(2026, 12, 30), lambda i: 100.0), "20261230")["on"])
        with self.assertRaises(run.kis.KisError):
            run.measure(c, "20261231")

    def test_flow(self):
        self.assertEqual(run.run(True, datetime(2026, 12, 28, 11), FakeClient("20261228")), 0)
        self.assertEqual((self.page()["asof"], self.page()["final"]), ("20261224", False))
        run.run(False, datetime(2026, 12, 29, 18, 50), FakeClient("20261230"))  # 월말 아님 → 되돌아가지 않음
        self.assertEqual(self.page()["asof"], "20261224")
        run.run(False, datetime(2026, 12, 30, 17), FakeClient("20261230"))      # 장 마감 확정 전
        self.assertEqual(self.page()["asof"], "20261224")
        run.run(False, datetime(2026, 12, 30, 18, 50), FakeClient("20270104"))
        self.assertEqual((self.page()["asof"], self.page()["final"]), ("20261230", True))
        again = FakeClient("20270104")
        run.run(False, datetime(2026, 12, 31, 18, 50), again)
        self.assertEqual(again.calls, 1)

    def test_catch_up(self):
        run.run(False, datetime(2027, 1, 5, 18, 50), FakeClient("20270106"))
        self.assertEqual((self.page()["asof"], self.page()["final"]), ("20261230", True))

    def test_failure_keeps_page(self):
        run.run(True, datetime(2026, 12, 28, 11), FakeClient("20261228"))
        before = run.OUTPUT.read_bytes()
        self.assertEqual(run.run(False, datetime(2026, 12, 30, 18, 50), FakeClient("20270104", "411060")), 1)
        self.assertEqual(run.OUTPUT.read_bytes(), before)

    def test_send_once_and_retry(self):
        sent = []
        at = datetime(2026, 12, 30, 18, 50)
        self.assertEqual(run.run(False, at, FakeClient("20270104"), lambda t: False), 1)   # 발송 실패
        self.assertEqual((self.page()["final"], self.page()["sent"]), (True, False))
        self.assertEqual(run.run(False, datetime(2027, 1, 4, 18, 50), FakeClient("20270105"), sent.append), 0)
        run.run(False, datetime(2027, 1, 5, 18, 50), FakeClient("20270106"), sent.append)
        self.assertEqual(len(sent), 1)
        self.assertIn("12월 확정 (12/30 종가)", sent[0])
        self.assertIn("1/5에 전부 맞추고", sent[0])

    def test_no_send_before_month_end(self):
        sent = []
        run.run(True, datetime(2026, 12, 28, 11), FakeClient("20261228"), sent.append)
        run.run(False, datetime(2026, 12, 29, 18, 50), FakeClient("20261230"), sent.append)
        self.assertEqual(sent, [])

    def test_failure_notice_only_near_month_end(self):
        sent = []
        run.run(False, datetime(2026, 12, 30, 18, 50), FakeClient("20270104", "411060"), sent.append)
        run.run(False, datetime(2027, 1, 15, 18, 50), FakeClient("20270118", "069500"), sent.append)
        self.assertEqual(len(sent), 1)

    def test_message_targets(self):
        assets = run.split_page(run.TEMPLATE.read_text(encoding="utf-8"))[1]["assets"]
        on = {a["k"]: a["k"] in ("SP500", "채10", "채3") for a in assets}
        for a in assets:
            a["on"] = on[a["k"]]
        text = run.message(assets, {**on, "SP500": False}, "20261230", "20270104")
        self.assertIn("S&P500 (449180) 20%  ▲ 지난달 10%", text)
        self.assertIn("국고채 3년 (114260) 30%  ▼ 지난달 40%", text)
        self.assertEqual(run.half_targets({k: True for k in on})["채3"], 0)
        self.assertEqual(run.half_targets({k: False for k in on})["채3"], 50)


if __name__ == "__main__":
    unittest.main()
