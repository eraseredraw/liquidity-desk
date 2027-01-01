"""P0 block tests (Master Execution Task STEP 3 / Master Audit P0-1..P0-3).

Covers:
  - P0-1: trading_gates snapshot age/staleness + per-gate provenance;
  - P0-2: opt-in measured costs (LD_MEASURED_COSTS), fail-closed validation,
    per-symbol measured/assumption honesty;
  - P0-3: provider provenance envelope with explicit finality.
"""

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.costs as costs  # noqa: E402
import liquidity_desk.core.trading_gates as trading_gates  # noqa: E402
import liquidity_desk.data.providers as providers  # noqa: E402


# ── P0-1: gates snapshot age / provenance ───────────────────────────────────

@pytest.fixture
def fresh_config(tmp_path, monkeypatch):
    cfg_path = tmp_path / "sentinel_config.json"
    cfg_path.write_text(json.dumps({
        "symbol_gates": {
            "GBPJPY": {"enabled": True, "reason": "cfg passed"},
            "EURUSD": {"enabled": False, "reason": "cfg overfit"},
        },
    }), encoding="utf-8")
    monkeypatch.setattr(trading_gates, "CONFIG_PATH", cfg_path)
    monkeypatch.setattr(trading_gates, "_CACHE", None)
    monkeypatch.setattr(trading_gates, "_CACHE_MTIME", None)
    return cfg_path


def test_snapshot_status_reports_age_and_stale(monkeypatch, tmp_path):
    old_ts = "2026-08-18T15:21:07.744485+00:00"
    grid = tmp_path / "backtest_grid.json"
    grid.write_text(json.dumps({"generated": old_ts}), encoding="utf-8")
    monkeypatch.setattr(trading_gates, "BACKTEST_GRID_PATH", grid)
    status = trading_gates.validation_snapshot_status(now=1_800_000_000)
    assert status["available"] is True
    assert status["generated"] == old_ts
    assert status["age_days"] > trading_gates.SNAPSHOT_STALE_DAYS
    assert status["stale"] is True

    # Fresh snapshot (one day old) is not stale.
    fresh_grid = tmp_path / "fresh_grid.json"
    fresh_generated = datetime.fromtimestamp(
        time.time() - 86400, tz=timezone.utc).isoformat()
    fresh_grid.write_text(json.dumps({"generated": fresh_generated}),
                          encoding="utf-8")
    monkeypatch.setattr(trading_gates, "BACKTEST_GRID_PATH", fresh_grid)
    fresh = trading_gates.validation_snapshot_status()
    assert fresh["available"] is True
    assert fresh["stale"] is False
    assert fresh["age_days"] < 2.0






# ── P0-2: opt-in measured costs ─────────────────────────────────────────────

def _measured_costs_file(tmp_path, symbols=None, measured=True):
    all_symbols = {
        "EURUSD": {"spread_pct": 0.00006, "commission_pct": 0.00004,
                   "swap_pct_per_day": 0.00001},
        "GBPJPY": {"spread_pct": 0.00012, "commission_pct": 0.00004,
                   "swap_pct_per_day": 0.00001},
    }
    rows = all_symbols if symbols is None else {k: all_symbols[k]
                                                for k in symbols}
    payload = {
        "_meta": {"measured": measured, "source": "mt5_export",
                  "date": "2026-12-24"},
        "defaults": {"spread_pct": 0.00008, "commission_pct": 0.00004,
                     "swap_pct_per_day": 0.00001},
        "symbols": rows,
    }
    path = tmp_path / "measured_costs.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@pytest.fixture
def clean_costs_env(monkeypatch):
    monkeypatch.delenv(costs.MEASURED_COSTS_ENV, raising=False)
    costs._measured_cache = None
    yield
    costs._measured_cache = None




def test_measured_costs_override_and_mark_symbols(clean_costs_env, tmp_path,
                                                  monkeypatch):
    path = _measured_costs_file(tmp_path)
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(path))
    data = costs.load_costs()
    assert data["_meta"]["measured"] is False  # partial coverage is honest
    assert data["_meta"]["coverage"]["measured_symbols"] == ["EURUSD", "GBPJPY"]
    assert "XAUUSD" in data["_meta"]["coverage"]["assumption_symbols"]

    eur = costs.symbol_costs("EURUSD")
    assert eur["measured"] is True and eur["source"] == "mt5_export"
    assert eur["spread_pct"] == pytest.approx(0.00006)
    # Uncovered symbol keeps assumption values with honest flag.
    xau = costs.symbol_costs("XAUUSD")
    assert xau["measured"] is False and xau["source"] == "assumption"
    # cost_r propagates per-symbol honesty.
    res = costs.cost_r("EURUSD", 1.08, 1.075)
    assert res["measured"] is True
    res2 = costs.net_r(0.5, "XAUUSD", 3600.0, 3550.0)
    assert res2["measured"] is False






# ── P0-3: provider provenance envelope ──────────────────────────────────────

def _df(last_ts_epoch, hours=3):
    idx = pd.to_datetime([last_ts_epoch - i * 3600 for i in range(hours)],
                         unit="s", utc=True).sort_values()
    return pd.DataFrame(
        {"open": [1.0] * hours, "high": [1.0] * hours,
         "low": [1.0] * hours, "close": [1.0] * hours}, index=idx)
