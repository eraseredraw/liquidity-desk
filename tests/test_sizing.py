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


def test_kelly_quarter_and_two_percent_cap():
    # p=0.52, RR=1 -> full Kelly 4%, quarter = 1% (under cap)
    assert sizing.kelly_risk_pct(0.52, 1.0) == pytest.approx(1.0)
    # p=0.6, RR=2 -> full 40%, quarter 10% -> capped at 2%
    assert sizing.kelly_risk_pct(0.6, 2.0) == pytest.approx(2.0)
    assert sizing.kelly_risk_pct(0.4, 1.0) == 0.0


def test_kelly_cap_comes_from_risk_guard(tmp_path, monkeypatch):
    p = tmp_path / "risk_guard.json"
    p.write_text(json.dumps({"max_risk_pct": 1.5, "min_risk_pct": 0.5}),
                 encoding="utf-8")
    monkeypatch.setattr(sizing, "RISK_FILE", p)
    assert sizing.kelly_risk_pct(0.6, 2.0) == pytest.approx(1.5)
    assert sizing.load_limits()["min_risk_pct"] == 0.5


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


def test_risk_never_exceeds_cap():
    res = sizing.next_risk_pct(9.0, previous_risk_pct=9.0, consecutive_losses=0)
    assert res["risk_pct"] == 2.0


def test_clamp_risk_rejects_non_finite_values():
    assert sizing.clamp_risk(float("nan")) == 0.0
    assert sizing.clamp_risk(float("inf")) == 0.0
    assert sizing.clamp_risk(float("-inf")) == 0.0
    assert sizing.clamp_risk("nan") == 0.0
    assert sizing.clamp_risk(0.5) == 0.5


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


def test_trailing_long_moves_to_be_and_follows_structure():
    r = sizing.trail_stop("long", 100.0, 95.0, 105.0)
    assert r["moved_to_be"] is True
    assert r["stop"] == 100.0
    assert r["locked_r"] == 0.0

    r2 = sizing.trail_stop("long", 100.0, 95.0, 108.0, structure=106.0)
    assert r2["stop"] == 106.0
    assert r2["locked_r"] == pytest.approx(1.2)

    # before +1R nothing moves
    r0 = sizing.trail_stop("long", 100.0, 95.0, 102.0)
    assert r0["stop"] == 95.0
    assert r0["moved_to_be"] is False


def test_trailing_never_loosens_and_short_mirror():
    # stop above entry on long is worse than breakeven: do not move back
    r = sizing.trail_stop("long", 100.0, 102.0, 110.0)
    assert r["stop"] >= 102.0

    s = sizing.trail_stop("short", 100.0, 105.0, 94.0, structure=95.0)
    assert s["stop"] == 95.0
    assert s["locked_r"] == pytest.approx(1.0)
    # at +1R -> breakeven for short
    s_be = sizing.trail_stop("sell", 100.0, 105.0, 95.0)
    assert s_be["stop"] == 100.0


def test_trailing_rejects_invalid_geometry():
    with pytest.raises(ValueError):
        sizing.trail_stop("long", 100.0, 100.0, 105.0)
    with pytest.raises(ValueError):
        sizing.trail_stop("sideways", 100.0, 95.0, 105.0)


def test_size_trade_enforces_holdout(tmp_path, monkeypatch):
    _gates(tmp_path, monkeypatch)
    res = sizing.size_trade("EURUSD", 1.07, 1.06, 1000.0, 1.0)
    assert res["veto"] is True
    assert res["lots"] is None
    assert "holdout" in res["reason"].lower()
    ok = sizing.size_trade("GBPJPY", 195.0, 196.0, 10000.0, 0.5,
                           prices={"USDJPY": 150.0})
    assert ok["veto"] is False
    assert ok["lots"] is not None and ok["lots"] >= 0.01


def test_size_trade_caps_risk_and_rejects_tiny_equity(tmp_path, monkeypatch):
    _gates(tmp_path, monkeypatch)
    res = sizing.size_trade("GBPJPY", 195.0, 196.0, 1000.0, 99.0,
                            prices={"USDJPY": 150.0})
    assert res["risk_pct"] == 2.0
    tiny = sizing.size_trade("GBPJPY", 195.0, 196.0, 1.0, 0.5,
                             prices={"USDJPY": 150.0})
    assert tiny["veto"] is True and tiny["lots"] is None


def test_edge_from_r_computes_kelly():
    edge = sizing.edge_from_r([2.0, -1.0, 2.0, -1.0, 2.0, -1.0])
    assert edge["n"] == 6
    assert edge["winrate"] == 50.0
    assert edge["rr"] == 2.0
    assert edge["kelly_risk_pct"] == pytest.approx(2.0)  # quarter Kelly 6.25% -> cap 2%
    empty = sizing.edge_from_r([])
    assert empty["n"] == 0 and empty["kelly_risk_pct"] == 0.0


def test_sizing_and_setups_api_are_wired(tmp_path, monkeypatch):
    _gates(tmp_path, monkeypatch)
    import liquidity_desk.webui as webui
    veto = webui.sizing_api("EURUSD", 1.07, 1.06, 1000.0, 1.0)
    assert veto["veto"] is True and veto["lots"] is None
    rules = webui.sizing_api()
    assert rules["limits"]["max_risk_pct"] == 2.0
    setups = webui.setups_api()
    assert setups["status"] == "ok"
    assert "XAUUSD" in setups["symbols"]
    assert setups["symbols"]["XAUUSD"]["breakout_h1"]["measured"] is False
    hz = webui.healthz()
    assert hz["ok"] is True and "uptime_s" in hz
