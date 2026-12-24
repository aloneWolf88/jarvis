# -*- coding: utf-8 -*-
"""batch2: status='collected' 대상 신호 계산 -> market_signal 저장, status='analyzed' 전환
(design.md 4장)
"""
import datetime  # 추가

from . import config, db, rules


class SignalError(Exception):
    pass


# 추가
def _kosdaq(trade_date: str, s5: bool):
    """코스닥 판정. 코스피와 같은 규칙. 당일 자료가 없으면 None."""
    rows = db.get_recent_kosdaq_flow(trade_date, config.STREAK_N + 1)
    if not rows or rows[0]["trade_date"] != trade_date:
        return None
    margin = db.get_recent_kosdaq_margin(trade_date, 6)
    oldest = datetime.date.fromisoformat(trade_date) - datetime.timedelta(days=config.MARGIN_MAX_AGE)
    if margin and margin[0]["trade_date"] < oldest.isoformat():
        margin = []
    wow_ok = len(margin) >= 6 and bool(margin[5]["margin_balance"])
    s1 = rules.s1_inst_streak(rows, n=config.STREAK_N)
    s2 = rules.s2_foreign_direction(rows[0])
    s4 = rules.s4_margin_surge(margin, x=config.MARGIN_SURGE_X)
    return {
        **{k: rows[0][k] for k in ("foreign_net", "inst_net", "indiv_net", "prog_arb_net", "prog_nonarb_net")},
        "verdict": rules.compute_verdict(s1, s2, s4, s5),
        "s1": s1, "s2": s2, "s4": s4, "s1_ok": len(rows) > config.STREAK_N,
        "inst_recent": [r["inst_net"] for r in rows[:config.STREAK_N]][::-1],  # 추가: 해설용, 과거 → 당일
        "margin_latest": margin[0] if margin else None,
        "margin_wow": margin[0]["margin_balance"] / margin[5]["margin_balance"] - 1 if wow_ok else None,
    }


def process(trade_date: str):
    # 수정: YYYYMMDD로 들어와도 YYYY-MM-DD로 정규화 후 이후 로직 전체에서 일관 사용
    # (기존 trade_date.replace("/", "-")는 YYYYMMDD -> YYYY-MM-DD 변환을 못 해
    #  collector.run() 결과를 그대로 넘기면 항상 SignalError가 나던 버그.
    #  또한 정규화 전 값을 rules.s5_event_day에 넘기면 date.fromisoformat()에서 크래시도 발생했음)
    trade_date = db.normalize_date(trade_date)
    market_rows = db.get_recent_market_flow(trade_date, config.STREAK_N + 1)
    if not market_rows or market_rows[0]["trade_date"] != trade_date:
        raise SignalError(f"market_flow에 {trade_date} 데이터 없음 (collector 먼저 실행 필요)")

    today_row = market_rows[0]

    s1 = rules.s1_inst_streak(market_rows, n=config.STREAK_N)
    s2 = rules.s2_foreign_direction(today_row)

    margin_rows = db.get_recent_margin_flow(trade_date, 6)
    # 추가: 오래된 신용잔고는 쓰지 않음
    oldest = datetime.date.fromisoformat(trade_date) - datetime.timedelta(days=config.MARGIN_MAX_AGE)
    if margin_rows and margin_rows[0]["trade_date"] < oldest.isoformat():
        margin_rows = []
    s4_ok = len(margin_rows) >= 6 and bool(margin_rows[5]["margin_balance"])  # 추가
    s4 = rules.s4_margin_surge(margin_rows, x=config.MARGIN_SURGE_X)

    s5 = rules.s5_event_day(trade_date)

    verdict = rules.compute_verdict(s1, s2, s4, s5)

    top_stocks = []
    if verdict == "BUY_BIAS":
        stock_rows = db.get_stock_flow(trade_date)
        top_stocks = rules.compute_top_stocks(stock_rows, max_n=config.TOP_STOCKS_MAX)

    detail = {
        "foreign_net": today_row.get("foreign_net"),
        "inst_net": today_row.get("inst_net"),
        "indiv_net": today_row.get("indiv_net"),
        "prog_arb_net": today_row.get("prog_arb_net"),
        "prog_nonarb_net": today_row.get("prog_nonarb_net"),
        "margin_latest": margin_rows[0] if margin_rows else None,
        "margin_wow": margin_rows[0]["margin_balance"] / margin_rows[5]["margin_balance"] - 1 if s4_ok else None,  # 추가
        "s1_ok": len(market_rows) > config.STREAK_N,  # 추가: 기관 연속 판정에 필요한 날짜 수 확보 여부
        "kosdaq": _kosdaq(trade_date, s5),  # 추가
        "inst_recent": [r["inst_net"] for r in market_rows[:config.STREAK_N]][::-1],  # 추가: 해설용, 과거 → 당일
    }

    db.upsert_market_signal(trade_date, s1, s2, s4, s5, verdict, top_stocks, detail)
    db.set_market_flow_status(trade_date, "analyzed")

    return {"trade_date": trade_date, "verdict": verdict, "top_stocks": top_stocks}
