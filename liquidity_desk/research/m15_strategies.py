"""m15_strategies.py — mechanical M15 entry-point research bench.

Pure, offline, no-lookahead detectors and a deterministic evaluator for
well-known professional intraday approaches on closed M15 OHLC bars:

  orb_m15                 opening-range breakout after a session open
  liquidity_sweep_m15     ICT/SMC sweep of a prior high/low + close reclaim
  bos_fvg_retest_m15      break of structure with a fair-value gap retest
  ema_pullback_m15        trend continuation pullback to the fast EMA
  session_extreme_raid    raid of the Asian range extreme at London open
  equal_highs_lows_sweep  sweep of equal highs/lows from confirmed swings
  vwap_reclaim            session VWAP puncture + close reclaim

Every detector uses only bars up to the signal bar. Entry is always the open
of the next bar; if both stop and target are inside one bar, the stop wins
(conservative OHLC assumption). Nothing here places orders, changes
`signal_from_features()`, or claims profitability. Costs are an explicit
assumption (`measured=False`) until a broker export is supplied.

References used for the rule shapes (not proof of edge):
  - Zarattini & Aziz (2023), "Can Day Trading Really Be Profitable?" SSRN
    4416622; Zarattini, Barbon & Aziz (2024) 5-minute ORB, SSRN 4729284.
  - BuildAlpha, "How to Backtest ICT and Smart Money Concepts" (sweep,
    reclaim, BOS and FVG expressed as testable closed-bar rules).
  - Backtrex 5-year liquidity-sweep backtest (vendor study, EURUSD/XAUUSD;
    useful as a hypothesis source, not independent validation).

Usage:
    python -m liquidity_desk.research.m15_strategies --list
    python -m liquidity_desk.research.m15_strategies --data bars.json --strategy orb_m15
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
from pathlib import Path

from liquidity_desk.research.flip_lock import _atr, _ema

NOTE = (
    "Research only: M15 entry-point study, no live orders, no profitability "
    "claim. Costs are assumption (measured=False) unless a validated broker "
    "export is supplied."
)
DEFAULT_TP_R = 2.0


def _clean_rows(rows) -> list[dict]:
    """Validate and normalize OHLC bars; reject malformed or unordered input."""
    out: list[dict] = []
    prev_t = None
    for idx, row in enumerate(rows or []):
        if not isinstance(row, dict):
            raise ValueError(f"bar {idx}: expected an object")
        try:
            t = float(row["time"])
            o = float(row["open"])
            h = float(row["high"])
            lo = float(row["low"])
            c = float(row["close"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"bar {idx}: time/open/high/low/close required") from exc
        vals = (t, o, h, lo, c)
        if any(isinstance(v, bool) or not math.isfinite(v) for v in vals):
            raise ValueError(f"bar {idx}: non-finite OHLC/time")
        if min(o, h, lo, c) <= 0 or h < max(o, c) or lo > min(o, c):
            raise ValueError(f"bar {idx}: invalid OHLC geometry")
        try:
            vol = float(row.get("volume", 0.0) or 0.0)
        except (TypeError, ValueError):
            vol = 0.0
        if isinstance(row.get("volume"), bool) or not math.isfinite(vol) or vol < 0:
            vol = 0.0
        if prev_t is not None and t <= prev_t:
            raise ValueError(f"bar {idx}: bars must be strictly time-ordered")
        prev_t = t
        out.append({"time": t, "open": o, "high": h, "low": lo, "close": c,
                    "volume": vol})
    return out


def _parse_hhmm(value) -> int:
    try:
        hh, mm = str(value).split(":", 1)
        h, m = int(hh), int(mm)
    except (ValueError, AttributeError) as exc:
        raise ValueError("session_start_utc must be HH:MM") from exc
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError("session_start_utc out of range")
    return h * 3600 + m * 60


def orb_m15(rows, *, session_start_utc: str = "07:00", range_bars: int = 1,
            session_hours: float = 4.0, tp_r: float = DEFAULT_TP_R,
            buffer_atr: float = 0.0, atr_period: int = 14,
            one_trade_per_session: bool = True,
            allow_last: bool = False) -> list[dict]:
    """Opening-range breakout: first M15 bar(s) after the session open.

    The range is the high/low of `range_bars` consecutive M15 bars starting
    exactly at `session_start_utc`. A later closed bar must close beyond the
    range (plus optional ATR buffer). Entry is the next bar's open; stop is
    the opposite side of the range; target is `tp_r` times risk.

    allow_last=True разрешает сигнал на последнем закрытом баре (entry_bar = n,
    следующий бар ещё не известен — вход считает forward/replay по next open).
    """
    bars = _clean_rows(rows)
    if int(range_bars) < 1:
        raise ValueError("range_bars must be >= 1")
    if float(session_hours) <= 0:
        raise ValueError("session_hours must be > 0")
    if float(tp_r) <= 0:
        raise ValueError("tp_r must be > 0")
    range_bars = int(range_bars)
    start_sec = _parse_hhmm(session_start_utc)
    atr = _atr(bars, int(atr_period)) if buffer_atr else [None] * len(bars)
    events: list[dict] = []
    n = len(bars)
    i = 0
    while i + range_bars < n:
        if int(round(bars[i]["time"])) % 86400 != start_sec:
            i += 1
            continue
        if any(abs((bars[i + k]["time"] - bars[i + k - 1]["time"]) - 900) > 1e-6
               for k in range(1, range_bars)):
            i += range_bars
            continue
        session_start = bars[i]["time"]
        range_high = max(b["high"] for b in bars[i:i + range_bars])
        range_low = min(b["low"] for b in bars[i:i + range_bars])
        j = i + range_bars
        found = False
        j_limit = n if allow_last else n - 1
        while j < j_limit:
            if bars[j]["time"] - session_start > float(session_hours) * 3600:
                break
            if bars[j]["time"] - bars[j - 1]["time"] > 4 * 900:
                break
            buf = float(buffer_atr) * (atr[j] or 0.0)
            close = bars[j]["close"]
            side = 1 if close > range_high + buf else -1 if close < range_low - buf else 0
            if side:
                stop = range_low if side == 1 else range_high
                events.append({
                    "strategy": "orb_m15", "side": side,
                    "signal_bar": j, "entry_bar": j + 1, "stop": stop,
                    "tp_r": float(tp_r), "level": range_high if side == 1 else range_low,
                    "range_high": range_high, "range_low": range_low,
                    "session_start": session_start,
                })
                found = True
                break
            j += 1
        if found and one_trade_per_session:
            next_session = session_start + 86400
            while i < n and bars[i]["time"] < next_session:
                i += 1
        else:
            i = j + 1 if found else i + 1
    return events


def liquidity_sweep_m15(rows, *, lookback: int = 20, min_sweep_atr: float = 0.1,
                        stop_buffer_atr: float = 0.1, tp_r: float = DEFAULT_TP_R,
                        atr_period: int = 14, cooldown_bars: int = 0,
                        allow_last: bool = False) -> list[dict]:
    """Sweep a prior N-bar extreme and reclaim it on the same closed bar.

    Bullish: low breaks below the prior N-bar low by at least
    `min_sweep_atr * ATR`, then closes back above that low. Bearish is the
    mirror. Entry is the next bar's open; stop sits beyond the sweep extreme.

    allow_last=True разрешает сигнал на последнем закрытом баре (entry_bar = n,
    следующий бар ещё не известен — вход считает forward/replay по next open).
    """
    bars = _clean_rows(rows)
    if int(lookback) < 2:
        raise ValueError("lookback must be >= 2")
    if float(tp_r) <= 0:
        raise ValueError("tp_r must be > 0")
    lookback = int(lookback)
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    last_signal = -10 ** 9
    start = max(lookback, int(atr_period))
    end = len(bars) if allow_last else len(bars) - 1
    for i in range(start, end):
        a = atr[i]
        if not a or a <= 0 or i - last_signal <= int(cooldown_bars):
            continue
        prior_high = max(b["high"] for b in bars[i - lookback:i])
        prior_low = min(b["low"] for b in bars[i - lookback:i])
        bar = bars[i]
        if bar["low"] < prior_low - float(min_sweep_atr) * a and bar["close"] > prior_low:
            side, level, extreme = 1, prior_low, bar["low"]
            stop = extreme - float(stop_buffer_atr) * a
        elif bar["high"] > prior_high + float(min_sweep_atr) * a and bar["close"] < prior_high:
            side, level, extreme = -1, prior_high, bar["high"]
            stop = extreme + float(stop_buffer_atr) * a
        else:
            continue
        events.append({
            "strategy": "liquidity_sweep_m15", "side": side,
            "signal_bar": i, "entry_bar": i + 1, "stop": stop,
            "tp_r": float(tp_r), "level": level, "swept_level": level,
            "sweep_extreme": extreme, "lookback": lookback,
        })
        last_signal = i
    return events


def _pivots_by_confirm(bars: list[dict], k: int) -> dict[int, list[tuple[str, float]]]:
    """Confirmed strict pivots keyed by the bar that confirms them (pivot+k)."""
    out: dict[int, list[tuple[str, float]]] = {}
    for p in range(k, len(bars) - k):
        hi, lo = bars[p]["high"], bars[p]["low"]
        if all(hi > bars[q]["high"] for q in range(p - k, p + k + 1) if q != p):
            out.setdefault(p + k, []).append(("high", hi))
        if all(lo < bars[q]["low"] for q in range(p - k, p + k + 1) if q != p):
            out.setdefault(p + k, []).append(("low", lo))
    return out


def bos_fvg_retest_m15(rows, *, swing_k: int = 2, min_break_atr: float = 0.1,
                       stop_buffer_atr: float = 0.1, tp_r: float = DEFAULT_TP_R,
                       atr_period: int = 14, retest_window: int = 12,
                       allow_last: bool = False) -> list[dict]:
    """Break of structure + fair-value gap retest.

    A confirmed swing high/low is broken by a closed bar with displacement
    (`min_break_atr * ATR`) that also leaves a 3-bar FVG. The setup waits for
    a later bar to trade back into the gap and close inside it; invalidation
    is a close through the gap or a touch of the protective stop. Entry is
    the open of the next bar; stop is beyond the swing/gap extreme.

    allow_last=True разрешает ретест-сигнал на последнем закрытом баре
    (entry_bar = n, следующий бар ещё не известен — вход считает forward/replay).
    """
    bars = _clean_rows(rows)
    if int(swing_k) < 1:
        raise ValueError("swing_k must be >= 1")
    if float(tp_r) <= 0 or int(retest_window) < 1:
        raise ValueError("tp_r and retest_window must be positive")
    swing_k = int(swing_k)
    atr = _atr(bars, int(atr_period))
    pivots = _pivots_by_confirm(bars, swing_k)
    last_high = last_low = None
    pending = None
    events: list[dict] = []
    n = len(bars)
    for i, bar in enumerate(bars):
        for kind, price in pivots.get(i, []):
            if kind == "high":
                last_high = price
            else:
                last_low = price
        a = atr[i] or 0.0
        if pending is not None:
            side = pending["side"]
            top, bottom = pending["fvg_top"], pending["fvg_bottom"]
            stop = pending["stop"]
            expired = i > pending["expires_bar"]
            if side == 1:
                invalid = bar["low"] <= stop or bar["close"] < bottom
                retest = bar["low"] <= top and bar["close"] >= bottom
            else:
                invalid = bar["high"] >= stop or bar["close"] > top
                retest = bar["high"] >= bottom and bar["close"] <= top
            if invalid:
                pending = None
            elif retest and (allow_last or i < n - 1):
                events.append({
                    "strategy": "bos_fvg_retest_m15", "side": side,
                    "signal_bar": i, "entry_bar": i + 1, "stop": stop,
                    "tp_r": float(tp_r), "fvg_top": top, "fvg_bottom": bottom,
                    "swing_level": pending["swing_level"],
                    "level": pending["swing_level"],
                })
                pending = None
                continue
            elif expired:
                pending = None
        if a <= 0 or i < 2 or (i >= n - 1 and not allow_last):
            continue
        prev_close = bars[i - 1]["close"]
        if (last_high is not None and bar["close"] > last_high + float(min_break_atr) * a
                and prev_close <= last_high and bar["low"] > bars[i - 2]["high"]):
            fvg_bottom, fvg_top = bars[i - 2]["high"], bar["low"]
            if fvg_top > fvg_bottom:
                swing_low = last_low if last_low is not None else min(
                    x["low"] for x in bars[max(0, i - swing_k):i + 1])
                stop = min(swing_low, fvg_bottom) - float(stop_buffer_atr) * a
                pending = {
                    "side": 1, "fvg_top": fvg_top, "fvg_bottom": fvg_bottom,
                    "stop": stop, "swing_level": last_high,
                    "created_bar": i, "expires_bar": i + int(retest_window),
                }
        elif (last_low is not None and bar["close"] < last_low - float(min_break_atr) * a
                and prev_close >= last_low and bar["high"] < bars[i - 2]["low"]):
            fvg_top, fvg_bottom = bars[i - 2]["low"], bar["high"]
            if fvg_top > fvg_bottom:
                swing_high = last_high if last_high is not None else max(
                    x["high"] for x in bars[max(0, i - swing_k):i + 1])
                stop = max(swing_high, fvg_top) + float(stop_buffer_atr) * a
                pending = {
                    "side": -1, "fvg_top": fvg_top, "fvg_bottom": fvg_bottom,
                    "stop": stop, "swing_level": last_low,
                    "created_bar": i, "expires_bar": i + int(retest_window),
                }
    return events


def ema_pullback_m15(rows, *, fast: int = 50, slow: int = 200,
                     atr_period: int = 14, touch_atr: float = 0.25,
                     stop_buffer_atr: float = 0.1, tp_r: float = DEFAULT_TP_R,
                     cooldown_bars: int = 8,
                     allow_last: bool = False) -> list[dict]:
    """Trend-continuation pullback to the fast EMA with a rejection close.

    Uptrend: fast EMA above slow EMA, bar wicks to within `touch_atr * ATR`
    of the fast EMA and closes above it on a bullish candle. Bearish mirror.
    Entry is the next bar's open; stop is beyond the rejection wick.

    allow_last=True разрешает сигнал на последнем закрытом баре (entry_bar = n,
    следующий бар ещё не известен — вход считает forward/replay по next open).
    """
    bars = _clean_rows(rows)
    fast, slow = int(fast), int(slow)
    if fast < 1 or slow <= fast:
        raise ValueError("fast/slow EMA periods invalid (need 0 < fast < slow)")
    if float(tp_r) <= 0:
        raise ValueError("tp_r must be > 0")
    closes = [b["close"] for b in bars]
    ema_fast = _ema(closes, fast)
    ema_slow = _ema(closes, slow)
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    last_signal = -10 ** 9
    start = max(slow, int(atr_period)) + 1
    end = len(bars) if allow_last else len(bars) - 1
    for i in range(start, end):
        f, s, a = ema_fast[i], ema_slow[i], atr[i]
        if f is None or s is None or not a or a <= 0:
            continue
        if i - last_signal <= int(cooldown_bars):
            continue
        bar = bars[i]
        if (f > s and bar["low"] <= f + float(touch_atr) * a
                and bar["close"] > f and bar["close"] > bar["open"]):
            side = 1
            stop = bar["low"] - float(stop_buffer_atr) * a
        elif (f < s and bar["high"] >= f - float(touch_atr) * a
                and bar["close"] < f and bar["close"] < bar["open"]):
            side = -1
            stop = bar["high"] + float(stop_buffer_atr) * a
        else:
            continue
        events.append({
            "strategy": "ema_pullback_m15", "side": side,
            "signal_bar": i, "entry_bar": i + 1, "stop": stop,
            "tp_r": float(tp_r), "level": f, "ema_fast": f, "ema_slow": s,
        })
        last_signal = i
    return events


def session_extreme_raid(rows, *, asia_start_utc: str = "00:00",
                         asia_end_utc: str = "07:00",
                         london_start_utc: str = "07:00",
                         london_end_utc: str = "10:00",
                         stop_buffer_atr: float = 0.1,
                         tp_r: float = 1.5, atr_period: int = 14,
                         min_asia_bars: int = 8,
                         window_bars: int = 20,
                         allow_last: bool = False) -> list[dict]:
    """Raid of the Asian session extreme during the London open window.

    The Asian range is the high/low of bars with time-of-day inside
    [asia_start_utc, asia_end_utc) on the same UTC day. Inside the London
    window [london_start_utc, london_end_utc) a closed bar that trades through
    the range extreme and closes back inside the range signals a reversal:
    raid of the high -> short, raid of the low -> long. Entry is the next bar's
    open; stop sits beyond the raid bar's extreme with an ATR buffer.

    allow_last: параметр единого интерфейса; последний закрытый бар уже
    допустим для сигнала (без look-ahead, вход считает forward/replay).
    """
    bars = _clean_rows(rows)
    asia_start = _parse_hhmm(asia_start_utc)
    asia_end = _parse_hhmm(asia_end_utc)
    lon_start = _parse_hhmm(london_start_utc)
    lon_end = _parse_hhmm(london_end_utc)
    if not (asia_start < asia_end <= lon_start < lon_end):
        raise ValueError("require asia_start < asia_end <= london_start < london_end")
    if float(tp_r) <= 0:
        raise ValueError("tp_r must be > 0")
    min_asia_bars = int(min_asia_bars)
    if min_asia_bars < 1:
        raise ValueError("min_asia_bars must be >= 1")
    atr = _atr(bars, int(atr_period))
    ranges: dict[int, list] = {}
    for bar in bars:
        t = int(round(bar["time"]))
        day, tod = divmod(t, 86400)
        if asia_start <= tod < asia_end:
            slot = ranges.setdefault(day, [bar["high"], bar["low"], 0])
            slot[0] = max(slot[0], bar["high"])
            slot[1] = min(slot[1], bar["low"])
            slot[2] += 1
    events: list[dict] = []
    signaled_days: set[int] = set()
    for i in range(len(bars)):
        bar = bars[i]
        a = atr[i]
        if not a or a <= 0:
            continue
        day, tod = divmod(int(round(bar["time"])), 86400)
        if not (lon_start <= tod < lon_end) or day in signaled_days:
            continue
        slot = ranges.get(day)
        if not slot or slot[2] < min_asia_bars:
            continue
        hi, lo = slot[0], slot[1]
        if hi <= lo:
            continue
        low_raid = bar["low"] < lo and lo < bar["close"] <= hi
        high_raid = bar["high"] > hi and lo <= bar["close"] < hi
        if low_raid == high_raid:
            continue
        if low_raid:
            side = 1
            stop = bar["low"] - float(stop_buffer_atr) * a
            level, extreme = lo, bar["low"]
        else:
            side = -1
            stop = bar["high"] + float(stop_buffer_atr) * a
            level, extreme = hi, bar["high"]
        events.append({
            "strategy": "session_extreme_raid", "side": side,
            "signal_bar": i, "entry_bar": i + 1, "stop": stop,
            "tp_r": float(tp_r), "level": level,
            "session_high": hi, "session_low": lo,
            "raid_extreme": extreme, "window_bars": int(window_bars),
        })
        signaled_days.add(day)
    return events


def equal_highs_lows_sweep(rows, *, swing_k: int = 2, eq_tol_atr: float = 0.1,
                           stop_buffer_atr: float = 0.1, tp_r: float = 1.5,
                           atr_period: int = 14, max_level_age: int = 48,
                           cooldown_bars: int = 8,
                           window_bars: int = 24,
                           allow_last: bool = False) -> list[dict]:
    """Sweep of equal highs/lows built from confirmed swing pivots.

    Strict k-bar pivots are only usable once confirmed at pivot+k (no
    look-ahead). Two confirmed highs (or lows) within eq_tol_atr * ATR form an
    equal level; a closed bar that trades through the level and closes back
    inside signals a reversal. Entry is the next bar's open; stop sits beyond
    the sweep bar's extreme with an ATR buffer.

    allow_last: параметр единого интерфейса; последний закрытый бар уже
    допустим для сигнала (без look-ahead, вход считает forward/replay).
    """
    bars = _clean_rows(rows)
    swing_k = int(swing_k)
    if swing_k < 1:
        raise ValueError("swing_k must be >= 1")
    if float(tp_r) <= 0 or float(eq_tol_atr) < 0:
        raise ValueError("tp_r must be > 0 and eq_tol_atr >= 0")
    if int(max_level_age) < 2:
        raise ValueError("max_level_age must be >= 2")
    atr = _atr(bars, int(atr_period))
    pivots = _pivots_by_confirm(bars, swing_k)
    highs: list[tuple[int, float]] = []
    lows: list[tuple[int, float]] = []
    events: list[dict] = []
    last_signal = -10 ** 9
    max_age = int(max_level_age)
    for i in range(len(bars)):
        for kind, price in pivots.get(i, []):
            if kind == "high":
                highs.append((i - swing_k, price))
            else:
                lows.append((i - swing_k, price))
        cutoff = i - max_age
        if highs:
            highs = [(p, px) for p, px in highs if p >= cutoff]
        if lows:
            lows = [(p, px) for p, px in lows if p >= cutoff]
        a = atr[i]
        if not a or a <= 0 or i - last_signal <= int(cooldown_bars):
            continue
        tol = float(eq_tol_atr) * a
        eq_high = None
        for idx in range(len(highs) - 1, 0, -1):
            _, h2 = highs[idx]
            for _, h1 in highs[:idx]:
                if abs(h1 - h2) <= tol:
                    eq_high = max(h1, h2)
                    break
            if eq_high is not None:
                break
        eq_low = None
        for idx in range(len(lows) - 1, 0, -1):
            _, l2 = lows[idx]
            for _, l1 in lows[:idx]:
                if abs(l1 - l2) <= tol:
                    eq_low = min(l1, l2)
                    break
            if eq_low is not None:
                break
        bar = bars[i]
        low_sweep = (eq_low is not None and bar["low"] < eq_low
                     and bar["close"] > eq_low)
        high_sweep = (eq_high is not None and bar["high"] > eq_high
                      and bar["close"] < eq_high)
        if low_sweep == high_sweep:
            continue
        if low_sweep:
            side = 1
            level = eq_low
            stop = bar["low"] - float(stop_buffer_atr) * a
        else:
            side = -1
            level = eq_high
            stop = bar["high"] + float(stop_buffer_atr) * a
        events.append({
            "strategy": "equal_highs_lows_sweep", "side": side,
            "signal_bar": i, "entry_bar": i + 1, "stop": stop,
            "tp_r": float(tp_r), "level": level, "equal_level": level,
            "swing_level": level, "window_bars": int(window_bars),
        })
        last_signal = i
    return events


def vwap_reclaim(rows, *, anchor_utc: str = "07:00",
                 stop_buffer_atr: float = 0.1, tp_r: float = 1.5,
                 atr_period: int = 14, min_volume_ratio: float = 0.8,
                 min_session_bars: int = 4, cooldown_bars: int = 4,
                 window_bars: int = 24,
                 allow_last: bool = False) -> list[dict]:
    """Session VWAP puncture and close reclaim on volume-bearing symbols.

    VWAP resets daily at anchor_utc and accumulates typical price x volume
    through the current closed bar. A bar that trades below VWAP and closes
    back above it is a long; the mirror is a short. Feeds without reliable
    volume (e.g. FX quotes with zero volume) return no events.

    allow_last: параметр единого интерфейса; последний закрытый бар уже
    допустим для сигнала (без look-ahead, вход считает forward/replay).
    """
    bars = _clean_rows(rows)
    if len(bars) < 30:
        return []
    nonzero = sum(1 for b in bars if b["volume"] > 0)
    if nonzero == 0 or nonzero < len(bars) * float(min_volume_ratio):
        return []
    if float(tp_r) <= 0:
        raise ValueError("tp_r must be > 0")
    anchor = _parse_hhmm(anchor_utc)
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    session_start = None
    cum_pv = cum_v = 0.0
    session_bars = 0
    last_signal = -10 ** 9
    for i, bar in enumerate(bars):
        t = int(round(bar["time"]))
        day, tod = divmod(t, 86400)
        start = (day * 86400 + anchor if tod >= anchor
                 else (day - 1) * 86400 + anchor)
        if session_start != start:
            session_start = start
            cum_pv = cum_v = 0.0
            session_bars = 0
        vol = float(bar["volume"])
        typical = (bar["high"] + bar["low"] + bar["close"]) / 3.0
        cum_pv += typical * vol
        cum_v += vol
        session_bars += 1
        if session_bars < int(min_session_bars):
            continue
        a = atr[i]
        if cum_v <= 0 or not a or a <= 0:
            continue
        if i - last_signal <= int(cooldown_bars):
            continue
        vwap = cum_pv / cum_v
        long_sig = bar["low"] < vwap and bar["close"] > vwap
        short_sig = bar["high"] > vwap and bar["close"] < vwap
        if long_sig == short_sig:
            continue
        if long_sig:
            side = 1
            stop = bar["low"] - float(stop_buffer_atr) * a
        else:
            side = -1
            stop = bar["high"] + float(stop_buffer_atr) * a
        events.append({
            "strategy": "vwap_reclaim", "side": side,
            "signal_bar": i, "entry_bar": i + 1, "stop": stop,
            "tp_r": float(tp_r), "level": vwap, "vwap": vwap,
            "session_start": session_start, "window_bars": int(window_bars),
        })
        last_signal = i
    return events


def evaluate_events(rows, events, *, cost_r: float = 0.0,
                    max_hold_bars: int = 32) -> list[dict]:
    """Deterministic next-open evaluation with stop-before-target on ties."""
    bars = _clean_rows(rows)
    if int(max_hold_bars) < 1:
        raise ValueError("max_hold_bars must be >= 1")
    try:
        cost = abs(float(cost_r))
    except (TypeError, ValueError) as exc:
        raise ValueError("cost_r must be a finite number") from exc
    if not math.isfinite(cost):
        raise ValueError("cost_r must be a finite number")
    trades: list[dict] = []
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        side = ev.get("side")
        if side not in (1, -1):
            continue
        try:
            entry_bar = int(ev["entry_bar"])
            stop = float(ev["stop"])
            tp_r = float(ev.get("tp_r", DEFAULT_TP_R))
        except (KeyError, TypeError, ValueError):
            continue
        if not (math.isfinite(stop) and math.isfinite(tp_r)) or tp_r <= 0:
            continue
        if entry_bar < 0 or entry_bar >= len(bars):
            continue
        entry = bars[entry_bar]["open"]
        risk = (entry - stop) * side
        if not math.isfinite(risk) or risk <= 0:
            continue
        target = entry + side * tp_r * risk
        hold = int(max_hold_bars)
        if ev.get("window_bars") is not None:
            try:
                ev_hold = int(ev["window_bars"])
            except (TypeError, ValueError):
                ev_hold = hold
            if ev_hold >= 1:
                hold = ev_hold
        end = min(len(bars), entry_bar + hold)
        exit_price = None
        exit_bar = None
        reason = None
        mfe = 0.0
        mae = 0.0
        for k in range(entry_bar, end):
            bar = bars[k]
            fav = (bar["high"] - entry) * side / risk if side == 1 else (entry - bar["low"]) / risk
            adv = (entry - bar["low"]) / risk if side == 1 else (bar["high"] - entry) / risk
            mfe = max(mfe, fav)
            mae = max(mae, adv)
            stop_hit = bar["low"] <= stop if side == 1 else bar["high"] >= stop
            target_hit = bar["high"] >= target if side == 1 else bar["low"] <= target
            if stop_hit:
                exit_price, exit_bar, reason = stop, k, "stop"
                break
            if target_hit:
                exit_price, exit_bar, reason = target, k, "target"
                break
        if exit_price is None:
            exit_bar = end - 1
            exit_price = bars[exit_bar]["close"]
            reason = "time"
        gross = (exit_price - entry) * side / risk
        trade = {
            "strategy": ev.get("strategy") or "unknown", "side": side,
            "signal_bar": ev.get("signal_bar"), "entry_bar": entry_bar,
            "entry_time": bars[entry_bar]["time"], "entry": entry,
            "stop": stop, "target": target, "tp_r": tp_r, "risk": risk,
            "exit_bar": exit_bar, "exit_time": bars[exit_bar]["time"],
            "exit": exit_price, "exit_reason": reason,
            "bars_held": exit_bar - entry_bar + 1,
            "gross_r": round(gross, 4), "net_r": round(gross - cost, 4),
            "mfe_r": round(mfe, 4), "mae_r": round(mae, 4),
            "cost_r": round(cost, 4),
        }
        for key in ("level", "range_high", "range_low", "fvg_top", "fvg_bottom",
                    "swept_level", "swing_level", "session_high", "session_low",
                    "raid_extreme", "equal_level", "vwap"):
            if key in ev:
                trade[key] = ev[key]
        trades.append(trade)
    return trades


def summarize(trades: list[dict]) -> dict:
    """Descriptive statistics only; small samples are not statistical proof."""
    n = len(trades)
    if not n:
        return {
            "n": 0, "wins": 0, "losses": 0, "win_rate_pct": None,
            "avg_gross_r": None, "avg_net_r": None, "expectancy_r": None,
            "total_gross_r": 0.0, "total_net_r": 0.0,
            "profit_factor": None, "max_drawdown_r": 0.0, "by_exit": {},
            "note": "No trades; descriptive statistics unavailable.",
        }
    gross = [float(t.get("gross_r") or 0.0) for t in trades]
    net = [float(t.get("net_r") or 0.0) for t in trades]
    wins = sum(1 for x in net if x > 0)
    losses = sum(1 for x in net if x <= 0)
    pos = sum(x for x in net if x > 0)
    neg = -sum(x for x in net if x < 0)
    cumulative = peak = dd = 0.0
    for x in net:
        cumulative += x
        peak = max(peak, cumulative)
        dd = max(dd, peak - cumulative)
    by_exit: dict[str, int] = {}
    for t in trades:
        reason = str(t.get("exit_reason") or "unknown")
        by_exit[reason] = by_exit.get(reason, 0) + 1
    avg_net = sum(net) / n
    return {
        "n": n, "wins": wins, "losses": losses,
        "win_rate_pct": round(100.0 * wins / n, 2),
        "avg_gross_r": round(sum(gross) / n, 4),
        "avg_net_r": round(avg_net, 4), "expectancy_r": round(avg_net, 4),
        "total_gross_r": round(sum(gross), 4), "total_net_r": round(sum(net), 4),
        "profit_factor": round(pos / neg, 3) if neg > 0 else None,
        "max_drawdown_r": round(dd, 4), "by_exit": dict(sorted(by_exit.items())),
        "note": "Descriptive only; sample may be small and costs may be assumption.",
    }


STRATEGIES: dict[str, dict] = {
    "orb_m15": {
        "fn": orb_m15,
        "title": "Opening Range Breakout (M15 session open)",
        "defaults": {"session_start_utc": "07:00", "range_bars": 1,
                     "session_hours": 4.0, "tp_r": DEFAULT_TP_R,
                     "buffer_atr": 0.0, "atr_period": 14,
                     "one_trade_per_session": True},
        "source": "Zarattini & Aziz ORB family; session-open breakout practice",
    },
    "liquidity_sweep_m15": {
        "fn": liquidity_sweep_m15,
        "title": "Liquidity sweep + reclaim (ICT/SMC)",
        "defaults": {"lookback": 20, "min_sweep_atr": 0.1,
                     "stop_buffer_atr": 0.1, "tp_r": DEFAULT_TP_R,
                     "atr_period": 14, "cooldown_bars": 0},
        "source": "BuildAlpha testable ICT/SMC sweep rules; Backtrex hypothesis",
    },
    "bos_fvg_retest_m15": {
        "fn": bos_fvg_retest_m15,
        "title": "Break of structure + FVG retest (ICT/SMC)",
        "defaults": {"swing_k": 2, "min_break_atr": 0.1,
                     "stop_buffer_atr": 0.1, "tp_r": DEFAULT_TP_R,
                     "atr_period": 14, "retest_window": 12},
        "source": "BuildAlpha testable BOS/FVG rules; ICT/SMC structure model",
    },
    "ema_pullback_m15": {
        "fn": ema_pullback_m15,
        "title": "EMA trend pullback continuation (M15)",
        "defaults": {"fast": 50, "slow": 200, "atr_period": 14,
                     "touch_atr": 0.25, "stop_buffer_atr": 0.1,
                     "tp_r": DEFAULT_TP_R, "cooldown_bars": 8},
        "source": "Trend-following pullback family (EMA fast/slow + ATR stop)",
    },
    "session_extreme_raid": {
        "fn": session_extreme_raid,
        "title": "Asian range extreme raid at London open (M15)",
        "defaults": {"asia_start_utc": "00:00", "asia_end_utc": "07:00",
                     "london_start_utc": "07:00", "london_end_utc": "10:00",
                     "stop_buffer_atr": 0.1, "tp_r": 1.5, "atr_period": 14,
                     "min_asia_bars": 8, "window_bars": 20},
        "source": "Session liquidity-raid model (Asian range sweep at London open)",
    },
    "equal_highs_lows_sweep": {
        "fn": equal_highs_lows_sweep,
        "title": "Equal highs/lows sweep from confirmed swings (M15)",
        "defaults": {"swing_k": 2, "eq_tol_atr": 0.1, "stop_buffer_atr": 0.1,
                     "tp_r": 1.5, "atr_period": 14, "max_level_age": 48,
                     "cooldown_bars": 8, "window_bars": 24},
        "source": "Liquidity pool sweep (equal highs/lows, confirmed pivots)",
    },
    "vwap_reclaim": {
        "fn": vwap_reclaim,
        "title": "Session VWAP puncture and close reclaim (M15)",
        "defaults": {"anchor_utc": "07:00", "stop_buffer_atr": 0.1,
                     "tp_r": 1.5, "atr_period": 14, "min_volume_ratio": 0.8,
                     "min_session_bars": 4, "cooldown_bars": 4,
                     "window_bars": 24},
        "source": "VWAP mean-reversion practice (session VWAP reclaim)",
    },
}


def intraday_projection(rows, *, atr_period: int = 14, fast: int = 50,
                        slow: int = 200, lookback: int = 20,
                        horizon_bars: int = 16) -> dict:
    """Descriptive M15 impulse and ATR-scaled range (not a forecast).

    `impulse_atr` measures the recent close-to-close move in ATR units;
    `expected_range` scales current ATR by sqrt(horizon_bars) as a simple
    volatility envelope. It is not a probability, target or order.
    """
    bars = _clean_rows(rows)
    fast, slow = int(fast), int(slow)
    lookback = int(lookback)
    horizon_bars = int(horizon_bars)
    if fast < 1 or slow <= fast or int(atr_period) < 1:
        raise ValueError("invalid indicator periods")
    if lookback < 1 or horizon_bars < 1:
        raise ValueError("lookback and horizon_bars must be positive")
    need = max(slow, int(atr_period), lookback + 1)
    if len(bars) < need:
        return {
            "status": "insufficient_data", "read_only": True,
            "production_change_allowed": False,
            "required_bars": need, "bars": len(bars),
            "reason": "not enough M15 bars for EMA/ATR/lookback",
            "note": NOTE,
        }
    closes = [b["close"] for b in bars]
    ema_fast, ema_slow = _ema(closes, fast), _ema(closes, slow)
    atr = _atr(bars, int(atr_period))
    a = atr[-1]
    f, s = ema_fast[-1], ema_slow[-1]
    if not a or a <= 0 or f is None or s is None:
        return {
            "status": "insufficient_data", "read_only": True,
            "production_change_allowed": False, "required_bars": need,
            "bars": len(bars), "reason": "ATR or EMA unavailable",
            "note": NOTE,
        }
    last = bars[-1]
    close = last["close"]
    ref = closes[-1 - lookback]
    impulse = close - ref
    impulse_pct = (impulse / ref * 100.0) if ref else None
    move = a * math.sqrt(horizon_bars)
    direction = "up" if f > s else "down" if f < s else "flat"
    recent = bars[-lookback:]
    return {
        "status": "ok", "read_only": True, "production_change_allowed": False,
        "as_of": last["time"], "close": close, "atr": round(a, 8),
        "trend": direction, "ema_fast": round(f, 8), "ema_slow": round(s, 8),
        "lookback_bars": lookback, "impulse": round(impulse, 8),
        "impulse_atr": round(impulse / a, 4),
        "impulse_pct": round(impulse_pct, 4) if impulse_pct is not None else None,
        "expected_range": {
            "horizon_bars": horizon_bars, "move_atr": round(math.sqrt(horizon_bars), 4),
            "move": round(move, 8), "high": round(close + move, 8),
            "low": round(close - move, 8),
        },
        "recent_range": {
            "high": max(b["high"] for b in recent),
            "low": min(b["low"] for b in recent),
        },
        "note": ("Descriptive only: past impulse and ATR-scaled volatility envelope, "
                 "not a price forecast, probability or order. Costs measured=False."),
    }


def backtest(rows, strategy: str, params: dict | None = None, *,
             cost_r: float = 0.0, max_hold_bars: int = 32,
             registry: dict | None = None) -> dict:
    """Run one M15 detector plus deterministic next-open evaluation."""
    reg = registry if registry is not None else STRATEGIES
    if strategy not in reg:
        raise ValueError(f"unknown strategy: {strategy}")
    spec = reg[strategy]
    merged = {**spec["defaults"], **(params or {})}
    bars = _clean_rows(rows)
    events = spec["fn"](bars, **merged)
    trades = evaluate_events(bars, events, cost_r=cost_r, max_hold_bars=max_hold_bars)
    return {
        "strategy": strategy, "title": spec["title"], "source": spec["source"],
        "params": merged, "read_only": True, "production_change_allowed": False,
        "costs": {"cost_r": cost_r, "measured": False, "source": "assumption"},
        "events": events, "trades": trades, "summary": summarize(trades),
        "note": NOTE,
    }


SWEEP_GRIDS: dict[str, dict[str, list]] = {
    "orb_m15": {"session_start_utc": ["07:00", "12:00"],
                "range_bars": [1, 2], "tp_r": [1.5, 2.0, 3.0],
                "buffer_atr": [0.0, 0.1]},
    "liquidity_sweep_m15": {"lookback": [10, 20], "min_sweep_atr": [0.1, 0.25],
                             "stop_buffer_atr": [0.1, 0.2],
                             "tp_r": [1.5, 2.0, 3.0]},
    "bos_fvg_retest_m15": {"swing_k": [2, 3], "min_break_atr": [0.1, 0.25],
                            "tp_r": [1.5, 2.0, 3.0], "retest_window": [8, 12]},
    "ema_pullback_m15": {"fast": [20, 50], "slow": [100, 200],
                          "touch_atr": [0.15, 0.25],
                          "tp_r": [1.5, 2.0, 3.0]},
}


def sweep(rows, strategy: str, grid: dict | None = None, *,
          train_frac: float = 0.7, cost_r: float = 0.0,
          max_hold_bars: int = 32, min_trades: int = 20,
          metric: str = "avg_net_r", registry: dict | None = None) -> dict:
    """Select parameters on the train slice and describe them on OOS test.

    This is a research optimisation helper, not independent validation: the
    test slice is after the split, HOLDOUT is never touched, multiple testing
    is not corrected and costs remain assumptions. Trades are simulated from
    closed bars with next-open entry and stop-before-target.
    """
    reg = registry if registry is not None else STRATEGIES
    if strategy not in reg:
        raise ValueError(f"unknown strategy: {strategy}")
    if not 0.1 <= float(train_frac) <= 0.9:
        raise ValueError("train_frac must be between 0.1 and 0.9")
    if metric not in ("avg_net_r", "total_net_r", "profit_factor"):
        raise ValueError("metric must be avg_net_r, total_net_r or profit_factor")
    bars = _clean_rows(rows)
    if len(bars) < 20:
        raise ValueError("not enough bars for a train/OOS sweep")
    split = int(len(bars) * float(train_frac))
    if split < 10 or len(bars) - split < 10:
        raise ValueError("train/test slices are too small")
    spec = reg[strategy]
    use_grid = grid if grid is not None else SWEEP_GRIDS.get(strategy, {})
    if not use_grid:
        use_grid = {}
    keys = sorted(use_grid)
    combos = list(itertools.product(*(use_grid[k] for k in keys))) if keys else [()]
    candidates = []
    for combo in combos:
        params = {**spec["defaults"], **dict(zip(keys, combo))}
        try:
            train_events = spec["fn"](bars[:split], **params)
            train_trades = evaluate_events(bars[:split], train_events,
                                           cost_r=cost_r, max_hold_bars=max_hold_bars)
        except ValueError:
            continue
        summary = summarize(train_trades)
        candidates.append({
            "params": {k: params[k] for k in keys} if keys else {},
            "train": summary,
        })
    eligible = [c for c in candidates if c["train"]["n"] >= int(min_trades)]
    if not eligible:
        return {
            "strategy": strategy, "read_only": True,
            "production_change_allowed": False,
            "train_frac": float(train_frac), "split_bar": split,
            "train_bars": split, "test_bars": len(bars) - split,
            "cost_r": cost_r, "costs": {"measured": False, "source": "assumption"},
            "grid": use_grid, "metric": metric, "min_trades": int(min_trades),
            "candidates": candidates, "selected": None,
            "reason": f"no parameter set reached min_trades={int(min_trades)}",
            "note": ("In-sample selection on train only; test is descriptive "
                     "OOS; HOLDOUT untouched; costs assumption; no profitability claim."),
        }
    def score(item):
        value = item["train"].get(metric)
        return value if isinstance(value, (int, float)) else float("-inf")
    eligible.sort(key=score, reverse=True)
    selected = eligible[0]
    full_params = {**spec["defaults"], **selected["params"]}
    all_events = spec["fn"](bars, **full_params)
    test_events = [e for e in all_events
                   if isinstance(e, dict) and int(e.get("signal_bar", -1)) >= split
                   and int(e.get("entry_bar", -1)) >= split]
    test_trades = evaluate_events(bars, test_events, cost_r=cost_r,
                                  max_hold_bars=max_hold_bars)
    train_events = spec["fn"](bars[:split], **full_params)
    train_trades = evaluate_events(bars[:split], train_events,
                                   cost_r=cost_r, max_hold_bars=max_hold_bars)
    return {
        "strategy": strategy, "read_only": True,
        "production_change_allowed": False,
        "train_frac": float(train_frac), "split_bar": split,
        "train_bars": split, "test_bars": len(bars) - split,
        "cost_r": cost_r, "costs": {"measured": False, "source": "assumption"},
        "grid": use_grid, "metric": metric, "min_trades": int(min_trades),
        "candidates": candidates,
        "selected": {
            "params": selected["params"], "train": selected["train"],
            "test": summarize(test_trades),
            "train_trades": train_trades, "test_trades": test_trades,
        },
        "note": ("In-sample selection on train only; test is descriptive OOS; "
                 "HOLDOUT untouched; costs assumption; multiple testing not "
                 "corrected; not independent validation or a profitability claim."),
    }


def walk_forward(rows, strategy: str, grid: dict | None = None, *,
                 folds: int = 3, initial_train_frac: float = 0.4,
                 cost_r: float = 0.0, max_hold_bars: int = 32,
                 min_trades: int = 20, metric: str = "avg_net_r",
                 registry: dict | None = None) -> dict:
    """Anchored walk-forward: select params on past bars, test the next fold.

    Fold 0 trains on the first `initial_train_frac` of bars and tests the next
    block; each later fold expands the train window through all earlier bars.
    Parameters are selected only on the train prefix; test events must signal
    and enter inside the fold. This is still descriptive research (costs are
    assumptions, multiple testing is not corrected, HOLDOUT is untouched).
    """
    reg = registry if registry is not None else STRATEGIES
    if strategy not in reg:
        raise ValueError(f"unknown strategy: {strategy}")
    try:
        folds = int(folds)
    except (TypeError, ValueError) as exc:
        raise ValueError("folds must be an integer between 2 and 10") from exc
    if folds < 2 or folds > 10:
        raise ValueError("folds must be an integer between 2 and 10")
    if not 0.1 <= float(initial_train_frac) <= 0.8:
        raise ValueError("initial_train_frac must be between 0.1 and 0.8")
    if metric not in ("avg_net_r", "total_net_r", "profit_factor"):
        raise ValueError("metric must be avg_net_r, total_net_r or profit_factor")
    bars = _clean_rows(rows)
    n = len(bars)
    initial = int(n * float(initial_train_frac))
    remaining = n - initial
    if initial < 10 or remaining < folds * 10:
        raise ValueError("not enough bars for walk-forward folds")
    spec = reg[strategy]
    use_grid = grid if grid is not None else SWEEP_GRIDS.get(strategy, {})
    if not use_grid:
        use_grid = {}
    keys = sorted(use_grid)
    combos = list(itertools.product(*(use_grid[k] for k in keys))) if keys else [()]

    def score(item):
        value = item["train"].get(metric)
        return value if isinstance(value, (int, float)) else float("-inf")

    fold_results = []
    all_test_trades = []
    for fold in range(folds):
        train_end = initial + int(remaining * fold / folds)
        test_end = initial + int(remaining * (fold + 1) / folds)
        train_bars = bars[:train_end]
        candidates = []
        for combo in combos:
            params = {**spec["defaults"], **dict(zip(keys, combo))}
            try:
                train_events = spec["fn"](train_bars, **params)
                train_trades = evaluate_events(train_bars, train_events,
                                               cost_r=cost_r,
                                               max_hold_bars=max_hold_bars)
            except ValueError:
                continue
            candidates.append({
                "params": {k: params[k] for k in keys} if keys else {},
                "train": summarize(train_trades),
            })
        eligible = [c for c in candidates if c["train"]["n"] >= int(min_trades)]
        selected = None
        test_trades = []
        if eligible:
            eligible.sort(key=score, reverse=True)
            selected = eligible[0]
            full_params = {**spec["defaults"], **selected["params"]}
            all_events = spec["fn"](bars, **full_params)
            test_events = [
                e for e in all_events
                if isinstance(e, dict)
                and int(e.get("signal_bar", -1)) >= train_end
                and train_end <= int(e.get("entry_bar", -1)) < test_end
            ]
            test_trades = evaluate_events(bars, test_events, cost_r=cost_r,
                                          max_hold_bars=max_hold_bars)
            all_test_trades.extend(test_trades)
        fold_results.append({
            "fold": fold,
            "train_end_bar": train_end,
            "test_start_bar": train_end,
            "test_end_bar": test_end,
            "train_bars": train_end,
            "test_bars": test_end - train_end,
            "selected": ({
                "params": selected["params"],
                "train": selected["train"],
                "test": summarize(test_trades),
            } if selected else None),
            "reason": (None if selected else
                       f"no parameter set reached min_trades={int(min_trades)}"),
            "test_trades": test_trades,
        })
    positive_folds = sum(
        1 for f in fold_results
        if f["selected"] and (f["selected"]["test"]["n"] or 0) > 0
        and (f["selected"]["test"]["avg_net_r"] or 0) > 0
    )
    return {
        "strategy": strategy, "read_only": True,
        "production_change_allowed": False,
        "folds": folds, "initial_train_frac": float(initial_train_frac),
        "initial_train_bars": initial, "bars": n,
        "cost_r": cost_r, "costs": {"measured": False, "source": "assumption"},
        "grid": use_grid, "metric": metric, "min_trades": int(min_trades),
        "fold_results": fold_results,
        "summary": summarize(all_test_trades),
        "positive_folds": positive_folds,
        "selected_folds": sum(1 for f in fold_results if f["selected"]),
        "note": ("Anchored walk-forward research: parameters selected on the "
                 "expanding train prefix only, test events signal and enter in "
                 "the next fold; HOLDOUT untouched; costs assumption; multiple "
                 "testing not corrected; descriptive, not profitability proof."),
    }


def backtest_all(rows, *, cost_r: float = 0.0, max_hold_bars: int = 32,
                 registry: dict | None = None) -> dict:
    """Run every registered M15 strategy on the same bars."""
    reg = registry if registry is not None else STRATEGIES
    return {name: backtest(rows, name, cost_r=cost_r, max_hold_bars=max_hold_bars,
                           registry=reg)
            for name in reg}


def load_bars(path: Path | str) -> list[dict]:
    """Load M15 bars from JSON (list or {bars/candles}) or CSV."""
    target = Path(path)
    text = target.read_text(encoding="utf-8")
    if target.suffix.lower() == ".json":
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("bars") or data.get("candles") or []
        if not isinstance(data, list):
            raise ValueError("JSON must contain a list of bars or {bars/candles}")
        return _clean_rows(data)
    reader = csv.DictReader(text.splitlines())
    return _clean_rows(list(reader))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M15 entry-point research bench")
    parser.add_argument("--list", action="store_true", help="list strategies")
    parser.add_argument("--projection", action="store_true",
                        help="print descriptive ATR impulse/range instead of strategies")
    parser.add_argument("--data", help="JSON/CSV file with time,open,high,low,close")
    parser.add_argument("--strategy", default="all")
    parser.add_argument("--vembit", action="store_true",
                        help="include the optional Vembit-style research layer")
    parser.add_argument("--cost-r", type=float, default=0.0,
                        help="assumed cost per trade in R (measured=False)")
    parser.add_argument("--max-hold-bars", type=int, default=32)
    parser.add_argument("--sweep", action="store_true",
                        help="train/OOS parameter sweep for --strategy")
    parser.add_argument("--walk-forward", action="store_true",
                        help="anchored walk-forward validation for --strategy")
    parser.add_argument("--folds", type=int, default=3)
    parser.add_argument("--initial-train-frac", type=float, default=0.4)
    parser.add_argument("--train-frac", type=float, default=0.7)
    parser.add_argument("--min-trades", type=int, default=20)
    parser.add_argument("--metric", default="avg_net_r",
                        choices=["avg_net_r", "total_net_r", "profit_factor"])
    parser.add_argument("--out-trades", help="write selected test trades to CSV")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    strategies = dict(STRATEGIES)
    grids = dict(SWEEP_GRIDS)
    if args.vembit:
        from liquidity_desk.research import vembit_layer
        strategies.update(vembit_layer.VEMBIT_STRATEGIES)
        grids.update(vembit_layer.VEMBIT_SWEEP_GRIDS)
    if args.strategy != "all" and args.strategy not in strategies:
        parser.error(f"unknown strategy: {args.strategy}")
    if args.list:
        print(json.dumps({k: {"title": v["title"], "defaults": v["defaults"],
                              "source": v["source"]} for k, v in strategies.items()},
                         ensure_ascii=False, indent=2))
        return 0
    if not args.data:
        parser.error("--data is required unless --list is used")
    rows = load_bars(args.data)
    if args.projection:
        proj = intraday_projection(rows)
        if args.json:
            print(json.dumps(proj, ensure_ascii=False, indent=2))
        else:
            if proj.get("status") == "ok":
                er = proj["expected_range"]
                print(f"projection: close={proj['close']} trend={proj['trend']} "
                      f"impulse={proj['impulse_atr']} ATR range=[{er['low']}..{er['high']}] "
                      f"({er['horizon_bars']} bars)")
            else:
                print(f"projection: {proj.get('status')} — {proj.get('reason')}")
            print(proj.get("note") or NOTE)
        return 0
    if args.sweep and args.walk_forward:
        parser.error("--sweep and --walk-forward are mutually exclusive")
    if args.walk_forward:
        if args.strategy == "all":
            out = {name: walk_forward(rows, name, grids.get(name, {}),
                                      folds=args.folds,
                                      initial_train_frac=args.initial_train_frac,
                                      cost_r=args.cost_r,
                                      max_hold_bars=args.max_hold_bars,
                                      min_trades=args.min_trades,
                                      metric=args.metric, registry=strategies)
                   for name in strategies}
        else:
            out = walk_forward(rows, args.strategy, grids.get(args.strategy, {}),
                               folds=args.folds,
                               initial_train_frac=args.initial_train_frac,
                               cost_r=args.cost_r,
                               max_hold_bars=args.max_hold_bars,
                               min_trades=args.min_trades, metric=args.metric,
                               registry=strategies)
        if args.out_trades:
            if args.strategy == "all":
                trades = []
                for res in out.values():
                    for fold in res.get("fold_results") or []:
                        trades.extend(fold.get("test_trades") or [])
            else:
                trades = []
                for fold in out.get("fold_results") or []:
                    trades.extend(fold.get("test_trades") or [])
            fields = ["strategy", "side", "entry_time", "entry", "stop", "target",
                      "exit_time", "exit", "exit_reason", "gross_r", "net_r",
                      "mfe_r", "mae_r", "bars_held"]
            with Path(args.out_trades).open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(trades)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            items = out.items() if args.strategy == "all" else [(args.strategy, out)]
            for name, res in items:
                s = res["summary"]
                print(f"{name}: walk-forward folds={res['folds']} "
                      f"selected={res['selected_folds']}/{res['folds']} "
                      f"positive_folds={res['positive_folds']}/{res['folds']} | "
                      f"OOS n={s['n']} avg={s['avg_net_r']} pf={s['profit_factor']}")
            print(NOTE if args.strategy == "all" else (out.get("note") or NOTE))
        return 0
    if args.sweep:
        if args.strategy == "all":
            out = {name: sweep(rows, name, grids.get(name, {}),
                               train_frac=args.train_frac, cost_r=args.cost_r,
                               max_hold_bars=args.max_hold_bars,
                               min_trades=args.min_trades, metric=args.metric,
                               registry=strategies)
                   for name in strategies}
        else:
            out = sweep(rows, args.strategy, grids.get(args.strategy, {}),
                        train_frac=args.train_frac, cost_r=args.cost_r,
                        max_hold_bars=args.max_hold_bars,
                        min_trades=args.min_trades, metric=args.metric,
                        registry=strategies)
        if args.out_trades:
            if args.strategy == "all":
                trades = []
                for res in out.values():
                    trades.extend((res.get("selected") or {}).get("test_trades") or [])
            else:
                trades = (out.get("selected") or {}).get("test_trades") or []
            fields = ["strategy", "side", "entry_time", "entry", "stop", "target",
                      "exit_time", "exit", "exit_reason", "gross_r", "net_r",
                      "mfe_r", "mae_r", "bars_held"]
            with Path(args.out_trades).open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(trades)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            items = out.items() if args.strategy == "all" else [(args.strategy, out)]
            for name, res in items:
                if not res.get("selected"):
                    print(f"{name}: sweep — {res.get('reason')}")
                    continue
                tr = res["selected"]["train"]
                te = res["selected"]["test"]
                print(f"{name}: params={res['selected']['params']} "
                      f"train n={tr['n']} avg={tr['avg_net_r']} | "
                      f"OOS n={te['n']} avg={te['avg_net_r']} pf={te['profit_factor']}")
            print(NOTE)
        return 0
    if args.strategy == "all":
        out = backtest_all(rows, cost_r=args.cost_r,
                           max_hold_bars=args.max_hold_bars, registry=strategies)
    else:
        out = backtest(rows, args.strategy, cost_r=args.cost_r,
                       max_hold_bars=args.max_hold_bars, registry=strategies)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        items = out.items() if args.strategy == "all" else [(args.strategy, out)]
        for name, res in items:
            s = res["summary"]
            print(f"{name}: trades={s['n']} win={s['win_rate_pct']}% "
                  f"avg_net_r={s['avg_net_r']} total_net_r={s['total_net_r']} "
                  f"pf={s['profit_factor']} dd_r={s['max_drawdown_r']}")
        print(NOTE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
