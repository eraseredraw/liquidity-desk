"""Tests for costs.py — издержки сделки (F1, P0).

Издержки обязаны считаться отдельно от gross; пока нет MT5-экспорта,
оценки помечены measured=false.
"""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent.parent
sys.path.insert(0, str(HERE))

import liquidity_desk.core.costs as costs


@pytest.fixture
def assumption_costs(tmp_path, monkeypatch):
    monkeypatch.delenv(costs.MEASURED_COSTS_ENV, raising=False)
    monkeypatch.setattr(costs, "MEASURED_COSTS_PATH",
                        tmp_path / "absent_costs_measured.json")
    costs._measured_cache = None
    yield
    costs._measured_cache = None


def test_defaults_cover_every_symbol_and_are_marked_unmeasured(assumption_costs):
    for sym in ("EURUSD", "GBPUSD", "AUDUSD", "USDCHF", "USDJPY",
                "EURJPY", "GBPJPY", "XAUUSD", "DAX", "BTCUSD"):
        c = costs.symbol_costs(sym)
        assert c["measured"] is False
        assert c["source"] == "assumption"
        assert c["spread_pct"] > 0
        assert c["commission_pct"] >= 0
        assert c["swap_pct_per_day"] >= 0


def test_cost_r_formula():
    c = costs.cost_r("EURUSD", 1.08, 1.075, days=0)
    # risk = 0.005; total_pct = 0.00007 + 0.00005 = 0.00012
    assert c["total_pct"] == pytest.approx(0.00012)
    assert c["cost_price"] == pytest.approx(1.08 * 0.00012)
    assert c["cost_r"] == pytest.approx(1.08 * 0.00012 / 0.005)


def test_net_r_is_gross_minus_cost():
    res = costs.net_r(0.5, "GBPJPY", 195.0, 196.0, days=0)
    c = costs.cost_r("GBPJPY", 195.0, 196.0, days=0)
    assert res["gross_r"] == pytest.approx(0.5)
    assert res["cost_r"] == pytest.approx(c["cost_r"])
    assert res["net_r"] == pytest.approx(0.5 - c["cost_r"])
    assert res["measured"] is False


def test_swap_grows_with_days_and_zero_for_btc():
    a = costs.cost_r("EURUSD", 1.08, 1.075, days=0)
    b = costs.cost_r("EURUSD", 1.08, 1.075, days=3)
    assert b["swap_pct"] == pytest.approx(3 * 0.00002)
    assert b["cost_r"] > a["cost_r"]
    btc0 = costs.cost_r("BTCUSD", 45000, 44000, days=0)
    btc5 = costs.cost_r("BTCUSD", 45000, 44000, days=5)
    assert btc5["swap_pct"] == 0 and btc5["cost_r"] == pytest.approx(btc0["cost_r"])


def test_unknown_symbol_uses_defaults():
    c = costs.symbol_costs("UNKNOWN")
    assert c["spread_pct"] == 0.0001
    assert c["measured"] is False


def test_invalid_geometry_raises():
    with pytest.raises(ValueError):
        costs.cost_r("EURUSD", 1.08, 1.08)
    with pytest.raises(ValueError):
        costs.cost_r("EURUSD", 0, 1.0)


def test_measured_defaults_do_not_leak_to_uncovered_symbols(tmp_path, monkeypatch):
    import json
    row = {"spread_pct": 0.00012, "commission_pct": 0.00005,
           "swap_pct_per_day": 0.00002, "slippage_pct": 0.00002}
    path = tmp_path / "measured.json"
    path.write_text(json.dumps({
        "_meta": {"measured": True, "source": "mt5-demo-2026-12-31",
                  "date": "2026-12-31"},
        "defaults": dict(row),
        "symbols": {"EURUSD": dict(row)},
    }), encoding="utf-8")
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(path))
    eur = costs.symbol_costs("EURUSD")
    assert eur["measured"] is True
    assert eur["slippage_pct"] == pytest.approx(0.00002)
    assert eur["spread_pct"] == pytest.approx(0.00012)
    xau = costs.symbol_costs("XAUUSD")
    assert xau["measured"] is False and xau["source"] == "assumption"
    assert xau["slippage_pct"] == pytest.approx(0.0)
    assert xau["spread_pct"] == pytest.approx(0.00008)
    assert xau["commission_pct"] == pytest.approx(0.0)


def test_costs_json_is_documented_assumption():
    import json
    data = json.loads((HERE / "config" / "costs.json").read_text(encoding="utf-8"))
    assert data["_meta"]["measured"] is False
    assert data["_meta"]["source"] == "assumption"
    assert "EURUSD" in data["symbols"]


def test_auto_pickup_of_config_costs_measured_json(tmp_path, monkeypatch):
    import json
    row = {"spread_pct": 0.00003, "commission_pct": 0.002,
           "swap_pct_per_day": 0.0, "slippage_pct": 0.0}
    assumption_row = {"spread_pct": 0.00007, "commission_pct": 0.00005,
                      "swap_pct_per_day": 0.00002, "slippage_pct": 0.0}
    auto = tmp_path / "costs_measured.json"
    auto.write_text(json.dumps({
        "_meta": {"measured": True, "source": "public-venues-kraken-binance",
                  "date": "2027-01-01"},
        "defaults": {"spread_pct": 0.0001, "commission_pct": 0.00005,
                     "swap_pct_per_day": 0.00002},
        "symbols": {
            "BTCUSD": {**row, "measured": True,
                       "source": "kraken-spread+binance_spot",
                       "fetched_at": "2027-01-01T10:00:00Z"},
            "EURUSD": {**assumption_row, "measured": False,
                       "source": "assumption",
                       "fetched_at": "2027-01-01T10:00:00Z"},
        },
    }), encoding="utf-8")
    monkeypatch.delenv(costs.MEASURED_COSTS_ENV, raising=False)
    monkeypatch.setattr(costs, "MEASURED_COSTS_PATH", auto)
    costs._measured_cache = None
    data = costs.load_costs()
    assert data["_meta"]["coverage"]["measured_symbols"] == ["BTCUSD"]
    assert "EURUSD" in data["_meta"]["coverage"]["assumption_symbols"]
    assert data["_meta"]["measured"] is False  # partial coverage is honest
    btc = costs.symbol_costs("BTCUSD")
    assert btc["measured"] is True
    assert btc["source"] == "kraken-spread+binance_spot"
    assert btc["commission_pct"] == pytest.approx(0.002)
    assert btc["spread_pct"] == pytest.approx(0.00003)
    eur = costs.symbol_costs("EURUSD")
    assert eur["measured"] is False and eur["source"] == "assumption"
    assert eur["spread_pct"] == pytest.approx(0.00007)
    assert eur["commission_pct"] == pytest.approx(0.00005)
    costs._measured_cache = None


def test_env_measured_costs_override_auto_file(tmp_path, monkeypatch):
    import json
    auto = tmp_path / "auto.json"
    auto.write_text(json.dumps({
        "_meta": {"measured": True, "source": "public", "date": "2027-01-01"},
        "defaults": {"spread_pct": 0.0001, "commission_pct": 0.00005,
                     "swap_pct_per_day": 0.00002},
        "symbols": {"BTCUSD": {
            "spread_pct": 0.00003, "commission_pct": 0.002,
            "swap_pct_per_day": 0.0, "measured": True, "source": "public",
            "fetched_at": "2027-01-01T10:00:00Z"}},
    }), encoding="utf-8")
    explicit = tmp_path / "explicit.json"
    explicit.write_text(json.dumps({
        "_meta": {"measured": True, "source": "mt5_export", "date": "2027-01-01"},
        "defaults": {"spread_pct": 0.0001, "commission_pct": 0.00005,
                     "swap_pct_per_day": 0.00002},
        "symbols": {"EURUSD": {
            "spread_pct": 0.00006, "commission_pct": 0.00004,
            "swap_pct_per_day": 0.00001}},
    }), encoding="utf-8")
    monkeypatch.setattr(costs, "MEASURED_COSTS_PATH", auto)
    monkeypatch.setenv(costs.MEASURED_COSTS_ENV, str(explicit))
    costs._measured_cache = None
    assert costs.symbol_costs("EURUSD")["measured"] is True
    assert costs.symbol_costs("BTCUSD")["measured"] is False
    costs._measured_cache = None


def test_invalid_auto_measured_file_fails_loudly(tmp_path, monkeypatch):
    import json
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({
        "_meta": {"measured": False, "source": "assumption"},
        "defaults": {"spread_pct": 0.0001, "commission_pct": 0.00005,
                     "swap_pct_per_day": 0.00002},
        "symbols": {"EURUSD": {"spread_pct": 0.00007,
                               "commission_pct": 0.00005,
                               "swap_pct_per_day": 0.00002}},
    }), encoding="utf-8")
    monkeypatch.delenv(costs.MEASURED_COSTS_ENV, raising=False)
    monkeypatch.setattr(costs, "MEASURED_COSTS_PATH", bad)
    costs._measured_cache = None
    with pytest.raises(ValueError, match="measured must be true"):
        costs.load_costs()
    costs._measured_cache = None


def test_repo_costs_measured_file_is_valid_and_partial():
    import json
    path = HERE / "config" / "costs_measured.json"
    if not path.is_file():
        pytest.skip("config/costs_measured.json отсутствует")
    from liquidity_desk.data.validate_costs import validate_costs
    assert validate_costs(path) == (True, [])
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["_meta"]["measured"] is True
    assert data["_meta"]["source"] != "assumption"
    assert data["_meta"]["date"]
    btc = data["symbols"]["BTCUSD"]
    assert btc["measured"] is True
    assert btc["source"] != "assumption"
    assert btc["fetched_at"]
    assert btc["spread_pct"] > 0
    assert btc["commission_pct"] > 0
    assert btc["swap_pct_per_day"] == 0.0
    for sym, row in data["symbols"].items():
        if sym == "BTCUSD":
            continue
        assert row["measured"] is False
        assert row["source"] == "assumption"
        assert row["fetched_at"]
