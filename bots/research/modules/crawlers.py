"""
네이버 금융 리서치 크롤러
"""
import logging
import os
import time

import re  # 추가: URL 정규화용

import requests
import yaml
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(BASE_DIR, "config.yaml"), encoding="utf-8") as f:
    config = yaml.safe_load(f)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36"
}

CATEGORIES = {
    "COMPANY":   {
        # 삭제: "url": "https://finance.naver.com/research/company_list.naver",
        "url": "https://stock.naver.com/api/stockSecurity/researches/v2/company",  # 수정: 네이버 개편 → JSON API
             "label": "종목분석"
             },
    "INDUSTRY":  {
        # 삭제: "url": "https://finance.naver.com/research/industry_list.naver",
        "url": "https://stock.naver.com/api/stockSecurity/researches/v2/industry",  # 수정: 네이버 개편 → JSON API
        "label": "산업분석"
        },
    
}

DELAY = config["crawl"]["delay_seconds"]
MAX_PAGES = config["crawl"]["max_pages"]
PAGE_SIZE = 30  # 추가: 페이지당 건수 (개편 전 목록과 동일)


# 추가: API 항목 → 기존 저장 형식 변환
def _parse_api_item(item, category_key):
    """pdf_url은 개편 전 URL 형식 유지 (nid 동일 → 기존 DB와 중복검사 호환)"""
    nid = item["nid"]
    return {
        "ticker_name": item.get("itemName"),  # INDUSTRY는 None (기존과 동일)
        "title": (item.get("title") or "").strip(),
        "security_firm": item.get("brokerName"),
        "published_date": item.get("writeDate"),  # YYYY-MM-DD
        "pdf_url": f"https://finance.naver.com/research/{category_key.lower()}_read.naver?nid={nid}",
    }


def crawl_category(category_key, pages=None):
    cat = CATEGORIES.get(category_key)
    if not cat:
        return []
    if pages is None:
        pages = MAX_PAGES

    reports = []
    for page in range(1, pages + 1):
        # 삭제: url = f"{cat['url']}?&page={page}"
        url = f"{cat['url']}?size={PAGE_SIZE}&index={page - 1}"  # 수정: index는 0부터
        logger.info(f"[{cat['label']}] 페이지 {page}")

        try:
            resp = requests.get(url, headers=HEADERS, timeout=10)
            # 삭제: resp.encoding = "euc-kr"
            # 삭제: soup = BeautifulSoup(resp.text, "html.parser")
            # 삭제: rows = soup.select("table.type_1 tr")

            # 삭제: for row in rows:
            # 삭제:     cells = row.select("td")
            # 삭제:     if len(cells) < 5:
            # 삭제:         continue
            # 삭제:     try:
            # 삭제:         if category_key == "COMPANY":
            # 삭제:             r = _parse_company(cells)
            # 삭제:         else:
            # 삭제:            r = _parse_general(cells, category_key) 
            resp.raise_for_status()  # 추가
            for item in resp.json()["items"]:  # 추가: 응답 형식이 바뀌면 아래 except에서 ERROR 기록
                try:
                    r = _parse_api_item(item, category_key)  # 추가
                    if r and r.get("title"):
                        r["category"] = category_key
                        reports.append(r)
                except Exception:
                    continue

            time.sleep(DELAY)
        except Exception as e:
            logger.error(f"크롤링 오류: {url} - {e}")

    logger.info(f"[{cat['label']}] {len(reports)}건")
    if not reports:  # 추가: 사이트 개편 시 0건이 조용히 지나가는 문제 방지
        logger.error(f"[{cat['label']}] 수집 0건 — 네이버 API 변경 여부 확인 필요")
    return reports


def _normalize_url(url):
    """추가: &page=N 제거 — 리포트가 목록에서 밀리면 page가 바뀌어 중복 저장되는 원인"""
    if not url:
        return url
    return re.sub(r"[?&]page=\d+", "", url)


# 참고: 아래 _parse_company / _extract_html_content / _parse_general 은 개편 전 HTML용 (현재 미사용)
def _parse_company(cells):
    ticker_name = cells[0].text.strip() if len(cells) > 0 else None
    a_tag = cells[1].select_one("a") if len(cells) > 1 else None
    title = a_tag.text.strip() if a_tag else None
    
    # 수정: 상대 URL → 절대 URL 변환
    detail_url = a_tag["href"] if a_tag and a_tag.get("href") else None
    if detail_url and not detail_url.startswith("http"):
        detail_url = "https://finance.naver.com/research/" + detail_url
    
    firm = cells[2].text.strip() if len(cells) > 2 else None
    date = cells[3].text.strip() if len(cells) > 3 else None
    if date:
        date = date.replace(".", "-").strip("-")
    return {"ticker_name": ticker_name, "title": title,
            "security_firm": firm, "published_date": date,
            "pdf_url": _normalize_url(detail_url)}  # 수정: page 파라미터 제거


def _extract_html_content(detail_url):
    """상세 페이지에서 본문 HTML 추출"""
    try:
        # 수정: 이미 절대 URL이므로 변환 불필요
        resp = requests.get(detail_url, headers=HEADERS, timeout=10)
        resp.encoding = "euc-kr"
        soup = BeautifulSoup(resp.text, "html.parser")
        
        # 본문 내용 추출
        content = soup.select_one(".research-detail-content, .report-content, .description")
        if content:
            text = content.get_text(strip=True)
            return text[:3000]  # 3000자 제한
        
        # fallback: 전체 본문에서 추출
        body = soup.select_one("body")
        if body:
            # 불필요한 태그 제거
            for tag in body.select("script, style, nav, footer"):
                tag.decompose()
            text = body.get_text(separator=" ", strip=True)
            return text[:3000]
        
        return None
    except Exception as e:
        logger.debug(f"HTML 추출 실패: {detail_url} - {e}")
        return None


def _parse_general(cells, category_key=None):  
    if category_key == "INDUSTRY":
        # 6칸: [업종, title, firm, 빈칸, date, 조회수]
        a_tag = cells[1].select_one("a") if len(cells) > 1 else None
        firm = cells[2].text.strip() if len(cells) > 2 else None
        date = cells[4].text.strip() if len(cells) > 4 else None
    else:
        # 5칸: MARKET/ECONOMY/DEBENTURE [title, firm, 빈칸, date, 조회수]
        a_tag = cells[0].select_one("a") if len(cells) > 0 else None
        firm = cells[1].text.strip() if len(cells) > 1 else None
        date = cells[3].text.strip() if len(cells) > 3 else None
    
    if date:
        date = date.replace(".", "-").strip("-")
    title = a_tag.text.strip() if a_tag else None
    pdf_url = a_tag["href"] if a_tag and a_tag.get("href") else None
    if pdf_url and not pdf_url.startswith("http"):
        pdf_url = "https://finance.naver.com/research/" + pdf_url
    return {"title": title, "security_firm": firm, "published_date": date,
            "pdf_url": _normalize_url(pdf_url)}  # 수정: page 파라미터 제거




def crawl_all():
    all_reports = []
    for key in CATEGORIES:
        all_reports.extend(crawl_category(key))
    return all_reports


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    reports = crawl_category("COMPANY", pages=1)
    for r in reports[:5]:
        print(r)