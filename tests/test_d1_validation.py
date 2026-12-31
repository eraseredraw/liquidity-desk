# -*- coding: utf-8 -*-
"""Offline tests for the D1 validation scorecard."""
from liquidity_desk.research import d1_validation as v


def _stats(avg=0.1, n=100, pf=1.2, wr=0.43):
    return {"n": n, "avg": avg, "pf": pf, "wr": wr}


def test_scorecard_passes_all_ten_when_checks_are_positive():
    per_symbol = {f"S{i}": _stats() for i in range(10)}
    yearly = {str(y): _stats() for y in range(2023, 2027)}
    card = v.scorecard(
        _stats(), _stats(avg=0.05), _stats(), _stats(avg=0.06), _stats(avg=0.03),
        yearly, per_symbol, {"n": 300, "avg": 0.1},
    )
    assert card["passed"] == 10 and card["total"] == 10
    assert card["positive_symbols"] == 10
    assert card["positive_years"] == 4


def test_scorecard_fails_negative_checks():
    per_symbol = {f"S{i}": _stats(avg=-0.1 if i < 4 else 0.1) for i in range(10)}
    yearly = {"2023": _stats(), "2024": _stats(), "2025": _stats(avg=-0.2), "2026": _stats(avg=-0.1)}
    card = v.scorecard(
        _stats(avg=-0.1), _stats(avg=-0.1), _stats(avg=-0.1, pf=0.9, wr=0.3),
        _stats(avg=-0.1), _stats(avg=-0.1), yearly, per_symbol,
        {"n": 20, "avg": -0.1},
    )
    assert card["passed"] == 0
    assert card["checks"]["oos_positive_symbols_ge_7_of_10"] is False
    assert card["checks"]["oos_positive_years_ge_3_of_4"] is False
    assert card["checks"]["paper_replay_oos_positive"] is False
