"""Offline breakout-quality diagnostics over closed H1 bars and a reference level.

Descriptive research context only: no trade signals, no entry/SL/TP, no
execution assumptions and no probability claims. Classifies the most recent
interaction with a specified level (PDH/PDL, session high/low, custom) using
only closed-bar geometry: close beyond level, excursion in ATR, prior touches,
retest/hold, and return speed. Volume, Delta/CVD, OFI, book depth and costs
are explicitly reported as unavailable because the cached H1 history carries
no volume and no L2 or trade-print dataset exists.

Reuses the bar validation and ATR helpers from ``core.daily_range`` instead of
duplicating them. No lookahead: bars with ``time + 3600 > now`` are excluded.
"""

from __future__ import annotations

from liquidity_desk.core.daily_range import _atr, _validate_bars

DEFAULT_LOOKBACK_BARS = 48
DEFAULT_ATR_PERIOD = 14
DEFAULT_BREAKOUT_ATR_MIN = 0.1
DEFAULT_SWEEP_WICK_ATR = 0.3
DEFAULT_RETEST_TOLERANCE_ATR = 0.25

DISCLAIMER = (
    "Офлайн-диагностика качества пробоя по закрытым H1-барам и заданному уровню. "
    "Описательная аналитика, не сигнал, не прогноз и не бэктест исполнения."
)
UNAVAILABLE_FIELDS = {
    "relative_volume": "Closed H1 bars with real traded volume (cached Yahoo H1 has no volume)",
    "delta_cvd": "Executed trade prints with price, size and aggressor side",
    "ofi": "Sequenced L2 snapshots or incremental updates from one venue",
    "book_depth": "Venue-specific L2 depth at the level and at the time of the break",
    "execution_cost": "Measured spread, commission and slippage for the instrument/venue",
}
LIMITATIONS = (
    "Bar geometry alone cannot distinguish a genuine breakout from a liquidity sweep.",
    "No volume, delta, CVD, OFI, L2 depth or measured execution costs are available.",
    "Sweep and absorption labels are descriptive candidates, not confirmed events.",
    "No entry, stop or target is computed; no edge or win rate is implied.",
)


def _touches_before(bars: list[dict], level: float, *, index: int,
                    tolerance: float) -> tuple[int, int]:
    """Distinct touch clusters and bar count before ``index``."""
    clusters = 0
    bars_touching = 0
    in_cluster = False
    for b in bars[:index]:
        hit = b["low"] - tolerance <= level <= b["high"] + tolerance
        if hit:
            bars_touching += 1
            if not in_cluster:
                clusters += 1
                in_cluster = True
        else:
            in_cluster = False
    return clusters, bars_touching


def analyze_breakout_quality(
    bars, *, level: float, direction: str, now: float | None = None,
    lookback_bars: int = DEFAULT_LOOKBACK_BARS,
    atr_period: int = DEFAULT_ATR_PERIOD,
    breakout_atr_min: float = DEFAULT_BREAKOUT_ATR_MIN,
    sweep_wick_atr: float = DEFAULT_SWEEP_WICK_ATR,
    retest_tolerance_atr: float = DEFAULT_RETEST_TOLERANCE_ATR,
    stale_after_h: float = 48.0,
) -> dict:
    """Classify the most recent breakout/sweep attempt at ``level``."""
    if direction not in ("up", "down"):
        raise ValueError("direction must be up or down")
    if not isinstance(level, (int, float)) or level <= 0:
        raise ValueError("level must be a positive finite number")
    if lookback_bars < 6 or atr_period < 2 or stale_after_h <= 0:
        raise ValueError("invalid parameters")

    clean, quality = _validate_bars(bars, now=now)
    base = {
        "status": "UNAVAILABLE",
        "classification": "insufficient_data",
        "level": float(level),
        "direction": direction,
        "read_only": True,
        "production_change_allowed": False,
        "no_lookahead": True,
        "disclaimer": DISCLAIMER,
        "limitations": LIMITATIONS,
        "unavailable_fields": UNAVAILABLE_FIELDS,
        "quality": {**quality, "status": "UNAVAILABLE"},
    }
    if len(clean) < atr_period + 3:
        return base

    atr = _atr(clean, atr_period)
    if not atr or atr <= 0:
        return base

    age_h = (float(now) - (clean[-1]["time"] + 3600)) / 3600.0 if now is not None else 0.0
    q_reasons = list(quality_reasons(quality))
    if age_h > stale_after_h:
        q_reasons.append("stale_h1_cache")
    status = "STALE" if "stale_h1_cache" in q_reasons else (
        "INCOMPLETE" if q_reasons else "VALID")
    base["quality"] = {**quality, "status": status, "reasons": q_reasons}
    base["status"] = status
    base["usable_as_context"] = status == "VALID"
    base["atr_h1"] = atr
    base["data_age_hours"] = None if now is None else round(age_h, 2)

    window = clean[-lookback_bars:]
    offset = len(clean) - len(window)
    tolerance = retest_tolerance_atr * atr
    sign = 1.0 if direction == "up" else -1.0

    def beyond(value: float) -> bool:
        return (value - level) * sign > 0

    def excursion(value: float) -> float:
        return (value - level) * sign / atr

    # Most recent confirmed close beyond the level, or a deep wick-only probe.
    confirmed_idx = None
    wick_idx = None
    for i, b in enumerate(window):
        if beyond(b["close"]):
            confirmed_idx = i
            wick_idx = None  # a later confirmed break supersedes an earlier wick
            break
        if beyond(b["high"] if direction == "up" else b["low"]) and excursion(
                b["high"] if direction == "up" else b["low"]) >= sweep_wick_atr:
            wick_idx = i

    prior_bars = window[:confirmed_idx] if confirmed_idx is not None else (
        window[:wick_idx] if wick_idx is not None else window)
    prior_tests, prior_touch_bars = _touches_before(
        clean, level, index=offset + (confirmed_idx if confirmed_idx is not None else
                                      (wick_idx if wick_idx is not None else len(window))),
        tolerance=tolerance)

    out = {
        **base,
        "lookback_bars": len(window),
        "prior_tests": prior_tests,
        "prior_touch_bars": prior_touch_bars,
        "breakout_bar": None,
        "subsequent_bars": 0,
        "close_excess_atr": None,
        "hold_bars": 0,
        "retest_bars": 0,
        "held_after_retest": None,
        "return_bars": None,
        "max_favorable_excursion_atr": None,
        "max_adverse_excursion_atr": None,
        "sweep_wick_atr": None,
    }

    if wick_idx is not None and confirmed_idx is None:
        b = window[wick_idx]
        extreme = b["high"] if direction == "up" else b["low"]
        out["breakout_bar"] = {"time": b["time"], "close": b["close"],
                               "high": b["high"], "low": b["low"],
                               "kind": "wick_only"}
        out["sweep_wick_atr"] = excursion(extreme)
        out["classification"] = "sweep_candidate"
        return out

    if confirmed_idx is None:
        out["classification"] = "no_breakout"
        return out

    b = window[confirmed_idx]
    after = window[confirmed_idx + 1:]
    out["breakout_bar"] = {"time": b["time"], "close": b["close"],
                           "high": b["high"], "low": b["low"],
                           "kind": "confirmed_close"}
    out["close_excess_atr"] = excursion(b["close"])
    out["subsequent_bars"] = len(after)
    out["hold_bars"] = sum(1 for x in after if beyond(x["close"]))

    retest_indices = [i for i, x in enumerate(after)
                      if x["low"] - tolerance <= level <= x["high"] + tolerance]
    out["retest_bars"] = len(retest_indices)
    if retest_indices:
        first = retest_indices[0]
        rest = after[first + 1:]
        out["held_after_retest"] = (all(beyond(x["close"]) for x in rest)
                                    if rest else None)

    return_idx = next((i + 1 for i, x in enumerate(after) if not beyond(x["close"])), None)
    out["return_bars"] = return_idx

    if after:
        favors = [(x["close"] - b["close"]) * sign / atr for x in after]
        out["max_favorable_excursion_atr"] = max(favors)
        out["max_adverse_excursion_atr"] = min(favors)

    if return_idx is not None:
        out["classification"] = ("false_breakout" if return_idx <= 2 and
                                 out["close_excess_atr"] < breakout_atr_min
                                 else "failed_breakout")
    elif retest_indices and out["held_after_retest"]:
        out["classification"] = "breakout_with_retest"
    elif out["close_excess_atr"] < breakout_atr_min:
        out["classification"] = "breakout_without_confirmation"
    else:
        out["classification"] = "confirmed_breakout"
    return out


def quality_reasons(quality: dict) -> list[str]:
    """Quality warnings from shared H1 bar validation."""
    reasons = []
    for key, label in (("flat_bars", "flat_h1_bars"),
                       ("unaligned_hours", "unaligned_h1_timestamps"),
                       ("duplicate_timestamps", "duplicate_h1_timestamps"),
                       ("rejected_bars", "rejected_invalid_bars")):
        if quality.get(key):
            reasons.append(label)
    return reasons
