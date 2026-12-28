import sys
import types

# 추가: 이 테스트는 LLM을 호출하지 않으므로 Conda 환경에 OpenAI 패키지가 없어도 수집되게 합니다.
if "openai" not in sys.modules:
    openai_stub = types.ModuleType("openai")
    openai_stub.OpenAI = object
    sys.modules["openai"] = openai_stub

from bots.book import bot, search


BOOKS = ["대한민국 공시의비밀", "남석관_부자로 사는 주식투자", "삼원금천비록"]
SECTIONS = [
    {"book": BOOKS[0], "title": "CB 리픽싱", "images": [],
     "body": "[p.49]\n공시된 리픽싱 주의점.\n\n[p.50]\n다음 쪽 본문."},
    {"book": BOOKS[1], "title": "주식 투자", "images": [],
     "body": "[p.49]\n남석관 책 본문."},
    {"book": BOOKS[2], "title": "삼원금천비록", "images": [],
     "body": "[p.74~77]\n삼원금천비록 본문."},
]


def _use_fake_books(monkeypatch):
    monkeypatch.setattr(bot.bsearch, "load", lambda: (SECTIONS, BOOKS))
    monkeypatch.setattr(bot.pageimg, "render", lambda *_args: [])


def test_T1_full_name_and_natural_request_shows_page(monkeypatch):
    _use_fake_books(monkeypatch)

    result = bot.page_text("대한민국 공시의 비밀 p49를 보여달라")

    assert "대한민국 공시의비밀 p.49 원문" in result
    assert "공시된 리픽싱 주의점." in result


def test_T2_short_book_name_and_page_suffix_shows_page(monkeypatch):
    _use_fake_books(monkeypatch)

    result = bot.page_text("공시의비밀 49쪽 보여줘")

    assert "대한민국 공시의비밀 p.49 원문" in result


def test_T3_page_range_with_original_text_shows_range(monkeypatch):
    _use_fake_books(monkeypatch)

    result = bot.page_text("공시의비밀 p.49~50 원문")

    assert "대한민국 공시의비밀 p.49~50 원문" in result
    assert "다음 쪽 본문." in result


def test_T4_question_signal_keeps_ai_path(monkeypatch):
    _use_fake_books(monkeypatch)

    assert bot.page_text("공시의비밀 p49 리픽싱이 뭐야?") is None


def test_T5_summary_request_keeps_ai_path(monkeypatch):
    _use_fake_books(monkeypatch)

    assert bot.page_text("공시의비밀 p49 요약해줘") is None


def test_T6_existing_book_and_range_behavior_is_preserved(monkeypatch):
    _use_fake_books(monkeypatch)

    result = bot.page_text("삼원금천비록 p.74~77 보여줘")

    assert "삼원금천비록 p.74~77 원문" in result
    assert "삼원금천비록 본문." in result


def test_T7_detects_short_tail_book_name():
    assert search.detect_books("공시의비밀 알려줘", BOOKS) == [BOOKS[0]]


def test_T8_existing_underscore_suffix_name_still_matches():
    assert search.detect_books("부자로 사는 주식투자 3장", BOOKS) == [BOOKS[1]]


def test_T9_four_character_tail_alias_is_not_added():
    assert search.detect_books("주식투자 어떻게 해", BOOKS) == []


def test_T10_leading_book_word_alone_is_not_an_alias():
    assert search.detect_books("대한민국 경제 전망", BOOKS) == []


def test_T11_page_word_form_is_recognized(monkeypatch):
    _use_fake_books(monkeypatch)

    result = bot.page_text("공시의비밀 49 페이지")

    assert "대한민국 공시의비밀 p.49 원문" in result


def test_T12_page_without_book_keeps_ai_path(monkeypatch):
    _use_fake_books(monkeypatch)

    assert bot.page_text("p49 보여줘") is None


def test_T13_year_range_without_page_suffix_keeps_ai_path(monkeypatch):
    _use_fake_books(monkeypatch)

    assert bot.page_text("공시의비밀 2011-2012 배당 추이") is None


def test_T14_count_range_without_page_suffix_keeps_ai_path(monkeypatch):
    _use_fake_books(monkeypatch)

    assert bot.page_text("공시의비밀 CB 리픽싱 1~2회 사례") is None


def test_T15_page_prefix_wins_over_earlier_date_range(monkeypatch):
    _use_fake_books(monkeypatch)

    result = bot.page_text("공시의비밀 2011-12월 p49 보여줘")

    assert "공시의비밀 p.49 원문" in result


def test_T16_unprefixed_range_requires_page_suffix(monkeypatch):
    _use_fake_books(monkeypatch)

    result = bot.page_text("공시의비밀 49~50쪽")

    assert "공시의비밀 p.49~50 원문" in result
