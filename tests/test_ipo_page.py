# -*- coding: utf-8 -*-
import unittest
from datetime import date

from bots.ipo import page, score

TODAY = date(2026, 12, 28)


def row(name, s=None, e=None, p=None, l=None, filed="2026-12-01", market="코스닥"):
    return {"market": market, "n": name, "filed": filed, "s": s, "e": e, "p": p, "l": l, "by": "증권"}


class IpoPageTest(unittest.TestCase):
    def states(self, rows, listed=()):
        return {r["n"]: r["st"] for r in page.upcoming(rows, set(listed), {}, TODAY)}

    def test_parse(self):
        head = "".join(f"<th>{h}</th>" for h in page.COLUMNS)
        body = "".join(f"<td>{v}</td>" for v in ("코스닥 상장추진", "가나", "2026-12-01", "2027-01-21 ~ 2027-01-22",
                                                 "11,500", "-", "한국투자증권(주)"))
        got = page.parse(f"<table><tr>{head}</tr><tr>{body}</tr></table>".encode("cp949"))[0]
        self.assertEqual((got["market"], got["s"], got["e"], got["p"], got["l"], got["by"]),
                         ("코스닥", "2027-01-21", "2027-01-22", 11500, None, "한국투자증권"))
        with self.assertRaises(ValueError):
            page.parse("<table><tr><th>없음</th></tr></table>".encode("cp949"))

    def test_states(self):
        got = self.states([
            row("예정", "2027-01-21", "2027-01-22"), row("중", "2026-12-28", "2026-12-29", 1000),
            row("대기", "2026-12-17", "2026-12-18", 1000, "2026-12-29"),
            row("미뤄짐", "2026-12-17", "2026-12-18", None, "2026-12-29"),
            row("날짜없음", "2026-12-17", "2026-12-18", 1000), row("미정"), row("오래된미정", filed="2026-01-01")])
        self.assertEqual(got, {"예정": "청약 예정", "중": "청약 중", "대기": "상장 대기", "미뤄짐": "확인 필요",
                               "날짜없음": "상장일 미정", "미정": "일정 미정"})

    def test_judge(self):
        rows = [row("가", "2026-12-29", "2026-12-30", 1000), row("나", "2027-01-21", "2027-01-22"),
                row("다", "2026-12-17", "2026-12-18", 1000, "2026-12-30"), row("라", "2026-12-17", "2026-12-18")]
        got = {r["n"]: r for r in page.upcoming(rows, set(), {"가": {"grade": "강추", "card_json": '{"grade": "강추"}'}}, TODAY)}
        self.assertEqual({k: v["a"] for k, v in got.items()},
                         {"가": "청약 추천", "나": "판정 전", "다": "판정 없음", "라": "보류"})
        self.assertEqual(got["가"]["card"], {"grade": "강추"})
        self.assertEqual(got["나"]["w"], "1/20 저녁에 나옴")

    def test_track(self):
        rules = score.load_rules()
        counts, each = score.track([], rules)
        self.assertEqual((counts, each), ({"청약 추천": [19, 0], "신중": [5, 4]}, {}))
        self.assertEqual([score.advice(g) for g in ("양호", "보통", "자료 부족")], ["청약 추천", "신중", "판정 불가"])

    def test_excluded(self):
        day = ("2027-01-21", "2027-01-22")
        got = self.states([row("하나스팩1호", *day), row("코넥스사", *day, market="코넥스"), row("상장(주)", *day),
                           row("지남", "2026-12-07", "2026-12-08", None, "2026-12-16"),
                           row("다시", *day, filed="2026-12-05"), row("다시", "2026-11-01", "2026-11-02", 1, "2026-11-09")],
                          listed={"상장"})
        self.assertEqual(got, {"다시": "청약 예정"})

    def test_by_year(self):
        got = page.by_year([{"d": "2026-01-02", "p": 10000, "o": 100.0, "c": -10.0},
                            {"d": "2026-02-02", "p": 20000, "o": -20.0, "c": -30.0}])[0]
        self.assertEqual((got["n"], got["o"], got["c"]["down"]), (2, {"mid": 40.0, "down": 1, "won": 3000}, 2))


if __name__ == "__main__":
    unittest.main()
