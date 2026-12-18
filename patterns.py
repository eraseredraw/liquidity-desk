"""Conservative chart-pattern detection on completed OHLC bars.

Patterns are facts about already closed bars, never promises about the future.
Every returned level is copied from a real bar high/low/close. Detection uses
only bars up to the pattern's own ``time_end``: appending a newer bar cannot
rewrite an older pattern.
"""

from __future__ import annotations

import math
import os
import threading
import time
from datetime import timezone

import numpy as np
import pandas as pd

_PATTERN_WINDOW = 40
_MAX_PATTERNS = 3
_MIN_BARS = 20


def _frame(bars):
    if bars is None or not isinstance(bars, pd.DataFrame) or len(bars) < _MIN_BARS:
        return None
    frame = bars.copy()
    if not isinstance(frame.index, pd.DatetimeIndex):
        return None
    if not {"open", "high", "low", "close"}.issubset(frame.columns):
        return None
    if frame.index.tz is None:
        frame.index = frame.index.tz_localize(timezone.utc)
    frame = frame.sort_index()
    for col in ("open", "high", "low", "close"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    if frame[["open", "high", "low", "close"]].isna().any().any():
        return None
    if not np.isfinite(frame[["open", "high", "low", "close"]].to_numpy(dtype=float)).all():
        return None
    if (frame["high"] < frame["low"]).any():
        return None
    return frame


def _atr(frame, period=14):
    prev = frame["close"].shift(1).fillna(frame["close"].iloc[0])
    tr = pd.concat([frame["high"] - frame["low"],
                    (frame["high"] - prev).abs(),
                    (frame["low"] - prev).abs()], axis=1).max(axis=1)
    return float(tr.iloc[-period:].mean())


def _pivots(window, k=1):
    """Strict local extrema; equal plateaus never count as pivots."""
    highs, lows = [], []
    h, l = window["high"].to_numpy(float), window["low"].to_numpy(float)
    for i in range(k, len(window) - k):
        if h[i] > max(h[i - k:i]) and h[i] > max(h[i + 1:i + k + 1]):
            highs.append((i, float(h[i])))
        if l[i] < min(l[i - k:i]) and l[i] < min(l[i + 1:i + k + 1]):
            lows.append((i, float(l[i])))
    return highs, lows


def _iso(ts):
    return pd.Timestamp(ts).tz_convert(timezone.utc).isoformat()


def _flag(frame):
    """Impulse then shallow counter-trend consolidation."""
    w = frame.iloc[-_PATTERN_WINDOW:]
    if len(w) < 30:
        return None
    atr = _atr(w)
    if atr <= 0:
        return None
    for impulse in (8, 10, 12, 14):
        for consolidation in range(8, 17):
            tail = w.iloc[-(impulse + consolidation):]
            pre, cons = tail.iloc[:impulse], tail.iloc[-consolidation:]
            change = float(pre["close"].iloc[-1] - pre["close"].iloc[0])
            if abs(change) < 1.2 * atr:
                continue
            impulse_range = float(pre["high"].max() - pre["low"].min())
            if impulse_range <= 0:
                continue
            cons_range = float(cons["high"].max() - cons["low"].min())
            if cons_range > 0.65 * impulse_range:
                continue
            up = change > 0
            # Consolidation must move against the impulse, but not erase it.
            retrace = ((float(pre["high"].max()) - float(cons["low"].min())) / impulse_range
                       if up else
                       (float(cons["high"].max()) - float(pre["low"].min())) / impulse_range)
            if not 0.08 <= retrace <= 0.62:
                continue
            last_close = float(cons["close"].iloc[-1])
            breakout = float(cons["high"].max()) if up else float(cons["low"].min())
            invalidation = float(cons["low"].min()) if up else float(cons["high"].max())
            if not (invalidation < breakout if up else invalidation > breakout):
                continue
            if up and last_close < invalidation:
                continue
            if not up and last_close > invalidation:
                continue
            drift = abs(float(cons["close"].iloc[-1] - cons["close"].iloc[0])) / atr
            confidence = round(min(0.85, 0.42 + 0.25 * (1 - cons_range / impulse_range)
                                   - 0.12 * drift), 2)
            return {
                "name": "flag", "variant": "bull" if up else "bear",
                "direction": "long" if up else "short",
                "breakout_level": breakout, "invalidation_level": invalidation,
                "confidence": confidence,
                "basis": f"pattern.flag.{'bull' if up else 'bear'}.breakout",
                "note": "импульс и узкая консолидация против него; вход по закрытию H1 выше/ниже границы консолидации",
            }
    return None


def _slope(values):
    y = np.asarray(values, dtype=float)
    x = np.arange(len(y), dtype=float)
    if len(y) < 2 or np.allclose(y, y[0]):
        return 0.0
    return float(np.polyfit(x, y, 1)[0])


def _triangle(frame):
    w = frame.iloc[-_PATTERN_WINDOW:]
    highs, lows = _pivots(w, k=1)
    highs, lows = highs[-3:], lows[-3:]
    if len(highs) < 2 or len(lows) < 2:
        return None
    last = float(w["close"].iloc[-1])
    # Relative tolerance: an ATR built from a wide envelope would mask a
    # perfectly valid convergence on low-volatility instruments.
    tol = 0.002 * abs(last)
    hs, ls = _slope([v for _, v in highs]), _slope([v for _, v in lows])
    if hs > tol or ls < -tol or (hs >= -tol and ls <= tol):
        return None
    if hs < -tol and ls > tol:
        variant, direction = "symmetric", ("long" if last >= float(w["close"].mean()) else "short")
    elif ls > tol:
        variant, direction = "ascending", "long"
    else:
        variant, direction = "descending", "short"
    breakout = float(w["high"].max()) if direction == "long" else float(w["low"].min())
    invalidation = float(w["low"].min()) if direction == "long" else float(w["high"].max())
    if not (invalidation < breakout if direction == "long" else invalidation > breakout):
        return None
    touches = len(highs) + len(lows)
    span = max(float(w["high"].max()) - float(w["low"].min()), tol)
    confidence = round(min(0.8, 0.38 + 0.07 * touches
                           + 0.1 * (min(abs(hs), abs(ls)) * len(w) / span)), 2)
    return {
        "name": "triangle", "variant": variant, "direction": direction,
        "breakout_level": breakout, "invalidation_level": invalidation,
        "confidence": confidence,
        "basis": f"pattern.triangle.{variant}.breakout",
        "note": "сходящиеся экстремумы; вход по закрытию H1 за границей фигуры, отмена — противоположная граница",
    }


def _head_and_shoulders(frame):
    w = frame.iloc[-_PATTERN_WINDOW:]
    highs, lows = _pivots(w, k=1)
    atr = _atr(w)
    if atr <= 0:
        return None
    for inverse in (False, True):
        pts = lows if inverse else highs
        if len(pts) < 3:
            continue
        a, b, c = pts[-3:]
        if not (a[0] < b[0] < c[0]):
            continue
        if inverse:
            extreme = b[1] < min(a[1], c[1]) - 0.8 * atr
            similar = abs(a[1] - c[1]) <= 0.25 * atr
        else:
            extreme = b[1] > max(a[1], c[1]) + 0.8 * atr
            similar = abs(a[1] - c[1]) <= 0.25 * atr
        if not (extreme and similar):
            continue
        # Neckline from the actual pivot between the head and the right shoulder.
        between = [v for i, v in (highs if inverse else lows) if b[0] < i < c[0]]
        if not between:
            continue
        neckline = float(max(between) if inverse else min(between))
        head = b[1]
        direction = "long" if inverse else "short"
        breakout = neckline
        invalidation = head
        if not (invalidation < breakout if inverse else invalidation > breakout):
            continue
        return {
            "name": "head_and_shoulders",
            "variant": "inverse" if inverse else "regular",
            "direction": direction,
            "breakout_level": breakout, "invalidation_level": invalidation,
            "confidence": round(min(0.85, 0.45 + 0.12 * abs(head - neckline) / atr), 2),
            "basis": f"pattern.head_and_shoulders.{'inverse' if inverse else 'regular'}.breakout",
            "note": "три экстремума с центральным головой; вход по закрытию H1 за линией шеи, отмена — голова",
        }
    return None


def _detect_at(frame):
    out = []
    for fn in (_flag, _triangle, _head_and_shoulders):
        try:
            found = fn(frame)
        except Exception:  # one detector must never kill the snapshot
            found = None
        if found:
            out.append(found)
    return out


def detect_patterns(bars):
    """Up to three freshest non-overlapping-in-time confirmed patterns."""
    frame = _frame(bars)
    if frame is None:
        return []
    found = {}
    first = max(0, len(frame) - _PATTERN_WINDOW - _MIN_BARS)
    for end in range(len(frame) - 1, first, -1):
        window = frame.iloc[:end + 1].iloc[-_PATTERN_WINDOW:]
        if len(window) < _MIN_BARS:
            break
        ts = _iso(window.index[-1])
        for pattern in _detect_at(window):
            key = (pattern["name"], pattern["variant"], ts)
            if key not in found:
                found[key] = {**pattern, "time_end": ts,
                              "time_start": _iso(window.index[0])}
    freshest = {}
    for p in found.values():
        key = (p["name"], p["variant"])
        if key not in freshest or p["time_end"] > freshest[key]["time_end"]:
            freshest[key] = p
    ordered = sorted(freshest.values(), key=lambda p: (p["time_end"], p["confidence"]),
                     reverse=True)
    return [{k: p[k] for k in ("name", "variant", "direction", "time_start",
                              "time_end", "breakout_level", "invalidation_level",
                              "confidence", "basis", "note")} for p in ordered[:_MAX_PATTERNS]]


_CACHE = {}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 600.0


def attach_patterns(snapshot, thesis, fetcher=None, ttl=_CACHE_TTL, deadline=None):
    """Add pattern facts and pattern-derived candidate levels to a snapshot.

    Network is opt-in via ``fetcher``; tests pass synthetic bars directly.
    The forming bar is excluded so a pattern is never confirmed by an open bar.

    ``deadline`` (unix ts) bounds the total time spent: once it passes, the
    remaining symbols are skipped. A single slow fetch can still overrun it,
    so callers that need a hard bound must also wrap this in a timeout.
    """
    if not fetcher or not isinstance(snapshot, dict):
        return snapshot
    symbols = snapshot.get("symbols") or {}
    thesis_symbols = (thesis or {}).get("symbols") or {}
    for sym, packed in symbols.items():
        if deadline is not None and time.time() >= deadline:
            break
        if not isinstance(packed, dict) or packed.get("ok") is False:
            continue
        yahoo = (thesis_symbols.get(sym) or {}).get("yahoo")
        if not yahoo:
            continue
        key = (yahoo, "1h", "2mo")
        now = time.time()
        with _CACHE_LOCK:
            cached = _CACHE.get(key)
            bars = cached[1] if cached and now - cached[0] < ttl else None
        if bars is None:
            try:
                bars = fetcher(yahoo, "1h", "2mo")
            except Exception:
                bars = None
            if bars is not None and len(bars):
                with _CACHE_LOCK:
                    _CACHE[key] = (now, bars)
        if bars is None or not len(bars):
            continue
        closed = bars.copy()
        last_ts = pd.Timestamp(closed.index[-1])
        if last_ts.tzinfo is None:
            last_ts = last_ts.tz_localize(timezone.utc)
        if (pd.Timestamp.now(timezone.utc) - last_ts) < pd.Timedelta(hours=1):
            closed = closed.iloc[:-1]
        found = detect_patterns(closed)
        levels = pattern_candidate_levels(closed)
        packed["patterns"] = found
        candidates = packed.setdefault("candidate_reversal_levels", [])
        seen = {(c.get("basis"), c.get("level")) for c in candidates if isinstance(c, dict)}
        for level in levels:
            key2 = (level["basis"], level["level"])
            if key2 in seen:
                continue
            seen.add(key2)
            candidates.append(level)
        packed["pattern_note"] = ("фигуры найдены по закрытым H1-барам; уровни фигур — реальные "
                                  "цены баров, не скруглённые уровни") if found else (
                                  "устойчивых фигур на закрытых H1-барах нет")
        if not found:
            packed["pattern_note"] = "устойчивых фигур на закрытых H1-барах нет"
    return snapshot


def pattern_candidate_levels(bars):
    """Levels for verdict.market_snapshot candidate_reversal_levels."""
    levels = []
    seen = set()
    for p in detect_patterns(bars):
        for kind in ("breakout_level", "invalidation_level"):
            level = p[kind]
            if not isinstance(level, (int, float)) or not math.isfinite(float(level)) or float(level) <= 0:
                continue
            basis = f"{p['basis'].replace('.breakout', '')}.{kind.split('_')[0]}"
            key = (basis, float(level), p["time_end"])
            if key in seen:
                continue
            seen.add(key)
            levels.append({"basis": basis, "level": float(level),
                           "time": p["time_end"], "direction": p["direction"]})
    return levels
