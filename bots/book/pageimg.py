# -*- coding: utf-8 -*-
"""book 원본 쪽 이미지: 인쇄 쪽 번호 → PDF 쪽 → JPG (data/book_pages/ 에 보관). PDF는 읽기만 한다."""
import glob
import json
import logging
import os
import statistics

from bots.book import search as bsearch

logger = logging.getLogger(__name__)

CACHE_DIR = os.path.join(bsearch._ROOT, "data", "book_pages")
DPI = 110


def _page_map(book: str, sections: list) -> list:
    """[(인쇄 쪽, PDF 쪽)] - 추출 캐시 우선, 없으면 절 frontmatter 의 시작 쪽"""
    cache = os.path.join(os.path.dirname(bsearch.books_dir()), "data", "cache", book)
    for name in ("pages_fixed.json", "pages.json"):
        path = os.path.join(cache, name)
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8-sig") as f:
            pages = json.load(f).get("pages") or []
        out = [(int(p["print_page"]), int(p["pdf_page"])) for p in pages if str(p.get("print_page") or "").isdigit()]
        if out:
            return out
    out = []
    for s in sections:
        if s["book"] != book:
            continue
        meta, _ = bsearch._split_front(bsearch._read(s["path"]))
        a, b = str(meta.get("pages") or "").split("-")[0], str(meta.get("pdf_pages") or "").split("-")[0]
        if a.isdigit() and b.isdigit():
            out.append((int(a), int(b)))
    return out


def _to_pdf_page(page: int, mapping: list) -> int:
    """주변 ±5쪽의 (PDF 쪽 - 인쇄 쪽) 중앙값 사용 (잘못 읽은 쪽 번호에 덜 민감)"""
    near = [pdf - pr for pr, pdf in mapping if abs(pr - page) <= 5]
    if not near:
        pr, pdf = min(mapping, key=lambda x: abs(x[0] - page))
        near = [pdf - pr]
    return page + round(statistics.median_low(near))


def render(book: str, start: int, end: int, sections: list) -> list:
    """[{"path","caption"}] - 실패하면 [] (텍스트만 보냄)"""
    try:
        pdfs = sorted(glob.glob(os.path.join(glob.escape(os.path.join(bsearch.books_dir(), book, "source")), "*.pdf")))
        mapping = _page_map(book, sections)
        if not pdfs or not mapping:
            return []
        import fitz
        fitz.TOOLS.mupdf_display_errors(False)  # 스캔 PDF의 숨은 OCR 글꼴 경고 억제
        out_dir = os.path.join(CACHE_DIR, book)
        os.makedirs(out_dir, exist_ok=True)
        out = []
        with fitz.open(pdfs[0]) as doc:
            for page in range(start, end + 1):
                no = _to_pdf_page(page, mapping)
                if not 1 <= no <= doc.page_count:
                    continue
                path = os.path.join(out_dir, f"pdf{no:04d}.jpg")
                if not os.path.isfile(path):
                    doc[no - 1].get_pixmap(dpi=DPI).save(path)
                out.append({"path": path, "caption": f"{book} p.{page} (원본 쪽)"})
        return out
    except Exception as e:
        logger.warning(f"[book] 원본 쪽 이미지 생성 실패: {book} p.{start}~{end} - {e}")
        return []
