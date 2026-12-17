# -*- coding: utf-8 -*-
"""market 모듈 설정 파라미터 (design.md 6장 확정값)"""

# --- 신호 파라미터 (D2) ---
STREAK_N = 3            # S1: 기관 순매수 연속일수
MARGIN_SURGE_X = 0.05   # S4: 신용잔고 급증 임계 5%

# --- 유니버스 (D3) ---
UNIVERSE_SIZE = 50      # KOSPI200 시가총액 상위 50

# --- 브리핑 ---
TOP_STOCKS_MAX = 10

# --- 스케줄 ---
SCHEDULE_TIME = "18:30"  # 평일. KRX 프로그램매매/신용잔고 확정 반영 시각 고려하여
                          # design.md 7.2 fail-close 정책과 함께 18:00 -> 18:30으로 조정

# --- DB ---
DB_PATH = "jarvis.db"  # research_bot과 동일 DB 공유 (기존 SQLite 재사용)

# --- KRX 프로그램매매 API (design.md 7.2, 실측 확정) ---
KRX_URL = "https://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd"
KRX_BLD_PROGRAM = "dbms/MDC/STAT/standard/MDCSTAT02601"
KRX_MKT_ID = "STK"  # KOSPI. 2026-07-20 실측 확정: ALL 대비 비차익 순매수 값이 다름을 확인 (STK가 KOSPI만 정상 필터링)
KRX_HEADERS = {
    "Referer": "https://data.krx.co.kr/",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
}

# --- KOFIA 신용잔고 API (design.md 7.3, 실측 확정) ---
KOFIA_URL = "https://freesis.kofia.or.kr/meta/getMetaDataList.do"
KOFIA_HEADERS = {
    "Content-Type": "application/json",
    "Referer": "https://freesis.kofia.or.kr/",
}
KOFIA_UNIT = "1000000"  # 응답 단위: 백만 원 -> DB 저장 시 원 단위로 환산(x1,000,000)

# --- 만기일/분기말 (S5) ---
# 선물옵션 만기일: 매월 두 번째 목요일
QUARTER_END_MONTHS = (3, 6, 9, 12)
