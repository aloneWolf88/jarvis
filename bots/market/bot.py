# -*- coding: utf-8 -*-
"""텔레그램 "/market", "시장", "수급": 저장된 최신 브리핑을 보여 준다. KRX 에 접속하지 않는다."""
from . import db, notifier


def latest() -> str:
    db.init_schema()
    day = db.latest_signal_date()
    if not day:
        return "아직 저장된 시장 브리핑이 없습니다. 평일 18:30 수집 후 볼 수 있습니다."
    return notifier.build_message(day)
