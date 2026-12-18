"""Tests for projection.py and /api/projection (forward scenario layer)."""
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.projection as projection


def _forecast():
    return {
        "id": "f1",
        "created_at": "2026-12-17T12:00:00+00:00",
        "forecast_at": "2026-12-17T12:00:00+00:00",
        "forecast_horizon_hours": 36,
        "symbols": {
            "EURUSD": {
                "price": 100.0,
                "bias": "short",
                "holdout_ok": True,
                "reversal_zones": [
                    {"basis": "zone_above", "level": 105.0,
                     "direction_after_touch": "down",
                     "reaction_probability_pct": 55,
                     "condition": "касание 105 и закрытие H1 ниже"},
                    {"basis": "zone_below", "level": 95.0,
                     "direction_after_touch": "up",
                     "reaction_probability_pct": 50,
                     "condition": "касание 95 и закрытие H1 выше"},
                ],
                "entry_rule": {"level": None, "direction": "short"},
                "sl": None, "tp": None,
            },
            "USDJPY": {
                "price": 100.0, "bias": "long", "holdout_ok": False,
                "reversal_zones": [],
                "entry_rule": {"level": 99.5, "direction": "long",
                               "trigger": "close >= 99.5"},
                "sl": 99.0, "tp": 102.0,
            },
        },
    }


def test_no_forecast():
    out = projection.build_projection(None)
    assert out["kind"] == "projection" and out["status"] == "no_forecast"


def test_projection_targets_and_entries():
    params = {"EURUSD": {"sl_buf": 0.99, "tp_buf": 1.01}}
    out = projection.build_projection(_forecast(), params_map=params)
    assert out["status"] == "ok"
    assert out["horizon_at"] == "2026-12-19T00:00:00+00:00"
    eur = out["symbols"]["EURUSD"]
    assert eur["up_target"] == 105.0 and eur["down_target"] == 95.0
    assert eur["up_distance_pct"] == 5.0 and eur["down_distance_pct"] == -5.0
    entries = eur["conditional_entries"]
    assert len(entries) == 2
    long_e = next(e for e in entries if e["side"] == "long")
    short_e = next(e for e in entries if e["side"] == "short")
    assert long_e["trigger_level"] == 95.0
    assert long_e["sl"] == 94.05 and long_e["tp"] == 106.05
    assert long_e["sl"] < long_e["trigger_level"] < long_e["tp"]
    assert short_e["trigger_level"] == 105.0
    assert short_e["sl"] == round(105 / 0.99, 5)
    assert short_e["tp"] == round(95 / 1.01, 5)
    assert short_e["tp"] < short_e["trigger_level"] < short_e["sl"]
    assert all(e["kind"] == "projection" and e["conditional"] for e in entries)
    assert all(e["executed"] is False for e in entries)


def test_short_without_opposite_target_has_tp_below_entry():
    forecast = {
        "id": "f2", "created_at": "2026-12-17T12:00:00+00:00",
        "symbols": {"GBPJPY": {
            "price": 200.0, "bias": "short", "holdout_ok": True,
            "reversal_zones": [{"basis": "zone_above", "level": 205.0,
                                "direction_after_touch": "down",
                                "condition": "касание 205 и закрытие H1 ниже"}],
        }},
    }
    out = projection.build_projection(forecast, params_map={"GBPJPY": {"sl_buf": 0.995, "tp_buf": 1.008}})
    e = out["symbols"]["GBPJPY"]["conditional_entries"][0]
    assert e["side"] == "short"
    assert e["sl"] > e["trigger_level"] > e["tp"]
    assert e["rr"] == 1.0


def test_entry_rule_added():
    out = projection.build_projection(_forecast())
    jpy = out["symbols"]["USDJPY"]
    entries = jpy["conditional_entries"]
    assert len(entries) == 1
    e = entries[0]
    assert e["basis"] == "entry_rule" and e["side"] == "long"
    assert e["trigger_level"] == 99.5 and e["sl"] == 99.0 and e["tp"] == 102.0
    assert e["distance_pct"] == -0.5


def test_unknown_direction_ignored():
    zone = {"level": 100.0, "direction_after_touch": "sideways"}
    assert projection.conditional_entry("EURUSD", zone, None, 101.0, {}) is None


def test_projection_api_route(monkeypatch):
    import liquidity_desk.webui as webui
    import liquidity_desk.core.verdict_log as verdict_log
    monkeypatch.setattr(verdict_log, "latest_assistant_forecast", lambda: _forecast())
    out = webui.projection_api()
    assert out["status"] == "ok" and "EURUSD" in out["symbols"]
