# -*- coding: utf-8 -*-
"""청약 알림 그림(PNG) 두 장. 값은 notify 가 넘기고 여기서는 그리기만 한다. 실패하면 None → 글자 알림.

디자인 참고: ai-relay/design 의 binance. 상승 빨강, 하락 파랑, 경고 주황.
텔레그램이 그림을 화면 폭에 맞추므로, 폭을 좁게 하고 두 장으로 나눠 글자를 크게 보이게 한다.
"""
import io
import logging

from bots.market.config import FONT_BOLD_PATHS, FONT_PATHS

logger = logging.getLogger(__name__)

BG, CARD, LINE, INK, BODY, SUB = "#0b0e11", "#1e2329", "#2b3139", "#ffffff", "#eaecef", "#d5dae1"
ACCENT, ON_ACCENT, UP, DOWN, WARN, EMPTY = "#fcd535", "#181a20", "#f6465d", "#4f93ff", "#ff9f43", "#3b444f"
WIDTH, MARGIN, PAD, ROW = 760, 20, 26, 66
MIN_SIZE = 28  # 긴 이름을 줄일 때 가장 작은 글자. 그래도 넘치면 끝을 자른다
LEVELS = {"상": (3, ACCENT), "중": (2, BODY), "하": (1, WARN)}


def render(data: dict):
    """그림 목록 [종목·점검, 닮은 종목·배정].
    data: name, dates, grade, stats[(이름,값)], items[(항목,값,상중하)], similar[(종목,시총,시초가,종가)],
    rivals[문구], allot[(증거금, 주식 수...)], notes[문구]"""
    try:
        return _draw(data)
    except Exception:
        logger.exception("청약 알림 그림 생성 실패")
        return None


def _draw(data: dict):
    from PIL import Image, ImageDraw, ImageFont

    path = next((p for p in (*FONT_BOLD_PATHS, *FONT_PATHS) if p.is_file()), None)
    if path is None:
        logger.warning("한글 글꼴이 없어 청약 알림 그림을 만들지 않음")
        return None
    fonts = {}

    def font(size):
        return fonts.setdefault(size, ImageFont.truetype(str(path), size))

    def canvas():
        page = Image.new("RGB", (WIDTH, 2000), BG)
        return page, ImageDraw.Draw(page)

    def png(page, height):
        out = io.BytesIO()
        page.crop((0, 0, WIDTH, int(height))).save(out, "PNG")
        return out.getvalue()

    image, draw = canvas()
    right = WIDTH - MARGIN - PAD

    def text(x, y, value, size, color=INK, anchor="lm", fit=None):
        while fit and size > MIN_SIZE and font(size).getlength(value) > fit:  # 긴 이름은 글자를 줄여 겹치지 않게
            size -= 2
        if fit and font(size).getlength(value) > fit:
            while value and font(size).getlength(value + "…") > fit:
                value = value[:-1]
            value += "…"
        draw.text((x, y), value, font=font(size), fill=color, anchor=anchor)

    # 제목과 등급
    y, grade = MARGIN, data["grade"]
    width = font(46).getlength(grade) + 72
    box = [WIDTH - MARGIN - width, y + 6, WIDTH - MARGIN, y + 82]
    text(MARGIN + 4, y + 24, f"내일 청약  {data['dates']}", 30, SUB)
    text(MARGIN + 4, y + 86, data["name"], 60, fit=box[0] - MARGIN - 30)
    fill, ink = {"강추": (ACCENT, ON_ACCENT), "양호": (None, ACCENT), "주의": (WARN, ON_ACCENT)}.get(grade, (EMPTY, INK))
    draw.rounded_rectangle(box, 38, fill=fill, outline=ACCENT if grade == "양호" else None, width=4)
    text((box[0] + box[2]) / 2, y + 43, grade, 46, ink, "mm")
    text(WIDTH - MARGIN - 6, y + 108, "등급 시험 중", 27, SUB, "rm")
    y += 136

    # 공모가·시가총액·공모금액
    draw.rounded_rectangle([MARGIN, y, WIDTH - MARGIN, y + 100], 16, fill=CARD)
    cell = (WIDTH - 2 * MARGIN) / len(data["stats"])
    for i, (name, value) in enumerate(data["stats"]):
        x = MARGIN + cell * (i + .5)
        text(x, y + 28, name, 29, INK, "mm")
        text(x, y + 68, value, 40, INK, "mm", fit=cell - 20)
        if i:
            draw.line([MARGIN + cell * i, y + 20, MARGIN + cell * i, y + 80], fill=LINE, width=2)
    y += 116

    def card(title, count):
        """카드를 그리고 (머리글 y, 행 가운데 y 목록, 다음 y)"""
        height = 62 + ROW * count + 8
        draw.rounded_rectangle([MARGIN, y, WIDTH - MARGIN, y + height], 16, fill=CARD)
        text(MARGIN + PAD, y + 33, title, 34)
        for n in range(count):
            draw.line([MARGIN + PAD, y + 62 + ROW * n, right, y + 62 + ROW * n], fill=LINE, width=2)
        return y + 34, [y + 62 + ROW * n + ROW / 2 for n in range(count)], y + height + 16

    # 청약 점검
    head, rows, following = card("청약 점검", len(data["items"]))
    found = [level for *_, level in data["items"]]
    text(right, head, " · ".join(f"{k} {found.count(k)}" for k in LEVELS), 30, BODY, "rm")
    for (name, value, level), mid in zip(data["items"], rows):
        text(MARGIN + PAD, mid, name, 34)
        text(506, mid, value, 38, INK, "rm")
        if level not in LEVELS:
            text(right, mid, level, 30, SUB, "rm")
            continue
        filled, color = LEVELS[level]
        for i in range(3):
            left = 530 + i * 42
            draw.rounded_rectangle([left, mid - 8, left + 36, mid + 8], 8, fill=color if i < filled else EMPTY)
        text(right, mid, level, 34, color, "rm")
    first = png(image, following - 16 + MARGIN)

    # 두 번째 그림
    image, draw = canvas()
    y = MARGIN
    text(MARGIN + 4, y + 26, data["name"], 44, fit=440)
    text(WIDTH - MARGIN - 6, y + 28, f"내일 청약 {data['dates']}", 27, SUB, "rm")
    y += 68
    columns = (424, 574, right)
    if data["similar"]:
        head, rows, following = card("닮은 과거 종목", len(data["similar"]))
        for x, name in zip(columns, ("시총", "시초가", "종가")):
            text(x, head, name, 32, INK, "rm")
        for (name, cap, *returns), mid in zip(data["similar"], rows):
            text(MARGIN + PAD, mid, name, 34, fit=236)
            text(columns[0], mid, cap, 32, BODY, "rm")
            for x, value in zip(columns[1:], returns):
                text(x, mid, value, 36, {"+": UP, "-": DOWN}.get(value[0], BODY), "rm")
        y = following

    head, rows, following = card("비례 배정 예상", len(data["allot"]))
    for x, name in zip(columns, data["rivals"]):
        text(x, head, name, 32, INK, "rm")
    for (name, *shares), mid in zip(data["allot"], rows):
        text(MARGIN + PAD, mid, name, 34)
        for x, value in zip(columns, shares):
            text(x, mid, value, 36, INK, "rm")
    y = following
    for line in data["notes"]:
        text(MARGIN + 6, y + 12, line, 30, BODY, fit=WIDTH - 2 * MARGIN - 12)
        y += 42
    return [first, png(image, y + MARGIN - 8)]
