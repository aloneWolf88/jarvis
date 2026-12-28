# -*- coding: utf-8 -*-
"""리포트 요약 벡터 검색: research.db(SQLite, 원본) 요약을 pgvector 에 색인. SQLite 는 읽기만 한다.

색인:  .venv\\Scripts\\python.exe -m bots.research.modules.vector   (새 건/바뀐 건만)
접속:  환경변수 BOOK_PG_DSN  (없으면 벡터 검색을 쓰지 않음)
"""
import hashlib
import logging
import os
import re
import sqlite3
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
if _ROOT not in sys.path:  # main.py(subprocess) 에서도 bots.* 를 import 할 수 있게
    sys.path.append(_ROOT)

logger = logging.getLogger(__name__)

SQLITE_PATH = os.path.join(os.path.dirname(_HERE), "research.db")
DAYS = 90            # 의미 검색 대상 기간(발행일 기준)
MAX_DISTANCE = 0.55  # 이보다 먼 결과는 관련 없는 것으로 본다

DDL = """CREATE TABLE IF NOT EXISTS report_chunk (
  report_id bigint PRIMARY KEY,
  content   text NOT NULL,
  hash      text NOT NULL,
  embedding vector(1024) NOT NULL
)"""

# 조건·집계 질문은 기존 SQL 경로가 정확하다
_SQL_WORDS = ("몇", "건수", "개수", "통계", "목표가", "투자의견", "상향", "하향", "신규",
              "오늘", "어제", "증권사", "목록", "BUY", "HOLD", "SELL", "매수", "매도")


def _rows(sql: str, params=()):
    con = sqlite3.connect(f"file:{SQLITE_PATH}?mode=ro", uri=True, timeout=30)
    try:
        con.row_factory = sqlite3.Row
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def index() -> int:
    """새 리포트/바뀐 요약만 임베딩. 갱신 건수 반환"""
    if not os.environ.get("BOOK_PG_DSN"):
        logger.warning("[report-vector] BOOK_PG_DSN 없음 - 색인 생략")
        return 0
    from bots.book import vector as bv
    rows = _rows("SELECT id, title, ticker_name, summary, keywords FROM research_report "
                 "WHERE COALESCE(summary,'') <> ''")
    with bv._connect() as conn:
        conn.execute(DDL)
        old = dict(conn.execute("SELECT report_id, hash FROM report_chunk").fetchall())
        conn.commit()
        todo = []
        for r in rows:
            text = "\n".join(str(r[k]) for k in ("title", "ticker_name", "summary", "keywords") if r[k])
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if old.pop(r["id"], None) != digest:
                todo.append((r["id"], text, digest))
        for i in range(0, len(todo), 64):
            part = todo[i:i + 64]
            vecs = bv._embed([t for _, t, _ in part])
            with conn.transaction():
                for (rid, text, digest), v in zip(part, vecs):
                    conn.execute(
                        "INSERT INTO report_chunk (report_id, content, hash, embedding) VALUES (%s,%s,%s,%s) "
                        "ON CONFLICT (report_id) DO UPDATE SET content=EXCLUDED.content, "
                        "hash=EXCLUDED.hash, embedding=EXCLUDED.embedding", (rid, text, digest, v))
            conn.commit()
            logger.info(f"[report-vector] {i + len(part)}/{len(todo)}")
        if old and rows:  # SQLite 에서 없어진 건 삭제
            conn.execute("DELETE FROM report_chunk WHERE report_id = ANY(%s)", (list(old),))
    logger.info(f"[report-vector] 색인 완료: 갱신 {len(todo)}건, 삭제 {len(old)}건")
    return len(todo)


def search(question: str, limit: int = 5, days: int = DAYS) -> list:
    """[(거리, row)] 가까운 순. 문제가 있으면 []"""
    if not os.environ.get("BOOK_PG_DSN"):
        return []
    try:
        from bots.book import vector as bv
        recent = {r["id"]: r for r in _rows(
            "SELECT * FROM research_report WHERE published_date >= DATE('now','localtime', ?)",
            (f"-{days} days",))}
        if not recent:
            return []
        vec = bv._embed([question])[0]
        with bv._connect() as conn:
            found = conn.execute(
                "SELECT report_id, embedding <=> %s FROM report_chunk WHERE report_id = ANY(%s) "
                "ORDER BY embedding <=> %s LIMIT %s", (vec, list(recent), vec, limit * 3)).fetchall()
        out, seen = [], set()
        for rid, dist in found:
            r = recent[rid]
            key = (r["title"], r["security_firm"])
            if dist <= MAX_DISTANCE and key not in seen:
                seen.add(key)
                out.append((dist, r))
        return out[:limit]
    except Exception as e:
        logger.warning(f"[report-vector] 검색 실패, 기존 방식 사용: {e}")
        return []


def answer(question: str):
    """의미 검색으로 답할 질문이면 목록 문자열, 아니면 None (기존 경로 사용)"""
    q = re.sub(r"(리포트|조회|알려\s*줘|찾아\s*줘|보여\s*줘|있어|있나|\?)", " ", question or "").strip()
    if len(q) < 2 or any(w.lower() in q.lower() for w in _SQL_WORDS):
        return None
    try:
        names = {r[0] for r in _rows("SELECT DISTINCT ticker_name FROM research_report "
                                     "WHERE COALESCE(ticker_name,'') <> ''")}
    except Exception as e:
        logger.warning(f"[report-vector] 종목 확인 실패: {e}")
        return None
    squeezed = q.replace(" ", "").lower()
    if any(len(n) >= 2 and n.replace(" ", "").lower() in squeezed for n in names):
        return None  # 종목이 들어간 질문은 종목 조회
    hits = search(q)
    if not hits:
        return None
    lines = [f"🔎 '{q}' 관련 리포트 {len(hits)}건 (최근 {DAYS}일, 의미 검색)"]
    for i, (_, r) in enumerate(hits, 1):
        who = " · ".join(x for x in (r["ticker_name"], r["security_firm"], r["published_date"]) if x)
        lines.append(f"\n{i}. {r['title']}\n   {who}\n   📝 {(r['summary'] or '').strip()}")
    return "\n".join(lines)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("httpx", "sentence_transformers"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    index()
