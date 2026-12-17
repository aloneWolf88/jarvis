# -*- coding: utf-8 -*-
"""book 봇: 책 검색 → 관련 절 본문을 Qwen4(Magnitude)에 넣어 답변 + 출처(책/쪽) 표시"""
import logging
import re

from bots.book import search as bsearch
from bots.research.modules.summarizer import llm_answer

logger = logging.getLogger(__name__)

PROMPT = """아래 [발췌]는 투자 책에서 가져온 내용이다. 이 내용만 근거로 질문에 한국어로 답하라.

규칙:
- 발췌에 없는 내용은 추측하지 말고 "책에서 확인되지 않습니다"라고 답한다.
- 숫자·고유명사·인용은 발췌 그대로 쓴다.
- 핵심을 먼저 말하고, 필요하면 3~6줄로 정리한다. 마크다운 서식은 쓰지 않는다.
- 근거가 된 쪽은 문장 끝에 (책이름 p.쪽) 형태로 적는다. 쪽은 발췌의 [p.N] 표기를 따른다.

[발췌]
{context}

질문: {question}

답변:"""

HELP = (
    "📚 책 질문 사용법\n\n"
    "/book 안전마진이 뭐야?\n"
    "/book 단도투자에서 켈리 공식 설명해줘  (책 이름을 넣으면 그 책만 검색)\n"
    "책 심리 투자에서 손절은 어떻게 해?  (텔레그램 일반 메시지는 '책 '으로 시작)\n"
    "/book 목록  — 등록된 책 보기\n\n"
    "※ 답변은 책 본문 일부를 AI가 요약한 것이라 숫자·인용은 출처 쪽에서 확인하세요."
)


def _strip_prefix(text: str) -> str:
    return re.sub(r"^\s*(?:/book|책)\s*[:：]?\s*", "", text.strip(), count=1)


def list_books() -> str:
    sections, books = bsearch.load()
    lines = [f"📚 등록된 책 {len(books)}권"]
    for b in books:
        lines.append(f"  • {b} ({sum(1 for s in sections if s['book'] == b)}절)")
    return "\n".join(lines)


def ask(text: str) -> str:
    q = _strip_prefix(text)
    if not q or q in ("도움말", "help", "?", "--help"):
        return HELP
    if q in ("목록", "책 목록", "list"):
        return list_books()
    try:
        hits, terms, only = bsearch.search(q, top_k=4)
    except FileNotFoundError as e:
        return f"❌ {e}"
    if not hits:
        return "관련된 내용을 책에서 찾지 못했습니다. 질문에 핵심 단어를 넣어 다시 물어보세요."

    parts, src = [], []
    for score, s in hits:
        parts.append(f"《{s['book']}》 {s['title']} (p.{s['pages']})\n{bsearch.excerpt(s, terms)}")
        src.append(f"  • {s['book']} — {s['title']} (p.{s['pages']})")
    context = "\n\n=====\n\n".join(parts)
    logger.info(f"[book] '{q}' → {[(s['book'], s['file'], round(sc, 1)) for sc, s in hits]} / 입력 {len(context)}자")

    answer = llm_answer(PROMPT.format(context=context, question=q), temperature=0.3)
    sources = "📖 참고한 절\n" + "\n".join(src)
    if not answer:  # llm_answer는 실패 시 "" 반환
        return "❌ Qwen4 응답 없음 (Magnitude 실행 여부 확인). 관련 절은 아래와 같습니다.\n\n" + sources
    return f"{answer}\n\n{sources}"
