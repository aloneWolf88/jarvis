# -*- coding: utf-8 -*-
"""market 모듈 DB 스키마 생성 및 CRUD (design.md 3장)

전용 SQLite 파일(data/market.db)을 쓴다.  # 수정: 기존에는 research_bot 과 공유한다고 가정
날짜는 모두 저장 시점에 YYYY-MM-DD로 정규화한다 (research_bot 교훈 반영).
"""
import json
import sqlite3
from contextlib import contextmanager

from . import config


@contextmanager
def get_conn():
    # 삭제: conn = sqlite3.connect(config.DB_PATH)
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)  # 추가
    conn = sqlite3.connect(config.DB_PATH, timeout=30)  # 수정: 잠금 대기 30초
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_schema():
    """4개 테이블 생성 (없으면). design.md 3.1~3.5"""
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS market_flow (
                trade_date       TEXT PRIMARY KEY,
                indiv_net        INTEGER,
                foreign_net      INTEGER,
                inst_net         INTEGER,
                prog_arb_net     INTEGER,
                prog_nonarb_net  INTEGER,
                kospi_close      REAL,
                kospi_volume     INTEGER,
                status           TEXT NOT NULL DEFAULT 'collected',
                created_at       TEXT NOT NULL
            );

            -- 추가: 코스닥 (코스피는 market_flow / margin_flow)
            CREATE TABLE IF NOT EXISTS kosdaq_flow (
                trade_date       TEXT PRIMARY KEY,
                indiv_net        INTEGER,
                foreign_net      INTEGER,
                inst_net         INTEGER,
                prog_arb_net     INTEGER,
                prog_nonarb_net  INTEGER,
                created_at       TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS kosdaq_margin (
                trade_date      TEXT PRIMARY KEY,
                margin_balance  INTEGER,
                created_at      TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sector_flow (
                trade_date   TEXT NOT NULL,
                sector_code  TEXT NOT NULL,
                sector_name  TEXT,
                foreign_net  INTEGER,
                inst_net     INTEGER,
                PRIMARY KEY (trade_date, sector_code)
            );

            CREATE TABLE IF NOT EXISTS stock_flow (
                trade_date   TEXT NOT NULL,
                ticker       TEXT NOT NULL,
                name         TEXT,
                foreign_net  INTEGER,
                inst_net     INTEGER,
                volume       INTEGER,
                vol_ma20     INTEGER,
                PRIMARY KEY (trade_date, ticker)
            );

            CREATE TABLE IF NOT EXISTS margin_flow (
                trade_date      TEXT PRIMARY KEY,
                margin_balance  INTEGER,
                created_at      TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS market_signal (
                trade_date       TEXT PRIMARY KEY,
                s1_inst          INTEGER,
                s2_foreign_prog  INTEGER,
                s4_margin_alert  INTEGER,
                s5_event_day     INTEGER,
                verdict          TEXT,
                top_stocks       TEXT,
                detail           TEXT
            );
            """
        )


def _normalize_date(d: str) -> str:
    """YYYYMMDD 또는 YYYY-MM-DD -> YYYY-MM-DD 로 정규화."""
    d = d.strip().replace(".", "-").replace("/", "-")
    if "-" not in d and len(d) == 8:
        return f"{d[0:4]}-{d[4:6]}-{d[6:8]}"
    return d


# 추가: 모듈 간 공통 trade_date 포맷(YYYY-MM-DD) 통일을 위한 공개 wrapper.
# collector/signal/notifier 등 외부 모듈에서 재사용 (기존 _normalize_date는 db 내부용으로 유지)
def normalize_date(d: str) -> str:
    return _normalize_date(d)


# ---------------- market_flow ----------------

def upsert_market_flow(row: dict):
    row = dict(row)
    row["trade_date"] = _normalize_date(row["trade_date"])
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO market_flow
                (trade_date, indiv_net, foreign_net, inst_net,
                 prog_arb_net, prog_nonarb_net, kospi_close, kospi_volume,
                 status, created_at)
            VALUES
                (:trade_date, :indiv_net, :foreign_net, :inst_net,
                 :prog_arb_net, :prog_nonarb_net, :kospi_close, :kospi_volume,
                 :status, :created_at)
            ON CONFLICT(trade_date) DO UPDATE SET
                indiv_net=excluded.indiv_net,
                foreign_net=excluded.foreign_net,
                inst_net=excluded.inst_net,
                prog_arb_net=excluded.prog_arb_net,
                prog_nonarb_net=excluded.prog_nonarb_net,
                kospi_close=excluded.kospi_close,
                kospi_volume=excluded.kospi_volume,
                -- 삭제: status=excluded.status  (재실행하면 발송 기록이 지워져 다시 발송됨)
                status=CASE WHEN market_flow.status='notified' THEN 'notified' ELSE excluded.status END
            """,
            row,
        )


def set_market_flow_status(trade_date: str, status: str):
    with get_conn() as conn:
        conn.execute(
            "UPDATE market_flow SET status=? WHERE trade_date=? AND status<>'notified'"  # 수정: 발송 기록 유지
            ,
            (status, _normalize_date(trade_date)),
        )


def get_market_flow_by_status(status: str):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM market_flow WHERE status=? ORDER BY trade_date", (status,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_recent_market_flow(before_date: str, n: int):
    """S1 연속일 계산용: before_date 이전(포함) 최근 n행, 최신순."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM market_flow WHERE trade_date<=? ORDER BY trade_date DESC LIMIT ?",
            (_normalize_date(before_date), n),
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------- sector_flow / stock_flow ----------------

def bulk_insert_sector_flow(rows: list):
    with get_conn() as conn:
        for row in rows:
            row = dict(row)
            row["trade_date"] = _normalize_date(row["trade_date"])
            conn.execute(
                """
                INSERT INTO sector_flow (trade_date, sector_code, sector_name, foreign_net, inst_net)
                VALUES (:trade_date, :sector_code, :sector_name, :foreign_net, :inst_net)
                ON CONFLICT(trade_date, sector_code) DO UPDATE SET
                    foreign_net=excluded.foreign_net, inst_net=excluded.inst_net
                """,
                row,
            )


def bulk_insert_stock_flow(rows: list):
    with get_conn() as conn:
        for row in rows:
            row = dict(row)
            row["trade_date"] = _normalize_date(row["trade_date"])
            conn.execute(
                """
                INSERT INTO stock_flow
                    (trade_date, ticker, name, foreign_net, inst_net, volume, vol_ma20)
                VALUES
                    (:trade_date, :ticker, :name, :foreign_net, :inst_net, :volume, :vol_ma20)
                ON CONFLICT(trade_date, ticker) DO UPDATE SET
                    foreign_net=excluded.foreign_net,
                    inst_net=excluded.inst_net,
                    volume=excluded.volume,
                    vol_ma20=excluded.vol_ma20
                """,
                row,
            )


def get_stock_flow(trade_date: str):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM stock_flow WHERE trade_date=?", (_normalize_date(trade_date),)
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------- margin_flow ----------------

def upsert_margin_flow(trade_date: str, margin_balance: int, created_at: str):
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO margin_flow (trade_date, margin_balance, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(trade_date) DO UPDATE SET margin_balance=excluded.margin_balance
            """,
            (_normalize_date(trade_date), margin_balance, created_at),
        )


def get_recent_margin_flow(before_date: str, n: int):
    """최신 공표일 기준 n행 (design.md: 당일 데이터 없음이 정상)."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM margin_flow WHERE trade_date<=? ORDER BY trade_date DESC LIMIT ?",
            (_normalize_date(before_date), n),
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------- 추가: 코스닥 ----------------

def upsert_kosdaq_flow(row: dict):
    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO kosdaq_flow
                (trade_date, indiv_net, foreign_net, inst_net, prog_arb_net, prog_nonarb_net, created_at)
            VALUES
                (:trade_date, :indiv_net, :foreign_net, :inst_net, :prog_arb_net, :prog_nonarb_net, :created_at)
            """,
            row,
        )


def get_recent_kosdaq_flow(before_date: str, n: int):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM kosdaq_flow WHERE trade_date<=? ORDER BY trade_date DESC LIMIT ?",
            (_normalize_date(before_date), n),
        ).fetchall()
        return [dict(r) for r in rows]


def upsert_kosdaq_margin(trade_date: str, margin_balance: int, created_at: str):
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO kosdaq_margin (trade_date, margin_balance, created_at) VALUES (?, ?, ?)",
            (_normalize_date(trade_date), margin_balance, created_at),
        )


def get_recent_kosdaq_margin(before_date: str, n: int):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM kosdaq_margin WHERE trade_date<=? ORDER BY trade_date DESC LIMIT ?",
            (_normalize_date(before_date), n),
        ).fetchall()
        return [dict(r) for r in rows]


# ---------------- market_signal ----------------

def upsert_market_signal(trade_date: str, s1, s2, s4, s5, verdict, top_stocks, detail):
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO market_signal
                (trade_date, s1_inst, s2_foreign_prog, s4_margin_alert, s5_event_day,
                 verdict, top_stocks, detail)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date) DO UPDATE SET
                s1_inst=excluded.s1_inst,
                s2_foreign_prog=excluded.s2_foreign_prog,
                s4_margin_alert=excluded.s4_margin_alert,
                s5_event_day=excluded.s5_event_day,
                verdict=excluded.verdict,
                top_stocks=excluded.top_stocks,
                detail=excluded.detail
            """,
            (
                _normalize_date(trade_date),
                int(s1), int(s2), int(s4), int(s5),
                verdict,
                json.dumps(top_stocks, ensure_ascii=False),
                json.dumps(detail, ensure_ascii=False),
            ),
        )


# 추가
def is_notified(trade_date: str) -> bool:
    with get_conn() as conn:
        return conn.execute(
            "SELECT 1 FROM market_flow WHERE trade_date=? AND status='notified'", (_normalize_date(trade_date),)
        ).fetchone() is not None


# 추가
def latest_signal_date():
    with get_conn() as conn:
        return conn.execute("SELECT MAX(trade_date) FROM market_signal").fetchone()[0]


# 추가
def signal_date_before(trade_date: str):
    with get_conn() as conn:
        return conn.execute(
            "SELECT MAX(trade_date) FROM market_signal WHERE trade_date<?", (_normalize_date(trade_date),)
        ).fetchone()[0]


def get_market_signal(trade_date: str):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM market_signal WHERE trade_date=?", (_normalize_date(trade_date),)
        ).fetchone()
        return dict(row) if row else None
