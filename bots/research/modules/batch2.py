"""
배치2: status=collected 건 → 상세 페이지 파싱 → LLM 요약 → DB 업데이트

[수정 이력]
- ticker_code, prev_target_price 보강 + done_ids 반환(N-2 알림용) + 예외처리
- ticker_name 은 batch1 크롤링값 보존 (qwen "종목명" placeholder 방지) → UPDATE 제외
- _to_int 상한 검증 (목표주가 1조 초과 = 영업이익 등 오추출로 간주 → None)
- published_date 폴백 (빈 값이면 당일 날짜로 채움)
"""
import logging
import re  # 추가
import time
from datetime import datetime

import requests
from bs4 import BeautifulSoup

from modules.db import get_conn, _normalize_date  # 수정: _normalize_date 추가
from modules.summarizer import summarize_report, check_llm_health  # 수정: check_llm_health 추가

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36"
}


# 삭제: def _fetch_detail(pdf_url: str) -> str | None:
# 삭제:     """상세 페이지 HTML 반환"""
# 삭제:     try:
# 삭제:         resp = requests.get(pdf_url, headers=HEADERS, timeout=10)
# 삭제:         resp.encoding = "euc-kr"
# 삭제:         return resp.text
# 삭제:     except Exception as e:
# 삭제:         logger.debug(f"HTML 요청 실패: {pdf_url} - {e}")
# 삭제:         return None
# 수정: 네이버 개편(stock.naver.com)으로 HTML 파싱 불가 → JSON API 조회로 교체
DETAIL_API = "https://stock.naver.com/api/stockSecurity/researches/v2/{kind}/{nid}"  # 추가


def _fetch_detail(pdf_url: str) -> dict | None:
    """저장된 pdf_url의 nid로 상세 API 조회 → dict 반환"""
    m = re.search(r"/(company|industry)_read\.naver\?nid=(\d+)", pdf_url)
    if not m:
        logger.warning(f"지원하지 않는 URL 형식: {pdf_url}")
        return None
    try:
        resp = requests.get(DETAIL_API.format(kind=m.group(1), nid=m.group(2)),
                            headers=HEADERS, timeout=10)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        logger.warning(f"상세 API 요청 실패: {pdf_url} - {e}")
        return None


# 삭제: def _parse_detail(html: str, category: str) -> dict:
# 삭제:     """상세 페이지 HTML 파싱"""
# 삭제:     soup = BeautifulSoup(html, "html.parser")
# 삭제:     result = {}

# 삭제:     # 공통: 날짜/증권사 (배치1에서 이미 저장되지만 검증용)
# 삭제:     source = soup.select_one("th.view_sbj p.source")
# 삭제:     if source:
# 삭제:         parts = source.get_text("|", strip=True).split("|")
# 삭제:         result["published_date"] = parts[1].strip() if len(parts) > 1 else None

# 삭제:     # 공통: 본문
# 삭제:     body = soup.select_one("td.view_cnt")
# 삭제:     result["body_text"] = body.get_text(strip=True)[:3000] if body else None

# 삭제:     if category == "COMPANY":
# 삭제:         # 목표가
# 삭제:         price = soup.select_one("div.view_info_1 em.money strong")
# 삭제:         if price:
# 삭제:             result["target_price"] = price.text.strip().replace(",", "")

# 삭제:         # 투자의견
# 삭제:         opinion = soup.select_one("div.view_info_1 em.coment")
# 삭제:         if opinion:
# 삭제:             result["investment_opinion"] = opinion.text.strip()

# 삭제:     return result
def _parse_detail(detail: dict, category: str) -> dict:
    """상세 API 응답 → 기존 파싱 결과 형식"""
    body = BeautifulSoup(detail.get("content") or "", "html.parser").get_text("\n", strip=True)
    result = {
        "published_date": detail.get("writeDate"),
        "body_text": body[:3000] or None,
    }
    if category == "COMPANY":
        result["target_price"] = detail.get("goalPrice")
        result["prev_target_price"] = detail.get("prevGoalPrice")  # 추가: LLM 추출보다 정확
        result["investment_opinion"] = detail.get("opinionText")
        result["ticker_code"] = detail.get("itemCode")             # 추가: LLM 오추출(날짜 등) 방지
    return result


# INTEGER 컬럼용 숫자 변환 (LLM이 "100,000원" 등 문자열 반환 + 오추출 대비)
def _to_int(value):
    if value is None:
        return None
    if isinstance(value, int):
        result = value
    else:
        try:
            cleaned = str(value).replace(",", "").replace("원", "").strip()
            if not cleaned or cleaned.lower() == "null":
                return None
            result = int(float(cleaned))
        except (ValueError, TypeError):
            return None
    # 추가: 목표주가 상한 (1조 초과 = 영업이익 등 오추출로 간주)
    if result > 1_000_000_000_000:
        return None
    return result


def _update_report(report_id: int, data: dict):
    """DB 업데이트 (ticker_name 은 batch1 값 보존을 위해 갱신 대상에서 제외)"""
    try:      
        conn = get_conn()
        conn.execute("""
            UPDATE research_report SET
                ticker_code = COALESCE(:ticker_code, ticker_code),
                published_date = COALESCE(NULLIF(published_date, ''), :published_date),
                target_price = COALESCE(:target_price, target_price),
                prev_target_price = COALESCE(:prev_target_price, prev_target_price),
                investment_opinion = COALESCE(:investment_opinion, investment_opinion),
                summary = :summary,
                keywords = :keywords,
                status = 'analyzed'
            WHERE id = :id
        """, {
            "id": report_id,
            "ticker_code": data.get("ticker_code"),
            "published_date": data.get("published_date"),
            "target_price": data.get("target_price"),
            "prev_target_price": data.get("prev_target_price"),
            "investment_opinion": data.get("investment_opinion"),
            "summary": data.get("summary"),
            "keywords": data.get("keywords"),
        })
        conn.commit()
        conn.close()
    except Exception as e:            # 추가: except
        logger.warning(f"DB 업데이트 실패 (ID {report_id}): {e}")

# 삭제: def batch2_job(limit: int = 100):
def batch2_job(limit: int = 50):  # 수정: 100 → 50 (추론 low 적용 시 스케줄러 30분 제한 초과 방지)
    """배치2 메인"""
    logger.info("🚀 배치2 시작 (파싱+요약)")

    conn = get_conn()
    rows = conn.execute("""
        SELECT id, category, ticker_name, title, pdf_url
        FROM research_report
        WHERE status = 'collected'
        AND pdf_url IS NOT NULL
        ORDER BY id ASC
        LIMIT ?
    """, (limit,)).fetchall()
    conn.close()

    total = len(rows)
    logger.info(f"대상: {total}건")

    done = failed = skipped = 0
    done_ids = []   # N-2 알림용 — 이번에 요약 완료된 report_id

    # 추가: 대상>0이면 루프 진입 전 LLM 헬스체크 1회 (다운 시 건당 재시도 낭비 방지)
    if total > 0 and not check_llm_health():
        logger.error("🛑 LLM 서버 다운 — 배치2 조기 종료")
        return {"done": 0, "skipped": 0, "failed": 0,
                "done_ids": [], "llm_down": True}  # 추가: llm_down 플래그

    for row in rows:
        report_id = row["id"]
        category = row["category"]
        title = row["title"]
        pdf_url = row["pdf_url"]

        logger.info(f"📄 [{category}] {title[:40]}")

        # HTML 요청
        html = _fetch_detail(pdf_url)
        if not html:
            logger.info("  ⏭️  상세 API 요청 실패")  # 수정: 문구
            skipped += 1
            continue

        # 파싱
        parsed = _parse_detail(html, category)
        if not parsed.get("body_text"):
            logger.info("  ⏭️  본문 추출 실패")
            skipped += 1
            continue

        # LLM 요약 (_parse_json 이 raise 할 수 있어 예외 처리)
        try:
            # 삭제: summary_data = summarize_report(parsed["body_text"], category)
            # 추가: 본문이 "동사"로만 표기되면 LLM이 회사명을 지어내므로 종목명·제목을 함께 전달
            header = f"제목: {title}\n"
            if row["ticker_name"]:
                header = f"종목명: {row['ticker_name']}\n" + header
            summary_data = summarize_report(header + parsed["body_text"], category)
        except Exception as e:
            logger.info(f"  ⏭️  LLM 요약/파싱 실패: {e}")
            failed += 1
            continue

        if not summary_data:
            logger.info("  ⏭️  LLM 요약 결과 없음")
            failed += 1
            continue

        # 추가: published_date 폴백 — 상세 파싱값 → 없으면 당일 날짜
        # pub_date = parsed.get("published_date") or datetime.now().strftime("%Y.%m.%d")  # 삭제: 점 포맷 혼재 원인
        pub_date = _normalize_date(parsed.get("published_date")) or datetime.now().strftime("%Y-%m-%d")  # 추가: 하이픈 포맷 통일

         # ① 먼저 정의 (반드시 _update_report 호출 위에)
        summary_val = summary_data.get("summary", "")
        if isinstance(summary_val, list):
            summary_val = "\n".join(str(s) for s in summary_val)

        keywords_val = summary_data.get("keywords", "")
        if isinstance(keywords_val, list):
            keywords_val = ", ".join(str(k) for k in keywords_val)


        # DB 업데이트 (ticker_name 제외 — batch1 크롤링값 보존)
        _update_report(report_id, {
            "published_date": pub_date,
            "ticker_code": parsed.get("ticker_code") or summary_data.get("tickerCode"),  # 수정: API 값 우선
            "target_price": _to_int(parsed.get("target_price") or summary_data.get("targetPrice")),
            "prev_target_price": _to_int(parsed.get("prev_target_price") or summary_data.get("prevTargetPrice")),  # 수정: API 값 우선
            "investment_opinion": parsed.get("investment_opinion") or summary_data.get("investmentOpinion"),           
            "summary": summary_val,                            # 추가: 정규화값
            "keywords": keywords_val,                          # 추가: 콤마 결합
        })
        done += 1
        done_ids.append(report_id)
        logger.info("  ✅ 완료")
        time.sleep(1)

    logger.info(f"🏁 배치2 완료: 성공 {done} / 스킵 {skipped} / 실패 {failed}")
    return {"done": done, "skipped": skipped, "failed": failed,
            "done_ids": done_ids, "llm_down": False}  # 추가: llm_down 기본 False


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s")
    batch2_job()