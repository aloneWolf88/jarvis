# -*- coding: utf-8 -*-
"""book 벡터 검색: 절 본문을 bge-m3 임베딩으로 pgvector 에 저장/검색.

색인:  .venv\\Scripts\\python.exe -m bots.book.vector          (바뀐 절만)
접속:  환경변수 BOOK_PG_DSN  (없으면 벡터 검색을 쓰지 않음)
"""
import hashlib
import argparse
import logging
import os
import re
import threading

from bots.book import search as bsearch

logger = logging.getLogger(__name__)

MODEL_NAME = "BAAI/bge-m3"  # 1024차원
CHUNK_CHARS = 1000
_model = None
_lock = threading.Lock()


def _get_model():
    """모델은 처음 쓸 때 한 번만 적재 (GPU는 Qwen4가 사용하므로 CPU)"""
    global _model
    with _lock:
        if _model is None:
            from sentence_transformers import SentenceTransformer
            _model = SentenceTransformer(MODEL_NAME, device="cpu")
            _model.max_seq_length = 1024
        return _model


def _embed(texts: list):
    return _get_model().encode(texts, batch_size=8, normalize_embeddings=True, show_progress_bar=False)


def _connect():
    import psycopg
    from pgvector.psycopg import register_vector
    conn = psycopg.connect(os.environ["BOOK_PG_DSN"], connect_timeout=5)
    register_vector(conn)
    return conn


def chunks(body: str) -> list:
    """쪽([p.N]) 단위로 모아 CHUNK_CHARS 안팎의 조각으로. 조각마다 [p.N] 표기 유지"""
    out, buf = [], ""
    for page in re.split(r"\n(?=\[p\.)", body):
        page = page.strip()
        if not page:
            continue
        if buf and len(buf) + len(page) > CHUNK_CHARS:
            out.append(buf)
            buf = ""
        mark = re.match(r"\[p\.[^\]]*\]", page)
        while len(page) > CHUNK_CHARS * 1.5:  # 긴 쪽은 나눔
            out.append(page[:CHUNK_CHARS])
            page = (mark.group(0) + " " if mark else "") + page[CHUNK_CHARS - 100:]
        buf = f"{buf}\n{page}" if buf else page
    if buf:
        out.append(buf)
    return out


def index(book: str = None):
    """바뀐 절만 다시 색인하고, 없어진 절은 삭제"""
    sections, books = bsearch.load(force=True, ready_only=book is None)
    if book is not None:
        sections = [s for s in sections if s["book"] == book]
    if not sections:  # 책 폴더를 못 읽은 상태에서 전체 삭제되는 것 방지
        logger.warning("색인할 절이 없습니다.")
        return
    with _connect() as conn:
        if book is None:
            rows = conn.execute("SELECT DISTINCT book, file, hash FROM book_chunk")
        else:
            rows = conn.execute("SELECT DISTINCT book, file, hash FROM book_chunk WHERE book=%s", (book,))
        # 추가: DB 응답을 받아 구성할 때도 지정 책만 남겨 타 책 삭제를 방지합니다.
        old = {(b, f): h for b, f, h in rows if book is None or b == book}
        conn.commit()
        done = 0
        for i, s in enumerate(sections, 1):
            head = f"{s['book']} / {s['chapter_title']} / {s['title']}"
            digest = hashlib.sha256((head + s["body"]).encode("utf-8")).hexdigest()
            key = (s["book"], s["file"])
            if old.pop(key, None) == digest:
                continue
            parts = chunks(s["body"])
            vecs = _embed([f"{head}\n{p}" for p in parts]) if parts else []
            with conn.transaction():
                conn.execute("DELETE FROM book_chunk WHERE book=%s AND file=%s", key)
                for n, (p, v) in enumerate(zip(parts, vecs)):
                    conn.execute(
                        "INSERT INTO book_chunk (book, file, chunk_no, content, hash, embedding) "
                        "VALUES (%s,%s,%s,%s,%s,%s)", (*key, n, p, digest, v))
            conn.commit()
            done += 1
            logger.info(f"[{i}/{len(sections)}] {head} ({len(parts)}조각)")
        for key in old:
            conn.execute("DELETE FROM book_chunk WHERE book=%s AND file=%s", key)
        if book is None:
            total = conn.execute("SELECT count(*) FROM book_chunk").fetchone()[0]
        else:
            total = conn.execute("SELECT count(*) FROM book_chunk WHERE book=%s", (book,)).fetchone()[0]
    logger.info(f"색인 완료: 갱신 {done}절, 삭제 {len(old)}절, 전체 {total}조각")
    print(f"BOOK_CHUNKS={total}")


def search(question: str, only: list = None, limit: int = 12) -> list:
    """[(book, file, content, distance)] 가까운 순. DB/모델 문제면 [] (키워드 검색만 사용)"""
    if not os.environ.get("BOOK_PG_DSN"):
        return []
    try:
        vec = _embed([question])[0]
        where = "WHERE book = ANY(%s) " if only else ""
        params = [vec] + ([list(only)] if only else []) + [vec, limit]
        with _connect() as conn:
            return conn.execute(
                f"SELECT book, file, content, embedding <=> %s FROM book_chunk {where}"
                "ORDER BY embedding <=> %s LIMIT %s", params).fetchall()
    except Exception as e:
        logger.warning(f"[book] 벡터 검색 실패, 키워드 검색만 사용: {e}")
        return []


def merge(keyword_hits: list, vector_rows: list, sections: list, top_k: int = 4):
    """순위 결합(RRF). (hits=[(점수, section)], {(book,file): 벡터가 찾은 본문 조각}) 반환"""
    by_key = {(s["book"], s["file"]): s for s in sections}
    score, found = {}, {}
    for rank, (_, s) in enumerate(keyword_hits):
        score[(s["book"], s["file"])] = 1 / (60 + rank)
    order = []
    for book, fn, content, _ in vector_rows:
        key = (book, fn)
        if key not in by_key:
            continue
        if key not in found:
            order.append(key)
        found.setdefault(key, [])
        if len(found[key]) < 3:
            found[key].append(content)
    for rank, key in enumerate(order):
        score[key] = score.get(key, 0) + 1 / (60 + rank)
    top = sorted(score, key=lambda k: -score[k])[:top_k]
    return [(score[k], by_key[k]) for k in top], {k: "\n".join(v) for k, v in found.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="책 절 벡터 색인")
    parser.add_argument("--book", help="지정한 책만 색인")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("httpx", "sentence_transformers"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    index(book=args.book)
