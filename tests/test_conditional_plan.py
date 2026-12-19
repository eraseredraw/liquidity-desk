"""Server-side conditional plan for forecast cards (P0 #1)."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from liquidity_desk.core import symbols  # noqa: E402
from liquidity_desk.trading import conditional_plan as cp  # noqa: E402
from liquidity_desk.trading import strategy  # noqa: E402
from liquidity_desk.trading.strategy_signal import signal_from_features  # noqa: E402


def test_buffers_match_signal_params_for_all_symbols():
    for sym, meta in symbols.SYMBOLS.items():
        spec = symbols.SYMBOL_SPECS[sym]
        params = symbols.SYMBOL_PARAMS[sym]
        assert spec["sl_buf"] == params["sl_buf"] == strategy.SYMBOL_PARAMS[sym]["sl_buf"]
        assert spec["tp_buf"] == params["tp_buf"] == strategy.SYMBOL_PARAMS[sym]["tp_buf"]
        assert spec["contract"] == meta["contract"]
        assert spec["quote"] == meta["quote"]


def test_short_zone_plan_uses_same_buffers_as_signal_from_features():
    item = {
        "engine_signal": "sell", "bias": "short", "holdout_ok": False, "veto": True,
        "entry_rule": {"level": None, "direction": "short"},
        "zones": {"below": 90.0, "above": 100.0}, "reversal_zones": [],
    }
    plan = cp.plan_for_symbol("EURUSD", item)
    params = symbols.SYMBOL_PARAMS["EURUSD"]
    sig = signal_from_features(
        last=101.0, ema200=99.0, h4_trend="bearish", d1_trend="bearish",
        liquidity_buy=None, liquidity_sell=100.0, nearest_below=90.0, nearest_above=110.0,
        params=params, w1_trend="bearish")
    assert sig["signal"] == "sell"
    assert plan["entry"] == 100.0
    assert plan["stop"] == sig["sl"]
    assert plan["tp"] == sig["tp"]
    assert plan["conditional"] is True and plan["actionable"] is False


def test_long_plan_without_opposite_zone_uses_2r_fallback():
    item = {
        "engine_signal": "buy", "bias": "long", "holdout_ok": False, "veto": True,
        "entry_rule": {"level": None, "direction": "long"},
        "zones": {}, "reversal_zones": [
            {"basis": "zone_below", "level": 1.08, "direction_after_touch": "up"},
        ],
    }
    plan = cp.plan_for_symbol("EURUSD", item)
    params = symbols.SYMBOL_PARAMS["EURUSD"]
    assert plan["entry"] == 1.08
    assert plan["stop"] == 1.08 * params["sl_buf"]
    assert plan["tp"] == 1.08 + 2 * abs(plan["entry"] - plan["stop"])


def test_actionable_explicit_plan_is_not_conditional():
    item = {
        "engine_signal": "buy", "bias": "long", "holdout_ok": True, "veto": False,
        "entry": 1.1, "sl": 1.09, "tp": 1.13,
    }
    plan = cp.plan_for_symbol("EURUSD", item)
    assert plan == {"entry": 1.1, "stop": 1.09, "tp": 1.13, "dir": "long",
                    "conditional": False, "actionable": True, "source": "engine"}


def test_custom_params_map_overrides_spec_buffers():
    item = {"engine_signal": "sell", "bias": "short", "zones": {"above": 100.0, "below": 90.0}}
    plan = cp.plan_for_symbol("EURUSD", item,
                              params_map={"EURUSD": {"sl_buf": 0.9, "tp_buf": 1.1}})
    assert plan["stop"] == 100.0 / 0.9
    assert plan["tp"] == 90.0 / 1.1


def test_latest_endpoint_attaches_plan_and_spec_without_mutating_record(monkeypatch):
    import liquidity_desk.core.verdict_log as verdict_log
    import liquidity_desk.webui as webui

    record = {
        "id": "f1", "symbols": {
            "EURUSD": {
                "engine_signal": "sell", "bias": "short", "holdout_ok": False, "veto": True,
                "zones": {"above": 1.1, "below": 1.05}, "reversal_zones": [],
            },
            "XAUUSD": {"engine_signal": "neutral", "bias": "none", "reversal_zones": []},
        },
    }
    monkeypatch.setattr(verdict_log, "latest_assistant_forecast", lambda: record)
    out = webui.assistant_forecast_latest()
    eu = out["symbols"]["EURUSD"]
    assert eu["spec"]["contract"] == 100000
    assert eu["conditional_plan"]["entry"] == 1.1
    assert eu["conditional_plan"]["dir"] == "short"
    assert out["symbols"]["XAUUSD"]["conditional_plan"] is None
    # The stored record is not mutated by enrichment.
    assert "conditional_plan" not in record["symbols"]["EURUSD"]
    assert "spec" not in record["symbols"]["EURUSD"]


def test_attach_plans_exposes_addons_allowed_from_geometry():
    from liquidity_desk.trading.advice import addon_plan
    item = {"engine_signal": "buy", "bias": "long", "holdout_ok": True, "veto": False,
            "entry": 1.10, "sl": 1.09, "tp": 1.13}
    out = cp.attach_plans({"symbols": {"EURUSD": item}})
    got = out["symbols"]["EURUSD"]["addons_allowed"]
    assert got == addon_plan(1.10, 1.09, 1.13, "long", risk_pct=1.0)["n_addons"]
    assert "addons_allowed" not in item


def test_latest_endpoint_no_forecast_shape(monkeypatch):
    import liquidity_desk.core.verdict_log as verdict_log
    import liquidity_desk.webui as webui

    monkeypatch.setattr(verdict_log, "latest_assistant_forecast", lambda: None)
    assert webui.assistant_forecast_latest() == {"symbols": {}, "status": "no_forecast"}
