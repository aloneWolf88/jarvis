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
    # 삭제: verdict = signal_row["verdict"]
    # 삭제: verdict_kr = VERDICT_KR.get(verdict, verdict)

    # 삭제: alerts = []
    # 삭제: if signal_row.get("s4_margin_alert"):
    # 삭제:     alerts.append("⚠️ 신용잔고 급증 (과열 경계)")
    # 삭제: if signal_row.get("s5_event_day"):
    # 삭제:     alerts.append("⚠️ 만기일/분기말 전후 (신호 감쇠)")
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
    # 삭제: def mark(value, ok=True):
    # 삭제:     return ("O" if value else "X") if ok else "자료 부족"

    # 삭제: if margin_row:
    # 삭제:     change = "5거래일 비교 자료 부족" if margin_wow is None else f"{margin_wow:+.1%}"
    # 삭제:     margin = f"신용잔고 {round(margin_row['margin_balance'] / 100_000_000):,}억 ({change}) ※{margin_row['trade_date'][5:]} 기준"
    # 삭제: else:
    # 삭제:     margin = "신용잔고 미반영 (최근 자료 없음)"
    # 삭제: lines = [
    # 삭제:     f"📊 시장 브리핑 {trade_date}",
    # 삭제:     f"판정: {verdict_kr}",
    # 삭제:     "",
    # 삭제:     "[코스피 순매수]",
    # 삭제:     f"외국인 {_fmt_eok(detail.get('foreign_net'))}억 | 기관 {_fmt_eok(detail.get('inst_net'))}억 | 개인 {_fmt_eok(detail.get('indiv_net'))}억",
    # 삭제:     f"비차익 {_fmt_eok(detail.get('prog_nonarb_net'))}억 | 차익 {_fmt_eok(detail.get('prog_arb_net'))}억",
    # 삭제:     margin,
    # 삭제:     "",
    # 삭제:     "[신호]",
    # 삭제:     f"기관 연속 순매수: {mark(signal_row.get('s1_inst'), detail.get('s1_ok', True))}",
    # 삭제:     f"외국인 방향성: {mark(signal_row.get('s2_foreign_prog'))}",
    # 삭제:     *alerts,
    # 삭제: ]
    # 추가: 코스피·코스닥을 같은 모양으로 표시
    def mark(value, ok=True):
        return ("O" if value else "X") if ok else "자료 부족"

    # 추가: 판정 이유 (rules.compute_verdict 와 같은 순서)
    def reason(s1, s2, s4):
        if signal_row.get("s5_event_day"):
            return "만기일/분기말 전후라 신호를 쓰지 않음"
        if s4:
            return "신용잔고가 5거래일 전보다 5% 이상 늘어남"
        if s1 and s2:
            return "아래 두 신호를 모두 충족"
        return "아래 두 신호를 모두 충족하지 못함"

    def block(name, data, verdict, s1, s2, s4, margin_row, margin_wow):
        if margin_row:
            change = "5거래일 비교 자료 부족" if margin_wow is None else f"{margin_wow:+.1%}"
            margin = f"신용잔고 {round(margin_row['margin_balance'] / 100_000_000):,}억 ({change}) ※{margin_row['trade_date'][5:]} 기준"
        else:
            margin = "신용잔고 미반영 (최근 자료 없음)"
        out = [
            f"[{name}] 판정: {VERDICT_KR.get(verdict, verdict)}",
            f"  → {reason(s1, s2, s4)}",  # 추가: 판정 이유
            f"개인 {_fmt_eok(data.get('indiv_net'))}억 | 기관 {_fmt_eok(data.get('inst_net'))}억 | 외국인 {_fmt_eok(data.get('foreign_net'))}억",
            f"비차익 {_fmt_eok(data.get('prog_nonarb_net'))}억 | 차익 {_fmt_eok(data.get('prog_arb_net'))}억",
            margin,
            # 삭제: f"기관 연속 순매수: {mark(s1, ...)} | 외국인 방향성: {mark(s2)}",
            # 추가: 신호마다 조건과 실제 값을 함께 표시
            "",
            f"기관 연속 순매수: {mark(s1, data.get('s1_ok', True))}",
            "  조건: 3일 연속 순매수, 당일이 전날보다 큼",
            "  값: " + (" → ".join(f"{_fmt_eok(v)}억" for v in data.get("inst_recent") or []) or "없음"),
            f"외인 매수: {mark(s2)}",  # 수정: 외국인 방향성 → 외인 매수
            "  조건: 외국인·비차익 순매수 모두 플러스",
            f"  값: 외국인 {_fmt_eok(data.get('foreign_net'))}억, 비차익 {_fmt_eok(data.get('prog_nonarb_net'))}억",
        ]
        if s4:
            out.append("⚠️ 신용잔고 급증 (과열 경계)")
        return out

    lines = [f"📊 시장 브리핑 {trade_date}", ""]
    lines += block("코스피", detail, signal_row["verdict"], signal_row.get("s1_inst"),
                   signal_row.get("s2_foreign_prog"), signal_row.get("s4_margin_alert"), margin_row, margin_wow)
    kq = detail.get("kosdaq")
    lines.append("")
    if kq:
        lines += block("코스닥", kq, kq["verdict"], kq["s1"], kq["s2"], kq["s4"], kq["margin_latest"], kq["margin_wow"])
    else:
        lines.append("[코스닥] 자료 없음")
    if signal_row.get("s5_event_day"):
        lines += ["", "⚠️ 만기일/분기말 전후 (신호 감쇠)"]
    top_stocks = signal_row.get("top_stocks") or []
    if top_stocks:
        lines += ["", "[자금 집중 종목]"]
        lines += [f"- {s['name']}({s['ticker']}) | 외인+기관 {_fmt_eok((s['foreign_net'] or 0) + (s['inst_net'] or 0))}억"
                  for s in top_stocks]
    # 삭제: text = "\n".join(lines + ["", f"※ {DISCLAIMER}"])
    text = "\n".join(lines + ["", "O = 조건 충족, X = 미충족 (금액 크기는 보지 않음)", f"※ {DISCLAIMER}"])  # 수정
    return text


# 추가: 시장별 해설 줄
def _explain_blocks(signal_row: dict, detail: dict) -> list:
    def mark(value, ok=True):
        return ("O" if value else "X") if ok else "자료 부족"

    def block(name, data, verdict, s1, s2, s4):
        if signal_row.get("s5_event_day"):
            why = "만기일/분기말 전후라 신호를 쓰지 않음"
        elif s4:
            why = "신용잔고가 5거래일 전보다 5% 이상 늘어남"
        elif s1 and s2:
            why = "두 신호 모두 충족"
        else:
            why = "두 신호를 모두 충족하지 못함"
        recent = " → ".join(_fmt_eok(v) for v in data.get("inst_recent") or []) or "없음"
        return [
            f"■ {name}: {VERDICT_KR.get(verdict, verdict)} ({why})",
            f"- 기관 3일 {mark(s1, data.get('s1_ok', True))}: {recent}",
            f"- 외인 매수 {mark(s2)}: 외국인 {_fmt_eok(data.get('foreign_net'))}, 비차익 {_fmt_eok(data.get('prog_nonarb_net'))}",
        ]

    lines = block("코스피", detail, signal_row["verdict"], signal_row.get("s1_inst"),
                  signal_row.get("s2_foreign_prog"), signal_row.get("s4_margin_alert"))
    kq = detail.get("kosdaq")
    lines += block("코스닥", kq, kq["verdict"], kq["s1"], kq["s2"], kq["s4"]) if kq else ["■ 코스닥: 자료 없음"]
    return lines


_CONDITIONS = [
    "",
    "[조건] O = 충족, X = 미충족",
    "기관 3일: 기관이 3일 연속 순매수, 당일이 전날보다 큼",
    "외인 매수: 외국인·비차익 모두 순매수",
    "",
    f"※ {DISCLAIMER}",
]


# 추가: 표 그림 아래에 붙는 해설 (사진 설명은 1024자 이내)
def render_explanation(trade_date: str, signal_row: dict, detail: dict) -> str:
    lines = [f"📊 시장 브리핑 {trade_date}", "", "[해설] (단위: 억)"]
    return "\n".join(lines + _explain_blocks(signal_row, detail) + _CONDITIONS)


# 추가: 확정 / 잠정을 나눈 해설. sections: [(제목, signal_row, detail)]
def render_compare(sections: list) -> str:
    lines = ["📊 시장 브리핑 (단위: 억)"]
    for title, signal_row, detail in sections:
        lines += ["", f"▶ {title}"] + _explain_blocks(signal_row, detail)
    if any("잠정" in title for title, _, _ in sections):
        lines += ["", "잠정 = 장중 지연값. 당일 금액이 작아 '기관 3일'은 X가 나오기 쉬움"]
    return "\n".join(lines + _CONDITIONS)
