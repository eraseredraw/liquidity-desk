"""Phase 2 extension tests: regime, degradation, exposure, calibration, growth."""

import copy
import json
import math
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.reversal_lab as reversal_lab  # noqa: E402
import liquidity_desk.trading.paper_engine as paper_engine  # noqa: E402
import liquidity_desk.trading.strategy_intelligence as si  # noqa: E402
import liquidity_desk.trading.strategy_research as sr  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


def make_bars(n=220, mode="trend_up", seed=5):
    rng = random.Random(seed)
    out = []
    t0 = 1_700_000_000
    px = 1.1000
    for i in range(n):
        if mode == "trend_up":
            px = 1.1000 + i * 0.0008
        elif mode == "trend_down":
            px = 1.3000 - i * 0.0008
        elif mode == "range":
            px = 1.1000 + 0.0015 * math.sin(i / 7)
        else:
            px = max(0.05, px + rng.gauss(0, 0.0015))
        span = max(0.0002, px * 0.0015)
        o = px - span * 0.2
        c = px + span * 0.2
        h = max(o, c) + span
        low = min(o, c) - span
        out.append({"time": t0 + i * 3600, "open": round(o, 5),
                    "high": round(h, 5), "low": round(low, 5),
                    "close": round(c, 5)})
    return out


def make_order(i, closed_r, *, rr=2.0, prob=None, side="buy", symbol="GBPJPY",
               cost_r=0.1):
    t = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(hours=i)
    signal = {"signal_id": f"sig-{i}",
              "features": {"trend_h4": "up", "trend_d1": "up", "trend_w1": "up"}}
    if prob is not None:
        signal["calibrated_probability"] = prob
    return {
        "id": f"ord-{i}", "symbol": symbol, "side": side, "status": "closed",
        "opened_at": (t - timedelta(hours=2)).isoformat(),
        "closed_at": t.isoformat(), "entry": 2000.0, "stop": 1990.0,
        "tp": 2020.0, "rr": rr, "lots": 0.1,
        "closed_r": round(closed_r, 4), "gross_r": round(closed_r + cost_r, 4),
        "cost_r": cost_r, "signal": signal, "data_quality": {"ok": True},
    }


def make_snapshot(strategy, rows, **order_kw):
    orders = [make_order(i, r, **order_kw) for i, r in enumerate(rows)]
    return {
        "status": "ok", "account": strategy, "strategy": strategy,
        "equity": 10000.0, "cash": 9900.0, "realized_r": round(sum(rows), 4),
        "stats": {"closed": len(orders), "open": 0,
                  "signals": {"total": 40, "opened": 30, "rejected": 5,
                              "missed": 3, "expired": 2}},
        "orders": list(reversed(orders)), "signals": [], "events": [],
    }


def test_detailed_regime_ten_classes_confidence_and_no_future(
        monkeypatch):
    assert len(sr.REGIME_CLASSES) == 10
    up = sr.classify_regime_detailed(make_bars(mode="trend_up"))
    down = sr.classify_regime_detailed(make_bars(mode="trend_down"))
    rng = sr.classify_regime_detailed(make_bars(mode="range"))
    assert up["regime"] in sr.REGIME_CLASSES and up["classified"] is True
    assert down["regime"] in sr.REGIME_CLASSES and down["classified"] is True
    assert up["regime"] != down["regime"]
    assert rng["regime"] in sr.REGIME_CLASSES
    for res in (up, down, rng):
        assert res["diagnostic_only"] is True
        assert res["confidence_is_heuristic"] is True
        assert res["confidence_is_probability"] is False
        assert res["avoid_future_information"] is True
        assert 0.0 <= res["confidence"] <= 1.0
    short = sr.classify_regime_detailed(make_bars(n=20))
    assert short["regime"] == "unclear" and short["classified"] is False
    assert short["confidence"] == 0.0
    # Causal: classification of prefix is identical when more future bars exist.
    prefix = up["bars"]
    bars = make_bars(mode="trend_up")
    assert sr.classify_regime_detailed(bars[:prefix])["regime"] == up["regime"]
    # Liquidity proxy: large-range wick rejection on the last bar.
    base = make_bars(n=140, mode="range")
    last = base[-1]
    base[-1] = {"time": last["time"], "open": last["close"],
                "high": last["close"] + 0.01, "low": last["close"] - 0.0005,
                "close": last["close"] - 0.0002}
    liq = sr.classify_regime_detailed(base)
    assert "liquidity_proxy" in liq["evidence"]
    # Transitions use rolling past-only windows.
    trans = sr.regime_transitions(make_bars(n=300, mode="range"), window=120, step=30)
    assert trans["windows"] == len(trans["series"])
    assert trans["diagnostic_only"] is True
    assert sr.regime_transitions(make_bars(n=30))["windows"] == 0


def test_degradation_states_and_no_auto_change():
    healthy = sr.degradation_monitor(make_snapshot(
        "single_entry", [0.6, 0.4, -0.3] * 12))
    assert healthy["state"] == "HEALTHY"
    assert healthy["no_auto_change"] is True
    assert healthy["production_change_allowed"] is False

    degraded = sr.degradation_monitor(make_snapshot(
        "single_entry", [0.5] * 10 + [-0.4] * 6 + [0.2, -0.1] * 7))
    assert degraded["state"] == "DEGRADED"
    assert degraded["reasons"] or degraded["flags"]
    assert degraded["advisory_actions"]

    suspended = sr.degradation_monitor(make_snapshot(
        "lot_acceleration", [0.5] * 11 + [-0.5] * 9))
    assert suspended["state"] == "SUSPENDED"

    warning = sr.degradation_monitor(make_snapshot("single_entry", [0.5] * 5))
    assert warning["state"] == "WARNING"
    assert "insufficient_sample" in warning["flags"]

    assert sr.degradation_monitor(None)["state"] == "RESEARCH_REQUIRED"
    assert sr.degradation_monitor(make_snapshot("single_entry", []))["state"] == (
        "RESEARCH_REQUIRED")


def test_portfolio_exposure_flags_concentration_duplicates_and_correlation():
    orders = [
        {"symbol": "EURUSD", "side": "buy", "status": "open", "risk_r": 1.5},
        {"symbol": "EURUSD", "side": "buy", "status": "open", "risk_r": 1.5},
    ]
    proposed = {"symbol": "EURUSD", "side": "buy", "status": "open", "risk_r": 1.0}
    before = copy.deepcopy((orders, proposed))
    res = sr.portfolio_exposure(orders, proposed=proposed)
    assert res["aggregate_risk_r"] == 4.0
    assert res["would_reject"] is True
    assert "currency_concentration" in res["flags"]
    assert "directional_concentration" in res["flags"]
    assert "duplicate_symbol_exposure" in res["flags"]
    assert "aggregate_open_risk_excessive" in res["flags"]
    assert "duplicate_symbol" in res["proposed_related_flags"]
    assert res["advisory_only"] is True
    assert res["production_change_allowed"] is False
    assert (orders, proposed) == before
    # Missing risk_r is counted as 1R and flagged, never assumed zero.
    assumed = sr.portfolio_exposure([{"symbol": "USDJPY", "side": "sell"}])
    assert assumed["aggregate_risk_r"] == 1.0
    assert assumed["assumed_risk_r_count"] == 1
    # Correlation detection from bars with identical return shape.
    base = make_bars(n=120, mode="random", seed=9)
    twin = [{**b, "open": b["open"] * 2, "high": b["high"] * 2,
             "low": b["low"] * 2, "close": b["close"] * 2} for b in base]
    corr = sr.portfolio_exposure(
        [{"symbol": "EURUSD", "side": "buy", "risk_r": 0.5},
         {"symbol": "GBPUSD", "side": "buy", "risk_r": 0.5}],
        bars_by_symbol={"EURUSD": base, "GBPUSD": twin})
    assert "correlated_instruments" in corr["flags"]
    assert corr["correlated_pairs"][0]["correlation"] == pytest.approx(1.0, abs=1e-6)
    assert corr["would_reject"] is True


def test_capital_growth_policies_complete_and_incomplete_marking():
    trades = [{"closed_r": r, "atr_pct": 0.004} for r in
              [0.5, -1.0, 0.8, -0.4, 1.2, -1.0, 0.3, -0.5, 0.9, -1.0] * 3]
    incomplete = sr.simulate_capital_growth(
        trades, starting_balances=(100.0, 1000.0, 10000.0))
    assert incomplete["ok"] is True
    assert incomplete["complete"] is False and incomplete["approximate"] is True
    assert set(incomplete["missing_inputs"]) == {
        "risk_per_lot_usd", "min_lot", "lot_step", "margin_per_lot_usd"}
    assert set(incomplete["policies"]) == set(sr.POLICIES)
    assert all(len(v) == 3 for v in incomplete["policies"].values())
    assert incomplete["no_martingale"] is True
    assert incomplete["production_change_allowed"] is False

    complete_trades = [{**t, "risk_per_lot_usd": 100.0, "min_lot": 0.01,
                        "lot_step": 0.01, "margin_per_lot_usd": 500.0}
                       for t in trades]
    done = sr.simulate_capital_growth(
        complete_trades, starting_balances=(100.0, 1000.0, 10000.0))
    assert done["ok"] is True and done["complete"] is True
    assert done["approximate"] is False
    for policy, runs in done["policies"].items():
        assert len(runs) == 3, policy
        for run in runs:
            assert run["trades_executed"] <= len(complete_trades)
            assert run["ending_equity"] >= 0.0
            assert "ruin_triggered" in run and "recovery_time_trades" in run
    # Sensitivity to starting capital is visible (same sequence, different equity).
    fixed = done["policies"]["fixed_fractional"]
    assert len({r["ending_equity"] for r in fixed}) >= 2
    empty = sr.simulate_capital_growth([])
    assert empty["ok"] is False
    bad_policy = sr.simulate_capital_growth(trades, policies=("martingale",))
    assert bad_policy["ok"] is False


def test_entry_quality_calibration_requires_declared_probability():
    rows = [0.6, -1.0, 0.8, -0.5, 0.4, -1.0, 0.7] * 5
    snap = make_snapshot("single_entry", rows, rr=2.2)
    report = sr.entry_quality_report(snap)
    assert report["ok"] is True
    assert report["n"] == 35 and report["sample_sufficient"] is True
    assert report["calibration_possible"] is False
    assert report["calibration_status"] == "NO_DECLARED_PROBABILITY"
    assert report["brier_score"] is None
    assert report["score_is_not_probability"] is True
    assert "3" in report["by_trend_alignment"]
    assert "1.5-2.5" in report["by_rr_bucket"]

    small = sr.entry_quality_report(make_snapshot("single_entry", [0.5, -0.5] * 5))
    assert small["calibration_possible"] is False
    assert small["calibration_status"] == "INSUFFICIENT_DATA"

    prob_orders = []
    for i, r in enumerate(rows):
        order = make_order(i, r, prob=0.7 if r > 0 else 0.4)
        prob_orders.append(order)
    prob_snap = {"orders": prob_orders}
    calibrated = sr.entry_quality_report(prob_snap)
    assert calibrated["calibration_possible"] is True
    assert calibrated["calibration_status"] == "CALIBRATION_COMPUTED"
    assert isinstance(calibrated["brier_score"], float)
    assert calibrated["expected_calibration_error_pct"] is not None
    assert calibrated["reliability_diagram"]
    assert sr.entry_quality_report(None)["ok"] is False


def test_exit_policy_comparison_reuses_payoff_and_marks_unsupported():
    rng = random.Random(5)
    px = 2000.0
    bars = []
    for i in range(600):
        px = max(1.0, px + rng.gauss(0, 2.5))
        span = px * 0.004
        o = px + rng.gauss(0, 1.0)
        c = px + rng.gauss(0, 1.0)
        bars.append({"time": 1_700_000_000 + i * 3600,
                     "open": round(o, 5),
                     "high": round(max(o, c) + abs(rng.gauss(0, span)), 5),
                     "low": round(min(o, c) - abs(rng.gauss(0, span)), 5),
                     "close": round(c, 5)})
    signals = reversal_lab.RULES["bos5"](bars)
    assert signals
    res = sr.compare_exit_policies(bars, signals, "GBPJPY")
    assert res["ok"] is True
    assert set(res["policies"]) == {"fixed_tp_sl", "trailing_stop", "time_based_exit"}
    assert res["same_entry_signals"] is True and res["isolates_exit_logic"] is True
    assert res["costs_measured"] is False
    assert res["production_change_allowed"] is False
    assert "partial_profit_taking" in res["unsupported_policies"]
    assert all("sample_sufficient" in p for p in res["policies"].values())
    assert sr.compare_exit_policies(bars, [], "GBPJPY")["ok"] is False
    assert sr.compare_exit_policies(bars, signals, "UNKNOWN")["ok"] is False


def test_governance_registry_append_only_and_no_activation(tmp_path):
    path = tmp_path / "governance.json"
    change = {
        "strategy": "single_entry", "change_description": "test proposal",
        "previous_config": {"tp": 2.0}, "new_config": {"tp": 2.5},
        "reason": "testing governance only", "supporting_experiment": "exp-1",
        "validation_result": "NOT_VALIDATED",
    }
    first = sr.register_governance_change(change, path=path, now=1_800_000_000)
    assert first["ok"] is True and first["duplicate"] is False
    rec = first["change"]
    assert rec["activation_status"] == "PROPOSED_NOT_APPLIED"
    assert rec["production_change_allowed"] is False
    assert rec["version_id"].startswith("V-")
    again = sr.register_governance_change(change, path=path)
    assert again["ok"] is True and again["duplicate"] is True
    conflict = copy.deepcopy(change)
    conflict["reason"] = "changed reason"
    conflict["version_id"] = rec["version_id"]
    assert sr.register_governance_change(conflict, path=path)["ok"] is False
    active = copy.deepcopy(change)
    active["activation_status"] = "ACTIVE"
    assert sr.register_governance_change(active, path=path)["ok"] is False
    missing = copy.deepcopy(change)
    missing.pop("validation_result")
    assert sr.register_governance_change(missing, path=path)["ok"] is False
    holdout = copy.deepcopy(change)
    holdout["supporting_experiment"] = "HOLDOUT-tuning"
    assert sr.register_governance_change(holdout, path=path)["ok"] is False
    assert len(sr.load_governance(path)) == 1
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError):
        sr.load_governance(path)


def test_governance_preflight_warns_and_never_activates(tmp_path):
    path = tmp_path / "governance.json"
    minimal = {
        "strategy": "single_entry", "change_description": "preflight proposal",
        "previous_config": {"tp": 2.0}, "new_config": {"tp": 2.5},
        "reason": "testing preflight only", "supporting_experiment": "exp-1",
        "validation_result": "NOT_VALIDATED",
    }
    pre = sr.governance_preflight(minimal)
    assert pre["ok"] is True and pre["ready_for_human_review"] is False
    for warning in ("missing_supporting_run_id", "missing_rollback_config",
                    "missing_test_names", "missing_oos_validation_reference",
                    "costs_measured_not_declared"):
        assert warning in pre["warnings"], warning
    assert pre["production_change_allowed"] is False
    assert pre["auto_activation_allowed"] is False
    assert pre["requires_human_review"] is True

    complete = copy.deepcopy(minimal)
    complete.update({
        "supporting_run_id": "run-1",
        "rollback_config": {"tp": 2.0},
        "test_names": ["tests/test_strategy_research.py::test_oracle_feedback_categories_evidence_and_tracking"],
        "validation_result": "OOS_DEV_ONLY_NOT_VALIDATED",
        "costs_measured": False,
    })
    ready = sr.governance_preflight(complete)
    assert ready["ok"] is True and ready["ready_for_human_review"] is True
    assert "costs_are_assumptions_measured_false" in ready["warnings"]

    measured = copy.deepcopy(complete)
    measured["costs_measured"] = True
    assert "costs_measured_true_requires_source" in sr.governance_preflight(measured)["warnings"]
    measured["costs_source"] = "broker export"
    assert sr.governance_preflight(measured)["ready_for_human_review"] is True
    bad_cost = copy.deepcopy(complete)
    bad_cost["costs_measured"] = "yes"
    assert sr.governance_preflight(bad_cost)["ok"] is False
    active = copy.deepcopy(complete)
    active["activation_status"] = "ACTIVE"
    assert sr.governance_preflight(active)["ok"] is False
    holdout = copy.deepcopy(complete)
    holdout["supporting_experiment"] = "HOLDOUT-check"
    assert sr.governance_preflight(holdout)["ok"] is False

    registered = sr.register_governance_change(minimal, path=path, now=1_800_000_000)
    assert registered["ok"] is True
    assert registered["change"]["preflight"]["ready_for_human_review"] is False
    assert registered["change"]["production_change_allowed"] is False


def test_oracle_feedback_categories_evidence_and_tracking():
    single = make_snapshot("single_entry", [0.3] * 16 + [-0.6] * 19)
    lot = make_snapshot("lot_acceleration", [0.4] * 35)
    fb = sr.oracle_feedback(single, lot, experiments=[{"experiment_id": "e1"}])
    assert fb["authority"] == "deterministic_engine"
    assert fb["ai_order_authority"] is False
    assert fb["production_change_allowed"] is False
    cats = fb["categories"]
    assert set(cats) == {"observed_facts", "statistical_findings", "hypotheses",
                         "recommendations", "unverified_assumptions"}
    assert cats["statistical_findings"]
    assert cats["unverified_assumptions"]
    for rec in cats["recommendations"]:
        assert rec["evidence_ids"] and rec["production_change_allowed"] is False
    missing = sr.oracle_feedback(None, None)
    assert missing["categories"]["recommendations"]
    assert missing["categories"]["observed_facts"]
    tracking = sr.oracle_feedback(
        single, lot, previous_recommendations=[
            {"recommendation_id": "R-1", "metric_before": -0.2, "metric_after": 0.1}])
    assert tracking["recommendation_tracking"]["available"] is True
    assert tracking["recommendation_tracking"]["items"][0]["improved"] is True


def test_routes_and_strategy_page(tmp_path, monkeypatch):
    monkeypatch.setattr(paper_engine, "STATE", tmp_path / "paper_state.json")
    monkeypatch.setattr(si, "EXPERIMENTS_FILE", tmp_path / "experiments.json")
    monkeypatch.setattr(sr, "GOVERNANCE_FILE", tmp_path / "governance.json")

    page = webui.strategy_page()
    assert page.status_code == 200
    html = page.body.decode("utf-8")
    for asset in ("/tokens.css", "/components.css", "/i18n.js", "/mode.js",
                  "/shell.js", "/strip.js", "data-ld-strip"):
        assert asset in html
    assert ":root" not in html

    data = webui.strategy_research()
    assert data["paper_only"] is True and data["budget_usd"] == 0.0
    assert set(data["degradation"]) == {"single_entry", "lot_acceleration"}
    assert data["entry_quality"]["single_entry"]["calibration_possible"] is False
    assert data["oracle_feedback"]["ai_order_authority"] is False
    assert "comparison" in data and "limitations" in data

    deg = webui.strategy_degradation()
    assert set(deg["degradation"]) == {"single_entry", "lot_acceleration"}
    assert webui.strategy_quality()["paper_only"] is True
    assert webui.strategy_exposure()["advisory_only"] is True
    assert webui.strategy_governance()["changes"] == []

    change = {
        "strategy": "single_entry", "change_description": "api proposal",
        "previous_config": {"a": 1}, "new_config": {"a": 2},
        "reason": "test", "supporting_experiment": "exp-api",
        "validation_result": "NOT_VALIDATED",
    }
    registered = webui.strategy_governance_register(change)
    assert registered["ok"] is True
    assert len(webui.strategy_governance()["changes"]) == 1
    with pytest.raises(HTTPException):
        webui.strategy_governance_register([1, 2, 3])
    bad = copy.deepcopy(change)
    bad["activation_status"] = "ACTIVE"
    with pytest.raises(HTTPException):
        webui.strategy_governance_register(bad)

    # Detailed regime route is fail-closed when candle quality is bad.
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **k: None)
    monkeypatch.setattr(webui, "_paper_data_quality",
                        lambda *a, **k: {"ok": False, "reason": "no_data"})
    out = webui.strategy_regime_detailed("GBPJPY")
    assert out["regime"] == "unclear" and out["classified"] is False
    with pytest.raises(HTTPException):
        webui.strategy_regime_detailed("NOPE")

    # Good quality path uses detailed classifier.
    cached = {"candles": make_bars(n=220, mode="trend_up")}
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **k: cached)
    monkeypatch.setattr(webui, "_paper_data_quality",
                        lambda *a, **k: {"ok": True, "bar_time": cached["candles"][-1]["time"]})
    good = webui.strategy_regime_detailed("GBPJPY")
    assert good["symbol"] == "GBPJPY"
    assert good["regime"] in sr.REGIME_CLASSES
    assert good["confidence_is_heuristic"] is True
    assert "transitions" in good
