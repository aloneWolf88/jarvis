# -*- coding: utf-8 -*-
"""차트/이미지 분석: Qwen4(Magnitude) 이미지 입력 사용 (OpenAI 호환 API)"""
import base64
import io
import logging

from PIL import Image

from bots.research.modules import summarizer

logger = logging.getLogger(__name__)

MAX_SIDE = 1568  # 긴 변 기준 축소 (토큰/속도 절약, 글자 판독에는 충분)

CHART_PROMPT = """이 주식 차트 이미지를 보고 한국어로 분석하라.
규칙:
- 이미지에 보이는 것만 근거로 한다. 읽을 수 없는 값·날짜는 추측하지 말고 '알 수 없음'이라고 쓴다.
- 보이지 않는 구간(예: 차트에 없는 기간의 거래량)을 지어내지 않는다.
- 종목명·티커는 이미지에 적힌 글자를 그대로 옮긴다.
- 마크다운 서식은 쓰지 않는다.

정리할 항목:
1) 종목/기간  2) 대략의 시작가·최고가(시점)·마지막 가격
3) 이동평균선·보조지표가 보이면 교차나 위치  4) 거래량이 크게 늘어난 구간
5) 현재 추세 한 줄 요약  6) 눈여겨볼 점 (지지/저항 가격대 등)"""

NOTE = "※ AI가 이미지에서 읽은 값입니다. 가격·날짜는 차트에서 직접 확인하세요. 투자 판단과 책임은 본인에게 있습니다."


def _prepare(data: bytes) -> str:
    img = Image.open(io.BytesIO(data))
    img.load()
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    if max(img.size) > MAX_SIDE:
        img.thumbnail((MAX_SIDE, MAX_SIDE))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def encode_image(data: bytes) -> str:
    """추가: 다른 모듈(book)에서 재사용하는 base64 인코딩 (축소 포함)"""
    return _prepare(data)


def analyze(data: bytes, question: str = "") -> str:
    """이미지 바이트 + (선택) 사용자 질문 → 분석 문자열. 실패 시 사유 문자열 반환."""
    try:
        b64 = _prepare(data)
    except Exception as e:
        return f"❌ 이미지를 열 수 없습니다: {e}"

    q = (question or "").strip()
    text = CHART_PROMPT if not q else f"{CHART_PROMPT}\n\n사용자 질문: {q}\n위 항목 대신 이 질문에 맞춰 답하되, 규칙은 그대로 지켜라."
    try:
        kwargs = {}
        if summarizer.REASONING_EFFORT:
            kwargs["extra_body"] = {"reasoning_effort": summarizer.REASONING_EFFORT}
        resp = summarizer._get_client().chat.completions.create(
            model=summarizer.MODEL,
            temperature=0.2,
            messages=[{"role": "user", "content": [
                {"type": "text", "text": text},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}},
            ]}],
            **kwargs,
        )
        answer = (resp.choices[0].message.content or "").strip()
    except Exception as e:
        logger.error(f"차트 분석 오류: {e}")
        return "❌ Qwen4 응답 없음 (Magnitude 실행 여부와 GPU 메모리를 확인하세요)"
    if not answer:
        return "❌ 분석 결과가 비어 있습니다. 다시 시도해 주세요."
    return f"{answer}\n\n{NOTE}"
