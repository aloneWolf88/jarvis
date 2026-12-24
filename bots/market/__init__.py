# -*- coding: utf-8 -*-
"""bots/market — 시장 자금흐름 분석 모듈 (design.md 기반)

사용 예:
    # 수정: 전체 실행은 python -m bots.market.run (--send 로 발송)
    from bots.market import collector, signal, notifier, db

    db.init_schema()
    collector.run("2026-12-28")            # batch1  수정: 날짜 필수, 반환값 없음
    signal.process("2026-12-28")           # batch2
    notifier.run("2026-12-28", send_fn=my_telegram_send)  # batch3
"""
