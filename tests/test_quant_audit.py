"""Deterministic tests for the pure-Python quant audit helper."""

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.quant_audit as qa  # noqa: E402


def test_bootstrap_ci_is_deterministic_and_positive_for_clear_winner():
    vals = [2.0, 1.5, -1.0, 2.0, 1.0, 2.5, -0.5, 1.5, 2.0, 1.0]
    a = qa.bootstrap_ci(vals, iterations=400, seed=7)
    b = qa.bootstrap_ci(vals, iterations=400, seed=7)
    assert a == b
    assert a["n"] == 10 and a["ci_low"] > 0 and a["prob_mean_positive"] > 0.95
    assert a["ci_low"] <= a["mean"] <= a["ci_high"]


def test_audit_handles_empty_invalid_and_constant_values():
    empty = qa.audit([])
    assert empty["n"] == 0 and empty["mean_r"] is None
    assert empty["bootstrap"]["ci_low"] is None
    vals = [1.0, "bad", None, float("nan"), float("inf"), -1.0]
    out = qa.audit(vals, iterations=100, seed=1)
    assert out["n"] == 2 and out["mean_r"] == 0.0
    const = qa.audit([1.0, 1.0, 1.0], iterations=50)
    assert const["std_r"] == 0.0 and const["t_stat"] is None
    assert const["bootstrap"]["ci_low"] == 1.0
    with pytest.raises(ValueError):
        qa.bootstrap_ci([1.0], iterations=0)
    with pytest.raises(ValueError):
        qa.bootstrap_ci([1.0], confidence=1.5)


def test_benjamini_hochberg_preserves_order_and_controls_fdr():
    out = qa.benjamini_hochberg([0.01, 0.04, 0.03, 0.002], alpha=0.05)
    assert out["m"] == 4 and out["any_significant"] is True
    assert [r["index"] for r in out["results"]] == [0, 1, 2, 3]
    assert all(r["reject"] for r in out["results"])
    assert out["results"][0]["p_adjusted"] == pytest.approx(0.02)
    assert out["results"][3]["p_adjusted"] == pytest.approx(0.008)
    none = qa.benjamini_hochberg([0.132, 0.503, 0.448, 0.996, 0.910])
    assert none["any_significant"] is False
    assert none["results"][0]["p_adjusted"] == pytest.approx(0.66)
    assert qa.benjamini_hochberg([])["m"] == 0
    with pytest.raises(ValueError):
        qa.benjamini_hochberg([0.5, 1.2])
    with pytest.raises(ValueError):
        qa.benjamini_hochberg([0.5], alpha=0)


def test_monte_carlo_drawdown_bounds_and_observed():
    vals = [1.0, -1.0, 1.0, -1.0]
    out = qa.monte_carlo_drawdown(vals, iterations=300, seed=3)
    assert out["n"] == 4
    assert out["observed_max_dd_r"] == 1.0
    assert 0 <= out["p50_max_dd_r"] <= out["p95_max_dd_r"] <= out["worst_max_dd_r"]
    assert out["p95_max_dd_r"] <= 4.0
    all_loss = qa.monte_carlo_drawdown([-1.0, -1.0], iterations=50, seed=1)
    assert all_loss["observed_max_dd_r"] == 2.0
    assert all_loss["p95_max_dd_r"] == 2.0
