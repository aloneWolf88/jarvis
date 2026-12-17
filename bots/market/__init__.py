# -*- coding: utf-8 -*-
"""bots/market — 시장 자금흐름 분석 모듈 (design.md 기반)

사용 예:
    from bots.market import collector, signal, notifier, db

    db.init_schema()
    result = collector.run()               # batch1
    signal.process(result["trade_date"])    # batch2
    notifier.run(result["trade_date"], send_fn=my_telegram_send)  # batch3
"""
