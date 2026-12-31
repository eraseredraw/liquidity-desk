"""Deterministic offline tests for the M5 BOS research bench."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.m5_bos as m5b  # noqa: E402
import liquidity_desk.research.m5_sniper as m5  # noqa: E402


def _frame(rows: int = 55) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01 00:00", periods=rows, freq="5min", tz="UTC")
    return pd.DataFrame(
        {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0},
        index=idx,
    )


def _daily(rows: int = 60) -> pd.DataFrame:
    idx = pd.date_range("2025-10-01", periods=rows, freq="D", tz="UTC")
    closes = [100.0 + i * 0.5 for i in range(rows)]
    return pd.DataFrame({"open": closes, "high": closes, "low": closes,
                         "close": closes}, index=idx)


def _h4(rows: int = 60) -> pd.DataFrame:
    idx = pd.date_range("2025-12-20 00:00", periods=rows, freq="4h", tz="UTC")
    closes = [100.0 + i * 0.5 for i in range(rows)]
    return pd.DataFrame({"open": closes, "high": closes, "low": closes,
                         "close": closes}, index=idx)


def _bullish_setup(monkeypatch):
    df = _frame()
    df.loc[df.index[10], "low"] = 98.0
    df.loc[df.index[20], "low"] = 99.5
    df.loc[df.index[15], "high"] = 100.0
    df.loc[df.index[30], "high"] = 103.5
    df.loc[df.index[48], "high"] = 100.2
    df.loc[df.index[48], "close"] = 100.1
    df.loc[df.index[49], "open"] = 100.1
    df.loc[df.index[49], "high"] = 100.6
    df.loc[df.index[49], "low"] = 100.0
    df.loc[df.index[49], "close"] = 100.4
    df.loc[df.index[50], "open"] = 100.4
    df.loc[df.index[50], "high"] = 104.0
    df.loc[df.index[50], "low"] = 100.2
    df.loc[df.index[50], "close"] = 103.8
    swings = {
        "swing_lows": [(df.index[10], 98.0), (df.index[20], 99.5)],
        "swing_highs": [(df.index[15], 100.0), (df.index[30], 103.5)],
    }
    monkeypatch.setattr(m5, "find_swings", lambda *a, **k: swings)
    monkeypatch.setattr(m5, "in_kill_zone", lambda *a, **k: (True, "london"))
    return df


def test_detect_events_enters_next_open_and_marks_kz_h4(monkeypatch):
    df = _bullish_setup(monkeypatch)
    events = m5b.detect_events(df, _daily(), symbol="EURUSD", start_bar=48,
                               end_bar=49, h4_df=_h4(), dedup_hours=0)
    assert len(events) == 1
    ev = events[0]
    assert ev["side"] == 1 and ev["signal_bar"] == 48 and ev["entry_bar"] == 49
    assert ev["entry"] == 100.1 and ev["stop"] == round(99.5 * 0.9995, 8)
    assert ev["tp"] == 103.5 and ev["tp_r"] > 1.5
    assert ev["kz_in"] is True and ev["kz_name"] == "london"
    assert ev["h4_ok"] is True and ev["d1_trend"] == "buy"


def test_detect_events_prefix_no_lookahead_and_kz_filter(monkeypatch):
    df = _bullish_setup(monkeypatch)
    assert m5b.detect_events(df.iloc[:49], _daily(), symbol="EURUSD",
                             start_bar=48, end_bar=49) == []
    monkeypatch.setattr(m5, "in_kill_zone", lambda *a, **k: (False, None))
    all_events = m5b.detect_events(df, _daily(), symbol="EURUSD",
                                   start_bar=48, end_bar=49, dedup_hours=0)
    assert len(all_events) == 1 and all_events[0]["kz_in"] is False
    assert m5b.detect_events(df, _daily(), symbol="EURUSD", start_bar=48,
                             end_bar=49, kz_only=True, dedup_hours=0) == []


def test_backtest_m5_target_costs_and_read_only(monkeypatch):
    df = _bullish_setup(monkeypatch)
    out = m5b.backtest_m5(df, _daily(), symbol="EURUSD", start_bar=48,
                          end_bar=49, cost_r=0.05, max_hold_bars=24,
                          dedup_hours=0, h4_df=_h4())
    assert out["read_only"] is True and out["production_change_allowed"] is False
    assert out["costs"] == {"cost_r": 0.05, "measured": False, "source": "assumption"}
    assert len(out["trades"]) == 1
    t = out["trades"][0]
    assert t["exit_reason"] == "target" and t["net_r"] == round(t["gross_r"] - 0.05, 4)
    assert out["summary"]["n"] == 1 and out["summary"]["win_rate_pct"] == 100.0
    with pytest.raises(ValueError):
        m5b.backtest_m5(df.iloc[:10], _daily(), symbol="EURUSD")


def test_h4_trend_uses_only_completed_4h_bars():
    h4 = _h4()
    future_idx = pd.Timestamp("2026-01-01 00:00", tz="UTC")
    extra = pd.DataFrame({"open": [1.0], "high": [1.0], "low": [1.0],
                          "close": [1.0]}, index=pd.DatetimeIndex([future_idx]))
    h4 = pd.concat([h4, extra])
    times = [future_idx, future_idx + pd.Timedelta(hours=4)]
    trends = m5b._h4_trends(_frame(), times, h4_df=h4)
    assert trends[0] == "bullish"
    assert trends[1] == "bearish"


def test_dedup_suppresses_same_side_within_window(monkeypatch):
    df = _bullish_setup(monkeypatch)
    df.loc[df.index[49], "close"] = 100.1
    df.loc[df.index[50], "open"] = 100.1
    events = m5b.detect_events(df, _daily(), symbol="EURUSD", start_bar=48,
                               end_bar=51, h4_df=_h4(), dedup_hours=12)
    assert len(events) == 1 and events[0]["signal_bar"] == 48
    events0 = m5b.detect_events(df, _daily(), symbol="EURUSD", start_bar=48,
                                end_bar=51, h4_df=_h4(), dedup_hours=0)
    assert len(events0) >= 2
