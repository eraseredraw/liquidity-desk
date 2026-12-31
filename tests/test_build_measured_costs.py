# -*- coding: utf-8 -*-
"""Tests for the broker-export → measured-costs converter (F1)."""

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.costs as costs  # noqa: E402
import liquidity_desk.data.build_measured_costs as builder  # noqa: E402
from liquidity_desk.data.validate_costs import validate_costs  # noqa: E402


def _write_mt5_export(path: Path, *, rows: int = 200, spread_points: float = 20.0,
                      start: datetime | None = None, step_days: int = 1,
                      with_spread: bool = True, close: float = 1.1) -> Path:
    start = start or datetime(2026, 1, 1)
    lines = ["<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>"]
    for i in range(rows):
        stamp = start + timedelta(days=i * step_days)
        spread = spread_points if with_spread else ""
        lines.append(
            f"{stamp:%Y.%m.%d}\t{stamp:%H:%M:%S}\t{close:.5f}\t{close + 0.001:.5f}\t"
            f"{close - 0.001:.5f}\t{close:.5f}\t10\t0\t{spread}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _write_spec(path: Path, **overrides) -> Path:
    symbol_row = {
        "digits": 5,
        "commission_pct": 0.00004,
        "swap_pct_per_day": 0.00001,
        "slippage_pct": 0.00002,
    }
    symbol_row.update(overrides.pop("symbol_row", {}))
    data = {
        "_meta": {"source": "mt5-demo-2026-12-31", "date": "2026-12-31",
                  "broker": "test-broker"},
        "symbols": {"EURUSD": symbol_row},
    }
    data.update(overrides)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_build_measured_costs_writes_provenance_and_valid_file(tmp_path, monkeypatch):
    mt5 = tmp_path / "mt5"
    mt5.mkdir()
    _write_mt5_export(mt5 / "EURUSD_M1.csv", rows=200, spread_points=20.0)
    spec = _write_spec(tmp_path / "spec.json")
    out = tmp_path / "measured_costs.json"

    payload = builder.build_measured_costs(mt5, spec, out)
    assert out.is_file()
    assert payload["_meta"]["measured"] is True
    assert payload["_meta"]["source"] == "mt5-demo-2026-12-31"
    assert payload["_meta"]["schema_version"] == builder.SCHEMA_VERSION
    prov = payload["_meta"]["provenance"]
    assert prov["spread"]["source"] == "mt5-m1-export"
    assert prov["slippage"]["source"] == "broker_spec"
    sym_prov = prov["symbols"]["EURUSD"]
    assert sym_prov["spread"]["rows"] == 200
    assert sym_prov["spread"]["span_days"] >= 180
    assert sym_prov["measured_fields"] == [
        "spread_pct", "commission_pct", "swap_pct_per_day", "slippage_pct"]
    row = payload["symbols"]["EURUSD"]
    # 20 points at digits=5 -> 0.0002 / 1.1 close = 0.0001818...
    assert row["spread_pct"] == pytest.approx(20 * 1e-5 / 1.1, rel=1e-6)
    assert row["commission_pct"] == 0.00004
    assert row["swap_pct_per_day"] == 0.00001
    assert row["slippage_pct"] == 0.00002
    assert payload["defaults"]["spread_pct"] == row["spread_pct"]
    assert validate_costs(out) == (True, [])

    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(out))
    costs._measured_cache = None
    try:
        c = costs.symbol_costs("EURUSD")
        assert c["measured"] is True and c["source"] == "mt5-demo-2026-12-31"
        assert c["provenance"]["spread"]["rows"] == 200
        cr = costs.cost_r("EURUSD", 1.08, 1.075, days=0)
        assert cr["slippage_pct"] == pytest.approx(0.00002)
        assert cr["total_pct"] == pytest.approx(
            row["spread_pct"] + 0.00004 + 0.00002)
        assert costs.symbol_costs("XAUUSD")["measured"] is False
    finally:
        costs._measured_cache = None


def test_build_rejects_short_export_and_writes_nothing(tmp_path):
    mt5 = tmp_path / "mt5"
    mt5.mkdir()
    _write_mt5_export(mt5 / "EURUSD_M1.csv", rows=10)
    spec = _write_spec(tmp_path / "spec.json")
    out = tmp_path / "measured_costs.json"
    with pytest.raises(builder.MeasuredCostsError, match="span"):
        builder.build_measured_costs(mt5, spec, out)
    assert not out.exists()


def test_build_rejects_missing_spread_and_bad_spec(tmp_path):
    mt5 = tmp_path / "mt5"
    mt5.mkdir()
    _write_mt5_export(mt5 / "EURUSD_M1.csv", rows=200, with_spread=False)
    spec = _write_spec(tmp_path / "spec.json")
    with pytest.raises(builder.MeasuredCostsError, match="SPREAD"):
        builder.build_measured_costs(mt5, spec, tmp_path / "out.json")

    _write_mt5_export(mt5 / "EURUSD_M1.csv", rows=200)
    bad_spec = _write_spec(tmp_path / "bad_spec.json",
                           symbol_row={"slippage_pct": -0.1})
    with pytest.raises(builder.MeasuredCostsError, match="slippage_pct"):
        builder.build_measured_costs(mt5, bad_spec, tmp_path / "out.json")
    assert not (tmp_path / "out.json").exists()


def test_build_rejects_assumption_source_and_finds_custom_export_name(tmp_path):
    mt5 = tmp_path / "mt5"
    mt5.mkdir()
    _write_mt5_export(mt5 / "XAUUSDm_M1.csv", rows=200, close=3500.0)
    bad = _write_spec(tmp_path / "assumption_spec.json",
                      _meta={"source": "assumption", "date": "2026-12-31"})
    with pytest.raises(builder.MeasuredCostsError, match="assumption"):
        builder.build_measured_costs(mt5, bad, tmp_path / "out.json")

    spec = _write_spec(tmp_path / "spec.json", symbols={
        "XAUUSD": {"digits": 2, "commission_pct": 0.0, "swap_pct_per_day": 0.00003,
                   "slippage_pct": 0.00001, "export_file": "XAUUSDm_M1.csv"}})
    payload = builder.build_measured_costs(mt5, spec, tmp_path / "out.json")
    assert set(payload["symbols"]) == {"XAUUSD"}
    assert payload["symbols"]["XAUUSD"]["spread_pct"] == pytest.approx(
        20 * 1e-2 / 3500.0, rel=1e-6)


def test_validate_costs_accepts_optional_slippage_and_checks_provenance(tmp_path):
    base = {
        "_meta": {"source": "mt5-demo", "measured": True, "date": "2026-12-31"},
        "defaults": {"spread_pct": 0.0001, "commission_pct": 0.00005,
                     "swap_pct_per_day": 0.00002, "slippage_pct": 0.00001},
        "symbols": {"EURUSD": {"spread_pct": 0.00007, "commission_pct": 0.00005,
                               "swap_pct_per_day": 0.00002, "slippage_pct": 0.00001}},
    }
    path = tmp_path / "ok.json"
    path.write_text(json.dumps(base), encoding="utf-8")
    assert validate_costs(path) == (True, [])

    bad = json.loads(json.dumps(base))
    bad["symbols"]["EURUSD"]["slippage_pct"] = "oops"
    path.write_text(json.dumps(bad), encoding="utf-8")
    ok, errors = validate_costs(path)
    assert ok is False and any("slippage_pct" in e for e in errors)

    with_prov = json.loads(json.dumps(base))
    with_prov["_meta"]["provenance"] = {"spread": {}, "commission": {},
                                        "swap": {}, "slippage": {},
                                        "symbols": {"EURUSD": {}}}
    path.write_text(json.dumps(with_prov), encoding="utf-8")
    assert validate_costs(path) == (True, [])

    broken = json.loads(json.dumps(with_prov))
    broken["_meta"]["provenance"]["symbols"] = {}
    path.write_text(json.dumps(broken), encoding="utf-8")
    ok, errors = validate_costs(path)
    assert ok is False and any("provenance.symbols.EURUSD" in e for e in errors)


def test_cli_returns_error_on_invalid_export(tmp_path):
    mt5 = tmp_path / "mt5"
    mt5.mkdir()
    spec = _write_spec(tmp_path / "spec.json")
    assert builder.main(["--mt5-dir", str(mt5), "--spec", str(spec),
                         "--out", str(tmp_path / "out.json")]) == 1
    assert not (tmp_path / "out.json").exists()
