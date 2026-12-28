from types import SimpleNamespace

from bots.book import vector


class FakeConnection:
    def __init__(self):
        self.commands = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def commit(self):
        pass

    def transaction(self):
        return self

    def execute(self, sql, params=None):
        self.commands.append((sql, params))
        if "SELECT DISTINCT" in sql:
            return [("A", "01-01_a.md", "old-a"), ("B", "01-01_b.md", "old-b")]
        if "count(*)" in sql:
            return SimpleNamespace(fetchone=lambda: (1,))
        return []


def test_T1_book_argument_limits_index_and_delete(monkeypatch, capsys):
    conn = FakeConnection()
    selected = {"ready_only": None}
    sections = [
        {"book": "A", "file": "01-01_a.md", "chapter_title": "", "title": "A", "body": "본문"},
        {"book": "B", "file": "01-01_b.md", "chapter_title": "", "title": "B", "body": "본문"},
    ]
    monkeypatch.setattr(vector.bsearch, "load", lambda **kwargs: (selected.update(kwargs) or (sections, ["A", "B"])))
    monkeypatch.setattr(vector, "_connect", lambda: conn)
    monkeypatch.setattr(vector, "_embed", lambda texts: [[0.1] for _ in texts])

    vector.index(book="A")

    assert selected["ready_only"] is False
    assert any("SELECT DISTINCT" in sql and "WHERE book=%s" in sql and params == ("A",)
               for sql, params in conn.commands)
    assert all("DELETE FROM book_chunk" not in sql or params[0] == "A"
               for sql, params in conn.commands)
    assert capsys.readouterr().out.strip() == "BOOK_CHUNKS=1"


def test_T2_named_book_loads_without_ready_filter(monkeypatch):
    selected = {}
    monkeypatch.setattr(vector.bsearch, "load", lambda **kwargs: (selected.update(kwargs) or ([], [])))
    vector.index(book="A")
    assert selected == {"force": True, "ready_only": False}
