"""
LLM 요약 모듈 - Magnitude (Qwen4 35B-A3B) 호출, OpenAI 호환 API
"""

import json
import logging
import os
import re  # 추가

import yaml
from openai import OpenAI

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(BASE_DIR, "config.yaml"), encoding="utf-8") as f:
    config = yaml.safe_load(f)

# 수정: 클라이언트 초기화를 함수 내부로 이동
MODEL = config["ollama"]["model"]
REASONING_EFFORT = config["ollama"].get("reasoning_effort")  # 추가: Qwen4 추론 강도 (없으면 서버 기본값)

def _get_client():
    """지연 초기화"""
    return OpenAI(
        base_url=config["ollama"]["api_base"],
        api_key="ollama",
    )
PDF_MAX_PAGES = config["crawl"]["pdf_max_pages"]
PDF_MAX_CHARS = config["crawl"]["pdf_max_chars"]


# 추가: LLM 서버 헬스체크 (배치 시작 전 Ollama 가동 여부 확인용)
def check_llm_health(timeout: int = 5) -> bool:
    """Ollama 서버에 경량 요청 1회. 응답 시 True, 연결 실패/타임아웃 시 False."""
    import httpx  # 추가: 지연 임포트
    api_base = config["ollama"]["api_base"]
    url = api_base.rstrip("/") + "/models"  # OpenAI 호환 경량 엔드포인트
    try:
        resp = httpx.get(url, timeout=timeout)
        resp.raise_for_status()
        return True
    except Exception:
        logger.error(f"LLM 서버 연결 불가: {api_base}")
        return False


def llm_answer(prompt, temperature=0.7):
    try:
        # 수정: 함수 호출 시점에 클라이언트 생성
        client = _get_client()
        resp = client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=temperature,
            extra_body={"reasoning_effort": REASONING_EFFORT} if REASONING_EFFORT else None,  # 추가
        )
        return resp.choices[0].message.content.strip()
    except Exception as e:
        logger.error(f"LLM 오류: {e}")
        return ""




# 추가: 로컬 모델이 섞어 쓰는 중국어 단어 감지 (한 글자 美·中 등은 국내 리포트 표기라 허용)
CHINESE_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
KOREAN_ONLY_RULE = "\n\n반드시 모든 값을 한국어로 작성하세요. 중국어·일본어 단어를 섞지 마세요."


def summarize_report(pdf_text, category):
    if not pdf_text:
        return {}

    prompts = {
        "COMPANY": """다음 종목분석 리포트를 JSON으로만 응답하세요. 다른 텍스트 없이.
{{"tickerName":"종목명","tickerCode":"코드 또는 null","investmentOpinion":"BUY|HOLD|SELL",
"targetPrice":목표주가,"prevTargetPrice":직전목표주가 또는 null,
"summary":"핵심 3줄 요약","keywords":"키워드3개"}}

본문:
{text}""",

        "INDUSTRY": """다음 산업분석 리포트를 JSON으로만 응답하세요. 다른 텍스트 없이.
{{"title":"산업명","trend":"트렌드 요약","benefitTickers":"수혜종목",
"summary":"핵심 3줄 요약","keywords":"키워드3개"}}

본문:
{text}""",

        "DEFAULT": """다음 {label} 리포트를 JSON으로만 응답하세요. 다른 텍스트 없이.
{{"title":"주제","summary":"핵심 3줄 요약","outlook":"전망 1줄","keywords":"키워드3개"}}

본문:
{text}""",
    }

    label_map = {"MARKET": "시황정보", "ECONOMY": "경제분석", "DEBENTURE": "채권분석"}

    if category in prompts:
        prompt = prompts[category].format(text=pdf_text)
    else:
        prompt = prompts["DEFAULT"].format(text=pdf_text, label=label_map.get(category, "분석"))

    # 삭제: result = llm_answer(prompt, temperature=0.3)
    # 삭제: return _parse_json(result)
    # 추가: JSON 파싱 실패 시 원문을 로그에 남기고 1회 재요청 (모델이 쉼표/따옴표를 틀리는 경우 대응)
    prompt += KOREAN_ONLY_RULE  # 추가
    first = None  # 추가: 중국어가 섞인 1차 결과 (재요청이 실패하면 이것을 사용)
    for attempt, temp in enumerate((0.3, 0.6), start=1):
        result = llm_answer(prompt, temperature=temp)
        try:
            # 삭제: return _parse_json(result)
            parsed = _parse_json(result)
            if attempt == 1 and CHINESE_RE.search(json.dumps(parsed, ensure_ascii=False)):
                first = parsed
                logger.info("  🔁 중국어 혼입 - 요약 재요청")
                continue
            return parsed or first or parsed
        except ValueError as e:
            if attempt == 2 and first:  # 추가
                return first
            logger.warning(f"요약 JSON 파싱 실패 ({attempt}/2회): {e}\n--- LLM 원문 ---\n{(result or '')[:2000]}\n--- 끝 ---")
            if attempt == 2:
                raise
            logger.info("  🔁 요약 재요청")


def _parse_json(text):
    if not text:
        return {}
    try:
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("```")[1]
            if cleaned.startswith("json"):
                cleaned = cleaned[4:]
        return json.loads(cleaned.strip())
    except (json.JSONDecodeError, ValueError) as e:
        raise ValueError(f"Failed to parse cleaned summary text: {e}")



if __name__ == "__main__":
    print(llm_answer("안녕하세요. 테스트입니다. 짧게 답변하세요."))
