# -*- coding: utf-8 -*-
"""rules.py 단위 테스트. design.md 5장 명세 기준으로 작성 (구현 코드 아님).
실행: python -m pytest bots/market/test_rules.py -v
"""
from . import rules


def test_s1_inst_streak_true():
    rows = [
        {"trade_date": "2026-07-16", "inst_net": 300},
        {"trade_date": "2026-07-15", "inst_net": 200},
        {"trade_date": "2026-07-14", "inst_net": 100},
        {"trade_date": "2026-07-13", "inst_net": -50},
    ]
    assert rules.s1_inst_streak(rows, n=3) is True


def test_s1_inst_streak_false_not_increasing():
    rows = [
        {"trade_date": "2026-07-16", "inst_net": 100},  # 어제보다 감소
        {"trade_date": "2026-07-15", "inst_net": 200},
        {"trade_date": "2026-07-14", "inst_net": 150},
        {"trade_date": "2026-07-13", "inst_net": -50},
    ]
    assert rules.s1_inst_streak(rows, n=3) is False


def test_s2_foreign_direction_true():
    row = {"foreign_net": 100, "prog_nonarb_net": 50}
    assert rules.s2_foreign_direction(row) is True


def test_s2_foreign_direction_false_mismatch():
    row = {"foreign_net": 100, "prog_nonarb_net": -50}
    assert rules.s2_foreign_direction(row) is False


def test_s3_dual_buy():
    stock_rows = [
        {"ticker": "A", "foreign_net": 10, "inst_net": 5},
        {"ticker": "B", "foreign_net": 10, "inst_net": -5},
        {"ticker": "C", "foreign_net": -10, "inst_net": 5},
    ]
    assert rules.s3_dual_buy(stock_rows) == ["A"]


def test_s4_margin_surge_true():
    rows = [{"margin_balance": v} for v in [1060, 1050, 1040, 1030, 1020, 1000]]
    assert rules.s4_margin_surge(rows, x=0.05) is True


def test_s4_margin_surge_false_insufficient_data():
    rows = [{"margin_balance": 1000}] * 3
    assert rules.s4_margin_surge(rows, x=0.05) is False


def test_s5_event_day_quarter_end():
    # 2026-09-30 은 3분기말
    assert rules.s5_event_day("2026-09-30") is True


def test_s5_event_day_normal():
    assert rules.s5_event_day("2026-07-16") is False


def test_s6_volume_filter():
    assert rules.s6_volume_filter({"volume": 100, "vol_ma20": 90}) is True
    assert rules.s6_volume_filter({"volume": 80, "vol_ma20": 90}) is False


def test_compute_verdict_priority():
    assert rules.compute_verdict(s1=True, s2=True, s4=True, s5=True) == "NEUTRAL"  # S5 최우선
    assert rules.compute_verdict(s1=True, s2=True, s4=True, s5=False) == "CAUTION"
    assert rules.compute_verdict(s1=True, s2=True, s4=False, s5=False) == "BUY_BIAS"
    assert rules.compute_verdict(s1=True, s2=False, s4=False, s5=False) == "NEUTRAL"


def test_compute_top_stocks():
    stock_rows = [
        {"ticker": "A", "name": "가", "foreign_net": 100, "inst_net": 50, "volume": 100, "vol_ma20": 90},
        {"ticker": "B", "name": "나", "foreign_net": 10, "inst_net": 5, "volume": 50, "vol_ma20": 90},  # S6 탈락
        {"ticker": "C", "name": "다", "foreign_net": 200, "inst_net": 100, "volume": 200, "vol_ma20": 90},
    ]
    top = rules.compute_top_stocks(stock_rows, max_n=10)
    assert [s["ticker"] for s in top] == ["C", "A"]
