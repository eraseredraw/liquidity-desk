# -*- coding: utf-8 -*-
"""Offline tests for the H4/H1/M15 scanner validation bench."""
import math

from liquidity_desk.research import mtf_validation as mv


def _trend_rows(n=900, step=3600, start=1735689600, drift=0.02, amp=1.0):
    rows = []
    for i in range(n):
        wave = math.sin(i / 9.0) * amp
        base = 100.0 + i * drift + wave
        rows.append({
            "time": start + i * step,
            "open": base, "high": base + 0.6, "low": base - 0.6, "close": base + 0.1,
        })
    return rows


def test_resample_h4_aggregates_ohlc():
    h1 = _trend_rows(n=16, step=3600)
    h4 = mv.resample_h4_rows(h1)
    assert len(h4) == 4
    first = h4[0]
    chunk = h1[:4]
    assert first["time"] == chunk[0]["time"]
    assert first["open"] == chunk[0]["open"]
    assert first["high"] == max(b["high"] for b in chunk)
    assert first["low"] == min(b["low"] for b in chunk)
    assert first["close"] == chunk[-1]["close"]


def test_split_time_is_chronological_boundary():
    trades = [{"entry_time": t} for t in (10, 20, 30, 40, 50, 60, 70, 80, 90, 100)]
    split = mv.split_time(trades, 0.7)
    assert sum(1 for t in trades if t["entry_time"] < split) == 7
    assert sum(1 for t in trades if t["entry_time"] >= split) == 3
    assert mv.split_time([], 0.7) == 0


def test_stats_handles_empty_and_wins():
    empty = mv._stats([])
    assert empty == {"n": 0, "avg": 0.0, "wr": 0.0, "pf": 0.0}
    s = mv._stats([{"net_r": 2.0}, {"net_r": -1.0}, {"net_r": 1.0}])
    assert s["n"] == 3
    assert s["avg"] == 0.6667
    assert s["wr"] == 0.667
    assert s["pf"] == 3.0


def test_validate_model_returns_scorecard_and_honest_costs():
    bars = {"EURUSD": _trend_rows(n=1200, step=14400, drift=0.05, amp=2.0)}
    out = mv.validate_model(bars, "h4_ema_pullback", include_paper=False)
    assert out["model"] == "h4_ema_pullback" and out["timeframe"] == "4h"
    assert out["costs"]["measured"] is False
    assert out["costs"]["cost_r"] == mv.COST_R_ASSUMPTION
    assert out["full"]["n"] == out["train"]["n"] + out["oos"]["n"]
    assert set(out["scorecard"]["checks"]) == {
        "full_avg_positive", "train_avg_positive", "oos_avg_positive",
        "oos_pf_above_1_1", "oos_wr_above_40pct", "oos_cost_2x_positive",
        "oos_cost_3x_positive", "oos_positive_symbols_ge_7_of_10",
        "oos_trades_ge_100", "paper_replay_oos_positive",
    }
    assert out["scorecard"]["total"] == 10
    assert out["scorecard"]["passed"] == sum(
        1 for ok in out["scorecard"]["checks"].values() if ok)
    assert set(out["per_symbol_oos"]) == {"EURUSD"}


def test_model_defaults_match_live_scanner_config():
    from liquidity_desk.research import m15_strategies as m15
    from liquidity_desk.trading.mtf_signals import DEFAULTS

    assert DEFAULTS["15m"]["models"] == ("orb_m15",)
    assert mv.MODELS["m15_orb"]["params"] == m15.STRATEGIES["orb_m15"]["defaults"]
    assert (mv.MODELS["m15_ema_pullback"]["params"]
            == m15.STRATEGIES["ema_pullback_m15"]["defaults"])
    assert mv.MODELS["h4_ema_pullback"]["params"]["fast"] == 20
