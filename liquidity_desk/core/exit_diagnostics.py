"""exit_diagnostics.py — read-only exit-efficiency diagnostics over observed MFE/MAE.

Uses the shared positive-magnitude convention (``mfe_r >= 0``, ``mae_r >= 0``,
both in R) from ``core.metrics`` / ``trading.shadow_mode`` / ``trading.paper_engine``.
Never fabricates excursions: trades without real observed closed-bar MFE/MAE
are excluded from excursion statistics and counted explicitly.

Advisory only: no order modification, no stop/TP tuning, no claimed edge.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict

from liquidity_desk.core.metrics import MIN_SAMPLE, MFE_MAE_CONVENTION

BOUNDS_TOLERANCE_R = 0.05
FAVORABLE_BEFORE_SL_R = 0.5

CAVEATS = (
    "descriptive_only_over_observed_post_entry_closed_bars",
    "no_automatic_stop_or_tp_change",
    "no_independent_oos_validation_of_trading_effectiveness",
    "costs_measured_false_unless_validated_operator_export",
    "mfe_mae_unavailable_without_real_marked_bars_never_fabricated",
)


def _num(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _group(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0}
    return {
        "n": len(rows),
        "avg_gross_r": round(statistics.fmean(r["gross_r"] for r in rows), 4),
        "avg_mfe_r": round(statistics.fmean(r["mfe_r"] for r in rows), 4),
        "avg_mae_r": round(statistics.fmean(r["mae_r"] for r in rows), 4),
        "avg_giveback_r": round(statistics.fmean(r["giveback_r"] for r in rows), 4),
    }


def exit_efficiency(trades: list[dict], *, min_sample: int = MIN_SAMPLE) -> dict:
    """Describe how much favorable excursion was realized vs given back.

    ``trades`` uses the canonical ``core.metrics`` row schema (``gross_r``,
    ``net_r``, ``mfe_r``, ``mae_r``, ``close_reason``). ``gross_r`` is preferred
    for excursion bounds because giveback is a gross price-path property;
    ``net_r`` is used only when ``gross_r`` is absent.
    """
    total = sum(1 for t in trades or [] if isinstance(t, dict))
    observed = []
    bounds_anomalies = 0
    for row in trades or []:
        if not isinstance(row, dict):
            continue
        mfe, mae = _num(row.get("mfe_r")), _num(row.get("mae_r"))
        if mfe is None or mae is None or mfe < 0 or mae < 0:
            continue
        gross = _num(row.get("gross_r"))
        realized = gross if gross is not None else _num(row.get("net_r"))
        if realized is None:
            continue
        if realized < -mae - BOUNDS_TOLERANCE_R or realized > mfe + BOUNDS_TOLERANCE_R:
            bounds_anomalies += 1
        observed.append({
            "gross_r": realized,
            "mfe_r": mfe,
            "mae_r": mae,
            "giveback_r": round(max(0.0, mfe - realized), 4),
            "close_reason": row.get("close_reason"),
        })

    n = len(observed)
    captures = [100.0 * r["gross_r"] / r["mfe_r"] for r in observed if r["mfe_r"] > 0]
    by_reason = defaultdict(list)
    for r in observed:
        by_reason[str(r["close_reason"] or "unknown")].append(r)

    if n == 0:
        verdict = "NO_OBSERVED_EXCURSIONS"
    elif n < min_sample:
        verdict = "INSUFFICIENT_SAMPLE"
    else:
        verdict = "DESCRIPTIVE_ONLY_NOT_INDEPENDENTLY_VALIDATED"

    return {
        "total_trades": total,
        "observed_n": n,
        "coverage_pct": round(100.0 * n / total, 2) if total else None,
        "mfe_mae_convention": MFE_MAE_CONVENTION,
        "avg_mfe_r": round(statistics.fmean(r["mfe_r"] for r in observed), 4) if n else None,
        "avg_mae_r": round(statistics.fmean(r["mae_r"] for r in observed), 4) if n else None,
        "avg_giveback_r": (round(statistics.fmean(r["giveback_r"] for r in observed), 4)
                           if n else None),
        "avg_mfe_capture_pct": round(statistics.fmean(captures), 2) if captures else None,
        "mfe_capture_n": len(captures),
        "stopped_with_favorable_excursion": sum(
            1 for r in observed
            if r["close_reason"] == "sl" and r["mfe_r"] >= FAVORABLE_BEFORE_SL_R),
        "excursion_bounds_anomalies": bounds_anomalies,
        "by_close_reason": {k: _group(by_reason[k]) for k in sorted(by_reason)},
        "verdict": verdict,
        "min_sample": min_sample,
        "diagnostic_only": True,
        "production_change_allowed": False,
        "no_automatic_parameter_change": True,
        "independently_validated": False,
        "caveats": list(CAVEATS),
    }


def open_order_excursions(orders: list[dict], *,
                          min_sample: int = MIN_SAMPLE) -> dict:
    """Read-only running MFE/MAE on open paper orders from real closed bars.

    Reuses ``paper_engine._observed_excursion_r`` as the single excursion
    definition. Never mutates orders, never fabricates excursions, never uses
    pre-entry or entry intra-bar path, and never proposes a stop/TP change.
    """
    from liquidity_desk.trading.paper_engine import _observed_excursion_r

    open_orders = [o for o in orders or []
                   if isinstance(o, dict) and o.get("status") == "open"]
    rows = []
    observed = []
    for order in open_orders:
        entry = _num(order.get("entry"))
        stop = _num(order.get("stop"))
        risk = abs(entry - stop) if entry is not None and stop is not None else None
        mfe, mae, bars, source = _observed_excursion_r(order)
        row = {
            "id": order.get("id"),
            "signal_id": order.get("signal_id"),
            "symbol": order.get("symbol"),
            "strategy": order.get("strategy"),
            "side": order.get("side"),
            "mfe_r": mfe,
            "mae_r": mae,
            "mfe_pct": (round(mfe * risk / entry * 100.0, 4)
                        if mfe is not None and risk and entry and entry > 0 else None),
            "mae_pct": (round(mae * risk / entry * 100.0, 4)
                        if mae is not None and risk and entry and entry > 0 else None),
            "observed_bars": bars,
            "source": source,
        }
        rows.append(row)
        if mfe is not None and mae is not None:
            observed.append(row)

    n = len(observed)
    if not open_orders:
        verdict = "NO_OPEN_ORDERS"
    elif n == 0:
        verdict = "NO_OBSERVED_EXCURSIONS"
    elif n < min_sample:
        verdict = "INSUFFICIENT_SAMPLE"
    else:
        verdict = "DESCRIPTIVE_ONLY_NOT_INDEPENDENTLY_VALIDATED"
    return {
        "open_orders": len(open_orders),
        "observed_n": n,
        "coverage_pct": round(100.0 * n / len(open_orders), 2) if open_orders else None,
        "mfe_mae_convention": MFE_MAE_CONVENTION,
        "avg_mfe_r": round(statistics.fmean(r["mfe_r"] for r in observed), 4) if n else None,
        "avg_mae_r": round(statistics.fmean(r["mae_r"] for r in observed), 4) if n else None,
        "max_mfe_r": round(max(r["mfe_r"] for r in observed), 4) if n else None,
        "max_mae_r": round(max(r["mae_r"] for r in observed), 4) if n else None,
        "orders": rows,
        "verdict": verdict,
        "min_sample": min_sample,
        "diagnostic_only": True,
        "production_change_allowed": False,
        "no_order_modification": True,
        "no_automatic_parameter_change": True,
        "independently_validated": False,
        "caveats": list(CAVEATS),
    }
