# -*- coding: utf-8 -*-
"""ipo DB 연결 및 스키마 (설계 5.3). 종목코드는 영문이 섞이므로 항상 TEXT."""
import sqlite3
from contextlib import contextmanager

from bots.ipo import config

SCHEMA = """
-- 기준 CSV 원본. 수집값과 대조하는 용도라 수집 단계에서 수정하지 않는다.
CREATE TABLE IF NOT EXISTS ipo_seed (
    code              TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    listing_date      TEXT NOT NULL,
    offer_price       INTEGER NOT NULL,
    open_price        INTEGER NOT NULL,
    first_close       INTEGER NOT NULL,
    price_20261222    INTEGER,          -- 종가/장중 여부 미확인
    net_float_pct     REAL,
    alloc_lockup_pct  REAL              -- 분모 미확인. 주식 수로 환산 금지
);
CREATE TABLE IF NOT EXISTS ipo_master (
    code              TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    market            TEXT,
    listing_date      TEXT NOT NULL,    -- YYYY-MM-DD
    offer_price       INTEGER,
    listed_shares     INTEGER,
    inst_competition  REAL,
    exclude_reason    TEXT
);
CREATE TABLE IF NOT EXISTS ipo_float (
    code                          TEXT PRIMARY KEY,
    gross_float_shares            INTEGER,
    alloc_lockup_shares           INTEGER,
    net_float_shares              INTEGER,
    net_float_pct                 REAL,
    existing_holder_float_shares  INTEGER,
    source_url                    TEXT
);
-- 추가(T3): 수요예측 확약 '신청'. 배정 기준은 ipo_float.alloc_lockup_shares
CREATE TABLE IF NOT EXISTS ipo_demand (
    code        TEXT NOT NULL,
    period      TEXT NOT NULL,          -- 미확약 / 15일 / 1개월 / 3개월 / 6개월
    requests    INTEGER,                -- 신청 건수
    shares      INTEGER NOT NULL,       -- 신청 수량(주)
    source_url  TEXT,
    PRIMARY KEY (code, period)
);
CREATE TABLE IF NOT EXISTS ipo_lockup (
    code           TEXT NOT NULL,
    release_date   TEXT NOT NULL,
    holder_type    TEXT NOT NULL,
    period         TEXT,
    shares         INTEGER,
    pct_of_listed  REAL,
    PRIMARY KEY (code, release_date, holder_type)
);
CREATE TABLE IF NOT EXISTS ipo_daily (
    code         TEXT NOT NULL,
    trade_date   TEXT NOT NULL,
    open         INTEGER,
    high         INTEGER,
    low          INTEGER,
    close        INTEGER,
    volume       INTEGER,
    foreign_net  INTEGER,               -- 순매수 수량(주)
    inst_net     INTEGER,               -- 순매수 수량(주)
    PRIMARY KEY (code, trade_date)
);
-- 추가(T4): 공모가 대비 상장일 결과(%). 무상증자·분할이 있어도 맞도록 비율로 저장
CREATE TABLE IF NOT EXISTS ipo_result (
    code           TEXT PRIMARY KEY,
    open_ret       REAL,                -- 공모가 → 상장일 시초가
    close_ret      REAL,                -- 공모가 → 상장일 종가
    next_open_ret  REAL,                -- 공모가 → 다음 거래일 시초가
    basis          TEXT,                -- 공모가 기준: KIND 수정공모가 / 확정공모가
    note           TEXT
);
-- 추가(T6): 청약 전날 시점의 예측. 한 번 저장하면 고치지 않는다. 상장 전이라 종목코드 대신 DART 고유번호를 쓴다
CREATE TABLE IF NOT EXISTS ipo_prediction (
    corp_code        TEXT NOT NULL,
    rule_version     TEXT NOT NULL,
    name             TEXT NOT NULL,
    sub_start        TEXT NOT NULL,
    offer_price      INTEGER NOT NULL,
    features_json    TEXT NOT NULL,     -- 항목별 값과 점수
    score            REAL,
    grade            TEXT NOT NULL,
    low              REAL,              -- 예상 시초가 범위(%)
    median           REAL,
    high             REAL,
    grade_shown      INTEGER NOT NULL,  -- 알림에 등급을 표시했는지 (검증 불합격이면 0)
    created_at       TEXT NOT NULL,
    sent_at          TEXT,
    listing_date     TEXT,              -- 상장 예정일 (KIND 또는 직접 등록)
    listing_sent_at  TEXT,
    PRIMARY KEY (corp_code, rule_version)
);
CREATE TABLE IF NOT EXISTS ipo_signal (
    code           TEXT NOT NULL,
    signal_date    TEXT NOT NULL,
    rule_id        TEXT NOT NULL,
    entry_date     TEXT,
    entry_price    INTEGER,
    features_json  TEXT,
    PRIMARY KEY (code, signal_date, rule_id)
);
CREATE TABLE IF NOT EXISTS ipo_backtest (
    run_id       TEXT NOT NULL,
    code         TEXT NOT NULL,
    rule_id      TEXT NOT NULL,
    signal_date  TEXT NOT NULL,
    hold_days    INTEGER NOT NULL,
    ret          REAL,
    excess_ret   REAL,
    cost         REAL,
    PRIMARY KEY (run_id, code, rule_id, signal_date, hold_days)
);
"""

# 추가(T2): 이미 만들어진 테이블에 늘릴 열. CREATE TABLE IF NOT EXISTS 로는 열이 늘지 않는다.
ADDED_COLUMNS = {
    "ipo_master": (("listing_type", "TEXT"),        # 신규상장 / 이전상장 / 재상장
                   ("offer_amount", "INTEGER"),     # 공모금액(원)
                   # 추가(T3): 투자설명서 값
                   ("corp_code", "TEXT"),
                   ("sub_start", "TEXT"),
                   ("sub_end", "TEXT"),
                   ("sub_limit", "INTEGER"),        # 일반 등급 청약한도(주)
                   ("deposit_rate", "REAL"),        # 증거금률 0~1
                   ("prospectus_no", "TEXT"),       # 값을 읽은 투자설명서 접수번호
                   ("dart_note", "TEXT")),          # 읽지 못한 항목과 이유
    "ipo_prediction": (("card_json", "TEXT"),       # 추가(2026-12-28): 화면에 보여 줄 청약 알림 내용
                       ("listing_manual", "INTEGER"),),  # 추가(2026-12-25): 상장 예정일을 직접 등록했으면 1
    "ipo_float": (("gross_float_pct", "REAL"),),    # 추가(T3): 청약 전 기준 유통비율(%)
}


@contextmanager
def get_conn(path=None):
    """정상 종료 시 commit, 예외 시 rollback"""
    conn = sqlite3.connect(path or config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_schema(conn):
    conn.executescript(SCHEMA)
    # 추가(T2): 없는 열만 추가하므로 여러 번 실행해도 된다
    for table, columns in ADDED_COLUMNS.items():
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, col_type in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {col_type}")
