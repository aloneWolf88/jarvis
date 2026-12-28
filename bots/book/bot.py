# -*- coding: utf-8 -*-
"""book 봇: 책 검색 → 관련 절 본문을 Qwen4(Magnitude)에 넣어 답변 + 출처(책/쪽) 표시"""
import logging
import os  # 추가
import re

from bots.book import pageimg  # 추가: 원본 쪽 이미지
from bots.book import search as bsearch
from bots.book import vector as bvector  # 추가: pgvector 검색
from bots.research.modules import summarizer
from bots.research.modules.summarizer import llm_answer
from bots.vision import chart as vchart  # 추가: 이미지 인코딩 재사용

logger = logging.getLogger(__name__)

# 수정: 텔레그램 가독성 - 결론 + 번호 항목 + 쪽은 별도 줄
# 삭제: - 핵심을 먼저 말하고, 필요하면 3~6줄로 정리한다. 마크다운 서식은 쓰지 않는다.
# 삭제: - 근거가 된 쪽은 문장 끝에 (책이름 p.쪽) 형태로 적는다. 쪽은 발췌의 [p.N] 표기를 따른다.
# 삭제: - 항목은 최대 4개, 항목마다 설명은 짧은 문장 2개 이내(한 문장 60자 안팎)로 쓰고 항목 사이에 빈 줄을 넣는다.
# 추가: 설명을 이전처럼 길게
PROMPT = """아래 [발췌]는 투자 책에서 가져온 내용이다. 이 내용만 근거로 질문에 한국어로 답하라.

규칙:
- 발췌에 없는 내용은 추측하지 말고 "책에서 확인되지 않습니다"라고 답한다.
- 숫자·고유명사·인용은 발췌 그대로 쓴다.
- 마크다운 기호(**, #, - )는 쓰지 않는다. 아래 [형식]을 그대로 따른다.
- 항목은 최대 4개, 항목마다 설명은 4~6문장으로 자세히 쓴다. 주장, 그렇게 보는 이유, 책에 나온 사례·수치를 함께 풀어 쓴다. 항목 사이에 빈 줄을 넣는다.
- 쪽은 문장 속에 쓰지 말고 항목 끝의 별도 줄에 적는다. 쪽은 발췌의 [p.N] 표기를 따른다.
- 한국어로만 쓴다.

[형식]
💡 (질문에 대한 결론 한 문장)

1️⃣ (소제목, 15자 이내)
(자세한 설명 4~6문장)
↳ 책이름 p.쪽

2️⃣ (소제목)
(자세한 설명 4~6문장)
↳ 책이름 p.쪽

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
    "삼원금천비록 p.74~77  → 해당 쪽 원문 보기\n"  # 추가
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


# 추가: "책이름 p.74~77 (보여줘)" → LLM 없이 책 본문을 그대로 보여준다
# 삭제: _PAGE_Q_RE = re.compile(r"p\.?\s*(\d+)(?:\s*[~\-–]\s*(\d+))?", re.I)
_PAGE_P_RE = re.compile(
    r"p\.?\s*(?P<p_start>\d+)(?:\s*[~\-–]\s*(?P<p_end>\d+))?", re.I)
# 추가: 숫자 범위는 쪽·페이지 접미사가 있을 때만 원문 요청으로 인식합니다.
_PAGE_Q_RE = re.compile(
    r"(?P<range_start>\d+)\s*[~\-–]\s*(?P<range_end>\d+)\s*(?:쪽|페이지)"
    r"|(?P<single_start>\d+)\s*(?:쪽|페이지)", re.I)
_PAGE_MARK_RE = re.compile(r"^\[p\.(\d+)(?:~(\d+))?\]")
# 삭제: _PAGE_FILLER_RE = re.compile(r"원문|본문|내용|보여\s*줘|보여\s*주세요|보여|알려\s*줘|페이지|쪽|[《》:.,?!↳]")
# 추가: 쪽 번호 뒤의 나머지 문장에 질문 신호가 있으면 AI 답변으로 보냅니다.
_QUESTION_RE = re.compile(r"\?|왜|어떻게|무엇|뭐|뭔|차이|의미|설명|요약|정리|비교|분석|이유|어떤")
MAX_PAGES = 10


def page_text(q: str):
    """쪽 보기 요청이 아니면 None"""
    # 추가: p 표기를 우선 탐색해 질문 앞의 연도·횟수 범위가 쪽을 가리지 않게 합니다.
    m = _PAGE_P_RE.search(q)
    if not m:
        m = _PAGE_Q_RE.search(q)
    if not m:
        return None
    sections, books = bsearch.load()
    only = bsearch.detect_books(q, books)
    if len(only) != 1:
        return None
    book = only[0]
    rest = re.sub(r"\s+", "", q[:m.start()] + q[m.end():]).lower()
    # 추가: 공백 정규화한 전체 책 이름과 '_' 뒤쪽 이름을 제거합니다.
    for name in (book, book.split("_")[-1]):
        rest = rest.replace(re.sub(r"\s+", "", name).lower(), "")
    # 삭제: if _PAGE_FILLER_RE.sub("", rest):  # 다른 질문이 붙어 있으면 평소처럼 답변
    if _QUESTION_RE.search(rest):
        return None
    # 추가: p49, 49쪽, 49~50페이지 형식을 같은 범위로 해석합니다.
    groups = m.groupdict()
    if groups.get("p_start"):
        start, end = int(groups["p_start"]), int(groups["p_end"] or groups["p_start"])
    elif groups.get("range_start"):
        start, end = int(groups["range_start"]), int(groups["range_end"])
    else:
        start = end = int(groups["single_start"])
    if end < start:
        start, end = end, start
    note = ""
    if end - start >= MAX_PAGES:
        end = start + MAX_PAGES - 1
        note = f"\n(한 번에 {MAX_PAGES}쪽까지 보여줍니다)"

    label = f"p.{start}" if start == end else f"p.{start}~{end}"  # 추가
    parts, images = [], []
    for s in sections:
        if s["book"] != book:
            continue
        picked = []
        for block in re.split(r"\n(?=\[p\.)", s["body"]):
            block = block.strip()
            mk = _PAGE_MARK_RE.match(block)
            if not mk:
                continue
            a, b = int(mk.group(1)), int(mk.group(2) or mk.group(1))
            b = max(a, b)  # 추가: [p.78~75] 처럼 끝 쪽이 잘못 적힌 표시는 시작 쪽만 사용
            if a <= end and b >= start:
                picked.append(block)
        if not picked:
            continue
        text = "\n\n".join(picked)
        for im in s["images"]:
            if os.path.basename(im["path"]) in text:
                images.append({"path": im["path"], "caption": f"{book} · {im['caption']}"})
        parts.append(f"■ {s['title']}\n" + bsearch._IMG_RE.sub(r"(그림: \1)", text))
    if not parts:
        return f"《{book}》 {label} 본문이 없습니다."
    images = pageimg.render(book, start, end, sections) or images  # 추가: 원본 쪽 사진 우선
    out = f"📄 {book} {label} 원문{note}\n\n" + "\n\n".join(parts)
    return {"text": out, "images": images} if images else out


def ask(text: str):
    """str 또는 {"text":..., "images":[{"path","caption"}]} (그림이 있을 때) 반환"""
    q = _strip_prefix(text)
    if not q or q in ("도움말", "help", "?", "--help"):
        return HELP
    if q in ("목록", "책 목록", "list"):
        return list_books()
    page = page_text(q)  # 추가: 쪽 원문 보기
    if page is not None:
        return page
    try:
        # 삭제: hits, terms, only = bsearch.search(q, top_k=4)
        hits, terms, only = bsearch.search(q, top_k=8)  # 추가: 벡터 결과와 합치기 위해 후보 확대
    except FileNotFoundError as e:
        return f"❌ {e}"
    # 추가: 키워드 + pgvector 순위 결합 (벡터 검색 실패 시 키워드 결과만 남음)
    hits, found = bvector.merge(hits, bvector.search(q, only), bsearch.load()[0], top_k=4)
    if not hits:
        return "관련된 내용을 책에서 찾지 못했습니다. 질문에 핵심 단어를 넣어 다시 물어보세요."

    parts, src = [], []
    for score, s in hits:
        # 삭제: parts.append(f"《{s['book']}》 {s['title']} (p.{s['pages']})\n{bsearch.excerpt(s, terms)}")
        body = found.get((s["book"], s["file"])) or bsearch.excerpt(s, terms)  # 추가: 벡터가 찾은 조각 우선
        parts.append(f"《{s['book']}》 {s['title']} (p.{s['pages']})\n{body}")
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
