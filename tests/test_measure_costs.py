"""Tests for measure_costs.py: public-data collection, validation, auto-pickup."""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent.parent
sys.path.insert(0, str(HERE))

import liquidity_desk.core.costs as costs  # noqa: E402
import liquidity_desk.data.measure_costs as measure  # noqa: E402
from liquidity_desk.data.validate_costs import validate_costs  # noqa: E402


def _kraken_rows():
    return [
        [1798798295, "100.0", "100.2"],
        [1798798296, "100.0", "100.1"],
        [1798798297, "100.0", "100.3"],
    ]


def _fake_http_kraken(url, params=None, *, timeout=10.0):
    if url == measure.KRAKEN_SPREAD_URL:
        return {"error": [], "result": {"XXBTZUSD": _kraken_rows()}}
    raise AssertionError(f"unexpected url {url}")


def _expected_spread():
    vals = []
    for row in _kraken_rows():
        bid, ask = float(row[1]), float(row[2])
        vals.append((ask - bid) / ((bid + ask) / 2.0))
    return statistics.median(vals)


def test_build_measures_crypto_spread_and_commission_roundtrip():
    data = measure.build_measured_costs(
        http_get=_fake_http_kraken, now="2027-01-01T12:00:00Z")
    assert data["_meta"]["measured"] is True
    assert data["_meta"]["date"] == "2027-01-01"
    assert data["_meta"]["coverage"]["measured_symbols"] == ["BTCUSD"]
    assert "EURUSD" in data["_meta"]["coverage"]["assumption_symbols"]
    btc = data["symbols"]["BTCUSD"]
    assert btc["measured"] is True
    assert btc["source"] == "kraken-spread+binance_spot"
    assert btc["fetched_at"] == "2027-01-01T12:00:00Z"
    assert btc["spread_pct"] == pytest.approx(_expected_spread())
    assert btc["commission_pct"] == pytest.approx(0.002)  # 2 * 0.10% taker
    assert btc["swap_pct_per_day"] == 0.0  # spot: funding not applied
    assert btc["slippage_pct"] == 0.0
    prov = data["_meta"]["provenance"]["symbols"]["BTCUSD"]
    assert prov["spread"]["samples"] == 3
    assert prov["spread"]["method"] == "median"
    assert prov["commission"]["roundtrip_rule"] == "2 * taker_fraction_per_side"
    assert prov["commission"]["alternatives_roundtrip"]["kraken_spot"] == pytest.approx(0.008)
    assert prov["swap"]["applied"] is False and prov["swap"]["instrument"] == "spot"
    assert prov["slippage"]["measured"] is False
    assert prov["slippage"]["value_fraction"] == 0.0


def test_assumption_symbols_keep_assumption_values_and_flags():
    data = measure.build_measured_costs(
        http_get=_fake_http_kraken, now="2027-01-01T12:00:00Z")
    eur = data["symbols"]["EURUSD"]
    assert eur["measured"] is False
    assert eur["source"] == "assumption"
    assert eur["fetched_at"] == "2027-01-01T12:00:00Z"
    assert eur["spread_pct"] == pytest.approx(0.00007)
    assert eur["commission_pct"] == pytest.approx(0.00005)
    assert eur["swap_pct_per_day"] == pytest.approx(0.00002)
    prov = data["_meta"]["provenance"]["symbols"]["EURUSD"]
    assert prov["measured"] is False and prov["source"] == "assumption"


def test_fallback_to_binance_bookticker_when_kraken_fails():
    def http_get(url, params=None, *, timeout=10.0):
        if url == measure.KRAKEN_SPREAD_URL:
            raise ValueError("kraken down")
        if url == measure.BINANCE_BOOK_URL:
            return {"bidPrice": "100.0", "askPrice": "100.2"}
        raise AssertionError(f"unexpected url {url}")

    data = measure.build_measured_costs(
        http_get=http_get, now="2027-01-01T12:00:00Z")
    btc = data["symbols"]["BTCUSD"]
    assert btc["measured"] is True
    assert btc["source"] == "binance-bookTicker+binance_spot"
    assert btc["spread_pct"] == pytest.approx(0.2 / 100.1)
    spread = data["_meta"]["provenance"]["symbols"]["BTCUSD"]["spread"]
    assert spread["samples"] == 1
    assert "kraken down" in spread["fallback_reason"]


def test_all_measurements_failing_raises_instead_of_faking():
    def http_get(url, params=None, *, timeout=10.0):
        raise ValueError("offline")

    with pytest.raises(ValueError, match="не удалось измерить"):
        measure.build_measured_costs(http_get=http_get, now="2027-01-01T12:00:00Z")


def test_write_measured_costs_validates_and_cli_writes(tmp_path, monkeypatch):
    data = measure.build_measured_costs(
        http_get=_fake_http_kraken, now="2027-01-01T12:00:00Z")
    out = tmp_path / "costs_measured.json"
    path = measure.write_measured_costs(data, out)
    assert path == out
    assert validate_costs(out) == (True, [])
    stored = json.loads(out.read_text(encoding="utf-8"))
    assert stored["symbols"]["BTCUSD"]["measured"] is True

    monkeypatch.setattr(measure, "build_measured_costs",
                        lambda **kwargs: data)
    out2 = tmp_path / "cli_out.json"
    assert measure.main(["--out", str(out2)]) == 0
    assert validate_costs(out2) == (True, [])


def test_write_rejects_invalid_payload(tmp_path):
    data = measure.build_measured_costs(
        http_get=_fake_http_kraken, now="2027-01-01T12:00:00Z")
    data["symbols"]["BTCUSD"]["measured"] = False
    data["symbols"]["BTCUSD"]["source"] = "assumption"
    with pytest.raises(ValueError, match="валидац"):
        measure.write_measured_costs(data, tmp_path / "bad.json")
    assert not (tmp_path / "bad.json").exists()


def test_generated_file_is_picked_up_by_load_costs(tmp_path, monkeypatch):
    data = measure.build_measured_costs(
        http_get=_fake_http_kraken, now="2027-01-01T12:00:00Z")
    auto = tmp_path / "costs_measured.json"
    measure.write_measured_costs(data, auto)
    monkeypatch.delenv(costs.MEASURED_COSTS_ENV, raising=False)
    monkeypatch.setattr(costs, "MEASURED_COSTS_PATH", auto)
    costs._measured_cache = None
    try:
        btc = costs.symbol_costs("BTCUSD")
        assert btc["measured"] is True
        assert btc["source"] == "kraken-spread+binance_spot"
        assert btc["commission_pct"] == pytest.approx(0.002)
        assert btc["spread_pct"] == pytest.approx(_expected_spread())
        eur = costs.symbol_costs("EURUSD")
        assert eur["measured"] is False and eur["source"] == "assumption"
        assert eur["spread_pct"] == pytest.approx(0.00007)
        meta = costs.load_costs()["_meta"]
        assert meta["coverage"]["measured_symbols"] == ["BTCUSD"]
        assert meta["measured"] is False
    finally:
        costs._measured_cache = None


def test_grader_falls_back_when_auto_measured_file_is_invalid(tmp_path, monkeypatch):
    from liquidity_desk.desk import grader
    from liquidity_desk.desk.models import compute_expires_at, compute_known_at

    bad = tmp_path / "bad_auto.json"
    bad.write_text(json.dumps({
        "_meta": {"measured": False, "source": "assumption"},
        "defaults": {"spread_pct": 0.0001, "commission_pct": 0.00005,
                     "swap_pct_per_day": 0.00002},
        "symbols": {"BTCUSD": {"spread_pct": 0.0002, "commission_pct": 0.0,
                               "swap_pct_per_day": 0.0}},
    }), encoding="utf-8")
    monkeypatch.delenv(costs.MEASURED_COSTS_ENV, raising=False)
    monkeypatch.setattr(costs, "MEASURED_COSTS_PATH", bad)
    costs._measured_cache = None
    base = 1798761600
    sig = {
        "id": "sig_bad_auto", "symbol": "BTCUSD", "tf": "15m", "direction": "long",
        "rule_id": "orb_m15", "status": "triggered",
        "entry": {"price": 100.0, "zone": None},
        "invalidation": {"price": 90.0, "reason": "stop"},
        "targets": [{"price": 120.0, "label": "TP1", "r": 2.0}],
        "rr": 2.0, "window_bars": 3, "bar_time": base,
        "known_at_utc": compute_known_at(base, "15m", 5),
        "expires_at_utc": compute_expires_at(base, "15m", 3),
    }
    bars = [
        {"time": base + 900, "open": 100, "high": 105, "low": 99, "close": 104, "volume": 1},
        {"time": base + 1800, "open": 104, "high": 122, "low": 103, "close": 118, "volume": 1},
    ]
    try:
        graded = grader.grade_signal(sig, bars)
        assert graded is not None
        assert graded["outcome"]["costs_measured"] is False
        assert graded["outcome"]["costs_source"] == "assumption-fallback"
    finally:
        costs._measured_cache = None
