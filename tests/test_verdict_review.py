"""Post-mortem builder: direction thesis, outcome, failure causes, alternatives."""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.llm.verdict_review as vr  # noqa: E402

T0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)


def make_candles(prices, pre=60):
    out = []
    for i in range(pre):
        ts = T0 - timedelta(hours=pre - i)
        out.append({"time": int(ts.timestamp()), "open": 1.1, "high": 1.101,
                    "low": 1.099, "close": 1.1})
    for i, price in enumerate(prices):
        ts = T0 + timedelta(hours=i)
        out.append({"time": int(ts.timestamp()), "open": price, "high": price + 0.001,
                    "low": price - 0.001, "close": price})
    return out


def make_record(**item_overrides):
    item = {
        "bias": "short",
        "ai_conviction": 3,
        "scenario_probabilities": {"up_pct": 20, "down_pct": 50, "sideways_pct": 30},
        "entry": 1.1000,
        "sl": 1.1050,
        "tp": 1.0900,
        "price": 1.1000,
        "engine_signal": "sell",
        "reversal_zones": [{
            "basis": "resistance", "level": 1.1000, "direction_after_touch": "down",
            "reaction_probability_pct": 55, "condition": "касание + закрытие H1 ниже",
            "outcome": {"status": "touched_reacted", "reaction_hit": True},
        }],
        "scenario_outcome": {"status": "graded", "realized_class": "down",
                             "brier_score": 0.18, "sigma_estimate_price": 0.004},
        "hourly_outcome": {"status": "graded", "direction_hit": True, "return_pct": -1.8},
    }
    item.update(item_overrides)
    return {
        "id": "rec-1", "record_type": "assistant_forecast",
        "created_at": T0.isoformat(), "forecast_at": T0.isoformat(),
        "snapshot_at": T0.isoformat(), "forecast_horizon_hours": 36,
        "symbols": {"EURUSD": item},
    }


def test_hit_reports_rule_alternative_and_zone_stats():
    candles = make_candles([1.100, 1.101, 1.099, 1.095, 1.090, 1.088] + [1.088] * 34)
    review = vr.build_review(make_record(), "EURUSD", candles)
    assert review["verdict"] == "hit"
    assert review["actual"]["realized_class"] == "down"
    assert review["zone_stats"]["touched"] == 1
    rule = [a for a in review["alternatives"] if a["name"].startswith("следовать правилу")]
    assert rule and rule[0]["return_pct"] > 0
    assert review["context"]["range_position_pct"] is not None
    assert review["zones"][0]["distance_atr"] is not None


def test_miss_names_cause_and_best_alternative():
    candles = make_candles([1.100, 1.098, 1.094, 1.090, 1.086] + [1.086] * 35)
    record = make_record(bias="long", engine_signal="buy", entry=1.1200,
                         scenario_outcome={"status": "graded", "realized_class": "down",
                                           "brier_score": 0.52,
                                           "sigma_estimate_price": 0.004},
                         hourly_outcome={"status": "graded", "direction_hit": False})
    review = vr.build_review(record, "EURUSD", candles)
    assert review["verdict"] == "miss"
    assert any("не совпало" in c for c in review["causes"])
    assert any("не сработало" in c for c in review["causes"])
    best = review["best_alternative"]
    assert best["return_pct"] > 0
    assert "продать" in best["name"].lower()


def test_pending_horizon_is_not_graded():
    candles = make_candles([1.100, 1.099, 1.098])
    record = make_record(scenario_outcome=None, hourly_outcome=None)
    review = vr.build_review(record, "EURUSD", candles)
    assert review["verdict"] == "pending"
    assert any("горизонт" in c for c in review["causes"])
