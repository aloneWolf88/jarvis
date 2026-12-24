# -*- coding: utf-8 -*-
"""브리핑의 표를 PNG 그림으로 만든다. 글꼴이 없거나 실패하면 None → 글자 브리핑으로 보낸다."""
import io
import logging

from . import config, templates

logger = logging.getLogger(__name__)

HEADERS = ["시장", "외국인", "기관", "개인", "비차익", "차익", "신용잔고", "판정", "연속", "방향"]
UP, DOWN, BLACK = (210, 30, 30), (20, 80, 200), (20, 20, 20)  # 순매수 빨강, 순매도 파랑


def _row(name: str, data: dict, verdict: str, s1, s2, margin: dict) -> list:
    def money(key):
        value = data.get(key)
        color = BLACK if not value else UP if value > 0 else DOWN
        return ("-" if value is None else templates._fmt_eok(value)), color

    balance = (margin or {}).get("margin_balance")
    streak = ("O" if s1 else "X") if data.get("s1_ok", True) else "-"
    return [
        (name, BLACK),
        *(money(k) for k in ("foreign_net", "inst_net", "indiv_net", "prog_nonarb_net", "prog_arb_net")),
        ("-" if balance is None else f"{round(balance / 100_000_000):,}", BLACK),
        (templates.VERDICT_KR.get(verdict, verdict), UP if verdict == "BUY_BIAS" else BLACK),
        (streak, BLACK),
        ("O" if s2 else "X", BLACK),
    ]


def _rows(signal_row: dict, detail: dict) -> list:
    rows = [_row("코스피", detail, signal_row["verdict"], signal_row.get("s1_inst"),
                 signal_row.get("s2_foreign_prog"), detail.get("margin_latest"))]
    kq = detail.get("kosdaq")
    if kq:
        rows.append(_row("코스닥", kq, kq["verdict"], kq["s1"], kq["s2"], kq["margin_latest"]))
    else:
        rows.append([("코스닥", BLACK)] + [("-", BLACK)] * (len(HEADERS) - 1))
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
        font, title = ImageFont.truetype(str(path), 28), ImageFont.truetype(str(path), 32)

        tables = [(title_, _rows(signal_row, detail), detail.get("margin_latest"))
                  for title_, signal_row, detail in sections]
        everything = [r for _, rows, _ in tables for r in rows]
        widths = [int(max(font.getlength(str(c)) for c in [h] + [r[i][0] for r in everything])) + 28
                  for i, h in enumerate(HEADERS)]
        row_h, pad, head_h, note_h, gap = 52, 20, 56, 40, 24
        width = max(sum(widths), *(int(title.getlength(f"시장 브리핑 {t}")) for t, _, _ in tables)) + pad * 2
        height = pad * 2 + sum(head_h + row_h * (len(rows) + 1) + note_h for _, rows, _ in tables) + gap * (len(tables) - 1)
        image = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(image)
        y0 = pad
        for name, rows, margin in tables:
            draw.text((pad, y0), f"시장 브리핑 {name}", font=title, fill=BLACK)
            top = y0 + head_h
            draw.rectangle([pad, top, pad + sum(widths), top + row_h], fill=(235, 238, 242))
            for n, row in enumerate([[(h, BLACK) for h in HEADERS]] + rows):
                x, y = pad, top + row_h * n
                for i, (text, color) in enumerate(row):
                    # 머리글과 글자 열은 가운데, 금액 열은 오른쪽 정렬
                    free = widths[i] - font.getlength(text)
                    offset = free - 14 if n and 1 <= i <= 6 else free / 2
                    draw.text((x + offset, y + 9), text, font=font, fill=color)
                    x += widths[i]
                draw.line([pad, y + row_h, pad + sum(widths), y + row_h], fill=(200, 200, 200))
            note = "단위: 억 원" + (f" · 신용잔고 {margin['trade_date'][5:]} 기준" if margin else "")
            draw.text((pad, top + row_h * (len(rows) + 1) + 8), note, font=font, fill=(110, 110, 110))
            y0 = top + row_h * (len(rows) + 1) + note_h + gap
        out = io.BytesIO()
        image.save(out, "PNG")
        return out.getvalue()
    except Exception:
        logger.exception("표 그림 생성 실패")
        return None
