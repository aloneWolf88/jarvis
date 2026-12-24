# -*- coding: utf-8 -*-
"""시장 수급 봇 M2~M4 테스트: KRX 수집, 자료 부족 표시, 중복 발송, 명령 구분. 외부 접속·발송 없음.

실행:  .venv\\Scripts\\python.exe -m unittest tests.test_market_flow -v
"""
import functools
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import pandas as pd

from bots.market import bot, collector, config, db, live, notifier, run, signal, table
from router import route

DAY = date(2026, 12, 23)
DAYS = ["2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23"]
EOK = 100_000_000


def frame(days, inst=None):
    cols = ["금융투자", "보험", "투신", "사모", "은행", "기타금융", "연기금", "기타법인", "개인", "외국인", "기타외국인", "전체"]
    rows = [[(inst or range(1, 99))[i] * EOK, 0, 0, 0, 0, 0, EOK, 0, -5 * EOK, 3 * EOK, 0, 0] for i in range(len(days))]
    return pd.DataFrame(rows, columns=cols, index=pd.to_datetime(days))


def program_response(payload=None, text="{}"):
    res = mock.Mock(text=text)
    res.json.return_value = payload or {"output": [
        {"ITM_TP_NM": "차익", "NETBID_TRDVAL": "-1,000"}, {"ITM_TP_NM": "비차익", "NETBID_TRDVAL": "200,000,000"}]}
    return res


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.session, self.stock = mock.Mock(), mock.Mock()
        self.session.post.return_value = program_response()
        self.stock.get_market_trading_value_by_date.return_value = frame(DAYS)
        margin = [{"trade_date": f"202612{d}", "margin_balance": 200_000 * EOK} for d in (22, 21, 18, 17, 16, 15)]
        for patch in (mock.patch.object(config, "DB_PATH", Path(tmp.name) / "market.db"),
                      mock.patch.object(collector.time, "sleep"),
                      mock.patch.object(collector, "_krx", return_value=self.session),
                      mock.patch.object(collector, "pykrx_stock", self.stock)):
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(collector, "fetch_margin_balance", return_value=margin)
        self.margin = patch.start()
        self.addCleanup(patch.stop)
        self.sent = []

    def send(self, text, image=None):
        self.sent.append(text)
        self.images = getattr(self, "images", []) + [image]
        return True


class CollectTest(Base):
    def test_maps_columns(self):
        collector.collect_market("2026-12-23")
        row = db.get_recent_market_flow("2026-12-23", 1)[0]
        self.assertEqual((row["indiv_net"], row["foreign_net"], row["inst_net"]), (-5 * EOK, 3 * EOK, 6 * EOK))
        self.assertEqual((row["prog_arb_net"], row["prog_nonarb_net"]), (-1000, 2 * EOK))

    def test_fills_only_missing_days(self):
        self.assertEqual(collector.collect_market("2026-12-23"), 5)
        with db.get_conn() as conn:
            conn.execute("DELETE FROM market_flow WHERE trade_date='2026-12-21'")
        self.assertEqual(collector.collect_market("2026-12-23"), 2)  # 빠진 날 + 당일
        self.assertEqual(len(db.get_recent_market_flow("2026-12-23", 10)), 5)

    def test_no_data_today(self):
        self.stock.get_market_trading_value_by_date.return_value = frame(DAYS[:-1])
        with self.assertRaises(collector.NoTradingData):
            collector.collect_market("2026-12-23")

    def test_changed_columns_are_error(self):
        self.stock.get_market_trading_value_by_date.return_value = frame(DAYS).drop(columns="연기금")
        with self.assertRaises(collector.CollectError):
            collector.collect_market("2026-12-23")

    def test_logout_is_error(self):
        self.session.post.return_value = program_response(text="LOGOUT")
        with self.assertRaises(collector.CollectError):
            collector.fetch_program_trading("20261223")


class LoginTest(unittest.TestCase):
    def test_id_not_printed_and_timeout_set(self):
        import contextlib
        import io
        from pykrx.website.comm import webio
        inner = mock.Mock()
        inner.request = request = mock.Mock()

        def login():
            print("  로그인 ID: secret-id")
            return mock.Mock(session=inner)

        out = io.StringIO()
        with mock.patch.object(webio, "get_auth_session", login), contextlib.redirect_stdout(out):
            collector._krx()
            collector._krx()
        self.assertNotIn("secret-id", out.getvalue())
        self.assertIsInstance(inner.request, functools.partial)
        inner.request("POST", "u")
        request.assert_called_once_with("POST", "u", timeout=config.KRX_TIMEOUT)

    def test_no_account(self):
        from pykrx.website.comm import webio
        with mock.patch.object(webio, "get_auth_session", return_value=None):
            with self.assertRaisesRegex(collector.CollectError, "KRX_ID"):
                collector._krx()


class RunTest(Base):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(config, "FONT_PATHS", [])
        patch.start()
        self.addCleanup(patch.stop)

    def test_sent_once(self):
        self.assertEqual(run.run(DAY, self.send), 0)
        self.assertIn("판정: 매수우위", self.sent[0])
        self.assertNotIn("자금 집중 종목", self.sent[0])
        run.run(DAY, self.send)
        with mock.patch("builtins.print"):
            run.run(DAY)  # 미리보기가 발송 기록을 지우면 안 됨
        run.run(DAY, self.send)
        self.assertEqual(len(self.sent), 1)
        run.run(DAY, self.send, force=True)
        self.assertEqual(len(self.sent), 2)

    def test_failed_send_is_retried(self):
        self.assertEqual(run.run(DAY, lambda text, image=None: False), 1)
        self.assertEqual(run.run(DAY, self.send), 0)
        self.assertEqual(len(self.sent), 1)

    def test_short_history(self):
        self.stock.get_market_trading_value_by_date.return_value = frame(DAYS[-2:])
        run.run(DAY, self.send)
        self.assertIn("기관 연속 순매수: 자료 부족", self.sent[0])

    def test_margin_failure_continues(self):
        self.margin.side_effect = collector.CollectError("x")
        run.run(DAY, self.send)
        self.assertIn("신용잔고 미반영", self.sent[0])

    def test_old_margin_is_ignored(self):
        collector.collect_market("2026-12-23")
        for d in range(1, 8):
            db.upsert_margin_flow(f"2026-12-0{d}", d * EOK, "")
        signal.process("2026-12-23")
        self.assertIn("신용잔고 미반영", bot.latest())

    def test_holiday_and_failure_messages(self):
        self.stock.get_market_trading_value_by_date.return_value = frame(DAYS[:-1])
        self.assertEqual(run.run(DAY, self.send), 0)
        self.stock.get_market_trading_value_by_date.return_value = frame([])
        self.assertEqual(run.run(DAY, self.send), 1)
        self.assertIn("휴장 또는 미공표", self.sent[0])
        self.assertIn("수집 실패", self.sent[1])

    def test_default_date(self):
        for now, expected in ((datetime(2026, 12, 28, 18, 30), date(2026, 12, 28)),
                              (datetime(2026, 12, 29, 9), date(2026, 12, 28)),
                              (datetime(2026, 12, 28, 9), date(2026, 12, 25))):
            self.assertEqual(run.default_date(now), expected)


class KosdaqTest(Base):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(config, "FONT_PATHS", [])
        patch.start()
        self.addCleanup(patch.stop)

    def test_both_markets(self):
        run.run(DAY, self.send)
        self.assertIn("[코스피] 판정", self.sent[0])
        self.assertIn("[코스닥] 판정", self.sent[0])
        self.assertIn("값: +4억 → +5억 → +6억", self.sent[0])  # 과거 → 당일
        self.assertIn("조건: 외국인·비차익 순매수 모두 플러스", self.sent[0])
        markets = [c.args[2] for c in self.stock.get_market_trading_value_by_date.call_args_list]
        self.assertEqual(markets, ["KOSPI", "KOSDAQ"])
        self.assertIn("KSQ", [c.kwargs["data"]["mktId"] for c in self.session.post.call_args_list])

    def test_kosdaq_failure_keeps_kospi(self):
        self.stock.get_market_trading_value_by_date.side_effect = [frame(DAYS), frame([])]
        self.assertEqual(run.run(DAY, self.send), 0)
        self.assertIn("[코스피] 판정: 매수우위", self.sent[0])
        self.assertIn("[코스닥] 자료 없음", self.sent[0])

    def test_kosdaq_margin(self):
        self.margin.return_value = [dict(r, kosdaq_balance=60_000 * EOK) for r in self.margin.return_value]
        run.run(DAY, self.send)
        self.assertIn("신용잔고 60,000억 (+0.0%)", self.sent[0])


class TableOrderTest(unittest.TestCase):
    def test_values_match_headers(self):
        data = {"indiv_net": 1 * EOK, "inst_net": 2 * EOK, "foreign_net": 3 * EOK, "prog_nonarb_net": 4 * EOK, "prog_arb_net": 5 * EOK}
        cells = [c[0] for c in table._row("코스피", data, "NEUTRAL", True, False, {"margin_balance": 6 * EOK})]
        self.assertEqual(dict(zip(table.HEADERS, cells)), {
            "": "코스피", "개인": "+1", "기관": "+2", "외국인": "+3", "비차익": "+4", "차익": "+5",
            "신용잔고": "6", "기관 3일": "O", "외인 매수": "X", "판정": "중립"})


class CommandTest(Base):
    def test_only_exact_words(self):
        for text in ("시장", "수급", " /market ", "브리핑"):
            self.assertEqual(route(text)["domain"], "market")
        for text in ("시장 전망 어때?", "수급이 뭐야", "삼성전자 리포트", "수집"):
            self.assertNotEqual(route(text)["domain"], "market")

    def test_empty_then_latest(self):
        self.assertIn("아직", bot.latest())
        run.run(DAY, self.send)
        result = bot.latest(datetime(2026, 12, 23, 20))
        self.assertEqual(result["text"], self.sent[0])
        self.assertEqual(result["photo"].getvalue()[:4], b"\x89PNG")
        self.assertLessEqual(len(result["text"]), 1024)

    def test_text_fallback_without_font(self):
        with mock.patch.object(config, "FONT_PATHS", []):
            run.run(DAY, self.send)
            self.assertIsNone(self.images[0])
            self.assertIn("[코스피] 판정", self.sent[0])
            self.assertEqual(bot.latest(datetime(2026, 12, 23, 20)), self.sent[0])


class LiveTest(Base):
    NOW = datetime(2026, 12, 24, 10, 1)

    def setUp(self):
        super().setUp()
        for patch in (mock.patch.object(live, "_load_account"), mock.patch.object(live, "_reset_session")):
            patch.start()
            self.addCleanup(patch.stop)
        run.run(DAY, self.send)
        self.stock.get_market_trading_value_by_date.return_value = frame(DAYS + ["2026-12-24"])

    def test_confirmed_and_provisional(self):
        result = bot.latest(self.NOW)
        self.assertIn("▶ 12-23 확정", result["text"])
        self.assertIn("▶ 12-24 잠정 10:01", result["text"])
        self.assertEqual(result["photo"].getvalue()[:4], b"\x89PNG")
        self.assertLessEqual(len(result["text"]), 1024)
        self.assertIsNone(db.get_market_signal("2026-12-24"))  # 잠정값은 저장하지 않음
        self.assertEqual(db.get_recent_market_flow("2026-12-24", 1)[0]["trade_date"], "2026-12-23")

    def test_before_open_and_holiday(self):
        calls = self.stock.get_market_trading_value_by_date.call_count
        self.assertNotIn("잠정", bot.latest(datetime(2026, 12, 24, 8, 0))["text"])
        self.assertEqual(self.stock.get_market_trading_value_by_date.call_count, calls)
        self.stock.get_market_trading_value_by_date.return_value = frame(DAYS)
        self.assertNotIn("잠정", bot.latest(self.NOW)["text"])

    def test_failure_shows_confirmed(self):
        self.stock.get_market_trading_value_by_date.return_value = frame([])
        text = bot.latest(self.NOW)["text"]
        self.assertIn("조회 실패", text)
        self.assertIn("2026-12-23", text)


class SendTest(unittest.TestCase):
    def send(self, *results, image=b"png"):
        conf = mock.mock_open(read_data="telegram:\n  token: T\n  allow_from: [1]\n")
        with mock.patch("builtins.open", conf), mock.patch.object(notifier.requests, "post") as post:
            post.side_effect = [mock.Mock(status_code=c) for c in results]
            ok = notifier.send_telegram("글", image)
        return ok, [c.args[0].rsplit("/", 1)[1] for c in post.call_args_list]

    def test_photo_with_caption(self):
        self.assertEqual(self.send(200), (True, ["sendPhoto"]))

    def test_photo_failure_sends_text(self):
        self.assertEqual(self.send(400, 200), (True, ["sendPhoto", "sendMessage"]))


if __name__ == "__main__":
    unittest.main()
