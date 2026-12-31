"""Deterministic tests for one-factor filter contribution experiments."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.filter_contribution as fc  # noqa: E402


def _candidates(n: int = 120, **overrides) -> list[dict]:
    out = []
    for i in range(n):
        winner = (i % 2 == 0)
        net_r = 1.2 if winner else -1.0
        filters = {name: True for name in fc.ALL_FILTERS}
        filters["trend_filter"] = winner
        filters["volatility"] = not (winner and i < 40)  # rejects 20 winners
        row = {
            "candidate_id": f"c-{i:03d}",
            "symbol": "EURUSD" if i % 2 == 0 else "GBPJPY",
            "entry_ts": f"2026-12-{(i // 24) + 1:02d}T{i % 24:02d}:00:00+00:00",
            "regime": "trend_up" if i < n // 2 else "range",
            "net_r": net_r,
            "filters": filters,
            "split": "dev",
            "cost_model": "assumption_v1",
            "entry_exit_model": "fixed_1_5atr_tp_1atr_sl",
        }
        row.update(overrides)
        out.append(row)
    return out


def _by_filter(report: dict, name: str, mode: str) -> dict:
    for c in report["contrasts"]:
        if c["filter"] == name and c["mode"] == mode:
            return c
    raise AssertionError(f"contrast {name}/{mode} missing")


def test_one_factor_contrasts_holm_and_stability():
    rows = _candidates()
    out = fc.evaluate_filter_contribution(
        rows, split="dev", cost_model="assumption_v1",
        entry_exit_model="fixed_1_5atr_tp_1atr_sl")
    assert out["ok"] is True
    assert out["production_change_allowed"] is False
    assert out["independent_validation"] is False
    assert out["costs_measured"] is False
    assert out["sealed_holdout_rejected"] is True
    assert out["budget_usd"] == 0.0
    assert out["shared_context"]["n_candidates"] == 120
    assert out["shared_context"]["split"] == "dev"
    assert out["shared_context"]["cost_model"] == "assumption_v1"
    assert out["shared_context"]["entry_exit_model"] == "fixed_1_5atr_tp_1atr_sl"
    assert out["baseline"]["n_signals"] == 120
    assert out["full_stack"]["n_signals"] == 40
    assert out["multiple_testing"]["method"] == "holm_bonferroni"
    assert out["multiple_testing"]["k_tests"] == 16
    assert sum(out["multiple_testing"]["rejected"]) >= 2
    assert len(out["multiple_testing"]["adjusted"]) == 16

    trend = _by_filter(out, "trend_filter", "baseline_plus_one")
    assert trend["signals_removed"] == 60
    assert trend["false_positives_prevented"] == 60
    assert trend["good_signals_rejected"] == 0
    assert trend["delta_exp_r"] > 0
    assert trend["p_value_one_sided"] < 0.05
    assert trend["holm_rejected"] is True
    assert trend["interpretation"] == "filter_appears_valuable"
    assert set(trend["stability_by_symbol"]) == {"EURUSD", "GBPJPY"}
    assert set(trend["stability_by_regime"]) == {"range", "trend_up"}
    assert out["by_filter"]["trend_filter"]["verdict"] == "CANDIDATE_VALUE_PAPER_ONLY"

    vol = _by_filter(out, "volatility", "baseline_plus_one")
    assert vol["signals_removed"] == 20
    assert vol["good_signals_rejected"] == 20
    assert vol["false_positives_prevented"] == 0
    assert vol["delta_exp_r"] < 0
    assert vol["holm_rejected"] is True
    assert vol["interpretation"] == "filter_appears_harmful"
    assert out["by_filter"]["volatility"]["verdict"] == "CANDIDATE_HARM"

    fx = _by_filter(out, "fxssi", "full_without_one")
    assert fx["delta_exp_r"] == 0.0
    assert fx["verdict"] == "NO_MEASURABLE_VALUE"
    assert out["by_filter"]["fxssi"]["verdict"] == "NO_MEASURABLE_VALUE"
    assert "fxssi" in out["summary"]["no_measurable_value_filters"]
    assert "trend_filter" not in out["summary"]["no_measurable_value_filters"]
    for c in out["contrasts"]:
        assert c["production_change_allowed"] is False
        assert c["holm_p_adjusted"] is not None
        assert c["holm_rejected"] is not None


def test_deterministic_and_protected_filters():
    rows = _candidates()
    a = fc.evaluate_filter_contribution(rows, seed=17, n_boot=100)
    b = fc.evaluate_filter_contribution(rows, seed=17, n_boot=100)
    assert a == b
    assert a["by_filter"]["kill_zone"]["safety_review_required"] is True
    assert a["by_filter"]["news_veto"]["safety_review_required"] is True
    assert a["mandatory_filters"] == ["data_quality", "risk_engine"]
    assert _by_filter(a, "kill_zone", "full_without_one")["verdict"] == "NO_MEASURABLE_VALUE"


def test_rejects_holdout_and_unsafe_or_inconsistent_inputs():
    assert fc.evaluate_filter_contribution(_candidates(), split="HOLDOUT")["status"] == "holdout_rejected"
    assert fc.evaluate_filter_contribution(_candidates(split="sealed_holdout"))["status"] == "holdout_rejected"
    bad = _candidates()
    bad[0]["filters"]["data_quality"] = False
    assert "обязательные фильтры" in fc.evaluate_filter_contribution(bad)["reason"]
    mixed = _candidates()
    mixed[0]["cost_model"] = "different"
    assert "cost_model" in fc.evaluate_filter_contribution(mixed)["reason"]
    fp = fc.evaluate_filter_contribution(_candidates(), dataset_fingerprint="fp-42")
    assert fp["ok"] is True
    assert fp["shared_context"]["dataset_fingerprint"] == "fp-42"
    dup = _candidates()
    dup[1]["candidate_id"] = dup[0]["candidate_id"]
    assert "дублированный" in fc.evaluate_filter_contribution(dup)["reason"]
    missing = _candidates()
    del missing[0]["filters"]["fxssi"]
    assert "filters обязаны" in fc.evaluate_filter_contribution(missing)["reason"]
    assert fc.evaluate_filter_contribution(_candidates(n=1))["status"] == "invalid_data"
    small = fc.evaluate_filter_contribution(_candidates(n=6))
    assert small["ok"] is True
    assert all(c["verdict"] == "INSUFFICIENT_SAMPLE" for c in small["contrasts"])


def test_delta_bootstrap_handles_sparse_disjoint_arms_without_index_error():
    rows = [{"candidate_id": "a", "net_r": 1.0},
            {"candidate_id": "b", "net_r": -0.5}]
    out = fc._delta_bootstrap(rows, {"a"}, {"b"}, n_boot=200, seed=1)
    low, high = out["delta_bootstrap_95"]
    assert low is not None and high is not None and low <= high
    assert 0.0 < out["p_value_one_sided"] <= 1.0
    assert 0.0 < out["p_value_harm_one_sided"] <= 1.0
