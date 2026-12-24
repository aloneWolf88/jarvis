# -*- coding: utf-8 -*-
"""Telegram 브리핑 템플릿 (design.md 8장)"""

VERDICT_KR = {
    "BUY_BIAS": "매수우위",
    "NEUTRAL": "중립",
    "CAUTION": "경계",
}

DISCLAIMER = "참고 지표이며 투자 판단·책임은 사용자에게 있음"


def _fmt_eok(won) -> str:
    """원 단위 -> 억 원 반올림 표기, +/- 부호 포함."""
    if won is None:
        return "N/A"
    eok = round(won / 100_000_000)
    return f"{eok:+,}"


def render_briefing(trade_date: str, signal_row: dict, margin_row: dict, detail: dict, margin_wow: float) -> str:
    verdict = signal_row["verdict"]
    verdict_kr = VERDICT_KR.get(verdict, verdict)

    alerts = []
    if signal_row.get("s4_margin_alert"):
        alerts.append("⚠️ 신용잔고 급증 (과열 경계)")
    if signal_row.get("s5_event_day"):
        alerts.append("⚠️ 만기일/분기말 전후 (신호 감쇠)")
    # 삭제: alerts_text = "\n".join(alerts)

    # 삭제:     top_stocks = signal_row.get("top_stocks") or []
    #     if top_stocks:
    #         lines = "\n".join(
    #             f"- {s['name']}({s['ticker']}) | 외인+기관 {_fmt_eok((s['foreign_net'] or 0) + (s['inst_net'] or 0))}억"
    #             for s in top_stocks
    #         )
    #     else:
    #         lines = "(해당 없음)"
    #
    #     margin_balance = margin_row.get("margin_balance") if margin_row else None
    #     margin_date = margin_row.get("trade_date") if margin_row else "N/A"
    #
    #     text = f"""📊 시장 브리핑 {trade_date}
    # 판정: {verdict_kr}
    #
    # [1층 시장]
    # 외국인 {_fmt_eok(detail.get('foreign_net'))}억 | 기관 {_fmt_eok(detail.get('inst_net'))}억 | 개인 {_fmt_eok(detail.get('indiv_net'))}억
    # 프로그램 비차익 {_fmt_eok(detail.get('prog_nonarb_net'))}억 (차익 {_fmt_eok(detail.get('prog_arb_net'))}억)
    # 신용잔고 {_fmt_eok(margin_balance)}억 ({margin_wow:+.1%}) ※{margin_date} 기준
    #
    # [신호]
    # 기관 연속 순매수: {'O' if signal_row.get('s1_inst') else 'X'} | 외국인 방향성: {'O' if signal_row.get('s2_foreign_prog') else 'X'}
    # {alerts_text}
    #
    # [자금 집중 종목]
    # {lines}
    #
    # ※ {DISCLAIMER}
    # """
    # 추가: 종목 칸은 있을 때만, 부족한 자료는 X 대신 "자료 부족"으로 표시
    def mark(value, ok=True):
        return ("O" if value else "X") if ok else "자료 부족"

    if margin_row:
        change = "5거래일 비교 자료 부족" if margin_wow is None else f"{margin_wow:+.1%}"
        margin = f"신용잔고 {round(margin_row['margin_balance'] / 100_000_000):,}억 ({change}) ※{margin_row['trade_date'][5:]} 기준"
    else:
        margin = "신용잔고 미반영 (최근 자료 없음)"
    lines = [
        f"📊 시장 브리핑 {trade_date}",
        f"판정: {verdict_kr}",
        "",
        "[코스피 순매수]",
        f"외국인 {_fmt_eok(detail.get('foreign_net'))}억 | 기관 {_fmt_eok(detail.get('inst_net'))}억 | 개인 {_fmt_eok(detail.get('indiv_net'))}억",
        f"비차익 {_fmt_eok(detail.get('prog_nonarb_net'))}억 | 차익 {_fmt_eok(detail.get('prog_arb_net'))}억",
        margin,
        "",
        "[신호]",
        f"기관 연속 순매수: {mark(signal_row.get('s1_inst'), detail.get('s1_ok', True))}",
        f"외국인 방향성: {mark(signal_row.get('s2_foreign_prog'))}",
        *alerts,
    ]
    top_stocks = signal_row.get("top_stocks") or []
    if top_stocks:
        lines += ["", "[자금 집중 종목]"]
        lines += [f"- {s['name']}({s['ticker']}) | 외인+기관 {_fmt_eok((s['foreign_net'] or 0) + (s['inst_net'] or 0))}억"
                  for s in top_stocks]
    text = "\n".join(lines + ["", f"※ {DISCLAIMER}"])
    return text
