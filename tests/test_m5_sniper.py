"""Regression tests for the M5 BOS sniper strategy.

Covered bugs from CODE_REVIEW.md:
- sell RR was computed risk/reward instead of reward/risk;
- `trend_d1` ("bullish"/"bearish") was rejected as an unknown direction;
- H4 agreement compared "bullish"/"bearish" to "buy"/"sell" and was always false;
- strategy_registry._check_m5 derived H4 from daily candles instead of analysis/4h.
"""
from __future__ import annotations

import pandas as pd

import liquidity_desk.research.m5_sniper as m5
import liquidity_desk.trading.strategy_registry as registry


def _frame(rows: int = 45) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01 00:00", periods=rows, freq="5min", tz="UTC")
    return pd.DataFrame(
        {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0},
        index=idx,
    )


def _patch_market(monkeypatch, df, swings=None):
    monkeypatch.setattr(m5, "fetch_candles", lambda *a, **k: df)
    if swings is None:
        idx = df.index
        swings = {
            "swing_lows": [(idx[10], 98.0), (idx[20], 99.5)],
            "swing_highs": [(idx[15], 100.0), (idx[30], 103.5)],
        }
    monkeypatch.setattr(m5, "find_swings", lambda *a, **k: swings)
    monkeypatch.setattr(m5, "in_kill_zone", lambda *a, **k: (True, "london"))


def test_buy_signal_accepts_bullish_trend_and_marks_h4(monkeypatch):
    df = _frame()
    df.loc[df.index[10], "low"] = 98.0
    df.loc[df.index[20], "low"] = 99.5
    df.loc[df.index[15], "high"] = 100.0
    df.loc[df.index[30], "high"] = 103.5
    df.loc[df.index[-1], "close"] = 100.1
    _patch_market(monkeypatch, df)

    res = m5.check(
        "EURUSD=X", "EURUSD", params={},
        d1_trend="bullish", h4_trend="bullish",
    )
    assert res is not None
    assert res["dir"] == "buy"
    assert res["d1_trend"] == "buy"
    assert res["h4_ok"] is True
    assert res["entry"] == 100.1
    assert res["sl"] == round(99.5 * 0.9995, 5)
    assert res["tp"] == 103.5
    expected_rr = (103.5 - 100.1) / (100.1 - 99.5 * 0.9995)
    assert res["rr"] == round(expected_rr, 2)


def test_sell_signal_computes_reward_over_risk(monkeypatch):
    df = _frame()
    df.loc[df.index[10], "high"] = 101.0
    df.loc[df.index[20], "high"] = 100.5
    df.loc[df.index[10:21], "low"] = 100.2
    df.loc[df.index[15], "low"] = 100.0
    df.loc[df.index[30], "low"] = 97.0
    df.loc[df.index[-1], "close"] = 99.9
    swings = {
        "swing_highs": [(df.index[10], 101.0), (df.index[20], 100.5)],
        "swing_lows": [(df.index[15], 100.0), (df.index[30], 97.0)],
    }
    _patch_market(monkeypatch, df, swings)

    res = m5.check(
        "EURUSD=X", "EURUSD", params={},
        d1_trend="bearish", h4_trend="bearish",
    )
    assert res is not None
    assert res["dir"] == "sell"
    assert res["d1_trend"] == "sell"
    assert res["h4_ok"] is True
    assert res["sl"] == round(100.5 * 1.0005, 5)
    assert res["tp"] == 97.0
    reward = 99.9 - 97.0
    risk = 100.5 * 1.0005 - 99.9
    assert res["rr"] == round(reward / risk, 2)
    assert res["rr"] > 1.5
    # The inverted legacy formula would have produced risk/reward < 1 and
    # rejected this valid setup.
    assert risk / reward < m5.DEFAULTS["min_rr"]


def test_sell_signal_rejects_chasing_more_than_015pct_below_break(monkeypatch):
    df = _frame()
    df.loc[df.index[10], "high"] = 101.0
    df.loc[df.index[20], "high"] = 100.5
    df.loc[df.index[10:21], "low"] = 100.2
    df.loc[df.index[15], "low"] = 100.0
    df.loc[df.index[30], "low"] = 97.0
    df.loc[df.index[-1], "close"] = 99.8
    swings = {
        "swing_highs": [(df.index[10], 101.0), (df.index[20], 100.5)],
        "swing_lows": [(df.index[15], 100.0), (df.index[30], 97.0)],
    }
    _patch_market(monkeypatch, df, swings)

    assert m5.check("EURUSD=X", "EURUSD", params={}, d1_trend="sell") is None


def test_h4_disagreement_is_false_not_unknown(monkeypatch):
    df = _frame()
    df.loc[df.index[10], "low"] = 98.0
    df.loc[df.index[20], "low"] = 99.5
    df.loc[df.index[15], "high"] = 100.0
    df.loc[df.index[30], "high"] = 103.5
    df.loc[df.index[-1], "close"] = 100.1
    _patch_market(monkeypatch, df)

    res = m5.check(
        "EURUSD=X", "EURUSD", params={},
        d1_trend="bullish", h4_trend="bearish",
    )
    assert res is not None and res["h4_ok"] is False


def test_check_accepts_injected_df5_without_fetching(monkeypatch):
    df = _frame()
    df.loc[df.index[10], "low"] = 98.0
    df.loc[df.index[20], "low"] = 99.5
    df.loc[df.index[15], "high"] = 100.0
    df.loc[df.index[30], "high"] = 103.5
    df.loc[df.index[-1], "close"] = 100.1
    _patch_market(monkeypatch, df)
    monkeypatch.setattr(m5, "fetch_candles",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no fetch")))
    res = m5.check("EURUSD=X", "EURUSD", params={}, d1_trend="bullish",
                   h4_trend="bullish", df5=df)
    assert res is not None and res["dir"] == "buy" and res["h4_ok"] is True


def test_registry_check_m5_reuses_analysis_and_passes_h4(monkeypatch):
    captured = {}
    monkeypatch.setattr(registry, "SYMBOL_PARAMS", {"EURUSD": {"k": 2}})

    def fake_check(yahoo_symbol, sym, params, cfg=None, d1_trend=None, h4_trend=None):
        captured.update({
            "yahoo_symbol": yahoo_symbol, "sym": sym,
            "d1_trend": d1_trend, "h4_trend": h4_trend,
        })
        return {
            "dir": "buy", "entry": 100.1, "sl": 99.5, "tp": 103.5, "rr": 2.0,
            "kz_in": True, "kz_name": "london", "h4_ok": True,
        }

    def no_fetch(*a, **k):
        raise AssertionError("analysis cache must be used instead of fetching candles")

    monkeypatch.setattr(registry, "m5_check", fake_check)
    monkeypatch.setattr(registry, "fetch_candles", no_fetch)
    res = registry._check_m5(
        "EURUSD=X", "EURUSD", {"dedup_h": 0},
        _analysis=[{"trend_d1": "bullish", "trend_h4": "bearish"}],
    )
    assert res["dir"] == "buy" and res["entry"] == 100.1
    assert captured == {
        "yahoo_symbol": "EURUSD=X", "sym": "EURUSD",
        "d1_trend": "buy", "h4_trend": "bearish",
    }
