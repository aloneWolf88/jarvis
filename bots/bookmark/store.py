# -*- coding: utf-8 -*-
"""북마크 저장소: 별도 SQLite(data/bookmarks.db). research.db 와 분리해 크롤러와 충돌하지 않게 한다."""
import hashlib
import json
import logging
import os
import sqlite3

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB_PATH = os.path.join(BASE_DIR, "data", "bookmarks.db")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bookmarks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL,          -- 'book' | 'research'
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    images TEXT NOT NULL DEFAULT '[]',   -- JSON: [{"path","caption"}] (경로만 저장)
    digest TEXT NOT NULL,        -- 같은 내용 중복 저장 방지
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE(user_id, digest)
)
"""


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute(_SCHEMA)
    return con


def add(user_id, kind: str, title: str, body: str, images=None):
    """저장. (id, 새로 저장됨 여부) 반환. 같은 내용이면 기존 id, False"""
    digest = hashlib.sha1((kind + "\n" + body).encode("utf-8")).hexdigest()
    with _conn() as con:
        row = con.execute("SELECT id FROM bookmarks WHERE user_id=? AND digest=?", (str(user_id), digest)).fetchone()
        if row:
            return row["id"], False
        cur = con.execute(
            "INSERT INTO bookmarks(user_id,kind,title,body,images,digest) VALUES(?,?,?,?,?,?)",
            (str(user_id), kind, title.strip()[:200], body, json.dumps(images or [], ensure_ascii=False), digest))
        return cur.lastrowid, True


def list_(user_id, offset: int = 0, limit: int = 8):
    """(rows, total) — 최신순"""
    with _conn() as con:
        total = con.execute("SELECT COUNT(*) FROM bookmarks WHERE user_id=?", (str(user_id),)).fetchone()[0]
        rows = con.execute(
            "SELECT id,kind,title,created_at FROM bookmarks WHERE user_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
            (str(user_id), limit, offset)).fetchall()
    return rows, total


def search(user_id, keyword: str, limit: int = 10):
    like = f"%{keyword.strip()}%"
    with _conn() as con:
        return con.execute(
            "SELECT id,kind,title,created_at FROM bookmarks WHERE user_id=? AND (title LIKE ? OR body LIKE ?) "
            "ORDER BY id DESC LIMIT ?", (str(user_id), like, like, limit)).fetchall()


def get(user_id, bid: int):
    with _conn() as con:
        row = con.execute("SELECT * FROM bookmarks WHERE user_id=? AND id=?", (str(user_id), bid)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["images"] = json.loads(d["images"] or "[]")
    return d


def delete(user_id, bid: int) -> bool:
    with _conn() as con:
        return con.execute("DELETE FROM bookmarks WHERE user_id=? AND id=?", (str(user_id), bid)).rowcount > 0
