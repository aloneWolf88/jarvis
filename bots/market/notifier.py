# -*- coding: utf-8 -*-
"""batch3: status='analyzed' 대상 브리핑 렌더 + Telegram 전송 -> status='notified'
(design.md 4장, 9장 검증 정책)

기존 jarvis telegram_bot.py의 전송 함수를 재사용한다고 가정.
프로젝트의 실제 전송 함수명이 다르면 send_telegram_message import 경로만 교체하면 됨.
"""
import json
import logging  # 추가

import requests  # 추가
import yaml  # 추가

from . import config, db, table, templates  # 수정

logger = logging.getLogger(__name__)  # 추가
CAPTION_LIMIT = 1024  # 추가: 텔레그램 사진 설명 길이 제한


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


# 추가
def build_report(trade_date: str):
    """(글, 표 그림 PNG). 그림을 못 만들면 (전체 글자 브리핑, None)."""
    full = build_message(trade_date)
    day = db.normalize_date(trade_date)
    row = db.get_market_signal(day)
    detail = json.loads(row["detail"] or "{}")
    image = table.render(day, row, detail)
    if image is None:
        return full, None
    try:
        return templates.render_explanation(day, row, detail), image
    except Exception:
        logger.exception("해설 생성 실패")
        return full, None


# 추가
def send_telegram(text: str, image: bytes = None) -> bool:
    """config.yaml 의 telegram 설정으로 발송. 토큰이 든 URL·예외 내용은 로그에 남기지 않는다."""
    with open(config.CONFIG_YAML, encoding="utf-8") as f:
        telegram = (yaml.safe_load(f) or {}).get("telegram") or {}
    chats = telegram.get("allow_from") or []
    if not telegram.get("token") or not chats:
        logger.error("config.yaml 에 telegram token 또는 allow_from 없음")
        return False
    base = f"https://api.telegram.org/bot{telegram['token']}/"

    def post(method, **kwargs) -> bool:
        try:
            res = requests.post(base + method, timeout=config.SEND_TIMEOUT, **kwargs)
        except requests.RequestException as e:
            logger.error("텔레그램 %s 실패: %s", method, type(e).__name__)
            return False
        if res.status_code != 200:
            logger.error("텔레그램 %s 실패: HTTP %s", method, res.status_code)
        return res.status_code == 200

    ok = True
    for chat in chats:
        if image:
            fits = len(text) <= CAPTION_LIMIT
            sent = post("sendPhoto", data={"chat_id": str(chat), **({"caption": text} if fits else {})},
                        files={"photo": ("market.png", image, "image/png")})
            if sent and fits:
                continue
        ok = post("sendMessage", json={"chat_id": str(chat), "text": text[:4096]}) and ok  # 그림 실패 시 글은 보낸다
    return ok


def run(trade_date: str, send_fn):
    """send_fn(text, image=None) -> bool : 발송 함수를 주입받아 사용."""
    # 삭제: message = build_message(trade_date)
    message, image = build_report(trade_date)  # 추가
    # 삭제: send_fn(message)
    if send_fn(message, image) is False:  # 추가: 발송에 실패하면 완료로 기록하지 않음
        raise NotifyError("텔레그램 발송 실패")
    db.set_market_flow_status(trade_date, "notified")
    return message
