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
