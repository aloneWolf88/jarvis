# -*- coding: utf-8 -*-
"""book 봇: 책 검색 → 관련 절 본문을 Qwen4(Magnitude)에 넣어 답변 + 출처(책/쪽) 표시"""
import logging
import re

from bots.book import search as bsearch
from bots.research.modules import summarizer
from bots.research.modules.summarizer import llm_answer
from bots.vision import chart as vchart  # 추가: 이미지 인코딩 재사용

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

{figure_note}
답변:"""

# 추가: 그림이 첨부될 때 지시문
FIGURE_NOTE = """[첨부 그림] 질문과 관련된 책의 그림·표가 함께 첨부되어 있다. 순서대로:
{items}
관련 있는 그림은 답변에서 "(그림1 참고)"처럼 언급하며 그림의 내용을 설명하라. 그림에서 읽을 수 없는 값은 추측하지 말고, 관련 없는 그림은 언급하지 않는다.
"""
MAX_IMAGES = 3  # 추가: 한 번에 첨부할 그림 수 (속도/GPU 메모리)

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


# 추가: 접두어("책 ") 없는 일반 메시지를 책 질문으로 볼 기준 점수 (일반 대화 최고 20.8 / 책 질문 다수 22 이상으로 측정)
AUTO_SCORE = 22.0


# 추가: 점수가 이 값 미만이면 LLM 판단 없이 일반 대화 (잡담 최고 점수보다 충분히 낮게)
CLS_MIN_SCORE = 8.0

CLS_PROMPT = """사용자 질문이 '투자 서적에 나올 법한 지식 질문'인지 판단하라.
책은 주식투자 이론·전략·매매 원칙·차트 패턴·공식·시장 사이클·투자 심리·재테크·고전 문헌 등을 다룬다.

참고(검색된 책 절 제목, 질문과 안 맞을 수도 있음):
{titles}

질문: {question}

판단 기준:
- YES: 투자 개념·용어·이론·공식·패턴·매매 방법·원칙·심리·역사를 묻는 질문 (생소한 용어나 표기가 달라도 투자 관련이면 YES)
- NO: 실시간 시세·특정 종목의 현재 주가/뉴스/실적·리포트 조회, 잡담, 날씨, 음식, 코딩, 투자와 무관한 질문
- YES 또는 NO 한 단어로만 답하라."""


def _llm_is_book(text: str, hits: list) -> bool:
    """추가: Qwen4에 책 질문 여부 분류 요청 (reasoning none, 짧은 타임아웃). 실패 시 점수 기준으로 대체"""
    try:
        titles = "\n".join(f"- {s['book']} / {s['title']}" for _, s in hits[:3])
        client = summarizer._get_client().with_options(timeout=20, max_retries=0)
        resp = client.chat.completions.create(
            model=summarizer.MODEL, temperature=0, max_tokens=8,
            messages=[{"role": "user", "content": CLS_PROMPT.format(titles=titles, question=text)}],
            extra_body={"reasoning_effort": "none"})
        ans = (resp.choices[0].message.content or "").strip().upper()
        logger.info(f"[book] 분류 '{text}' → {ans!r}")
        return ans.startswith("YES") or ans.startswith("예")
    except Exception as e:
        logger.warning(f"[book] 분류 실패, 점수 기준으로 대체: {e}")
        return bool(hits) and hits[0][0] >= AUTO_SCORE


def is_book_question(text: str) -> bool:
    """수정: 책 이름이 있으면 True / 검색 점수가 매우 낮으면 False / 그 외는 LLM이 판단 (실패 시 False)"""
    try:
        sections, books = bsearch.load()
        if bsearch.detect_books(text, books):
            return True
        hits, _, _ = bsearch.search(text, top_k=3)
        if not hits or hits[0][0] < CLS_MIN_SCORE:
            return False
        # 삭제: return bool(hits) and hits[0][0] >= AUTO_SCORE
        return _llm_is_book(text, hits)
    except Exception as e:
        logger.warning(f"[book] 자동 판단 실패: {e}")
        return False


def list_books() -> str:
    sections, books = bsearch.load()
    lines = [f"📚 등록된 책 {len(books)}권"]
    for b in books:
        lines.append(f"  • {b} ({sum(1 for s in sections if s['book'] == b)}절)")
    return "\n".join(lines)


def _answer_with_images(prompt: str, images: list) -> str:
    """추가: 그림을 함께 넣어 Qwen4(비전) 호출. 실패 시 "" 반환 (호출부에서 그림 없이 재시도)"""
    try:
        content = [{"type": "text", "text": prompt}]
        for im in images:
            with open(im["path"], "rb") as f:
                content.append({"type": "image_url",
                                "image_url": {"url": "data:image/png;base64," + vchart.encode_image(f.read())}})
        kwargs = {"extra_body": {"reasoning_effort": summarizer.REASONING_EFFORT}} if summarizer.REASONING_EFFORT else {}
        resp = summarizer._get_client().chat.completions.create(
            model=summarizer.MODEL, temperature=0.3, messages=[{"role": "user", "content": content}], **kwargs)
        return (resp.choices[0].message.content or "").strip()
    except Exception as e:
        logger.warning(f"[book] 그림 포함 답변 실패, 그림 없이 재시도: {e}")
        return ""


def ask(text: str):
    """str 또는 {"text":..., "images":[{"path","caption"}]} (그림이 있을 때) 반환"""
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

    # 추가: 상위 2개 절에 연결된 그림 (최대 MAX_IMAGES장)
    images = []
    for _, s in hits[:2]:
        for im in s["images"]:
            if len(images) < MAX_IMAGES:
                images.append({"path": im["path"], "caption": f"{s['book']} · {im['caption']}"})
    logger.info(f"[book] '{q}' → {[(s['book'], s['file'], round(sc, 1)) for sc, s in hits]} / 입력 {len(context)}자")

    # 삭제: answer = llm_answer(PROMPT.format(context=context, question=q), temperature=0.3)
    answer = ""
    # 삭제(주석): 그림을 모델에 넣는 호출은 느려 제거 → 본문은 텍스트만, 그림은 텔레그램 ◀ ▶ 버튼으로 제공
    # if images:
    #     items = "\n".join(f"[그림{i}] {im['caption']}" for i, im in enumerate(images, 1))
    #     answer = _answer_with_images(
    #         PROMPT.format(context=context, question=q, figure_note=FIGURE_NOTE.format(items=items)), images)
    if not answer:
        answer = llm_answer(PROMPT.format(context=context, question=q, figure_note=""), temperature=0.3)
    sources = "📖 참고한 절\n" + "\n".join(src)
    if not answer:  # llm_answer는 실패 시 "" 반환
        return "❌ Qwen4 응답 없음 (Magnitude 실행 여부 확인). 관련 절은 아래와 같습니다.\n\n" + sources
    out = f"{answer}\n\n{sources}"
    return {"text": out, "images": images} if images else out  # 수정: 그림이 있으면 dict
