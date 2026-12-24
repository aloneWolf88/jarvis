# -*- coding: utf-8 -*-
"""텔레그램 "/market", "시장", "수급": 직전 확정 브리핑과 오늘 값(장중이면 잠정)을 나눠 보여 준다."""
import io  # 추가
import json
import logging
from datetime import datetime

from . import collector, db, live, notifier, table, templates

logger = logging.getLogger(__name__)


def _stored(day: str):
    row = db.get_market_signal(day)
    return row, json.loads(row["detail"] or "{}")


def latest(now: datetime = None):  # 수정: 글 또는 {"photo": 표 그림, "text": 해설}
    db.init_schema()
    now = now or datetime.now()
    today = now.date().isoformat()
    day = db.latest_signal_date()
    sections, note = [], ""  # (제목, signal_row, detail)

    if day == today:  # 오늘 확정 브리핑이 있으면 그 전 거래일과 나란히
        prev = db.signal_date_before(today)
        if prev:
            sections = [(f"{prev[5:]} 확정", *_stored(prev)), (f"{today[5:]} 확정", *_stored(today))]
    else:
        provisional = None
        if live.is_open(now):
            try:
                provisional = live.today(now)
            except collector.CollectError as e:
                logger.warning("오늘 잠정값 조회 실패: %s", e)
                note = "\n\n⚠️ 오늘 잠정값 조회 실패"
        if provisional:
            if day:
                sections.append((f"{day[5:]} 확정", *_stored(day)))
            sections.append((f"{today[5:]} 잠정 {now:%H:%M}", *provisional))

    if sections:
        text = templates.render_compare(sections)
        image = table.render_sections(sections)
    elif day:
        text, image = notifier.build_report(day)
        text += note
    else:
        return "아직 저장된 시장 브리핑이 없습니다. 평일 18:30 수집 후 볼 수 있습니다." + note
    return {"photo": io.BytesIO(image), "text": text} if image else text
