"""Offline daily range, ADR, PDH/PDL and UTC session context from closed H1 bars.

No network, no synthetic bars, no order book reconstruction and no trade
signals. Input is an explicit list of H1 OHLC bars (epoch seconds, UTC); the
only source used by the API is already-cached H1 candle history. All derived
fields are descriptive context for research and scenario evaluation — reaching
ADR or breaking a previous-day extreme is never treated as an automatic
reversal or continuation signal.

No lookahead: ``now`` bounds the data; only bars whose hourly interval has
closed (``time + 3600 <= now``) are used, and only UTC days/weeks/sessions that
have fully elapsed are marked ``complete``.
"""

from __future__ import annotations

import math
import statistics
from datetime import datetime, timezone

DAY_S = 86400
HOUR_S = 3600
DEFAULT_ADR_PERIOD = 14
DEFAULT_REGIME_LOOKBACK = 60
DEFAULT_ATR_PERIOD = 14
DEFAULT_STALE_AFTER_H = 48.0
# UTC session windows; not exchange-certified (no venue calendar in this data).
SESSIONS = {
    "asia": (0, 7),
    "london": (7, 12),
    "new_york": (12, 17),
}
DISCLAIMER = (
    "Офлайн-контекст дневного диапазона, ADR, PDH/PDL и UTC-сессий по закрытым "
    "H1-барам. Без объёма, стакана и прогноза; достижение ADR не является сигналом."
)
LIMITATIONS = (
    "UTC session boundaries are approximations, not exchange-certified calendars.",
    "Cached H1 history may contain flat holiday bars and unaligned timestamps; "
    "these are reported in quality warnings rather than silently repaired.",
    "No tick volume, true traded volume, L2 depth or executed trade flow is available.",
    "Volatility regime is a descriptive quantile of past completed daily ranges.",
    "ADR expansion/contraction and PDH/PDL breaks have no validated predictive edge here.",
)


def _finite(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        val = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def _validate_bars(bars, *, now: float | None) -> tuple[list[dict], dict]:
    clean: list[dict] = []
    rejected = 0
    duplicates = 0
    excluded_open = 0
    seen: set[int] = set()
    for raw in bars or []:
        if not isinstance(raw, dict):
            rejected += 1
            continue
        ts = _finite(raw.get("time"))
        o = _finite(raw.get("open"))
        h = _finite(raw.get("high"))
        lo = _finite(raw.get("low"))
        c = _finite(raw.get("close"))
        if None in (ts, o, h, lo, c) or min(ts, o, h, lo, c) <= 0:
            rejected += 1
            continue
        if h < lo or h + 1e-12 < max(o, c) or lo - 1e-12 > min(o, c):
            rejected += 1
            continue
        if now is not None and ts + HOUR_S > now:
            excluded_open += 1
            continue
        key = int(ts)
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        clean.append({"time": ts, "open": o, "high": h, "low": lo, "close": c})
    clean.sort(key=lambda b: b["time"])
    flat = sum(1 for b in clean if b["high"] == b["low"] == b["open"] == b["close"])
    unaligned = sum(1 for b in clean if abs(b["time"] % HOUR_S) > 1)
    return clean, {
        "input_bars": len(bars or []),
        "accepted_bars": len(clean),
        "rejected_bars": rejected,
        "duplicate_timestamps": duplicates,
        "excluded_open_bars": excluded_open,
        "flat_bars": flat,
        "unaligned_hours": unaligned,
        "first_bar": clean[0]["time"] if clean else None,
        "last_bar": clean[-1]["time"] if clean else None,
    }


def _day_index(ts: float) -> int:
    return int(math.floor(ts / DAY_S))


def _day_str(day_idx: int) -> str:
    return datetime.fromtimestamp(day_idx * DAY_S, tz=timezone.utc).date().isoformat()


def _week_start_day(day_idx: int) -> int:
    weekday = datetime.fromtimestamp(day_idx * DAY_S, tz=timezone.utc).weekday()
    return day_idx - weekday


def _aggregate(bars: list[dict], *, label: str) -> dict | None:
    if not bars:
        return None
    high = max(b["high"] for b in bars)
    low = min(b["low"] for b in bars)
    close = bars[-1]["close"]
    return {
        label: True,
        "open": bars[0]["open"],
        "high": high,
        "low": low,
        "close": close,
        "range": high - low,
        "range_pct": (high - low) / low * 100.0 if low > 0 else None,
        "bars": len(bars),
        "first_time": bars[0]["time"],
        "last_time": bars[-1]["time"],
    }


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    idx = (len(ordered) - 1) * q
    lo, hi = math.floor(idx), math.ceil(idx)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (idx - lo)


def _atr(clean: list[dict], period: int) -> float | None:
    if len(clean) < 2:
        return None
    trs = []
    for idx, b in enumerate(clean):
        if idx == 0:
            trs.append(b["high"] - b["low"])
        else:
            prev = clean[idx - 1]["close"]
            trs.append(max(b["high"] - b["low"], abs(b["high"] - prev),
                           abs(b["low"] - prev)))
    return statistics.mean(trs[-period:])


def _session_stats(bars: list[dict], day_idx: int, start_h: int, end_h: int,
                   now: float, *, adr: float | None) -> dict:
    start = day_idx * DAY_S + start_h * HOUR_S
    end = day_idx * DAY_S + end_h * HOUR_S
    subset = [b for b in bars if start <= b["time"] < end]
    out = {
        "utc_window": f"{start_h:02d}:00-{end_h:02d}:00",
        "complete": end <= now,
        "bars": len(subset),
        "high": None,
        "low": None,
        "range": None,
        "range_pct_of_adr": None,
    }
    if subset:
        out["high"] = max(b["high"] for b in subset)
        out["low"] = min(b["low"] for b in subset)
        out["range"] = out["high"] - out["low"]
        if adr and adr > 0:
            out["range_pct_of_adr"] = out["range"] / adr * 100.0
    return out


def analyze_daily_range(bars, *, symbol: str | None = None, now: float | None = None,
                        adr_period: int = DEFAULT_ADR_PERIOD,
                        regime_lookback: int = DEFAULT_REGIME_LOOKBACK,
                        atr_period: int = DEFAULT_ATR_PERIOD,
                        stale_after_h: float = DEFAULT_STALE_AFTER_H) -> dict:
    """Compute descriptive daily-range / session context from closed H1 bars."""
    if adr_period < 2 or regime_lookback < 5 or atr_period < 2 or stale_after_h <= 0:
        raise ValueError("invalid analysis parameters")

    clean, quality = _validate_bars(bars, now=now)
    if not clean:
        return {
            "status": "UNAVAILABLE",
            "symbol": symbol,
            "read_only": True,
            "production_change_allowed": False,
            "disclaimer": DISCLAIMER,
            "quality": {**quality, "status": "UNAVAILABLE",
                        "reasons": ["no_valid_closed_h1_bars"]},
            "previous_day": None,
            "current_day": None,
            "adr": None,
            "sessions": None,
        }

    as_of = clean[-1]["time"] + HOUR_S if now is None else float(now)
    groups: dict[int, list[dict]] = {}
    for b in clean:
        groups.setdefault(_day_index(b["time"]), []).append(b)

    completed_days = sorted(d for d in groups if (d + 1) * DAY_S <= as_of)
    current_day_idx = _day_index(as_of - 1e-9)
    if current_day_idx in groups and current_day_idx > (completed_days[-1] if completed_days else -10**9):
        has_current = True
        current_day_age_h = (as_of - current_day_idx * DAY_S) / 3600.0
    else:
        has_current = False
        current_day_age_h = (as_of - current_day_idx * DAY_S) / 3600.0

    prev_day = _aggregate(groups[completed_days[-1]], label="complete") if completed_days else None
    if prev_day:
        prev_day["date"] = _day_str(completed_days[-1])
        prev_day["day_index"] = completed_days[-1]
        prev_day["high_label"] = "PDH"
        prev_day["low_label"] = "PDL"

    adr = None
    regime = {"status": "insufficient_data", "label": None, "quantile": None,
              "latest_range": None, "lookback_days": 0, "heuristic": True}
    if completed_days:
        recent = [groups[d] for d in completed_days[-adr_period:]]
        ranges = [max(b["high"] for b in g) - min(b["low"] for b in g) for g in recent]
        pcts = [(r / g[-1]["close"] * 100.0) for r, g in zip(ranges, recent)]
        adr = {
            "period_days": len(ranges),
            "mean_range": statistics.mean(ranges),
            "median_range": statistics.median(ranges),
            "mean_range_pct": statistics.mean(pcts),
            "atr_h1": _atr(clean, atr_period),
            "atr_to_adr": None,
            "data": "closed_h1_bars_utc_days",
        }
        if adr["mean_range"] > 0 and adr["atr_h1"] is not None:
            adr["atr_to_adr"] = adr["atr_h1"] / adr["mean_range"]

        look = [max(b["high"] for b in groups[d]) - min(b["low"] for b in groups[d])
                for d in completed_days[-regime_lookback:]]
        if len(look) >= 20:
            q = _quantile(look[:-1], 0.5) if len(look) >= 3 else None
            # Rank of the latest completed day within the lookback distribution.
            below = sum(1 for v in look[:-1] if v < look[-1])
            rank = below / (len(look) - 1)
            label = "compressed" if rank < 0.25 else ("expanded" if rank > 0.75 else "normal")
            regime = {
                "status": "ok", "label": label, "quantile": round(rank, 4),
                "latest_range": look[-1], "lookback_days": len(look),
                "median_range": q, "heuristic": True,
            }

    current = None
    if has_current:
        current = _aggregate(groups[current_day_idx], label="complete")
        current["complete"] = False
        current["date"] = _day_str(current_day_idx)
        current["day_index"] = current_day_idx
        adr_val = adr["mean_range"] if adr else None
        atr_val = adr["atr_h1"] if adr else None
        current["range_used_pct_of_adr"] = (current["range"] / adr_val * 100.0
                                            if adr_val and adr_val > 0 else None)
        current["position_in_day_range"] = ((current["close"] - current["low"]) / current["range"]
                                            if current["range"] > 0 else None)
        current["above_pdh"] = (current["close"] > prev_day["high"]
                                if prev_day else None)
        current["below_pdl"] = (current["close"] < prev_day["low"]
                                if prev_day else None)
        current["high_above_pdh"] = (current["high"] > prev_day["high"]
                                     if prev_day else None)
        current["low_below_pdl"] = (current["low"] < prev_day["low"]
                                    if prev_day else None)
        current["distance_to_pdh_atr"] = ((prev_day["high"] - current["close"]) / atr_val
                                          if prev_day and atr_val and atr_val > 0 else None)
        current["distance_to_pdl_atr"] = ((current["close"] - prev_day["low"]) / atr_val
                                          if prev_day and atr_val and atr_val > 0 else None)
        current["distance_to_pdh_pct_of_adr"] = ((prev_day["high"] - current["close"]) / adr_val * 100.0
                                                 if prev_day and adr_val and adr_val > 0 else None)
        current["distance_to_pdl_pct_of_adr"] = ((current["close"] - prev_day["low"]) / adr_val * 100.0
                                                 if prev_day and adr_val and adr_val > 0 else None)

    # Previous completed ISO week (Monday 00:00 UTC to next Monday 00:00 UTC).
    prev_week = None
    if completed_days:
        week_starts = sorted({_week_start_day(d) for d in completed_days})
        full = [w for w in week_starts if (w + 7) * DAY_S <= as_of]
        if full:
            w = full[-1]
            wb = [b for b in clean if w * DAY_S <= b["time"] < (w + 7) * DAY_S]
            prev_week = _aggregate(wb, label="complete")
            if prev_week:
                prev_week["week_start"] = _day_str(w)
                prev_week["week_end"] = _day_str(w + 6)

    sessions = None
    if completed_days or has_current:
        target_day = current_day_idx if has_current else completed_days[-1]
        day_bars = groups[target_day]
        sessions = {
            "date": _day_str(target_day),
            "current_day": has_current,
            "windows": {name: _session_stats(day_bars, target_day, start_h, end_h, as_of,
                                             adr=adr["mean_range"] if adr else None)
                        for name, (start_h, end_h) in SESSIONS.items()},
            "note": "UTC approximations; no exchange session calendar or volume data.",
        }

    reasons = []
    if quality["flat_bars"]:
        reasons.append("flat_h1_bars")
    if quality["unaligned_hours"]:
        reasons.append("unaligned_h1_timestamps")
    if quality["duplicate_timestamps"]:
        reasons.append("duplicate_h1_timestamps")
    if quality["rejected_bars"]:
        reasons.append("rejected_invalid_bars")
    if not has_current and current_day_age_h > 6.0:
        reasons.append("no_current_utc_day_bars")
    if completed_days and len(groups[completed_days[-1]]) < 12:
        reasons.append("partial_last_completed_day")
    age_h = (as_of - (clean[-1]["time"] + HOUR_S)) / 3600.0 if now is not None else 0.0
    data_age_h = None if now is None else round(age_h, 2)
    if age_h > stale_after_h:
        reasons.append("stale_h1_cache")
    status = "STALE" if "stale_h1_cache" in reasons else (
        "INCOMPLETE" if reasons else "VALID")

    return {
        "status": status,
        "symbol": symbol,
        "as_of": as_of,
        "data_age_hours": data_age_h,
        "read_only": True,
        "production_change_allowed": False,
        "no_lookahead": True,
        "disclaimer": DISCLAIMER,
        "limitations": LIMITATIONS,
        "quality": {**quality, "status": status, "reasons": reasons},
        "previous_day": prev_day,
        "previous_week": prev_week,
        "current_day": current,
        "adr": adr,
        "volatility_regime": regime,
        "sessions": sessions,
    }
