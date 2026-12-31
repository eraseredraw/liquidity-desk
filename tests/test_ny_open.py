"""Regression tests for the NY Open first 5-minute candle strategy.

Covers CODE_REVIEW defects: Timestamp-int arithmetic returning None on every
path, inverted buy/sell confirmation, wick-only breakout, missing session
window, arbitrary pre-market fallback for the opening range, and negative risk.
"""
from __future__ import annotations

import pandas as pd

import liquidity_desk.research.ny_open as ny


def _bar_frame(start_utc: str, bars: list[dict], tz: str = "UTC") -> pd.DataFrame:
    idx = pd.date_range(start_utc, periods=len(bars), freq="5min", tz=tz)
    rows = []
    for b in bars:
        rows.append({
            "open": b.get("open", 100.0),
            "high": b.get("high", 101.0),
            "low": b.get("low", 100.0),
            "close": b.get("close", 100.5),
            "volume": 1.0,
        })
    return pd.DataFrame(rows, index=idx)


def _buy_session(tz: str = "UTC") -> pd.DataFrame:
    # 2026-01-05 (EST, UTC-5): 09:30 ET = 14:30 UTC.
    # Previous day and pre-market rows make the old oldest-candle bug fail.
    frames = [
        _bar_frame("2026-01-02 14:30", [
            {"open": 80.0, "high": 81.0, "low": 80.0, "close": 80.5},
        ], tz=tz),
        _bar_frame("2026-01-05 13:00", [
            {"open": 91.0, "high": 95.0, "low": 90.0, "close": 92.0},
        ], tz=tz),
        _bar_frame("2026-01-05 14:30", [
            # opening range: high 101, low 100, mid 100.5
            {"open": 100.5, "high": 101.0, "low": 100.0, "close": 100.6},
            # first close outside above
            {"open": 100.6, "high": 101.6, "low": 100.5, "close": 101.5},
            # retest back inside range
            {"open": 101.5, "high": 101.6, "low": 100.8, "close": 100.9},
            # confirmation close above range
            {"open": 100.9, "high": 101.7, "low": 100.7, "close": 101.3},
            # next candle: entry at open 101.6
            {"open": 101.6, "high": 101.8, "low": 101.2, "close": 101.5},
        ], tz=tz),
    ]
    return pd.concat(frames)


def _sell_session(tz: str = "UTC") -> pd.DataFrame:
    frames = [
        _bar_frame("2026-01-05 13:00", [
            {"open": 91.0, "high": 95.0, "low": 90.0, "close": 92.0},
        ], tz=tz),
        _bar_frame("2026-01-05 14:30", [
            {"open": 100.5, "high": 101.0, "low": 100.0, "close": 100.4},
            {"open": 100.4, "high": 100.6, "low": 99.3, "close": 99.5},
            # retest back inside range, close inside
            {"open": 99.6, "high": 100.3, "low": 99.4, "close": 100.1},
            # confirmation close below range
            {"open": 100.0, "high": 100.2, "low": 99.2, "close": 99.4},
            # next candle: entry at open 99.3
            {"open": 99.3, "high": 99.5, "low": 98.9, "close": 99.0},
        ], tz=tz),
    ]
    return pd.concat(frames)


def _patch(monkeypatch, df):
    monkeypatch.setattr(ny, "fetch_candles", lambda *a, **k: df)


def test_buy_setup_confirms_retest_and_enters_next_open(monkeypatch):
    _patch(monkeypatch, _buy_session())
    res = ny.check(
        "^GSPC", "SPX", at_ts=pd.Timestamp("2026-01-05 14:51", tz="UTC"),
    )
    assert res is not None
    assert res["dir"] == "buy"
    assert res["range_high"] == 101.0
    assert res["range_low"] == 100.0
    assert res["range_50pct"] == 100.5
    assert res["entry"] == 101.6
    assert res["sl"] == 100.5
    assert res["tp"] == 103.8
    assert res["rr"] == 2.0
    assert res["breakout_candle_idx"] == "2026-01-05 14:35:00"
    assert res["confirm_candle_idx"] == "2026-01-05 14:45:00"
    assert res["entry_candle_idx"] == "2026-01-05 14:50:00"
    assert res["kz_in"] is True and res["kz_name"] == "ny_overlap"


def test_sell_setup_confirms_retest_and_enters_next_open(monkeypatch):
    _patch(monkeypatch, _sell_session())
    res = ny.check(
        "^GSPC", "SPX", at_ts=pd.Timestamp("2026-01-05 14:51", tz="UTC"),
    )
    assert res is not None
    assert res["dir"] == "sell"
    assert res["entry"] == 99.3
    assert res["sl"] == 100.5
    assert res["tp"] == 96.9
    assert res["rr"] == 2.0


def test_wick_outside_range_is_not_a_breakout(monkeypatch):
    df = _bar_frame("2026-01-05 14:30", [
        {"open": 100.5, "high": 101.0, "low": 100.0, "close": 100.6},
        # wick above range_high, close inside
        {"open": 100.7, "high": 101.5, "low": 100.4, "close": 100.9},
        {"open": 100.9, "high": 101.2, "low": 100.6, "close": 100.7},
        {"open": 100.7, "high": 101.1, "low": 100.3, "close": 100.8},
        {"open": 100.8, "high": 101.0, "low": 100.5, "close": 100.9},
    ])
    _patch(monkeypatch, df)
    assert ny.check(
        "^GSPC", "SPX", at_ts=pd.Timestamp("2026-01-05 14:51", tz="UTC"),
    ) is None


def test_buy_breakout_followed_by_close_below_range_does_not_emit_buy(monkeypatch):
    df = _bar_frame("2026-01-05 14:30", [
        {"open": 100.5, "high": 101.0, "low": 100.0, "close": 100.6},
        {"open": 100.6, "high": 101.6, "low": 100.5, "close": 101.5},
        # full reversal through the bottom, not a buy retest confirmation
        {"open": 101.4, "high": 101.5, "low": 99.5, "close": 99.8},
        {"open": 99.8, "high": 100.2, "low": 99.6, "close": 100.1},
        {"open": 100.1, "high": 100.4, "low": 99.9, "close": 100.2},
    ])
    _patch(monkeypatch, df)
    assert ny.check(
        "^GSPC", "SPX", at_ts=pd.Timestamp("2026-01-05 14:51", tz="UTC"),
    ) is None


def test_missing_0930_candle_does_not_fall_back_to_premarket(monkeypatch):
    df = _bar_frame("2026-01-05 14:35", [
        {"open": 100.5, "high": 101.6, "low": 100.5, "close": 101.5},
        {"open": 101.5, "high": 101.6, "low": 100.8, "close": 100.9},
        {"open": 100.9, "high": 101.7, "low": 100.7, "close": 101.3},
        {"open": 101.6, "high": 101.8, "low": 101.2, "close": 101.5},
    ])
    _patch(monkeypatch, df)
    assert ny.check(
        "^GSPC", "SPX", at_ts=pd.Timestamp("2026-01-05 14:51", tz="UTC"),
    ) is None


def test_setup_only_evaluated_inside_window(monkeypatch):
    _patch(monkeypatch, _buy_session())
    # 12:00 ET (17:00 UTC) is outside 09:30-11:30 ET.
    assert ny.check(
        "^GSPC", "SPX", at_ts=pd.Timestamp("2026-01-05 17:00", tz="UTC"),
    ) is None
    # 09:00 ET (14:00 UTC) is before the opening candle.
    assert ny.check(
        "^GSPC", "SPX", at_ts=pd.Timestamp("2026-01-05 14:00", tz="UTC"),
    ) is None


def test_confirmation_candle_must_be_closed(monkeypatch):
    _patch(monkeypatch, _buy_session())
    # Confirmation candle starts 14:45; at 14:47 it is still forming.
    assert ny.check(
        "^GSPC", "SPX", at_ts=pd.Timestamp("2026-01-05 14:47", tz="UTC"),
    ) is None


def test_entry_below_range_mid_is_rejected(monkeypatch):
    df = _buy_session()
    # Next candle gaps down below the 50 % stop level -> negative risk.
    df.iloc[-1, df.columns.get_loc("open")] = 99.0
    _patch(monkeypatch, df)
    assert ny.check(
        "^GSPC", "SPX", at_ts=pd.Timestamp("2026-01-05 14:51", tz="UTC"),
    ) is None


def test_summer_session_uses_edt(monkeypatch):
    # 2026-07-06 (EDT, UTC-4): 09:30 ET = 13:30 UTC.
    df = _bar_frame("2026-07-06 13:30", [
        {"open": 100.5, "high": 101.0, "low": 100.0, "close": 100.6},
        {"open": 100.6, "high": 101.6, "low": 100.5, "close": 101.5},
        {"open": 101.5, "high": 101.6, "low": 100.8, "close": 100.9},
        {"open": 100.9, "high": 101.7, "low": 100.7, "close": 101.3},
        {"open": 101.6, "high": 101.8, "low": 101.2, "close": 101.5},
    ])
    _patch(monkeypatch, df)
    res = ny.check(
        "^GSPC", "SPX", at_ts=pd.Timestamp("2026-07-06 13:51", tz="UTC"),
    )
    assert res is not None
    assert res["dir"] == "buy" and res["entry"] == 101.6
    assert res["kz_in"] is True  # 13:45 UTC -> ny_overlap in kill zones


def test_naive_index_is_treated_as_utc(monkeypatch):
    df = _buy_session()
    df.index = df.index.tz_localize(None)
    _patch(monkeypatch, df)
    res = ny.check(
        "^GSPC", "SPX", at_ts=pd.Timestamp("2026-01-05 14:51", tz="UTC"),
    )
    assert res is not None and res["entry"] == 101.6


def test_first_candle_helper_finds_requested_session_only():
    df = _buy_session()
    candle = ny._first_ny_open_candle(df, ny._to_et("2026-01-05 15:00").date())
    assert candle is not None
    assert float(candle["high"]) == 101.0
    # No 09:30 candle on this date -> None, not an arbitrary row.
    assert ny._first_ny_open_candle(df, ny._to_et("2026-01-06 15:00").date()) is None


def test_ny_open_is_routed_only_to_us_indices():
    from liquidity_desk.trading import agent_loop

    assert "ny_open" in agent_loop._route("SPX", "^GSPC", {})
    assert "ny_open" in agent_loop._route("NDX", "^NDX", {})
    # DAX opens in Frankfurt; the 09:30 ET opening range is not its open.
    assert "ny_open" not in agent_loop._route("DAX", "^GDAXI", {})
    # M5 sniper is research-only (NO-GO) and must not be routed actively.
    assert "m5" not in agent_loop._route("DAX", "^GDAXI", {})
