"""F9b validation tests: fallback geometry, combined F9+F9b MT, gates, schema."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.setups_backtest as sb  # noqa: E402
import liquidity_desk.trading.validation_f9 as v9  # noqa: E402
import liquidity_desk.trading.validation_f9b as v9b  # noqa: E402


def _trade(i: int, net_r: float, *, tier: str = "B", ts: str | None = None) -> dict:
    return {
        "symbol": "EURUSD", "setup": "breakout", "side": "long",
        "entry": 100.0, "sl": 99.0, "tp": 102.0,
        "entry_ts": ts or f"2025-{1 + i // 28:02d}-{1 + i % 28:02d}T00:00:00+00:00",
        "result": "win" if net_r > 0 else "loss",
        "bars_held": 10, "days": 0.4,
        "gross_r": net_r + 0.1, "cost_r": 0.1, "net_r": net_r,
        "measured": False, "cost_source": "assumption", "win": net_r > 0,
        "tier": tier,
    }


def _monthly_trades(n: int = 18, edge: float = 0.4) -> list[dict]:
    stamps = pd.date_range("2024-01-15", periods=n, freq="MS", tz="UTC")
    rows = []
    for i, ts in enumerate(stamps):
        net = edge if i % 2 == 0 else -1.0
        rows.append(_trade(i, net, ts=(ts + pd.Timedelta(days=5)).isoformat()))
    return rows


def _positive_trades(n: int = 100, edge: float = 0.5) -> list[dict]:
    stamps = pd.date_range("2024-01-15", periods=n, freq="D", tz="UTC")
    return [_trade(i, edge, ts=(ts + pd.Timedelta(hours=1)).isoformat())
            for i, ts in enumerate(stamps)]


def _df(n: int = 120) -> pd.DataFrame:
    idx = pd.date_range("2025-01-01", periods=n, freq="1h", tz="UTC")
    closes = [100.0 + (i % 7) * 0.1 for i in range(n)]
    return pd.DataFrame({
        "open": closes, "high": [c + 0.5 for c in closes],
        "low": [c - 0.5 for c in closes], "close": closes,
    }, index=idx)


def _flat_atr_df(n: int = 80) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=n, freq="5min", tz="UTC")
    closes = [100.0] * n
    return pd.DataFrame({
        "open": closes, "high": [101.0] * n,
        "low": [99.0] * n, "close": closes,
    }, index=idx)


def _f9_fixture(path: Path, n_cells: int = 2) -> None:
    symbols = {"EURUSD": {}}
    kinds = ("breakout_h1", "reversal_m5")
    for kind in kinds[:n_cells]:
        symbols["EURUSD"][kind] = {
            "setup": kind, "symbol": "EURUSD",
            "splits": {
                "holdout": {
                    "summary": {"n_closed": 10, "net_exp": 0.1},
                    "p_value": 0.5,
                },
            },
        }
    path.write_text(json.dumps({
        "schema_version": "f9.validation.v1",
        "h70": {"status": "N", "verdict": "rejected"},
        "symbols": symbols,
    }), encoding="utf-8")


@pytest.mark.parametrize("side,setup_levels", [
    ("long", {"sl": 99.5, "tp": 101.0}),
    ("short", {"sl": 100.5, "tp": 99.0}),
])
def test_fallback_geometry_uses_actual_entry_and_atr_distances(
        monkeypatch, side, setup_levels):
    df = _flat_atr_df()
    atr = float(sb.setups.atr_series(df, 14).iloc[30])
    assert atr == pytest.approx(2.0)

    def fake_setup(*args, **kwargs):
        return {"setup": "reversal", "side": side, **setup_levels}

    monkeypatch.setattr(sb.setups, "reversal_setup", fake_setup)
    trades = sb.run_event_backtest(
        df, "reversal", "EURUSD", lambda ts: [{"level": 100.0, "side": side}],
        hold_bars=3, bars_per_day=288, exit_shape={"stop_atr": 1.0,
                                                   "target_atr": 3.0})
    assert trades
    trade = trades[0]
    entry = 100.0
    assert trade["entry"] == pytest.approx(entry)
    assert trade["sl"] == pytest.approx(entry - 1.0 * atr if side == "long"
                                        else entry + 1.0 * atr)
    assert trade["tp"] == pytest.approx(entry + 3.0 * atr if side == "long"
                                        else entry - 3.0 * atr)
    assert trade["net_r"] < 0


def test_fallback_shape_constants_pre_registered():
    assert v9b.STOP_ATR == 1.0
    assert v9b.TARGETS == (3.0, 4.0)
    assert v9b.EXPECTED_WR_PCT == [30, 45]
    assert v9b.DEFAULTS["stop_atr"] == 1.0
    assert v9b.DEFAULTS["target_atr"] == [3.0, 4.0]


def test_fallback_lookahead_audit_passes_with_exit_shape():
    df = _df(120)
    for target in (3.0, 4.0):
        res = v9.lookahead_audit(
            df, "breakout", "EURUSD", hold_bars=5,
            exit_shape={"stop_atr": 1.0, "target_atr": target})
        assert res["passed"] is True
        assert res["zones_match"] and res["trades_match"]
        assert res["future_perturbation_match"] and res["entry_is_bar_open"]


def test_evaluate_cell_metrics_bootstrap_wf_and_costs():
    trades = _monthly_trades(18)
    cell = v9b.evaluate_cell("breakout_h1", "EURUSD", 4.0, trades,
                             df=_df(120), hold_bars=24, bars_per_day=24)
    assert cell["setup"] == "breakout_h1"
    assert cell["symbol"] == "EURUSD"
    assert cell["target_atr"] == 4.0
    assert cell["exit_shape"] == {"stop_atr": 1.0, "target_atr": 4.0}
    assert cell["tier"] == "B"
    assert set(cell["splits"]) == {"dev", "oos", "holdout"}
    hold = cell["splits"]["holdout"]
    assert hold["bootstrap"]["n_boot"] == 1000
    assert hold["costs_measured"] is False
    assert hold["costs_source"] == "assumption"
    assert cell["walk_forward"]["params"] == {"train_months": 12,
                                               "test_months": 3}
    assert cell["lookahead"]["passed"] is True
    assert cell["costs_measured"] is False


def test_run_validation_combined_multiple_testing_counts(tmp_path, monkeypatch):
    f9_path = tmp_path / "f9.json"
    _f9_fixture(f9_path, n_cells=2)
    base = _monthly_trades(18)
    monkeypatch.setattr(v9, "load_market_data",
                        lambda sym, yahoo, kind: (_df(120), "cache"))
    monkeypatch.setattr(sb, "run_event_backtest",
                        lambda *a, **k: [dict(t) for t in base])
    monkeypatch.setattr(v9, "lookahead_audit",
                        lambda *a, **k: {"passed": True, "trades_compared": 1})

    report = v9b.run_validation(
        symbols={"EURUSD": "EURUSD=X"},
        kinds=("breakout_h1", "reversal_m5"),
        targets=(3.0, 4.0),
        f9_report_path=f9_path,
    )
    assert v9b.validate_report_schema(report) == []
    assert report["cells_count"] == 4
    assert len(report["tables"]) == 4 * 3 * 4
    assert {r["target_atr"] for r in report["tables"]} == {3.0, 4.0}
    assert all(r["costs_measured"] is False
               and r["costs_source"] == "assumption"
               for r in report["tables"])
    mt = report["multiple_testing"]
    assert mt["f9_cells_count"] == 2
    assert mt["f9b_cells_count"] == 4
    assert mt["cells_count"] == 6
    assert len(mt["tests"]) == 6
    assert sum(1 for row in mt["tests"] if row["source"] == "F9") == 2
    assert sum(1 for row in mt["tests"] if row["source"] == "F9b") == 4
    assert mt["bonferroni"]["k_tests"] == 6
    assert mt["holm"]["k_tests"] == 6 and mt["bh"]["k_tests"] == 6
    assert report["verdict"]["f9b"] == "NO-GO"
    assert report["h70"]["verdict"] == "rejected"
    assert report["fallback_shape"]["stop_atr"] == 1.0
    assert report["fallback_shape"]["target_atr"] == [3.0, 4.0]


def test_run_validation_go_gate_requires_n20_and_exp03(tmp_path, monkeypatch):
    f9_path = tmp_path / "f9.json"
    _f9_fixture(f9_path, n_cells=2)
    positive = _positive_trades(100, edge=0.5)
    monkeypatch.setattr(v9, "load_market_data",
                        lambda sym, yahoo, kind: (_df(120), "cache"))
    monkeypatch.setattr(sb, "run_event_backtest",
                        lambda *a, **k: [dict(t) for t in positive])
    monkeypatch.setattr(v9, "lookahead_audit",
                        lambda *a, **k: {"passed": True, "trades_compared": 1})
    report = v9b.run_validation(
        symbols={"EURUSD": "EURUSD=X"}, kinds=("breakout_h1",),
        targets=(3.0, 4.0), f9_report_path=f9_path)
    assert v9b.validate_report_schema(report) == []
    assert report["go_summary"]["go_count"] == 2
    assert report["go_summary"]["go_cells"][0]["n"] >= 20
    assert report["verdict"]["f9b"] == "GO (conditional on measured costs)"
    assert report["verdict"]["conditional_on_measured_costs"] is True


def test_offline_graceful_skip_without_cache(tmp_path, monkeypatch):
    f9_path = tmp_path / "f9.json"
    _f9_fixture(f9_path, n_cells=2)
    monkeypatch.setattr(v9, "LOCK_CACHE", tmp_path / "lock")
    monkeypatch.setattr(v9, "CACHE_DIR", tmp_path / "f9")
    monkeypatch.setattr(sb, "_fetch_for_backtest",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    report = v9b.run_validation(
        symbols={"EURUSD": "EURUSD=X"}, kinds=("breakout_h1",),
        targets=(3.0, 4.0), f9_report_path=f9_path)
    assert report["cells_count"] == 0
    blocks = report["symbols"]["EURUSD"]["breakout_h1"]
    for key in ("t3", "t4"):
        err = blocks[key]
        assert "offline" in err["error"] or "no breakout_h1 data" in err["error"]
        assert err["costs_measured"] is False
        assert err["costs_source"] == "assumption"
    assert report["verdict"]["f9b"] == "NO-GO"
    assert report["h70"]["verdict"] == "rejected"
    mt = report["multiple_testing"]
    assert mt["cells_count"] == 2 and mt["f9b_cells_count"] == 0
    assert v9b.validate_report_schema(report) == []


def test_event_recording_schema(tmp_path):
    report = {
        "cells_count": 40,
        "fallback_shape": {"stop_atr": 1.0, "target_atr": [3.0, 4.0],
                           "expected_wr_pct": [30, 45]},
        "kill_summary": {"killed_count": 40},
        "go_summary": {"go_count": 0},
        "multiple_testing": {"cells_count": 60, "f9_cells_count": 20,
                             "f9b_cells_count": 40},
        "verdict": {"f9b": "NO-GO", "costs_measured": False,
                    "costs_source": "assumption"},
    }
    path = tmp_path / "agent_events.jsonl"
    ev = v9b.emit_validation_event(report, path=path)
    rows = [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1 and rows[0] == ev
    assert set(ev) == {"ts", "seat", "kind", "text", "artifact"}
    assert ev["seat"] == "CHIEF" and ev["kind"] == "validation_f9b"
    assert ev["artifact"]["verdict"] == "NO-GO"
    assert ev["artifact"]["mt_cells_count"] == 60
    assert ev["artifact"]["costs_measured"] is False
    assert ev["artifact"]["costs_source"] == "assumption"
    assert "T" in ev["ts"]


def test_validate_report_schema_rejects_broken():
    broken = {"schema_version": "bad", "phase": "F9b"}
    errors = v9b.validate_report_schema(broken)
    assert any("bad schema_version" in e for e in errors)
    assert any("missing costs" in e for e in errors)
    assert any("bad verdict.f9b" in e for e in errors)


def test_actual_f9_report_supplies_20_cells():
    tests, data = v9b.load_f9_tests()
    assert data["schema_version"] == "f9.validation.v1"
    assert len(tests) == 20
    assert all(0.0 <= t["raw_p"] <= 1.0 for t in tests)
    assert all(t["source"] == "F9" for t in tests)
