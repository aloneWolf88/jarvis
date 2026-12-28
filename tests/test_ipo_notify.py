# -*- coding: utf-8 -*-
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests  # noqa: E402

from bots.ipo import card, config, db, dart_parse, notify, score  # noqa: E402

TOKEN = "123456:secret-token"
ITEMS = {k: {"weight": 20, "full": 20, "half": 10, "high_is_good": True} for k in score.ITEMS}
SHOWN = {"use_grade": True}
HIDDEN = {"use_grade": False}
GRADE_ONLY = {"use_grade": False, "grade_ok": True, "range_ok": False}


def rules(final):
    return {"version": "t", "items": ITEMS, "final": final}


def stock(**kw):
    return {"code": "C1", "corp_code": "C1", "name": "가나다", "sub_start": "2026-12-09", "sub_end": "2026-12-10",
            "offer_price": 10000, "offer_amount": 8_500_000_000, "listed_shares": 8_401_071, "cap": 840.0, "ratio": 10.1,
            "lockup": 0.0, "float": 37.8, "competition": 74.3, "mood": 13.0, "sub_limit": 7000, "deposit_rate": .5,
            "listing_date": None, "open_ret": None, "close_ret": None, "next_open_ret": None, "url": "u", **kw}


PREDICTION = {"score": 0, "parts": dict.fromkeys(ITEMS, 0), "grade": "주의", "below": 25.0, "median": 56.1,
              "low": -13.2, "high": 186.0, "similar": []}


class NotifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / "config.yaml").write_text(f'telegram:\n  token: "{TOKEN}"\n  allow_from: ["1"]\n', encoding="utf-8")
        for name, value in (("ROOT", root), ("DB_PATH", root / "ipo.db")):
            patcher = mock.patch.object(config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_allotment_matches_design_example(self):
        self.assertEqual((2, 10_000_000, False), notify.allotment(10000, 10_000_000, .5, 7000, 1000))
        for money in (50_000_000, 100_000_000):  # 한도 7,000주 = 3,500만원
            self.assertEqual((7, 35_000_000, True), notify.allotment(10000, money, .5, 7000, 1000))

    def test_failed_validation_hides_grade_and_range(self):
        text = notify.subscription_text(stock(), PREDICTION, rules(HIDDEN), True, [])
        for word in ("주의", "+56%", "+186%", "예상 수익", "/20"):
            self.assertNotIn(word, text)
        self.assertIn("등급 없음", text)

    def test_grade_only_hides_range_and_profit(self):
        text = notify.subscription_text(stock(), PREDICTION, rules(GRADE_ONLY), False, [])  # 20종목이 지나도 시험 중
        self.assertIn("등급: 주의 (시험 중)", text)
        for word in ("등급 없음", "+56%", "-13%", "+186%", "예상 수익", "/20"):
            self.assertNotIn(word, text)

    def test_advice_in_text_and_caption(self):
        track = {"청약 추천": [32, 1], "신중": [22, 10]}
        for text in (notify.subscription_text(stock(), PREDICTION, rules(GRADE_ONLY), True, [], track),
                     notify.card_caption(stock(), PREDICTION, [], track)):
            self.assertIn("청약 판단: 신중 (시험 중)", text)
            self.assertIn("22종목 중 10종목이 시초가 손해", text)
        self.assertLess(len(notify.card_caption(stock(), PREDICTION, ["DART"], track)), notify.CAPTION_LIMIT)
        self.assertNotIn("청약 판단", notify.subscription_text(stock(), PREDICTION, rules(HIDDEN), True, [], track))

    def test_grade_only_is_recorded_and_listing_alert_is_unchanged(self):
        self._run(False, final=GRADE_ONLY)
        with db.get_conn() as conn:
            self.assertEqual(1, conn.execute("SELECT grade_shown FROM ipo_prediction").fetchone()[0])
        row = {**PREDICTION, "name": "가나다", "listing_date": "2026-12-18", "offer_price": 10000}
        self.assertNotIn("등급", notify.listing_text(row, {}, GRADE_ONLY["use_grade"]))

    def test_passed_validation_shows_grade_and_profit(self):
        text = notify.subscription_text(stock(), PREDICTION, rules(SHOWN), True, [])
        for word in ("주의 (시험 중)", "-13%~+186%", "9,220", "-4,640", "35,200"):  # 설계 7.1 예시 값
            self.assertIn(word, text)

    def test_missing_values_are_marked(self):
        s = stock(offer_amount=None, ratio=None, lockup=None, float=None, competition=None, sub_limit=None, deposit_rate=None)
        text = notify.subscription_text(s, {**PREDICTION, "median": None}, rules(HIDDEN), True, ["DART"])
        for word in ("자료 없음", "한도 없이", "50%로 가정", "갱신 실패: DART"):
            self.assertIn(word, text)

    def _run(self, really, response=None, final=HIDDEN):
        with mock.patch.object(notify, "find_upcoming", side_effect=lambda *a: [stock()]), \
                mock.patch.object(score, "load_rules", return_value=rules(final)), \
                mock.patch.object(notify, "allocation", return_value={}), \
                mock.patch.object(notify.requests, "post", side_effect=response) as post, mock.patch("builtins.print"):
            notify.run(date(2026, 12, 8), really, update=False)
        return post.call_count

    def test_dry_run_never_sends(self):
        self.assertEqual(0, self._run(False))

    def test_sent_only_once_and_failure_is_retried(self):
        ok, bad = mock.Mock(status_code=200), mock.Mock(status_code=500)
        self.assertEqual(1, self._run(True, [bad]))
        self.assertEqual(1, self._run(True, [ok]))   # 실패한 알림은 다시
        self.assertEqual(0, self._run(True, []))     # 성공한 알림은 다시 보내지 않음

    def test_first_prediction_is_kept(self):
        self._run(False)
        with db.get_conn() as conn:
            conn.execute("UPDATE ipo_prediction SET low=-99")
        self._run(False)
        with db.get_conn() as conn:
            self.assertEqual([(-99,)], [tuple(r) for r in conn.execute("SELECT low FROM ipo_prediction")])

    def test_card_sent_once_with_text_fallback(self):
        ok, bad = mock.Mock(status_code=200), mock.Mock(status_code=500)
        self.assertEqual(2, self._run(True, [bad, bad], GRADE_ONLY))  # 그림 실패 → 글자도 실패
        self.assertEqual(2, self._run(True, [bad, ok], GRADE_ONLY))   # 그림 실패 → 글자 성공
        self.assertEqual(0, self._run(True, [], GRADE_ONLY))

    def test_card_success_sends_only_two_photos(self):
        self.assertEqual(2, self._run(True, [mock.Mock(status_code=200)] * 2, GRADE_ONLY))

    def test_second_photo_failure_sends_text(self):
        ok, bad = mock.Mock(status_code=200), mock.Mock(status_code=500)
        with mock.patch.object(notify.requests, "post", side_effect=[ok, bad, ok]) as post:
            self.assertTrue(notify.send("전체 글", [b"1", b"2"], "설명"))
        photo1, photo2, text = post.call_args_list
        self.assertEqual(("설명", "false"), (photo1[1]["data"]["caption"], photo1[1]["data"]["disable_notification"]))
        self.assertEqual(("", "true"), (photo2[1]["data"]["caption"], photo2[1]["data"]["disable_notification"]))
        self.assertIn("전체 글", text[1]["json"]["text"])

    def test_card_token_is_not_logged(self):
        error = requests.ConnectionError(f"https://api.telegram.org/bot{TOKEN}/sendPhoto")
        with mock.patch.object(notify.requests, "post", side_effect=error), self.assertLogs(notify.logger) as logs:
            self.assertFalse(notify.send("x", [b"png"], "c"))
        self.assertNotIn(TOKEN, "".join(logs.output))

    def test_card_values_match_text_alert(self):
        s = stock()
        similar = [{"name": "가", "cap": 1041.0, "open_ret": -0.3, "close_ret": 33.0}]
        data = notify.card_data(s, {**PREDICTION, "similar": similar}, rules(GRADE_ONLY))
        text = notify.subscription_text(s, {**PREDICTION, "similar": similar}, rules(GRADE_ONLY), True, [])
        self.assertEqual([("1천만원", "4주", "2주", "1주"), ("5천만 · 1억원 *", "14주", "7주", "3주")], data["allot"])
        for name, value, level in data["items"]:
            self.assertIn(value.replace(" ", ""), text)
        self.assertEqual(("가", "1,041억", "0%", "+33%"), data["similar"][0])
        self.assertIn("7,000주(3,500만원)", data["notes"][0])

    def test_card_draws_missing_and_long_values(self):
        s = stock(name="아주아주긴이름의테스트종목회사홀딩스", offer_amount=None, ratio=None, lockup=None, float=None,
                  competition=None, sub_limit=None, deposit_rate=None, sub_end=None)
        for grade in ("강추", "양호", "보통", "주의", "자료 부족"):
            pages = card.render(notify.card_data(s, {**PREDICTION, "grade": grade}, rules(GRADE_ONLY)))
            self.assertEqual([b"\x89PNG"] * 2, [png[:4] for png in pages])
        caption = notify.card_caption(s, PREDICTION, ["DART"])
        for word in ("한도 없이", "50%로 가정", "갱신 실패: DART", "주의 (시험 중)"):
            self.assertIn(word, caption)
        with mock.patch.object(card, "FONT_PATHS", []), mock.patch.object(card, "FONT_BOLD_PATHS", []):
            self.assertIsNone(card.render(notify.card_data(s, PREDICTION, rules(GRADE_ONLY))))

    def test_token_is_not_logged(self):
        error = requests.ConnectionError(f"https://api.telegram.org/bot{TOKEN}/sendMessage")
        with mock.patch.object(notify.requests, "post", side_effect=error), self.assertLogs(notify.logger) as logs:
            self.assertFalse(notify.send("x"))
        self.assertNotIn(TOKEN, "".join(logs.output))

    def test_listing_alert_needs_registered_date(self):
        self._run(False)
        with self.assertRaises(ValueError):
            notify.set_listing("없는종목", "2026-12-18")
        with self.assertRaises(ValueError):
            notify.set_listing("가나다", "2026-12-01")
        notify.set_listing("가나다", "2026-12-18")
        with mock.patch.object(notify, "find_upcoming", return_value=[]), mock.patch.object(notify, "allocation", return_value={}), \
                mock.patch.object(score, "load_rules", return_value=rules(HIDDEN)), mock.patch("builtins.print") as out:
            self.assertEqual(1, notify.run(date(2026, 12, 17), False, update=False))
        text = out.call_args[0][0]
        self.assertIn("시초가 전량 매도", text)
        self.assertNotIn("등급", text)

    def test_track_record(self):
        self._run(True, [mock.Mock(status_code=200)])
        with db.get_conn() as conn:
            conn.execute("UPDATE ipo_prediction SET low=-13, high=186")
            conn.execute("INSERT INTO ipo_master (code, name, listing_date, corp_code) VALUES ('0012G0','가나다','2026-12-18','C1')")
            conn.execute("INSERT INTO ipo_result (code, open_ret, close_ret, next_open_ret) VALUES ('0012G0', 51.3, 182.5, 180)")
            text = notify.track_record(conn)
        self.assertIn("범위 안 1/1", text)

    def test_offering_from_cover(self):
        xml = ("<TABLE><TR><TD>( 증권의 종목과 발행증권수 )보통주식 2,400,000 주</TD></TR>"
               "<TR><TD>( 모 집 또는 매 출 총 액 ) 14,400,000,000원 ~ 16,800,000,000 원</TD></TR></TABLE>"
               "<P>확정공모가액인 8,000원 기준. 상장예정주식수 14,004,955주</P>")
        self.assertEqual({"offer_price": 8000, "offer_amount": 19_200_000_000, "listed_shares": 14004955},
                         dart_parse.offering(xml))


if __name__ == "__main__":
    unittest.main()
