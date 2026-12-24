# -*- coding: utf-8 -*-
"""오늘 장중(잠정) 값. KRX 에서 바로 받아 판정만 하고 저장하지 않는다."""
import datetime
import logging
import os

from . import collector, config, db, rules

logger = logging.getLogger(__name__)
OPEN_AT = datetime.time(9, 20)  # KRX 값은 20분 안팎 늦게 나온다


def is_open(now: datetime.datetime) -> bool:
    return now.weekday() < 5 and now.time() >= OPEN_AT


def _load_account():
    """Windows: 계정 등록 전에 뜬 봇은 환경변수가 없으므로 사용자 환경변수를 직접 읽는다."""
    if os.name != "nt":
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        for name in ("KRX_ID", "KRX_PW"):
            if not os.environ.get(name):
                try:
                    os.environ[name] = winreg.QueryValueEx(key, name)[0]
                except OSError:
                    pass


def _reset_session():
    """다른 곳에서 로그인해 세션이 끊긴 경우, 다음 호출에서 다시 로그인하게 한다."""
    try:
        from pykrx.website.comm import auth
        auth.set_auth_session(None)
    except ImportError:
        pass


def _judge(market: str, mkt_id: str, margin_fn, today: datetime.date, s5: bool):
    """한 시장의 오늘 값과 판정. 오늘 자료가 없으면(휴장) None."""
    start = today - datetime.timedelta(days=config.MARKET_DAYS)
    investors = collector.fetch_investor_range(start.strftime("%Y%m%d"), today.strftime("%Y%m%d"), market)
    day = today.isoformat()
    if day not in investors:
        return None
    program = collector.fetch_program_trading(today.strftime("%Y%m%d"), mkt_id)
    rows = [{**investors[d], **(program if d == day else {})} for d in sorted(investors, reverse=True)]
    margin = margin_fn(day, 6)
    oldest = today - datetime.timedelta(days=config.MARGIN_MAX_AGE)
    if margin and margin[0]["trade_date"] < oldest.isoformat():
        margin = []
    s1 = rules.s1_inst_streak(rows, n=config.STREAK_N)
    s2 = rules.s2_foreign_direction(rows[0])
    s4 = rules.s4_margin_surge(margin, x=config.MARGIN_SURGE_X)
    return {
        **rows[0],
        "verdict": rules.compute_verdict(s1, s2, s4, s5),
        "s1": s1, "s2": s2, "s4": s4, "s1_ok": len(rows) > config.STREAK_N,
        "inst_recent": [r["inst_net"] for r in rows[:config.STREAK_N]][::-1],
        "margin_latest": margin[0] if margin else None,
    }


def today(now: datetime.datetime):
    """(signal_row, detail) — 저장된 브리핑과 같은 모양. 휴장이면 None. 실패하면 CollectError."""
    _load_account()
    db.init_schema()
    day = now.date()
    s5 = rules.s5_event_day(day.isoformat())
    for attempt in (1, 2):
        try:
            kospi = _judge("KOSPI", config.KRX_MKT_ID, db.get_recent_margin_flow, day, s5)
            break
        except collector.CollectError:
            if attempt == 2:
                raise
            _reset_session()
    if kospi is None:
        return None
    try:
        kosdaq = _judge("KOSDAQ", config.KRX_MKT_ID_KOSDAQ, db.get_recent_kosdaq_margin, day, s5)
    except collector.CollectError as e:
        logger.warning("코스닥 잠정값 없음: %s", e)
        kosdaq = None
    signal_row = {"verdict": kospi["verdict"], "s1_inst": kospi["s1"], "s2_foreign_prog": kospi["s2"],
                  "s4_margin_alert": kospi["s4"], "s5_event_day": s5}
    return signal_row, {**kospi, "kosdaq": kosdaq}
