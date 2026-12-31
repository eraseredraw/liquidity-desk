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


def test_valid_spec_loads_and_is_authoritative(tmp_path, monkeypatch):
    path = spec_file(tmp_path)
    monkeypatch.setenv(venue_specs.VENUE_SPECS_ENV, str(path))
    spec = venue_specs.get_spec("EURUSD")
    assert spec["complete"] is True
    assert spec["measured"] is True
    assert spec["venue"] == "test_venue"
    assert spec["contract_size"] == 100000
    assert venue_specs.get_spec("GBPUSD")["complete"] is False
    assert venue_specs.get_spec("EURUSD", venue="other")["complete"] is False
    assert venue_specs.summary()["authoritative_symbols"] == ["EURUSD"]


def test_partial_and_corrupt_specs_fail_loudly(tmp_path):
    partial = {"_meta": {"source": "x", "measured": True},
               "symbols": {"EURUSD": {"venue": "test_venue", "contract_size": 100000}}}
    ok, errors = venue_specs.validate_spec_file(partial)
    assert ok is False and any("min_lot" in e for e in errors)
    path = tmp_path / "partial.json"
    path.write_text(json.dumps(partial), encoding="utf-8")
    with pytest.raises(ValueError, match="spec отклонён"):
        venue_specs.load_specs(path)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="невалидный JSON"):
        venue_specs.load_specs(bad)


def test_safe_bounds_and_enum_are_enforced(tmp_path):
    _, errors = venue_specs.validate_spec_file({
        "_meta": {"source": "x", "measured": True},
        "symbols": {"EURUSD": complete_spec(leverage=1000.0, margin_mode="unknown")},
    })
    assert any("leverage" in e for e in errors)
    assert any("margin_mode" in e for e in errors)


def test_align_lots_rounds_down_and_fails_closed():
    spec = venue_specs.conservative_spec("EURUSD")
    assert venue_specs.align_lots(0.5, spec) == (None, "incomplete_venue_spec")
    full = complete_spec(min_lot=0.1, lot_step=0.05, max_lot=2.0)
    assert venue_specs.align_lots(0.74, full) == (0.7, "")
    assert venue_specs.align_lots(0.09, full) == (None, "below_min_lot")
    assert venue_specs.align_lots(5.0, full) == (2.0, "")
    assert venue_specs.align_lots(0.5, complete_spec(lot_step=0.0)) == (
        None, "invalid_venue_spec")
    assert venue_specs.align_lots(0.5, complete_spec(min_lot=0.0)) == (
        None, "invalid_venue_spec")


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


def test_sizing_with_venue_spec_is_additive_and_never_weakens(monkeypatch):
    monkeypatch.delenv(venue_specs.VENUE_SPECS_ENV, raising=False)
    kwargs = dict(symbol="EURUSD", entry=1.1000, stop=1.0950, equity=10000.0,
                  risk_pct=0.5, check_holdout=False)
    legacy = sizing.size_trade(**kwargs)
    assert legacy["veto"] is False and legacy["lots"] == 0.09
    assert "venue_spec_complete" not in legacy
    incomplete = venue_specs.conservative_spec("EURUSD")
    vetoed = sizing.size_trade(**kwargs, venue_spec=incomplete)
    assert vetoed["veto"] is True and vetoed["lots"] is None
    assert vetoed["reason"] == "incomplete_venue_spec"
    full = complete_spec(min_lot=0.01, lot_step=0.05, max_lot=1.0)
    aligned = sizing.size_trade(**kwargs, venue_spec=full)
    assert aligned["veto"] is False and aligned["lots"] <= legacy["lots"]
    assert aligned["lots"] == 0.05
    assert aligned["venue_spec_complete"] is True and aligned["venue"] == "test_venue"
