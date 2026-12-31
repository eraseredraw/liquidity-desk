"""Deterministic read-only comparison tests for paper account ledgers."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

import liquidity_desk.research.lifecycle_comparison as lc  # noqa: E402


def _order(sid, oid, *, gross_r, cost_r=0.04, mfe_r=None, mae_r=None,
           marked_bars=None, signal=None, side="buy"):
    return {
        "id": oid, "signal_id": sid, "status": "closed", "symbol": "EURUSD",
        "strategy": "single_entry", "side": side,
        "entry": 1.1000, "stop": 1.0950, "tp": 1.1100,
        "risk_money": 50.0, "gross_r": gross_r, "cost_r": cost_r,
        "closed_r": round(gross_r - cost_r, 4),
        "pnl_usd": round((gross_r - cost_r) * 50.0, 2),
        "holding_days": 0.5, "close_reason": "tp" if gross_r > 0 else "sl",
        "costs_measured": False, "costs_source": "assumption",
        "mfe_r": mfe_r, "mae_r": mae_r,
        "mfe_mae_source": "closed_h1_ohlc_observed" if mfe_r is not None else None,
        "marked_bars": marked_bars or [],
        "signal": signal or "buy",
    }


def _state(single, lot):
    return {"accounts": {
        "single_entry": {"orders": single, "cash": 1000.0, "equity": 1000.0,
                         "realized_pnl": 0.0, "realized_r": 0.0},
        "lot_acceleration": {"orders": lot, "cash": 1000.0, "equity": 1000.0,
                             "realized_pnl": 0.0, "realized_r": 0.0},
    }}


def test_empty_state_is_honest_and_read_only():
    out = lc.compare_paper_accounts(_state([], []))
    assert out["ok"] is True
    assert out["read_only"] is True
    assert out["production_change_allowed"] is False
    assert out["no_order_execution"] is True
    assert out["independently_validated"] is False
    assert out["costs_measured"] is False
    assert out["verdict"] == "NO_CLOSED_ORDERS"
    assert out["paired"]["verdict"] == "NO_PAIRED_CLOSED_TRADES"
    assert out["accounts"]["single_entry"]["exit_efficiency"]["verdict"] == "NO_OBSERVED_EXCURSIONS"


def test_paired_deltas_and_shared_metrics_with_no_anomalies():
    bars = [{"high": 1.1060, "low": 1.0980}, {"high": 1.1100, "low": 1.0990}]
    s = [_order("sig-1", "s-1", gross_r=2.0, mfe_r=2.0, mae_r=0.4,
                marked_bars=bars),
         _order("sig-2", "s-2", gross_r=-1.0, mfe_r=0.3, mae_r=1.0,
                marked_bars=bars)]
    l = [_order("sig-1", "l-1", gross_r=2.0, mfe_r=2.0, mae_r=0.4,
                marked_bars=bars),
         _order("sig-2", "l-2", gross_r=-1.2, mfe_r=0.3, mae_r=1.0,
                marked_bars=bars)]
    out = lc.compare_paper_accounts(_state(s, l), min_sample=2)
    assert out["lifecycle_audit"]["anomaly_counts"] == {}
    assert out["lifecycle_audit"]["orders_total"] == 4
    assert out["accounts"]["single_entry"]["closed_n"] == 2
    assert out["accounts"]["lot_acceleration"]["closed_n"] == 2
    assert out["accounts"]["single_entry"]["mfe_r_mean"] == 1.15
    assert out["accounts"]["single_entry"]["mae_r_mean"] == 0.7
    assert out["accounts"]["single_entry"]["exit_efficiency"]["observed_n"] == 2
    p = out["paired"]
    assert p["paired_n"] == 2
    assert p["mean_net_r_delta_lot_minus_single"] == -0.1
    assert p["total_net_r_delta_lot_minus_single"] == -0.2
    assert p["sign_flips"] == 0
    assert p["mean_mfe_r_delta"] == 0.0
    assert p["mean_mae_r_delta"] == 0.0
    assert p["mean_cost_r_delta"] == 0.0
    assert p["verdict"] == "DESCRIPTIVE_ONLY_NOT_INDEPENDENTLY_VALIDATED"
    assert out["verdict"] == "DESCRIPTIVE_ONLY_NOT_INDEPENDENTLY_VALIDATED"
    assert out["independently_validated"] is False
    assert out["costs_measured"] is False
    assert out["mfe_mae_convention"] == "positive_magnitude_in_R"


def test_duplicate_signal_ids_are_excluded_from_pairs_only():
    s = [_order("sig-dup", "s-1", gross_r=1.0),
         _order("sig-dup", "s-2", gross_r=1.0)]
    l = [_order("sig-dup", "l-1", gross_r=1.0)]
    out = lc.compare_paper_accounts(_state(s, l), min_sample=1)
    assert out["paired"]["paired_n"] == 0
    assert out["paired"]["verdict"] == "NO_PAIRED_CLOSED_TRADES"
    assert out["accounts"]["single_entry"]["closed_n"] == 2
    assert out["accounts"]["lot_acceleration"]["closed_n"] == 1


def test_full_sample_remains_descriptive_and_invalid_state_fails_loudly():
    s = [_order(f"sig-{i}", f"s-{i}", gross_r=1.0) for i in range(30)]
    l = [_order(f"sig-{i}", f"l-{i}", gross_r=1.0) for i in range(30)]
    out = lc.compare_paper_accounts(_state(s, l))
    assert out["paired"]["paired_n"] == 30
    assert out["paired"]["sufficient_sample"] is True
    assert out["verdict"] == "DESCRIPTIVE_ONLY_NOT_INDEPENDENTLY_VALIDATED"
    assert out["independently_validated"] is False
    with pytest.raises(ValueError, match="paper state"):
        lc.compare_paper_accounts([])
    with pytest.raises(ValueError, match="accounts"):
        lc.compare_paper_accounts({"orders": []})


def test_readonly_route_uses_real_paper_state_without_mutation(tmp_path, monkeypatch):
    import liquidity_desk.trading.paper_engine as pe
    import liquidity_desk.webui as webui
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    pe.save_state(pe._empty())
    before = pe.load_state()
    out = webui.lifecycle_comparison_route()
    after = pe.load_state()
    assert out["ok"] is True and out["read_only"] is True
    assert out["production_change_allowed"] is False
    assert out["verdict"] == "NO_CLOSED_ORDERS"
    assert out["lifecycle_audit"]["anomaly_counts"] == {}
    assert before == after
