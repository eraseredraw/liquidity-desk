"""Deterministic tests for the opt-in venue specification layer."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from liquidity_desk.core import sizing, venue_specs  # noqa: E402


def complete_spec(**overrides):
    spec = {
        "venue": "test_venue",
        "complete": True,
        "contract_size": 100000,
        "min_lot": 0.01,
        "lot_step": 0.01,
        "tick_size": 0.00001,
        "tick_value": 1.0,
        "max_lot": 10.0,
        "leverage": 30.0,
        "commission_per_lot": 3.0,
        "spread_price": 0.00012,
        "margin_rate": 1.0 / 30.0,
        "liquidation_buffer_pct": 5.0,
        "margin_mode": "isolated",
        "margin_currency": "USD",
        "trading_hours": "24/5",
    }
    spec.update(overrides)
    return spec


def spec_file(tmp_path, symbols=None, *, meta=None):
    payload = {
        "_meta": meta or {
            "source": "operator test export",
            "measured": True,
            "exported_at": "2026-12-26T00:00:00Z",
            "costs_measured": False,
        },
        "symbols": symbols if symbols is not None else {"EURUSD": complete_spec()},
    }
    path = tmp_path / "venue_specs.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_default_is_incomplete_and_conservative(monkeypatch):
    monkeypatch.delenv(venue_specs.VENUE_SPECS_ENV, raising=False)
    assert venue_specs.load_specs() == {}
    spec = venue_specs.get_spec("EURUSD")
    assert spec["complete"] is False
    assert spec["measured"] is False
    assert spec["source"] == "unavailable"
    assert spec["min_lot"] == 0.01 and spec["lot_step"] == 0.01
    assert spec["leverage"] == 1.0
    assert spec["contract_size"] is None  # never invented
    assert venue_specs.summary()["no_builtin_broker_specs"] is True










def test_check_spec_risk_is_conservative():
    incomplete = venue_specs.conservative_spec("EURUSD")
    out = venue_specs.check_spec_risk(incomplete, lots=1.0, price=1.1,
                                      quote_to_usd=1.0, equity=1000.0)
    assert out["ok"] is False and out["reason"] == "incomplete_venue_spec"
    full = complete_spec()
    ok = venue_specs.check_spec_risk(full, lots=0.1, price=1.1,
                                     quote_to_usd=1.0, equity=10000.0)
    assert ok["ok"] is True and ok["required_margin_usd"] > 0
    fail = venue_specs.check_spec_risk(full, lots=10.0, price=1.1,
                                       quote_to_usd=1.0, equity=200.0)
    assert fail["ok"] is False and "margin_exceeds_cap" in fail["reason"]
