# -*- coding: utf-8 -*-
"""ny_open.py — NY Open First 5-Minute Candle (Casper SMC).

Rules:
  1. Mark High/Low of the first 5-minute candle of the NY session (09:30 ET).
  2. Wait for a candle to CLOSE outside that range (breakout).
  3. Once outside: wait for price to re-ENTER the range, then CLOSE again
     outside the range on the breakout side (retest/confirmation).
  4. Enter at the open of the next candle after confirmation.
  5. SL = 50 % level of the first candle range.
  6. TP = 2R (double the stop distance).
  7. Setup window: 09:30-11:30 ET. No setup -> skip the day.

Only closed candles are used for breakout/confirmation; the entry candle open
may belong to the currently forming bar.
"""

from datetime import datetime, timezone, timedelta
from pathlib import Path
import sys

try:
    from zoneinfo import ZoneInfo
    _ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - minimal fallback without DST rules
    _ET = timezone(timedelta(hours=-5))

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from liquidity_desk.trading.strategy import fetch_candles, in_kill_zone

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
SESSION_START_MIN = 9 * 60 + 30   # 09:30 ET
SESSION_END_MIN = 11 * 60 + 30    # 11:30 ET
SESSION_OPEN_HOUR = 9
SESSION_OPEN_MINUTE = 30
CANDLE_MINUTES = 5
LOOKBACK_M5 = 50  # retained for callers; fetch range is "1d"
DEFAULTS = {
    "min_rr": 1.5,
    "max_rr": 6.0,
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _to_utc(ts) -> pd.Timestamp:
    """Normalize a timestamp/date to a tz-aware UTC pandas Timestamp."""
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        return t.tz_localize("UTC")
    return t.tz_convert("UTC")


def _to_et(ts) -> datetime:
    return _to_utc(ts).to_pydatetime().astimezone(_ET)


def _candle_start_minutes_et(ts) -> int:
    """Minutes from midnight in America/New_York for a candle start."""
    et = _to_et(ts)
    return et.hour * 60 + et.minute


def _candle_end_minutes_et(ts, interval_min: int = CANDLE_MINUTES) -> int:
    """Minutes from midnight ET for candle end (start + interval)."""
    return _candle_start_minutes_et(ts) + interval_min


def _is_ny_open_candle(ts) -> bool:
    """True only for the 09:30 ET opening-range candle."""
    et = _to_et(ts)
    return et.hour == SESSION_OPEN_HOUR and et.minute == SESSION_OPEN_MINUTE


def _in_setup_window(ts) -> bool:
    minutes = _candle_start_minutes_et(ts)
    return SESSION_START_MIN <= minutes <= SESSION_END_MIN


def _ny_open_position(df: pd.DataFrame, session_date) -> int | None:
    """Return positional index of the 09:30 ET candle for session_date."""
    for pos, ts in enumerate(df.index):
        et = _to_et(ts)
        if et.date() == session_date and et.hour == SESSION_OPEN_HOUR \
                and et.minute == SESSION_OPEN_MINUTE:
            return pos
    return None


def _first_ny_open_candle(df: pd.DataFrame, session_date=None) -> pd.Series | None:
    """Find the 09:30 ET opening-range candle for the requested session.

    Never falls back to an arbitrary pre-market candle. When session_date is
    omitted, the ET date of the last row is used.
    """
    if df is None or len(df) == 0:
        return None
    if session_date is None:
        session_date = _to_et(df.index[-1]).date()
    pos = _ny_open_position(df, session_date)
    if pos is None:
        return None
    return df.iloc[pos]


def _range_of_candle(candle: pd.Series) -> tuple[float, float]:
    """Return (high, low) of the opening-range candle."""
    return float(candle["high"]), float(candle["low"])


def _fib_50(high: float, low: float) -> float:
    """50 % Fibonacci level of the range."""
    return (high + low) / 2.0


def _format_ts(ts) -> str:
    return _to_utc(ts).strftime("%Y-%m-%d %H:%M:%S")


def _normalize_frame(df: pd.DataFrame, at_ts=None) -> pd.DataFrame | None:
    if df is None or len(df) == 0:
        return None
    df = df.copy()
    try:
        if not isinstance(df.index, pd.DatetimeIndex):
            df.index = pd.to_datetime(df.index, utc=True)
        elif df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        else:
            df.index = df.index.tz_convert("UTC")
    except Exception:
        return None
    df = df.sort_index()
    df = df[~df.index.duplicated(keep="last")]
    if at_ts is not None:
        ref = _to_utc(at_ts)
        df = df[df.index <= ref]
    return df


# ---------------------------------------------------------------------------
# Core check function
# ---------------------------------------------------------------------------


def check(yahoo_symbol: str, sym: str = None, params: dict = None,
          cfg: dict = None, at_ts: datetime = None) -> dict | None:
    """Check the NY Open 5-minute candle strategy.

    Returns a signal dict with dir/entry/sl/tp/rr and range details, or None
    when the setup is not confirmed inside the 09:30-11:30 ET window.
    """
    try:
        cfg = {**DEFAULTS, **(cfg or {})}
        sym = sym or (params or {}).get("symbol") or yahoo_symbol.split(".")[0]

        ref_ts = _to_utc(at_ts) if at_ts is not None else pd.Timestamp.now(tz="UTC")
        # The setup must be evaluated inside the NY-open trading window.
        if not _in_setup_window(ref_ts):
            return None
        session_date = _to_et(ref_ts).date()

        df = fetch_candles(yahoo_symbol, "5m", "1d")
        df = _normalize_frame(df, at_ts=at_ts)
        if df is None or len(df) == 0:
            return None

        start_pos = _ny_open_position(df, session_date)
        if start_pos is None:
            return None
        first_candle = df.iloc[start_pos]
        range_high, range_low = _range_of_candle(first_candle)
        range_50pct = _fib_50(range_high, range_low)
        range_size = range_high - range_low
        if range_size <= 0:
            return None

        after = df.iloc[start_pos + 1:]
        if len(after) < 2:
            return None

        dir_side = None
        breakout_ts = None
        reentered = False
        confirm_pos = None
        confirm_ts = None

        for pos, (ts, candle) in enumerate(after.iterrows()):
            ts_utc = _to_utc(ts)
            et = _to_et(ts_utc)
            if et.date() != session_date:
                break
            # Only closed candles can confirm a breakout/retest.
            if ts_utc + pd.Timedelta(minutes=CANDLE_MINUTES) > ref_ts:
                break
            minutes = et.hour * 60 + et.minute
            if minutes >= SESSION_END_MIN:
                break

            close = float(candle["close"])
            high = float(candle["high"])
            low = float(candle["low"])

            if dir_side is None:
                if close > range_high:
                    dir_side = "buy"
                    breakout_ts = ts_utc
                    reentered = False
                elif close < range_low:
                    dir_side = "sell"
                    breakout_ts = ts_utc
                    reentered = False
                continue

            if dir_side == "buy":
                if close < range_low:
                    # Failed buy breakout: treat as a fresh sell breakout.
                    dir_side = "sell"
                    breakout_ts = ts_utc
                    reentered = False
                    continue
                if low <= range_high and high >= range_low:
                    reentered = True
                if reentered and close > range_high:
                    confirm_pos = pos
                    confirm_ts = ts_utc
                    break
            else:
                if close > range_high:
                    # Failed sell breakout: treat as a fresh buy breakout.
                    dir_side = "buy"
                    breakout_ts = ts_utc
                    reentered = False
                    continue
                if low <= range_high and high >= range_low:
                    reentered = True
                if reentered and close < range_low:
                    confirm_pos = pos
                    confirm_ts = ts_utc
                    break

        if confirm_pos is None or breakout_ts is None or confirm_ts is None:
            return None

        # Entry = open of the next candle after confirmation.
        entry_pos = start_pos + 1 + confirm_pos + 1
        if entry_pos >= len(df):
            return None
        entry_ts = df.index[entry_pos]
        entry_et = _to_et(entry_ts)
        if entry_et.date() != session_date:
            return None
        if entry_et.hour * 60 + entry_et.minute > SESSION_END_MIN:
            return None
        entry = float(df.iloc[entry_pos]["open"])

        # SL = 50 % level of the opening range; risk must be positive.
        sl = range_50pct
        if dir_side == "buy":
            risk = entry - sl
            if risk <= 0:
                return None
            tp = entry + 2 * risk
        else:
            risk = sl - entry
            if risk <= 0:
                return None
            tp = entry - 2 * risk
        rr = round(abs(tp - entry) / risk, 2)
        if not (cfg["min_rr"] <= rr <= cfg["max_rr"]):
            return None

        # Tag the kill zone as of the confirmation candle, not the report time.
        kz_in, kz_name = in_kill_zone(confirm_ts.to_pydatetime())

        return {
            "dir": dir_side,
            "entry": round(entry, 5),
            "sl": round(sl, 5),
            "tp": round(tp, 5),
            "rr": rr,
            "range_high": round(range_high, 5),
            "range_low": round(range_low, 5),
            "range_50pct": round(range_50pct, 5),
            "confirm_candle_idx": _format_ts(confirm_ts),
            "breakout_candle_idx": _format_ts(breakout_ts),
            "entry_candle_idx": _format_ts(entry_ts),
            "strategy": "ny_open",
            "ts": ref_ts.isoformat(),
            "symbol": sym,
            "kz_in": kz_in,
            "kz_name": kz_name,
            "is_crypto": False,
        }
    except Exception:
        return None


if __name__ == "__main__":
    result = check(yahoo_symbol="^GSPC", sym="SPX")
    if result:
        print("NY OPEN SIGNAL:")
        for k, v in result.items():
            print(f"  {k}: {v}")
    else:
        print("No valid NY Open setup at this time.")
