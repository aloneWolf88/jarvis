# -*- coding: utf-8 -*-
"""브리핑의 표를 PNG 그림으로 만든다. 글꼴이 없거나 실패하면 None → 글자 브리핑으로 보낸다."""
import io
import logging

from . import config, templates

logger = logging.getLogger(__name__)

# 삭제: HEADERS = ["시장", "외국인", "기관", "개인", "비차익", "차익", "신용잔고", "판정", "연속", "방향"]
# 삭제: UP, DOWN, BLACK = (210, 30, 30), (20, 80, 200), (20, 20, 20)  # 순매수 빨강, 순매도 파랑
# 추가: 어두운 디자인 (참고: VoltAgent/awesome-design-md 의 binance). 순매수 빨강, 순매도 파랑은 유지
HEADERS = ["", "개인", "기관", "외국인", "비차익", "차익", "신용잔고", "기관 3일", "외인 매수", "판정"]  # 수정: 연속 → 기관 3일, 방향 → 외인 매수
BG, CARD, LINE = "#0b0e11", "#1e2329", "#2b3139"
INK, BODY, MUTED, OFF = "#ffffff", "#eaecef", "#929aa5", "#707a8a"
ACCENT, ON_ACCENT, UP, DOWN = "#fcd535", "#181a20", "#f6465d", "#4f93ff"


def _row(name: str, data: dict, verdict: str, s1, s2, margin: dict) -> list:
    def money(key):
        value = data.get(key)
        color = BODY if not value else UP if value > 0 else DOWN
        return ("-" if value is None else templates._fmt_eok(value)), color

    balance = (margin or {}).get("margin_balance")
    streak = ("O" if s1 else "X") if data.get("s1_ok", True) else "-"
    return [
        (name, INK),
        *(money(k) for k in ("indiv_net", "inst_net", "foreign_net", "prog_nonarb_net", "prog_arb_net")),
        ("-" if balance is None else f"{round(balance / 100_000_000):,}", BODY),
        (streak, ACCENT if streak == "O" else OFF),
        ("O" if s2 else "X", ACCENT if s2 else OFF),
        (templates.VERDICT_KR.get(verdict, verdict), {"BUY_BIAS": ACCENT, "CAUTION": UP}.get(verdict, LINE)),  # 색 = 버튼 배경
    ]


def _rows(signal_row: dict, detail: dict) -> list:
    rows = [_row("코스피", detail, signal_row["verdict"], signal_row.get("s1_inst"),
                 signal_row.get("s2_foreign_prog"), detail.get("margin_latest"))]
    kq = detail.get("kosdaq")
    if kq:
        rows.append(_row("코스닥", kq, kq["verdict"], kq["s1"], kq["s2"], kq["margin_latest"]))
    else:
        rows.append([("코스닥", INK)] + [("-", OFF)] * (len(HEADERS) - 2) + [("자료 없음", LINE)])
    return rows


def render(trade_date: str, signal_row: dict, detail: dict):
    """PNG bytes. 그릴 수 없으면 None."""
    return render_sections([(trade_date, signal_row, detail)])


def render_sections(sections: list):
    """[(제목, signal_row, detail)] 를 위아래로 그린다."""
    try:
        from PIL import Image, ImageDraw, ImageFont

        path = next((p for p in config.FONT_PATHS if p and p.is_file()), None)
        if path is None:
            logger.warning("한글 글꼴이 없어 표 그림을 만들지 않음 (MARKET_FONT 로 지정 가능)")
            return None
        # 삭제: font, title = ImageFont.truetype(str(path), 28), ImageFont.truetype(str(path), 32)
        bold = next((p for p in config.FONT_BOLD_PATHS if p.is_file()), path)  # 추가

        def font(size, strong=False):  # 추가
            return ImageFont.truetype(str(bold if strong else path), size)


        tables = [(title_, _rows(signal_row, detail), detail.get("margin_latest"))
                  for title_, signal_row, detail in sections]
        # 삭제: 밝은 표 디자인
        # everything = [r for _, rows, _ in tables for r in rows]
        # widths = [int(max(font.getlength(str(c)) for c in [h] + [r[i][0] for r in everything])) + 28
        #           for i, h in enumerate(HEADERS)]
        # row_h, pad, head_h, note_h, gap = 52, 20, 56, 40, 24
        # width = max(sum(widths), *(int(title.getlength(f"시장 브리핑 {t}")) for t, _, _ in tables)) + pad * 2
        # height = pad * 2 + sum(head_h + row_h * (len(rows) + 1) + note_h for _, rows, _ in tables) + gap * (len(tables) - 1)
        # image = Image.new("RGB", (width, height), "white")
        # draw = ImageDraw.Draw(image)
        # y0 = pad
        # for name, rows, margin in tables:
        #     draw.text((pad, y0), f"시장 브리핑 {name}", font=title, fill=BLACK)
        #     top = y0 + head_h
        #     draw.rectangle([pad, top, pad + sum(widths), top + row_h], fill=(235, 238, 242))
        #     for n, row in enumerate([[(h, BLACK) for h in HEADERS]] + rows):
        #         x, y = pad, top + row_h * n
        #         for i, (text, color) in enumerate(row):
        #             # 머리글과 글자 열은 가운데, 금액 열은 오른쪽 정렬
        #             free = widths[i] - font.getlength(text)
        #             offset = free - 14 if n and 1 <= i <= 6 else free / 2
        #             draw.text((x + offset, y + 9), text, font=font, fill=color)
        #             x += widths[i]
        #         draw.line([pad, y + row_h, pad + sum(widths), y + row_h], fill=(200, 200, 200))
        #     note = "단위: 억 원" + (f" · 신용잔고 {margin['trade_date'][5:]} 기준" if margin else "")
        #     draw.text((pad, top + row_h * (len(rows) + 1) + 8), note, font=font, fill=(110, 110, 110))
        #     y0 = top + row_h * (len(rows) + 1) + note_h + gap
        # 추가: 어두운 카드 디자인
        f_title, f_date, f_state, f_head = font(40, True), font(30, True), font(22, True), font(29, True)  # 수정: 모두 볼드, 머리글 23 → 29
        f_value, f_balance, f_pill, f_note = font(30, True), font(30, True), font(25, True), font(22, True)  # 수정: 모두 볼드
        margin_out, pad, title_h, head_h, row_h, note_h = 24, 28, 88, 66, 78, 62  # 수정: 머리글 높이 58 → 66
        cell_fonts = [f_value] * 6 + [f_balance, f_value, f_value, f_pill]
        extra = [20] + [28] * 6 + [28, 28, 56]  # 열 사이 여백, 마지막은 버튼 여백
        widths = [int(max(f_head.getlength(h), *(cell_fonts[i].getlength(r[i][0]) for _, rows, _ in tables for r in rows)))
                  + extra[i] for i, h in enumerate(HEADERS)]
        right = margin_out + pad * 2 + sum(widths)
        block_h = [title_h + head_h + row_h * len(rows) + 8 + note_h for _, rows, _ in tables]
        image = Image.new("RGB", (right + margin_out, margin_out * 2 + sum(block_h)), BG)
        draw = ImageDraw.Draw(image)
        y0 = margin_out
        for (name, rows, margin), height in zip(tables, block_h):
            day, _, state = name.partition(" ")  # "12-24 잠정 10:04" → 날짜 / 상태
            state = state or "확정"
            x, mid = margin_out + 4, y0 + 40
            draw.text((x, mid), "시장 브리핑", font=f_title, fill=INK, anchor="lm")
            x += f_title.getlength("시장 브리핑") + 20
            draw.text((x, mid + 3), day, font=f_date, fill=MUTED, anchor="lm")
            x += f_date.getlength(day) + 20
            w = f_state.getlength(state) + 32
            draw.rounded_rectangle([x, mid - 19, x + w, mid + 21], 20, outline=ACCENT, width=2)
            draw.text((x + w / 2, mid + 1), state, font=f_state, fill=ACCENT, anchor="mm")

            top = y0 + title_h
            bottom = top + head_h + row_h * len(rows) + 8
            draw.rounded_rectangle([margin_out, top, right, bottom], 20, fill=CARD, outline=LINE, width=2)
            lefts = [margin_out + pad + sum(widths[:i]) for i in range(len(widths))]
            for i, h in enumerate(HEADERS):
                money = 1 <= i <= 6
                at = lefts[i] + (widths[i] - 8 if money else widths[i] / 2 + (5 if i == 9 else 0))
                draw.text((at, top + 35), h, font=f_head, fill=INK, anchor="rm" if money else "mm")  # 수정: 회색 → 흰색
            for n, row in enumerate(rows):
                y = top + head_h + row_h * n
                mid = y + row_h / 2
                draw.line([margin_out + pad, y, right - pad, y], fill=LINE, width=2)
                for i, (text, color) in enumerate(row):
                    x, w = lefts[i], widths[i]
                    if i == 0:
                        draw.text((x, mid), text, font=f_value, fill=color, anchor="lm")
                    elif i <= 6:
                        draw.text((x + w - 8, mid), text, font=cell_fonts[i], fill=color, anchor="rm")
                    elif i <= 8:
                        draw.text((x + w / 2, mid), text, font=f_value, fill=color, anchor="mm")
                    else:
                        draw.rounded_rectangle([x + 10, mid - 24, x + w, mid + 24], 24, fill=color)
                        ink = {ACCENT: ON_ACCENT, UP: INK}.get(color, BODY)
                        draw.text((x + 5 + w / 2, mid), text, font=f_pill, fill=ink, anchor="mm")
            note = "단위 억 원" + (f"  ·  신용잔고 {margin['trade_date'][5:]} 기준" if margin else "") + "  ·  빨강 순매수, 파랑 순매도"
            draw.text((margin_out + 4, bottom + 26), note, font=f_note, fill=MUTED, anchor="lm")
            y0 += height
        out = io.BytesIO()
        image.save(out, "PNG")
        return out.getvalue()
    except Exception:
        logger.exception("표 그림 생성 실패")
        return None
