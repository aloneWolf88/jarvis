from bots.book import search


def _make_book(root, name):
    book = root / name
    book.mkdir()
    (book / "00_index.md").write_text("| 파일 | 장 | 절 | 제목 | 페이지 | 소제목 | 키워드 | 설명 | 그림 |\n", encoding="utf-8")
    (book / "01-01_start.md").write_text(
        "---\nbook: " + name + "\nchapter: 1\nsection: 1\ntitle: 시작\npages: 1-2\n---\n본문\n",
        encoding="utf-8",
    )
    return book


def test_T3_load_includes_only_ready_books_by_default(monkeypatch, tmp_path):
    a = _make_book(tmp_path, "A")
    _make_book(tmp_path, "B").joinpath(".ready").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(search, "books_dir", lambda: str(tmp_path))

    sections, books = search.load(force=True)

    assert books == ["B"]
    assert [section["book"] for section in sections] == ["B"]


def test_T4_ready_change_reloads_without_restart(monkeypatch, tmp_path):
    a = _make_book(tmp_path, "A")
    _make_book(tmp_path, "B").joinpath(".ready").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(search, "books_dir", lambda: str(tmp_path))
    assert search.load(force=True)[1] == ["B"]

    (a / ".ready").write_text("{}", encoding="utf-8")

    assert search.load()[1] == ["A", "B"]
