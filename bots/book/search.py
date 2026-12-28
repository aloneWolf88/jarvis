# -*- coding: utf-8 -*-
"""book 검색: book-index 변환 결과(절 단위 .md + 00_index.md)를 키워드로 검색.

- 벡터 검색 없음. 질문 단어를 제목/키워드/소제목/설명/본문과 대조해 점수화 (희귀 단어일수록 가중).
- 책 폴더는 읽기 전용으로만 사용한다.
"""
import logging
import math
import os
import re

import yaml

logger = logging.getLogger(__name__)

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_BOOKS_DIR = r"E:\workspace\book-index\books"

_SECTION_RE = re.compile(r"^\d{2}-\d{2}_.*\.md$")
_TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9]+")
_PAGE_SPLIT_RE = re.compile(r"\n(?=\[p\.)")
_IMG_RE = re.compile(r"!\[([^\]]*)\]\((images/[^)]+)\)")  # 추가: 본문의 그림 표기 ![캡션](images/파일.png)

# 질문에서 검색에 쓰지 않을 말 / 조사
_STOP = {"뭐", "무엇", "어떻게", "알려줘", "알려", "설명", "설명해", "대해", "대한", "관련", "내용", "책", "에서",
         "이란", "무슨", "어떤", "있어", "있나", "하는", "해줘", "말해", "뭐야", "인가", "인지", "하면", "정리", "요약"}
_SUFFIXES = ("에서는", "에서", "으로", "에게", "이란", "이라", "라는", "란", "은", "는", "이", "가", "을", "를",
             "의", "에", "로", "와", "과", "도", "만", "이야", "야", "요", "해줘", "해", "인가", "일까")

_cache = {}


def books_dir() -> str:
    try:
        with open(os.path.join(_ROOT, "config.yaml"), encoding="utf-8") as f:
            return ((yaml.safe_load(f) or {}).get("book") or {}).get("dir") or DEFAULT_BOOKS_DIR
    except Exception:
        return DEFAULT_BOOKS_DIR


def _ns(s: str) -> str:
    """공백 제거 + 소문자 (띄어쓰기 차이 흡수)"""
    return re.sub(r"\s+", "", s or "").lower()


def _read(path: str) -> str:
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        return f.read()


def _parse_index(path: str) -> dict:
    """00_index.md 표 → {파일명: {subheads, desc}}"""
    out = {}
    if not os.path.exists(path):
        return out
    cols = None
    for line in _read(path).splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cols is None:
            if "파일" in cells:
                cols = cells
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        row = dict(zip(cols, cells))
        if row.get("파일"):
            out[row["파일"]] = {"subheads": row.get("소제목", ""), "desc": row.get("설명", "")}
    return out


def _split_front(text: str):
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end > 0:
            try:
                meta = yaml.safe_load(text[3:end]) or {}
            except Exception:
                meta = {}
            return meta, text[end + 4:].lstrip("\n")
    return {}, text


def _signature(root: str, ready_only: bool = True):
    sig = []
    for b in sorted(os.listdir(root)):
        p = os.path.join(root, b)
        ready = os.path.isfile(os.path.join(p, ".ready"))
        if os.path.isdir(p) and os.path.exists(os.path.join(p, "00_index.md")) and (ready or not ready_only):
            sig.append((b, len(os.listdir(p)), int(os.path.getmtime(os.path.join(p, "00_index.md"))), ready))
    return tuple(sig)


def load(force: bool = False, ready_only: bool = True):
    """모든 책의 절 목록을 메모리에 적재 (폴더가 바뀌면 자동 재적재)."""
    root = books_dir()
    if not os.path.isdir(root):
        raise FileNotFoundError(f"책 폴더 없음: {root}")
    sig = _signature(root, ready_only=ready_only)
    cache = _cache.setdefault(ready_only, {"sig": None, "sections": [], "books": []})
    if not force and cache["sig"] == sig:
        return cache["sections"], cache["books"]

    sections, books = [], []
    for book, *_rest in sig:
        bdir = os.path.join(root, book)
        idx = _parse_index(os.path.join(bdir, "00_index.md"))
        books.append(book)
        for fn in sorted(os.listdir(bdir)):
            if not _SECTION_RE.match(fn):
                continue
            try:
                meta, body = _split_front(_read(os.path.join(bdir, fn)))
            except Exception as e:
                logger.warning(f"절 읽기 실패: {book}/{fn} - {e}")
                continue
            ix = idx.get(fn, {})
            # 추가: 절에 연결된 그림 (frontmatter images + 본문 캡션)
            caps = {m.group(2): m.group(1).strip() for m in _IMG_RE.finditer(body)}
            imgs = []
            for rel in (meta.get("images") or []):
                ap = os.path.join(bdir, str(rel).replace("/", os.sep))
                if os.path.isfile(ap):
                    imgs.append({"path": ap, "caption": caps.get(str(rel), os.path.basename(ap))})
            kws = meta.get("keywords") or []
            sections.append({
                "book": book, "file": fn, "path": os.path.join(bdir, fn),
                "title": str(meta.get("title") or fn),
                "chapter_title": str(meta.get("chapter_title") or ""),
                "pages": str(meta.get("pages") or ""),
                "keywords": " ".join(map(str, kws)) if isinstance(kws, list) else str(kws),
                "subheads": ix.get("subheads", ""), "desc": ix.get("desc", ""),
                "images": imgs,
                "body": body, "ns_body": _ns(body),
            })
    cache.update(sig=sig, sections=sections, books=books)
    logger.info(f"책 적재: {len(books)}권 {len(sections)}절")
    return sections, books


def query_terms(question: str):
    """질문 → [(단어, 가중치)]. 3글자 이상 단어는 2글자 조각도 약하게 추가."""
    terms = {}
    for tok in _TOKEN_RE.findall(question):
        base = tok
        for suf in _SUFFIXES:
            if len(base) - len(suf) >= 2 and base.endswith(suf):
                base = base[: -len(suf)]
                break
        base = base.lower()
        if len(base) < 2 or base in _STOP or tok in _STOP:
            continue
        terms[base] = max(terms.get(base, 0), 1.0)
        if len(base) >= 3:
            for i in range(len(base) - 1):
                terms.setdefault(base[i:i + 2], 0.35)
    return list(terms.items())


def detect_books(question: str, books: list):
    """질문에 책 이름(공백 무시, 앞부분 3자 이상)이 있으면 그 책만."""
    q = _ns(question)
    # 추가: 책 이름 뒤쪽의 연속 단어 묶음도 후보로 만듭니다.
    suffix_candidates = {}
    suffix_owners = {}
    legacy_candidates = {}
    for book in books:
        legacy_candidates[book] = {_ns(book), _ns(book.split("_")[-1])}
        words = [word for part in book.split("_") for word in part.split() if word]
        suffixes = {_ns("".join(words[start:])) for start in range(1, len(words))}
        suffixes = {name for name in suffixes if len(name) >= 5}
        suffix_candidates[book] = suffixes
        for name in suffixes:
            suffix_owners.setdefault(name, set()).add(book)

    # 추가: 2권 이상에 겹치는 뒤쪽 묶음은 이름 후보에서 제외합니다.
    ambiguous_suffixes = {name for name, owners in suffix_owners.items() if len(owners) > 1}
    hit = []
    for book in books:
        names = legacy_candidates[book] | {
            name for name in suffix_candidates[book] if name not in ambiguous_suffixes
        }
        names.difference_update(ambiguous_suffixes)
        if any(len(n) >= 3 and n in q for n in names):
            hit.append(book)
    return hit


def search(question: str, top_k: int = 4):
    sections, books = load()
    only = detect_books(question, books)
    pool = [s for s in sections if not only or s["book"] in only]
    terms = query_terms(question)
    if not terms or not pool:
        return [], terms, only

    n = len(pool)
    df = {t: sum(1 for s in pool if t in s["ns_body"]) for t, _ in terms}
    scored = []
    for s in pool:
        score = 0.0
        title, kw, sub, desc = _ns(s["title"] + s["chapter_title"]), _ns(s["keywords"]), _ns(s["subheads"]), _ns(s["desc"])
        for t, w in terms:
            if not df[t]:
                continue
            idf = math.log(1 + n / df[t])
            cnt = s["ns_body"].count(t)
            if cnt:
                score += w * idf * (1 + math.log(min(cnt, 20)))
            if t in title:
                score += w * idf * 3
            if t in kw or t in sub:
                score += w * idf * 2
            if t in desc:
                score += w * idf * 1.5
        if score > 0:
            scored.append((score, s))
    scored.sort(key=lambda x: -x[0])
    top = scored[:top_k]

    # 드문 단어(질문 단어 중 3개 절 이하에만 등장)가 든 절은 점수가 낮아도 포함 (흔한 단어에 밀리는 것 방지)
    extras = 0
    for t, w in terms:
        if w < 1.0 or not (0 < df[t] <= 3) or extras >= 2:
            continue
        if any(t in s["ns_body"] for _, s in top):
            continue
        cand = max((x for x in scored if t in x[1]["ns_body"]), key=lambda x: x[1]["ns_body"].count(t), default=None)
        if cand:
            top = top[:top_k - 1] + [cand]
            extras += 1
    return top, terms, only


def excerpt(section: dict, terms, budget: int = 4500) -> str:
    """절 본문에서 질문 단어가 많은 쪽(페이지) 덩어리를 골라 budget 글자 안으로 반환 (원래 순서 유지)."""
    chunks = _PAGE_SPLIT_RE.split(section["body"])
    if sum(len(c) for c in chunks) <= budget:
        return "\n".join(chunks)
    scored = []
    for i, c in enumerate(chunks):
        nc = _ns(c)
        scored.append((sum(w * min(nc.count(t), 5) for t, w in terms), i))
    chosen, used = set(), 0
    for sc, i in sorted(scored, key=lambda x: -x[0]):
        if used + len(chunks[i]) > budget and chosen:
            continue
        chosen.add(i)
        used += len(chunks[i])
        if used >= budget:
            break
    return "\n".join(chunks[i] for i in sorted(chosen))[: budget + 800]
