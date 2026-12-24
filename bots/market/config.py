# -*- coding: utf-8 -*-
"""market 모듈 설정 파라미터 (design.md 6장 확정값)"""
import os  # 추가
from pathlib import Path  # 추가

# --- 신호 파라미터 (D2) ---
STREAK_N = 3            # S1: 기관 순매수 연속일수
MARGIN_SURGE_X = 0.05   # S4: 신용잔고 급증 임계 5%

# --- 유니버스 (D3) ---
UNIVERSE_SIZE = 50      # KOSPI200 시가총액 상위 50

# --- 브리핑 ---
TOP_STOCKS_MAX = 10

# --- 스케줄 ---
CONFIRMED_HOUR = 18  # 추가: 이 시각 전에는 당일 자료를 확정값으로 보지 않음
SCHEDULE_TIME = "18:30"  # 평일. KRX 프로그램매매/신용잔고 확정 반영 시각 고려하여
                          # design.md 7.2 fail-close 정책과 함께 18:00 -> 18:30으로 조정

# --- 추가: 표 그림 글꼴 (Linux 우선, Windows 호환) ---
FONT_PATHS = [Path(p) for p in (
    os.environ.get("MARKET_FONT"),
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "C:/Windows/Fonts/malgun.ttf",
) if p]
FONT_BOLD_PATHS = [Path(p) for p in (  # 추가: 없으면 보통 글꼴 사용
    os.environ.get("MARKET_FONT_BOLD"),
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "C:/Windows/Fonts/malgunbd.ttf",
) if p]
CONFIG_YAML = Path(__file__).resolve().parents[2] / "config.yaml"  # 추가: 텔레그램 설정
SEND_TIMEOUT = 30  # 추가: 초

# --- DB ---
# 삭제: DB_PATH = "jarvis.db"  # research_bot과 동일 DB 공유 (기존 SQLite 재사용)
DB_PATH = Path(__file__).resolve().parents[2] / "data" / "market.db"  # 추가: 전용 DB, 실행 위치와 무관한 절대 경로

# --- KRX 프로그램매매 API (design.md 7.2, 실측 확정) ---
KRX_URL = "https://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd"
KRX_BLD_PROGRAM = "dbms/MDC/STAT/standard/MDCSTAT02601"
KRX_MKT_ID = "STK"  # KOSPI. 2026-07-20 실측 확정: ALL 대비 비차익 순매수 값이 다름을 확인 (STK가 KOSPI만 정상 필터링)
KRX_MKT_ID_KOSDAQ = "KSQ"  # 추가: 코스닥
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
    "User-Agent": KRX_HEADERS["User-Agent"],  # 추가: 없으면 빈 응답
}
KOFIA_HOME = "https://freesis.kofia.or.kr/"  # 추가: 쿠키를 먼저 받아야 응답이 온다
KOFIA_OBJ_NM = "STATSCU0100000070BO"         # 추가: 신용공여 잔고 추이 (2026-12-24 실측)
KOFIA_TIMEOUT = 40                           # 추가: 초. 응답에 약 20초 걸림
KRX_TIMEOUT = 30                             # 추가: 초
MARKET_DAYS = 14                             # 추가: 매번 대조할 기간(일)
MARGIN_MAX_AGE = 7                           # 추가: 신용잔고가 이보다 오래되면(일) 판정에 쓰지 않음
MARGIN_DAYS = 20                             # 추가: 조회 기간(일). 5거래일 비교에 6건 이상 필요
KOFIA_UNIT = "1000000"  # 응답 단위: 백만 원 -> DB 저장 시 원 단위로 환산(x1,000,000)

# --- 만기일/분기말 (S5) ---
# 선물옵션 만기일: 매월 두 번째 목요일
QUARTER_END_MONTHS = (3, 6, 9, 12)
