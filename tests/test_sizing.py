"""Tests for sizing.py (E5): fractional Kelly cap, anti-martingale, trailing,
holdout enforcement, lot sizing."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.sizing as sizing
import liquidity_desk.core.trading_gates as trading_gates


def _gates(tmp_path, monkeypatch):
    cfg = tmp_path / "sentinel_config.json"
    cfg.write_text(json.dumps({"symbol_gates": {
        "EURUSD": {"enabled": False, "reason": "test: holdout failed"},
        "GBPJPY": {"enabled": True, "reason": "test: passed"},
    }}), encoding="utf-8")
    monkeypatch.setattr(trading_gates, "CONFIG_PATH", cfg)
    monkeypatch.setattr(trading_gates, "_CACHE", None)
    monkeypatch.setattr(trading_gates, "_CACHE_MTIME", None)
    monkeypatch.setattr(trading_gates, "_EXTRA", {})


def test_kelly_fraction_positive_and_negative():
    assert sizing.kelly_fraction(0.52, 1.0) == pytest.approx(0.04)
    assert sizing.kelly_fraction(52, 1.0) == pytest.approx(0.04)
    assert sizing.kelly_fraction(0.4, 1.0) == 0.0
    assert sizing.kelly_fraction(None, 1.0) == 0.0
    assert sizing.kelly_fraction(0.5, 0) == 0.0






def test_anti_martingale_blocks_risk_increase_after_loss():
    res = sizing.next_risk_pct(2.0, previous_risk_pct=0.5, consecutive_losses=1)
    assert res["blocked"] is True
    assert res["risk_pct"] == 0.5
    # on a win the same proposal is allowed (and capped at 2%)
    ok = sizing.next_risk_pct(2.0, previous_risk_pct=0.5, consecutive_losses=0)
    assert ok["blocked"] is False
    assert ok["risk_pct"] == 2.0
    # direct check
    assert sizing.check_martingale(0.5, 1.0, 2)["allowed"] is False
    assert sizing.check_martingale(0.5, 0.25, 2)["allowed"] is True






def test_size_trade_fails_closed_on_unknown_symbol_and_non_finite_inputs():
    unknown = sizing.size_trade("ZZZ", 1.0, 0.9, 1000.0, 1.0, check_holdout=False)
    assert unknown["veto"] is True and "unknown symbol" in unknown["reason"]
    nan_price = sizing.size_trade("GBPJPY", 195.0, 196.0, 10000.0, 0.5,
                                  prices={"USDJPY": float("nan")},
                                  check_holdout=False)
    assert nan_price["veto"] is True
    inf_equity = sizing.size_trade("GBPJPY", 195.0, 196.0, float("inf"), 0.5,
                                   prices={"USDJPY": 150.0}, check_holdout=False)
    assert inf_equity["veto"] is True and inf_equity["reason"] == "invalid geometry"
