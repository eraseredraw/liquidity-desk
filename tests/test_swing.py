"""swing: гигиена данных, сигналы без look-ahead, движок next-open, издержки,
пирамидинг, дневная кривая, DSR/PBO/FDR."""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from liquidity_desk.research import swing


def _ts(y, m, d, h=0):
    return datetime(y, m, d, h, tzinfo=timezone.utc)


def _df_from_ohlc(rows, start=None):
    """rows: list of (open, high, low, close) on consecutive UTC days."""
    start = start or _ts(2026, 1, 1)
    idx = pd.date_range(start, periods=len(rows), freq="D", tz="UTC")
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx).astype(float)
    df["volume"] = 100.0
    return df


def _trend_df(n=40, base=100.0, step=0.5, rng=1.0):
    rows = []
    price = base
    for _ in range(n):
        o = price
        c = price + step
        h = max(o, c) + rng / 2.0
        lo = min(o, c) - rng / 2.0
        rows.append((o, h, lo, c))
        price = c
    return _df_from_ohlc(rows)


# ── гигиена ─────────────────────────────────────────────────────────────────
def test_sanitize_bars_drops_bad_rows_and_forming():
    idx = pd.to_datetime([
        "2026-01-01", "2026-01-01", "2026-01-02", "2026-01-03",  # dup + zero range
        "2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08",
        "2026-01-09", "2026-01-10", "2026-01-11",
    ], utc=True)
    df = pd.DataFrame({
        "open": [100, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110],
        "high": [101, 102, 102, 103, 105, 106, 107, 108, 109, 110, 111],
        "low": [99, 100, 101, 103, 103, 104, 105, 106, 107, 108, 109],
        "close": [100.5, 101.5, 101.5, 103, 104.5, 105.5, 106.5, 107.5, 108.5, 109.5, 110.5],
        "volume": [1.0] * 11,
    }, index=idx)
    # invalid OHLC: high below close on 2026-01-06
    df.loc[pd.Timestamp("2026-01-06", tz="UTC"), "high"] = 100.0
    now = _ts(2026, 1, 12, 0).timestamp()
    clean, rep = swing.sanitize_bars(df, "EURUSD", "1d", now_ts=now, crypto=False)
    assert rep["rows_raw"] == 11
    assert rep["removed_duplicates"] == 1
    assert rep["removed_zero_range"] >= 1
    assert rep["removed_invalid_ohlc"] == 1
    assert rep["removed_weekend"] >= 2  # 10/11 Jan 2026 = Sat/Sun
    assert clean.index.is_monotonic_increasing
    assert str(clean.index.tz) == "UTC"
    assert (clean["high"] >= clean[["open", "close"]].max(axis=1)).all()






# ── индикаторы и сигналы: отсутствие look-ahead ────────────────────────────






# ── движок: next-open, stop-first, таймаут, издержки ────────────────────────
def _engine_df(rows, atr=1.0):
    df = _df_from_ohlc(rows)
    df["atr14"] = atr
    return df


def _spec(**kw):
    base = {"tf": "d1", "stop_atr": 1.0, "target_r": 2.0, "max_hold_days": 5,
            "add_on": None}
    base.update(kw)
    return base


def _cost(spread=0.0001, comm=0.0001, swap=0.0001, slip=0.0):
    return {"spread_pct": spread, "commission_pct": comm,
            "swap_pct_per_day": swap, "slippage_pct": slip,
            "measured": False, "source": "test"}


def test_entry_is_next_bar_open_not_signal_close():
    rows = [(100, 100.5, 99.5, 100)] * 3
    rows.append((100.7, 101.5, 100.2, 100.6))
    rows += [(100.7, 101.0, 100.5, 100.8)] * 2
    # signal on bar 2, entry must be open of bar 3
    df = _engine_df(rows, atr=1.0)
    sig = pd.Series([0, 0, 1, 0, 0, 0], index=df.index)
    trades = swing.run_symbol_variant(df, sig, _spec(), "EURUSD", _cost(), "T")
    assert len(trades) == 1
    tr = trades[0]
    assert tr["entry_utc"] == "2026-01-04T00:00:00Z"  # bar index 3 (start Jan 1)
    assert tr["entry_price"] == 100.7
    # entry bar is checked for stop/target (high 101.5 < target 102.7, low > stop)
    assert tr["exit_reason"] == "end_of_data"


def test_stop_first_when_both_hit_same_bar():
    rows = [(100, 100.5, 99.5, 100)] * 3
    # signal at bar 2 -> entry bar 3 open=100; stop=99, target=102; bar hits both
    rows.append((100, 103, 98, 100))
    df = _engine_df(rows, atr=1.0)
    sig = pd.Series([0, 0, 1, 0], index=df.index)
    trades = swing.run_symbol_variant(df, sig, _spec(), "EURUSD", _cost(), "T")
    assert len(trades) == 1
    tr = trades[0]
    assert tr["exit_reason"] == "stop_entry_bar"
    assert tr["gross_r"] == -1.0
    assert tr["exit_price"] == 99.0


















# ── метрики, DSR, PBO, FDR ──────────────────────────────────────────────────
