"""Deterministic tests for read-only Phase E/F lifecycle diagnostics."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.lifecycle_audit as la  # noqa: E402


def _order(oid: str = "o-1", **overrides) -> dict:
    row = {
        "id": oid,
        "opened_at": "2026-12-01T00:00:00+00:00",
        "status": "closed",
        "account": "single_entry",
        "strategy": "zone",
        "strategy_version": "v3",
        "signal_id": "sig-1",
        "data_quality": "ok",
        "plan_source": "risk_engine",
        "hypothesis_source": "analysis_context",
        "symbol": "EURUSD",
        "side": "buy",
        "entry": 1.1000,
        "stop": 1.0950,
        "tp": 1.1100,
        "lots": 0.1,
        "rr": 2.0,
        "risk_pct": 1.0,
        "risk_money": 10.0,
        "cost_r": 0.05,
        "cost_money": 0.5,
        "costs_measured": False,
        "costs_source": "assumption",
        "closed_at": "2026-12-01T04:00:00+00:00",
        "exit": 1.1100,
        "close_reason": "tp",
        "gross_r": 2.0,
        "closed_r": 1.95,
        "holding_days": 0.1667,
        "gross_pnl_usd": 20.0,
        "pnl_usd": 19.5,
    }
    row.update(overrides)
    return row


def test_audit_clean_snapshot_coverage_and_mfe_mae_from_bars():
    o1 = _order("o-1", marked_bars=[
        {"high": 1.1050, "low": 1.0980},
        {"high": 1.1100, "low": 1.1020},
    ])
    o2 = _order("o-2", side="sell", entry=1.2000, stop=1.2050, tp=1.1900,
                gross_r=2.0, closed_r=1.95, marked_bars=[
                    {"high": 1.2030, "low": 1.1950},
                ])
    out = la.audit_paper_lifecycle({"single_entry": {"orders": [o1]},
                                    "lot_acceleration": {"orders": [o2]}})
    assert out["ok"] is True
    assert out["read_only"] is True
    assert out["production_change_allowed"] is False
    assert out["budget_usd"] == 0.0
    assert out["orders_total"] == 2
    assert out["closed_orders"] == 2
    assert out["status_counts"] == {"closed": 2}
    assert out["per_account"] == {"lot_acceleration": {"orders_total": 1, "closed": 1},
                                  "single_entry": {"orders_total": 1, "closed": 1}}
    assert out["missing_required_fields"] == []
    assert out["overall_coverage_pct"] == 100.0
    assert out["provenance_coverage"]["data_quality"] == 1.0
    assert out["anomalies"] == []
    assert out["mfe_mae_available_orders"] == 2
    assert out["mfe_mae_unavailable_orders"] == 0
    assert "_mfe_mae_from_bars" not in out
    assert la._mfe_mae_from_bars(o1) == (2.0, 0.4)
    assert la._mfe_mae_from_bars(o2) == (1.0, 0.6)
    assert la._mfe_mae_from_bars(_order("o-3")) == (None, None)


def test_audit_detects_anomalies_without_fabricating_mfe_mae():
    bad = _order("o-1", closed_r=1.10, costs_measured=True, stop=1.1050,
                 holding_days=-1.0)
    dup = _order("o-1")
    out = la.audit_paper_lifecycle({"single_entry": {"orders": [bad, dup]}})
    assert out["ok"] is True
    assert out["orders_total"] == 2
    assert out["mfe_mae_available_orders"] == 0
    assert out["mfe_mae_unavailable_orders"] == 2
    assert out["optional_field_presence"]["marked_bars"] == 0.0
    codes = set(out["anomaly_counts"])
    assert {"duplicate_or_missing_order_id", "r_attribution_mismatch",
            "assumption_marked_as_measured", "invalid_stop_geometry",
            "negative_holding_days"} <= codes
    assert any(a["code"] == "r_attribution_mismatch" and a["gross_r"] == 2.0
               for a in out["anomalies"] if a["code"] == "r_attribution_mismatch")


def test_audit_invalid_snapshots_fail_closed():
    assert la.audit_paper_lifecycle({})["status"] == "invalid_data"
    assert la.audit_paper_lifecycle({"a": {"orders": "not-a-list"}})["status"] == "invalid_data"
    assert la.audit_paper_lifecycle({"a": {"orders": ["not-a-dict"]}})["status"] == "invalid_data"


def _sequence(n_losses_before: int = 0, *, seed_r: float = -1.0) -> list[dict]:
    rows = []
    for i in range(40):
        r = seed_r if i < n_losses_before else (1.5 if i % 2 == 0 else -1.0)
        rows.append({
            "candidate_id": f"c-{i}",
            "entry_ts": f"2026-12-{(i // 24) + 1:02d}T{i % 24:02d}:00:00+00:00",
            "closed_r": r,
            "split": "oos",
            "cost_model": "assumption_v1",
            "dataset_fingerprint": "fp-growth-v1",
            "costs_measured": False,
        })
    return rows


def test_growth_comparison_shared_inputs_no_martingale_and_risk_caps():
    rows = _sequence()
    out = la.compare_single_vs_acceleration(
        rows, split="oos", cost_model="assumption_v1",
        dataset_fingerprint="fp-growth-v1",
        starting_equity=1000.0, base_risk_pct=1.0, growth_cap=1.25,
        max_risk_pct=2.0)
    assert out["ok"] is True
    assert out["diagnostic_only"] is True
    assert out["production_change_allowed"] is False
    assert out["independent_validation"] is False
    assert out["no_martingale"] is True
    assert out["identical_inputs"] is True
    assert out["expectancy_r_identical_by_construction"] is True
    assert out["costs_measured"] is False
    assert out["sealed_holdout_rejected"] is True
    assert out["budget_usd"] == 0.0
    assert out["shared_context"]["dataset_fingerprint"] == "fp-growth-v1"
    assert out["single_entry"]["expectancy_r"] == out["lot_acceleration"]["expectancy_r"]
    assert out["single_entry"]["capital_utilization_pct_max"] == 1.0
    assert out["lot_acceleration"]["capital_utilization_pct_max"] <= 2.0
    assert out["lot_acceleration"]["capital_utilization_pct_mean"] >= 1.0
    assert out["single_entry"]["trades_executed"] == 40
    assert out["lot_acceleration"]["trades_executed"] == 40
    assert out["single_entry"]["sufficient_sample"] is True
    assert out["lot_acceleration"]["sufficient_sample"] is True
    assert out["lot_acceleration"]["ruin_triggered"] is False
    assert len(out["single_entry"]["equity_curve"]) == 41
    assert out["canonical_trade_stats"]["n"] == 40


def test_growth_comparison_dd_stop_and_tail_risk_flag():
    # Long losing streak first: win-gated acceleration never increases risk,
    # and the drawdown circuit breaker stops new trades.
    rows = _sequence(n_losses_before=30, seed_r=-1.0)
    for r in rows:
        r["dataset_fingerprint"] = "fp-dd-v1"
    out = la.compare_single_vs_acceleration(rows, dataset_fingerprint="fp-dd-v1",
                                            max_drawdown_stop_pct=10.0)
    assert out["ok"] is True
    assert out["single_entry"]["trades_skipped_by_dd_stop"] > 0
    assert out["lot_acceleration"]["trades_skipped_by_dd_stop"] > 0
    assert out["single_entry"]["severe_drawdown_triggered"] is False
    assert out["single_entry"]["capital_utilization_pct_max"] == 1.0
    assert out["lot_acceleration"]["capital_utilization_pct_max"] == 1.0
    assert out["single_entry"]["consecutive_losses_max"] == 30
    assert out["lot_acceleration"]["consecutive_losses_max"] == 30
    # Sharp rebound after a long flat stretch: acceleration amplifies exposure
    # on wins and can show disproportionate tail risk.
    rebounds = [dict(r, closed_r=(2.0 if i % 5 == 0 else -1.0),
                     dataset_fingerprint="fp-tail-v1")
                for i, r in enumerate(_sequence())]
    out2 = la.compare_single_vs_acceleration(rebounds, dataset_fingerprint="fp-tail-v1")
    assert out2["ok"] is True
    assert isinstance(out2["tail_risk_disproportionate"], bool)
    assert out2["tail_risk_ratio"] is not None


def test_growth_comparison_drawdown_metrics_are_peak_to_trough():
    seq = [{"closed_r": 2.0}, {"closed_r": -1.0},
           {"closed_r": -1.0}, {"closed_r": 3.0}]
    out = la.compare_single_vs_acceleration(
        seq, starting_equity=1000.0, base_risk_pct=1.0, max_risk_pct=2.0)
    single = out["single_entry"]
    curve = single["equity_curve"]
    peak = curve[0]
    worst_usd = 0.0
    for value in curve:
        peak = max(peak, value)
        worst_usd = max(worst_usd, peak - value)
    assert single["max_drawdown_usd"] == round(worst_usd, 2)
    assert single["max_drawdown_r"] == 2.0
    assert out["canonical_trade_stats"]["max_drawdown_r"] == 2.0


def test_growth_comparison_rejects_holdout_and_inconsistent_context():
    assert la.compare_single_vs_acceleration([])["status"] == "invalid_data"
    ho = [dict(r, split="holdout") for r in _sequence()]
    assert la.compare_single_vs_acceleration(ho)["status"] == "holdout_rejected"
    assert la.compare_single_vs_acceleration(_sequence(), split="HOLDOUT")["status"] == "holdout_rejected"
    assert la.compare_single_vs_acceleration(_sequence(), cost_model="HOLDOUT_v1")["status"] == "holdout_rejected"
    assert la.compare_single_vs_acceleration(_sequence(), base_risk_pct=0)["status"] == "invalid_parameters"
    assert la.compare_single_vs_acceleration(_sequence(), growth_cap=0.5)["status"] == "invalid_parameters"
    mixed = _sequence()
    mixed[0]["cost_model"] = "different"
    bad = la.compare_single_vs_acceleration(mixed, cost_model="assumption_v1")
    assert bad["status"] == "invalid_data"
    assert "cost_model" in bad["reason"]
    missing = _sequence()
    del missing[0]["closed_r"]
    assert la.compare_single_vs_acceleration(missing)["status"] == "invalid_data"
    measured = la.compare_single_vs_acceleration(
        _sequence(), measured_costs_validated=True)
    assert measured["costs_measured"] is False
