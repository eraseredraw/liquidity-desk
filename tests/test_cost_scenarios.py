"""Phase D (S6): cost scenarios and expectancy sensitivity.

Scenarios are multipliers on configured cost assumptions. They must never be
presented as measured market facts, and existing measured/assumption flags
must remain honest per symbol.
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from liquidity_desk.core import costs  # noqa: E402
import liquidity_desk.trading.paper_engine as pe  # noqa: E402
import liquidity_desk.trading.strategy_intelligence as si  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_costs_env(monkeypatch, tmp_path):
    monkeypatch.delenv(costs.MEASURED_COSTS_ENV, raising=False)
    costs._measured_cache = None
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.delenv(pe.PAPER_AUTO_ENV, raising=False)
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)
    yield
    costs._measured_cache = None


def test_cost_scenarios_scale_configured_values_and_never_claim_measured():
    scenarios = costs.cost_scenarios()
    assert {"base", "pessimistic", "optimistic"} <= set(scenarios)
    assert scenarios["_meta"]["measured"] is False
    assert scenarios["_meta"]["multipliers"] == {
        "base": 1.0, "pessimistic": 2.0, "optimistic": 0.5}
    assert scenarios["_meta"]["base_costs_measured"] is False

    for symbol in ("EURUSD", "GBPJPY", "XAUUSD", "BTCUSD"):
        configured = costs.symbol_costs(symbol)
        base = scenarios["base"][symbol]
        assert base["measured"] is False
        assert base["spread_pct"] == pytest.approx(configured["spread_pct"])
        assert base["commission_pct"] == pytest.approx(configured["commission_pct"])
        assert base["swap_pct_per_day"] == pytest.approx(configured["swap_pct_per_day"])
        for name, mult in (("optimistic", 0.5), ("pessimistic", 2.0)):
            row = scenarios[name][symbol]
            assert row["scenario"] == name and row["multiplier"] == mult
            assert row["measured"] is False
            assert row["source"] == "assumption_scenario"
            assert row["spread_pct"] == pytest.approx(
                configured["spread_pct"] * mult)
            assert row["commission_pct"] == pytest.approx(
                configured["commission_pct"] * mult)
            assert row["swap_pct_per_day"] == pytest.approx(
                configured["swap_pct_per_day"] * mult)

    # Existing per-symbol/API flags remain untouched assumption values.
    assert costs.symbol_costs("EURUSD")["measured"] is False
    assert costs.symbol_costs("EURUSD")["source"] == "assumption"


def test_scaled_scenarios_stay_assumption_even_with_measured_base(tmp_path,
                                                                  monkeypatch):
    rows = {
        "EURUSD": {"spread_pct": 0.00006, "commission_pct": 0.00004,
                   "swap_pct_per_day": 0.00001},
        "GBPJPY": {"spread_pct": 0.00012, "commission_pct": 0.00004,
                   "swap_pct_per_day": 0.00001},
    }
    path = tmp_path / "measured_costs.json"
    path.write_text(json.dumps({
        "_meta": {"measured": True, "source": "mt5_export", "date": "2026-12-24"},
        "defaults": {"spread_pct": 0.00008, "commission_pct": 0.00004,
                     "swap_pct_per_day": 0.00001},
        "symbols": rows,
    }), encoding="utf-8")
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(path))

    scenarios = costs.cost_scenarios()
    assert scenarios["base"]["EURUSD"]["measured"] is True
    assert scenarios["base"]["EURUSD"]["source"] == "mt5_export"
    assert scenarios["base"]["XAUUSD"]["measured"] is False
    for name in ("pessimistic", "optimistic"):
        eur = scenarios[name]["EURUSD"]
        assert eur["measured"] is False
        assert eur["source"] == "assumption_scenario"
        assert eur["base_measured"] is True
        assert eur["spread_pct"] == pytest.approx(
            0.00006 * costs.COST_SCENARIO_MULTIPLIERS[name])
        assert scenarios[name]["XAUUSD"]["base_measured"] is False
    # Existing measured propagation is not touched by scenario generation.
    assert costs.symbol_costs("EURUSD")["measured"] is True
    assert costs.cost_r("EURUSD", 1.08, 1.075)["measured"] is True


def test_expectancy_under_scenarios_math_empty_and_invalid_rows():
    trades = [
        {"gross_r": 2.0, "cost_r": 0.1, "costs_measured": False},
        {"gross_r": -1.0, "cost_r": 0.1, "closed_r": -1.1},
        {"gross_r": None, "cost_r": 0.1},  # not a closed trade
        {"gross_r": 1.0, "cost_r": -0.01},  # invalid negative cost
    ]
    out = costs.expectancy_under_scenarios(trades)
    assert out["status"] == "ok" and out["n_trades"] == 2
    assert out["skipped_trades"] == 2
    assert out["_meta"]["measured"] is False
    assert out["base_costs_measured"] is False

    expected = {"optimistic": (0.5, 0.45, 1.95 / 1.05),
                "base": (1.0, 0.4, 1.9 / 1.1),
                "pessimistic": (2.0, 0.3, 1.8 / 1.2)}
    for name, (mult, exp, pf) in expected.items():
        row = out[name]
        assert row["multiplier"] == mult
        assert row["measured"] is False
        assert row["expectancy_r"] == pytest.approx(exp)
        assert row["avg_cost_r"] == pytest.approx(0.1 * mult)
        assert row["avg_gross_r"] == pytest.approx(0.5)
        assert row["total_r"] == pytest.approx(exp * 2)
        assert row["winrate_pct"] == 50.0
        assert row["profit_factor"] == pytest.approx(pf, abs=1e-3)

    empty = costs.expectancy_under_scenarios([])
    assert empty["status"] == "no_data" and empty["n_trades"] == 0
    for name in ("base", "pessimistic", "optimistic"):
        assert empty[name]["expectancy_r"] is None
        assert empty[name]["winrate_pct"] is None
        assert empty[name]["measured"] is False
    assert costs.expectancy_under_scenarios("broken")["status"] == "no_data"

    # Snapshot dicts with an `orders` list are accepted too.
    snap = {"orders": [{"gross_r": 1.0, "closed_r": 0.9, "status": "closed"}]}
    via_snap = costs.expectancy_under_scenarios(snap)
    assert via_snap["n_trades"] == 1
    assert via_snap["base"]["expectancy_r"] == pytest.approx(0.9)
    assert via_snap["pessimistic"]["expectancy_r"] == pytest.approx(0.8)


def test_account_diagnostics_includes_aligned_cost_scenarios():
    orders = []
    for i, r in enumerate([0.4] * 35 + [-0.2] * 5):
        orders.append({
            "id": f"o{i}", "status": "closed", "symbol": "GBPJPY",
            "closed_at": f"2026-01-01T00:{i:02d}:00+00:00",
            "closed_r": r, "gross_r": r + 0.05, "cost_r": 0.05,
            "gross_pnl_usd": r * 100.0, "cost_money": 2.0,
            "pnl_usd": r * 100.0 - 2.0, "costs_source": "assumption",
            "costs_measured": False,
        })
    snap = {
        "account": "single_entry", "strategy": "single_entry",
        "strategy_version": pe.STRATEGY_VERSIONS["single_entry"],
        "orders": orders, "equity": 100000.0, "cash": 99000.0,
        "stats": {"open": 0, "signals": {"total": 0}},
    }
    diag = si.account_diagnostics(snap, n_boot=10)
    cs = diag["cost_scenarios"]
    assert cs["status"] == "ok" and cs["n_trades"] == 40
    assert cs["base"]["expectancy_r"] == pytest.approx(diag["avg_r"], abs=1e-4)
    assert diag["stress_2x_cost_net_r"] == pytest.approx(
        cs["pessimistic"]["expectancy_r"])
    assert diag["avg_cost_r"] == pytest.approx(cs["base"]["avg_cost_r"])
    assert cs["optimistic"]["expectancy_r"] > cs["base"]["expectancy_r"] > (
        cs["pessimistic"]["expectancy_r"])
    assert cs["_meta"]["measured"] is False
    assert all(cs[name]["measured"] is False
               for name in ("base", "pessimistic", "optimistic"))

    empty = si.account_diagnostics({
        "account": "single_entry", "strategy": "single_entry",
        "strategy_version": pe.STRATEGY_VERSIONS["single_entry"],
        "orders": [], "stats": {"open": 0, "signals": {"total": 0}},
    }, n_boot=10)
    assert empty["cost_scenarios"]["status"] == "no_data"
    assert empty["stress_2x_cost_net_r"] is None


def test_paper_snapshot_exposes_cost_scenario_indicator_without_measuring():
    snap = pe.snapshot()
    assert snap["cost_scenarios"]["status"] == "no_data"
    assert snap["cost_scenarios"]["n_trades"] == 0

    prices = {"GBPJPY": {"price": 206.2}, "USDJPY": {"price": 150.0}}
    opened = pe.place_order({
        "symbol": "GBPJPY", "side": "buy", "entry": 206.2, "stop": 205.2,
        "tp": 208.2, "risk_pct": 0.5,
    }, prices)
    assert opened["ok"] is True
    # Open trades are not closed trades and must not enter expectancy.
    assert pe.snapshot()["cost_scenarios"]["n_trades"] == 0
    closed = pe.close_order(opened["order"]["id"], prices)
    assert closed["ok"] is True and closed["order"]["status"] == "closed"

    snap = pe.snapshot()
    cs = snap["cost_scenarios"]
    assert cs["status"] == "ok" and cs["n_trades"] == 1
    assert cs["base_costs_measured"] is False
    assert cs["_meta"]["measured"] is False
    assert cs["base"]["expectancy_r"] == pytest.approx(
        closed["order"]["closed_r"], abs=1e-3)
    assert cs["pessimistic"]["expectancy_r"] < cs["base"]["expectancy_r"]
    assert cs["optimistic"]["expectancy_r"] > cs["base"]["expectancy_r"]
    assert webui.paper_snapshot()["cost_scenarios"]["n_trades"] == 1
