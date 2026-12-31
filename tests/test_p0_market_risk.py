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


def test_snapshot_status_missing_or_corrupt_is_stale_fail_closed(
        monkeypatch, tmp_path):
    missing = tmp_path / "missing.json"
    monkeypatch.setattr(trading_gates, "BACKTEST_GRID_PATH", missing)
    status = trading_gates.validation_snapshot_status()
    assert status["available"] is False and status["stale"] is True

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(trading_gates, "BACKTEST_GRID_PATH", corrupt)
    status = trading_gates.validation_snapshot_status()
    assert status["available"] is False and status["stale"] is True
    assert "не разбирается" in status["reason"]


def test_gate_status_carries_source_override_and_snapshot(fresh_config,
                                                          monkeypatch,
                                                          tmp_path):
    grid = tmp_path / "backtest_grid.json"
    grid.write_text(json.dumps({
        "generated": "2026-08-18T15:21:07.744485+00:00"}), encoding="utf-8")
    monkeypatch.setattr(trading_gates, "BACKTEST_GRID_PATH", grid)

    status = trading_gates.status()
    # Defaults + config overrides: all five known symbols, never fewer.
    assert set(status) == {"GBPJPY", "EURUSD", "XAUUSD", "GBPUSD", "DAX"}
    gbp = status["GBPJPY"]
    eur = status["EURUSD"]
    assert gbp["source"] == "symbol_gates" and eur["source"] == "symbol_gates"
    assert gbp["enabled"] is True and eur["enabled"] is False
    assert gbp["snapshot_generated"] == "2026-08-18T15:21:07.744485+00:00"
    assert gbp["snapshot_age_days"] > trading_gates.SNAPSHOT_STALE_DAYS
    assert gbp["snapshot_stale"] is True and eur["snapshot_stale"] is True
    assert gbp["owner_override"] is False
    assert status["DAX"]["source"] == "default"

    # Default gates (no config override) report source=default.
    monkeypatch.setattr(trading_gates, "CONFIG_PATH",
                        tmp_path / "absent_config.json")
    monkeypatch.setattr(trading_gates, "_CACHE", None)
    monkeypatch.setattr(trading_gates, "_CACHE_MTIME", None)
    status = trading_gates.status()
    assert status["GBPJPY"]["source"] == "default"

    # holdout_override marks the owner decision explicitly (real-world usage:
    # symbol_gates enables the symbol, holdout_override records the reason).
    cfg = tmp_path / "override_config.json"
    cfg.write_text(json.dumps({
        "symbol_gates": {
            "XAUUSD": {"enabled": True, "reason": "owner enabled"}},
        "holdout_override": {
            "XAUUSD": {"enabled": True, "reason": "owner decision"}}}),
        encoding="utf-8")
    monkeypatch.setattr(trading_gates, "CONFIG_PATH", cfg)
    monkeypatch.setattr(trading_gates, "_CACHE", None)
    monkeypatch.setattr(trading_gates, "_CACHE_MTIME", None)
    status = trading_gates.status()
    assert status["XAUUSD"]["owner_override"] is True
    assert status["XAUUSD"]["enabled"] is True
    assert status["XAUUSD"]["source"] == "symbol_gates"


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


def test_env_unset_keeps_assumption_contract(clean_costs_env):
    assert costs.load_costs()["_meta"]["measured"] is False
    c = costs.symbol_costs("EURUSD")
    assert c["measured"] is False and c["source"] == "assumption"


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


def test_full_measured_coverage_marks_meta_measured(clean_costs_env, tmp_path,
                                                    monkeypatch):
    path = tmp_path / "full_costs.json"
    rows = {}
    for sym in ("EURUSD", "GBPUSD", "AUDUSD", "USDCHF", "USDJPY",
                "EURJPY", "GBPJPY", "XAUUSD", "DAX", "BTCUSD"):
        rows[sym] = {"spread_pct": 0.0001, "commission_pct": 0.00002,
                     "swap_pct_per_day": 0.00001}
    path.write_text(json.dumps({
        "_meta": {"measured": True, "source": "broker_export",
                  "date": "2026-12-24"},
        "defaults": {"spread_pct": 0.0001, "commission_pct": 0.00002,
                     "swap_pct_per_day": 0.00001},
        "symbols": rows,
    }), encoding="utf-8")
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(path))
    data = costs.load_costs()
    assert data["_meta"]["measured"] is True
    assert data["_meta"]["coverage"]["assumption_symbols"] == []
    for sym in rows:
        assert costs.symbol_costs(sym)["measured"] is True


def test_invalid_measured_costs_fail_loudly(clean_costs_env, tmp_path,
                                            monkeypatch):
    # measured=false in the file must be rejected (assumption masquerade).
    path = _measured_costs_file(tmp_path, measured=False)
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(path))
    with pytest.raises(ValueError, match="measured must be true"):
        costs.load_costs()

    # Missing file fails loudly too.
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV,
                       str(tmp_path / "absent.json"))
    with pytest.raises(ValueError, match="не найден"):
        costs.load_costs()

    # A field-less symbol row is rejected.
    bad = tmp_path / "bad_row.json"
    bad.write_text(json.dumps({
        "_meta": {"measured": True, "source": "mt5"},
        "defaults": {"spread_pct": 0.0001, "commission_pct": 0.00002,
                     "swap_pct_per_day": 0.0},
        "symbols": {"EURUSD": {"spread_pct": 0.0001}},
    }), encoding="utf-8")
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(bad))
    with pytest.raises(ValueError, match="commission_pct"):
        costs.symbol_costs("EURUSD")


# ── P0-3: provider provenance envelope ──────────────────────────────────────

def _df(last_ts_epoch, hours=3):
    idx = pd.to_datetime([last_ts_epoch - i * 3600 for i in range(hours)],
                         unit="s", utc=True).sort_values()
    return pd.DataFrame(
        {"open": [1.0] * hours, "high": [1.0] * hours,
         "low": [1.0] * hours, "close": [1.0] * hours}, index=idx)


def test_fetch_attaches_full_provenance(monkeypatch):
    now = int(time.time())
    final_bar = now // 3600 * 3600 - 3600  # last fully closed H1 bar

    def fake_provider(symbol, interval, range_):
        df = _df(final_bar)
        return df

    monkeypatch.setattr(providers, "_real_key", lambda name: True)
    monkeypatch.setattr(providers, "twelvedata", fake_provider)
    df = providers.fetch("GBPJPY=X", "1h", "2mo")
    env = providers.provenance_envelope(df)
    assert env["provider"] == "twelvedata"
    assert env["source_symbol"] == "GBP/JPY"
    assert env["normalized_symbol"] == "GBPJPY"
    assert env["asset_class"] == "forex"
    assert env["instrument_fidelity"] == "exact"
    assert env["timeframe"] == "1h"
    assert env["interval_seconds"] == 3600
    assert env["fetched_at"] >= final_bar + 3600
    assert env["last_bar_final"] is True
    assert env["bar_open_semantics"] is True
    assert env["validation_status"] == "PASS"


def test_envelope_marks_incomplete_last_bar():
    now = int(time.time())
    live_bar = now // 3600 * 3600  # current, still forming bar
    df = _df(live_bar)
    df.attrs.update({
        "provider": "kraken", "source_symbol": "XBTUSD",
        "normalized_symbol": "BTCUSD", "asset_class": "crypto",
        "instrument_fidelity": "exact", "timeframe": "1h",
        "fetched_at": now, "interval_seconds": 3600,
    })
    env = providers.provenance_envelope(df)
    assert env["last_bar_final"] is False


def test_envelope_fails_closed_on_unknown_fields():
    df = _df(int(time.time()))
    env = providers.provenance_envelope(df)
    assert env["provider"] is None
    assert env["last_bar_final"] is False
    assert env["interval_seconds"] is None
    assert env["validation_status"] is None


def test_asset_class_from_universe():
    assert providers.asset_class("BTCUSD") == "crypto"
    assert providers.asset_class("GBPJPY") == "forex"
    assert providers.asset_class("XAUUSD") == "metal"
    assert providers.asset_class("DAX") == "index"
    assert providers.asset_class("NOPE") == "unknown"
