# -*- coding: utf-8 -*-
"""batch3: status='analyzed' 대상 브리핑 렌더 + Telegram 전송 -> status='notified'
(design.md 4장, 9장 검증 정책)

기존 jarvis telegram_bot.py의 전송 함수를 재사용한다고 가정.
프로젝트의 실제 전송 함수명이 다르면 send_telegram_message import 경로만 교체하면 됨.
"""
import json

from . import db, templates


class NotifyError(Exception):
    pass


# 삭제: 자료가 부족해도 0% 로 표시됨 → signal.py 가 detail 에 저장한 값을 사용
# def _compute_margin_wow(margin_rows: list) -> float:
#     """margin_rows: 최신순. 5거래일 전 대비 변화율."""
#     if len(margin_rows) < 6:
#         return 0.0
#     latest, base = margin_rows[0]["margin_balance"], margin_rows[5]["margin_balance"]
#     if not latest or not base:
#         return 0.0
#     return latest / base - 1


def build_message(trade_date: str) -> str:
    trade_date = db.normalize_date(trade_date)  # 추가: 브리핑 문구에 표시되는 날짜 포맷 통일
    signal_row = db.get_market_signal(trade_date)
    if not signal_row:
        raise NotifyError(f"market_signal에 {trade_date} 데이터 없음 (signal.py 먼저 실행 필요)")

    signal_row["top_stocks"] = json.loads(signal_row["top_stocks"] or "[]")
    detail = json.loads(signal_row["detail"] or "{}")

    # 삭제: margin_rows = db.get_recent_margin_flow(trade_date, 6)
    # 삭제: margin_row = margin_rows[0] if margin_rows else None
    # 삭제: margin_wow = _compute_margin_wow(margin_rows)
    margin_row, margin_wow = detail.get("margin_latest"), detail.get("margin_wow")  # 추가

    try:
        return templates.render_briefing(trade_date, signal_row, margin_row, detail, margin_wow)
    except Exception as e:  # 템플릿 렌더 실패 -> 원시 수치 fallback (design.md 9장)
        return (
            f"[market 브리핑 렌더 실패 - 원시 데이터]\n{trade_date}\n"
            f"verdict={signal_row.get('verdict')}\ndetail={detail}\n(error: {e})"
        )


def run(trade_date: str, send_fn):
    """send_fn(text: str) -> None : 기존 jarvis telegram_bot.py의 전송 함수를 주입받아 사용."""
    message = build_message(trade_date)
    # 삭제: send_fn(message)
    if send_fn(message) is False:  # 추가: 발송에 실패하면 완료로 기록하지 않음
        raise NotifyError("텔레그램 발송 실패")
    db.set_market_flow_status(trade_date, "notified")
    return message
