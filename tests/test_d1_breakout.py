# -*- coding: utf-8 -*-
"""Offline tests for the D1 Donchian breakout candidate."""
import datetime as dt
import json
from pathlib import Path

import pandas as pd

from liquidity_desk.trading import d1_breakout, telegram_alert


def _bars(closes, highs=None, lows=None, start="2026-01-01"):
    idx = pd.date_range(start, periods=len(closes), freq="D", tz="UTC")
    if highs is None:
        highs = [c + 1.0 for c in closes]
    if lows is None:
        lows = [c - 1.0 for c in closes]
    return pd.DataFrame({"open": closes, "high": highs, "low": lows,
                         "close": closes, "volume": 1000}, index=idx)


def test_compute_signal_long_uses_prior_channel_and_closed_bars():
    closes = [100.0] * 25 + [110.0]
    df = _bars(closes)
    now = dt.datetime(2026, 1, 27, 12, tzinfo=dt.timezone.utc)
    sig = d1_breakout.compute_signal(df, "XAUUSD", now=now)
    assert sig is not None
    assert sig["dir"] == "buy"
    assert sig["entry"] == 110.0
    assert sig["sl"] < sig["entry"] < sig["tp"]
    assert sig["rr"] == 4.0
    assert sig["bar_time"] == int(df.index[-1].timestamp())


def test_compute_signal_short():
    closes = [1.0] * 25 + [0.99]
    idx = pd.date_range("2026-01-01", periods=len(closes), freq="D", tz="UTC")
    df = pd.DataFrame({
        "open": closes, "high": [c + 0.002 for c in closes],
        "low": [c - 0.002 for c in closes], "close": closes, "volume": 1000,
    }, index=idx)
    now = dt.datetime(2026, 1, 27, 12, tzinfo=dt.timezone.utc)
    sig = d1_breakout.compute_signal(df, "EURUSD", now=now)
    assert sig is not None
    assert sig["dir"] == "sell"
    assert sig["tp"] < sig["entry"] < sig["sl"]




















def _sig(symbol="EURUSD", bar_time=1767225600, direction="sell"):
    if direction == "sell":
        return {
            "symbol": symbol, "dir": "sell", "entry": 1.06, "sl": 1.07,
            "tp": 1.02, "rr": 4.0, "bar_time": bar_time,
            "ts": "2026-12-31T00:00:00+00:00", "timeframe": "1D",
            "extra": {"lookback": 20, "stop_atr": 2.0, "target_r": 4.0,
                      "max_hold": 20, "bar_date": "2026-12-30"},
        }
    return {
        "symbol": symbol, "dir": "buy", "entry": 1.06, "sl": 1.05,
        "tp": 1.10, "rr": 4.0, "bar_time": bar_time,
        "ts": "2026-12-31T00:00:00+00:00", "timeframe": "1D",
        "extra": {"lookback": 20, "stop_atr": 2.0, "target_r": 4.0,
                  "max_hold": 20, "bar_date": "2026-12-30"},
    }
