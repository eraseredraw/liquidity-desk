"""Phase 2 extension: strategy research diagnostics (paper-only, zero budget).

This module complements `strategy_intelligence.py` with the analytical pieces
required for research: a detailed market-regime model with heuristic confidence,
degradation monitoring, portfolio/exposure checks, entry-quality calibration
from closed paper trades, capital-growth policy simulation, trade-management
comparison (reusing `reversal_lab.payoff`), governance records and Oracle-style
feedback classification.

Safety boundaries:
  - deterministic, offline, no network, budget_usd = 0.0;
  - read-only over snapshots; never edits paper orders, production strategies or
    risk limits;
  - heuristics are never presented as probabilities or profitability proof;
  - missing data, costs or instrument specs are marked explicitly, never filled.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import statistics
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from liquidity_desk.core.signals_log import wilson
from liquidity_desk.research import reversal_lab
from liquidity_desk.trading import strategy_intelligence as si

HERE = Path(__file__).resolve().parents[2]
GOVERNANCE_FILE = Path(os.environ.get(
    "LD_STRATEGY_GOVERNANCE", str(HERE / "var" / "strategy_governance.json")))
MIN_SAMPLE = si.MIN_SAMPLE_TRADES
BUDGET_USD = 0.0
NOTE = ("Paper/research diagnostics only; оценочные издержки measured=false; "
        "не независимая валидация, не заявление о прибыльности и не разрешение "
        "менять production. F9/F9b остаются NO-GO.")
REGIME_CLASSES = (
    "strong_bullish_trend", "strong_bearish_trend", "weak_trend",
    "sideways_range", "high_volatility", "low_volatility",
    "volatility_expansion", "volatility_compression", "liquidity_driven",
    "unstable_unclear",
)
DEGRADATION_STATES = (
    "HEALTHY", "WARNING", "DEGRADED", "SUSPENDED", "RESEARCH_REQUIRED",
)
CURRENCIES = ("EUR", "USD", "JPY", "GBP", "AUD", "CHF", "NZD", "CAD")
ALLOWED_ACTIVATION = (
    "PROPOSED_NOT_APPLIED", "VALIDATED_NOT_ACTIVATED", "REJECTED", "REVERTED",
)


def _now(now=None) -> str:
    if now is None:
        return datetime.now(timezone.utc).isoformat()
    if isinstance(now, (int, float)) and not isinstance(now, bool):
        return datetime.fromtimestamp(float(now), tz=timezone.utc).isoformat()
    return str(now)


def _hash_id(prefix: str, payload, length: int = 12) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"), default=str)
    return f"{prefix}-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:length]}"


def _num(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _closed_orders(snapshot) -> list[dict] | None:
    if not isinstance(snapshot, dict):
        return None
    orders = [o for o in snapshot.get("orders") or []
              if isinstance(o, dict) and o.get("status") == "closed"
              and _num(o.get("closed_r"))]
    if any(o.get("closed_at") or o.get("opened_at") for o in orders):
        orders = sorted(orders, key=lambda o: str(o.get("closed_at")
                                                  or o.get("opened_at") or ""))
    else:
        orders = list(reversed(orders))
    return orders


def _profit_factor(values: list[float]) -> float | None:
    wins = sum(v for v in values if v > 0)
    losses = -sum(v for v in values if v < 0)
    if losses > 0:
        return round(wins / losses, 3)
    return None if wins > 0 else 0.0


def _max_drawdown(values: list[float]) -> float:
    equity = 0.0
    peak = 0.0
    worst = 0.0
    for value in values:
        equity += value
        peak = max(peak, equity)
        worst = max(worst, peak - equity)
    return round(worst, 4)


def _losing_streak(values: list[float]) -> int:
    best = cur = 0
    for value in values:
        if value <= 0:
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


def _winrate_pct(values: list[float]) -> float | None:
    if not values:
        return None
    return round(100.0 * sum(1 for v in values if v > 0) / len(values), 2)


# ── Detailed market regime (10 classes, heuristic confidence) ───────────────

def _regime_confidence(components: dict[str, float]) -> float:
    """Combine 0..1 evidence components into a heuristic confidence, not probability."""
    if not components:
        return 0.0
    vals = [max(0.0, min(1.0, float(v))) for v in components.values()]
    total = sum(w * v for v, w in zip(vals, (0.35, 0.25, 0.2, 0.2)[:len(vals)]))
    weight_sum = sum((0.35, 0.25, 0.2, 0.2)[:len(vals)])
    return round(max(0.0, min(0.95, total / weight_sum)) if weight_sum else 0.0, 3)


def classify_regime_detailed(bars: list[dict], *, fast: int = 20, slow: int = 50,
                             atr_period: int = 14, volatile_mult: float = 2.0,
                             trend_margin: float = 0.0005,
                             confidence_threshold: float = 0.45) -> dict:
    """Classify closed H1 bars into up to 10 diagnostic regimes.

    Confidence is a deterministic heuristic based on indicator separation and
    structure agreement; it is NOT a calibrated probability. When evidence is
    contradictory or weak the label is `unclear` (`classified=False`). Only the
    passed bars are used, so no future information leaks.
    """
    base = {"diagnostic_only": True, "confidence_is_heuristic": True,
            "confidence_is_probability": False, "avoid_future_information": True,
            "regime_classes": list(REGIME_CLASSES), "budget_usd": BUDGET_USD}
    clean = si._valid_bars(bars)
    if clean is None:
        return {"regime": "unclear", "classified": False, "confidence": 0.0,
                "confidence_label": "insufficient_data",
                "reason": "insufficient_or_invalid_bars",
                "bars": len(bars) if isinstance(bars, list) else 0, **base}
    closes = [b["close"] for b in clean]
    ema_fast = si._ema_series(closes, fast)
    ema_slow = si._ema_series(closes, slow)
    atrs = si._atr_series(clean, atr_period)
    if not ema_fast or not ema_slow or len(atrs) < 2:
        return {"regime": "unclear", "classified": False, "confidence": 0.0,
                "confidence_label": "indicators_unavailable",
                "reason": "indicators_unavailable", "bars": len(clean), **base}
    fast_v, slow_v, atr_v, last = ema_fast[-1], ema_slow[-1], atrs[-1], closes[-1]
    median_atr = statistics.median(atrs)
    if median_atr <= 0 or slow_v <= 0 or last <= 0:
        return {"regime": "unclear", "classified": False, "confidence": 0.0,
                "confidence_label": "invalid_scale", "reason": "invalid_scale",
                "bars": len(clean), **base}
    atr_pct = atr_v / last
    gap = (fast_v - slow_v) / slow_v
    vol_ratio = atr_v / median_atr
    prev_atr = atrs[-min(11, len(atrs))]
    atr_change = (atr_v / prev_atr) if prev_atr > 0 else 1.0
    # Simple structure from the last 20 bars (causal: completed bars only).
    tail = clean[-min(20, len(clean)):]
    highs = [b["high"] for b in tail]
    lows = [b["low"] for b in tail]
    hh = highs[-1] > max(highs[:-1]) if len(highs) > 1 else False
    hl = lows[-1] > min(lows[:-1]) if len(lows) > 1 else False
    lh = highs[-1] < max(highs[:-1]) if len(highs) > 1 else False
    ll = lows[-1] < min(lows[:-1]) if len(lows) > 1 else False
    structure = ("bullish" if hh and hl else "bearish" if lh and ll
                 else "mixed")
    # Wick/body proxy for liquidity-driven bar (no orderbook/volume assumed).
    last_bar = clean[-1]
    rng = last_bar["high"] - last_bar["low"]
    body = abs(last_bar["close"] - last_bar["open"])
    wick = max(0.0, rng - body)
    wick_ratio = wick / rng if rng > 0 else 0.0
    body_ratio = body / rng if rng > 0 else 0.0
    liquidity_proxy = (rng >= 1.5 * atr_v and wick_ratio >= 0.6)
    evidence = {
        "ema_fast": round(fast_v, 6), "ema_slow": round(slow_v, 6),
        "ema_gap_pct": round(gap * 100.0, 4), "atr": round(atr_v, 6),
        "atr_pct": round(atr_pct, 6), "vol_ratio": round(vol_ratio, 3),
        "atr_change_10": round(atr_change, 3), "structure": structure,
        "wick_ratio": round(wick_ratio, 3), "body_ratio": round(body_ratio, 3),
        "liquidity_proxy": liquidity_proxy,
    }
    trend_direction = 0
    if fast_v > slow_v and last > slow_v * (1.0 + trend_margin):
        trend_direction = 1
    elif fast_v < slow_v and last < slow_v * (1.0 - trend_margin):
        trend_direction = -1
    sep = min(1.0, abs(gap) / max(trend_margin * 8.0, 1e-9))
    agree = 1.0 if ((trend_direction == 1 and structure == "bullish")
                    or (trend_direction == -1 and structure == "bearish")) else (
        0.5 if structure == "mixed" else 0.0)
    vol_sep = min(1.0, abs(vol_ratio - 1.0) / 0.5)
    components = {"trend": sep, "structure": agree, "vol_sep": vol_sep,
                  "liquidity": 1.0 if liquidity_proxy else 0.0}

    volatility_state = "normal"
    if vol_ratio >= volatile_mult:
        volatility_state = "high"
    elif vol_ratio <= 0.65:
        volatility_state = "low"
    if liquidity_proxy:
        regime = "liquidity_driven"
        confidence = _regime_confidence(
            {"a": 0.75, "b": 0.8 if wick_ratio >= 0.65 else 0.5,
             "c": vol_sep, "d": 1.0})
        reason = "large_range_wick_rejection_proxy"
    elif atr_change >= 1.25 and (vol_ratio >= 1.0 or volatility_state == "high"):
        regime = "volatility_expansion"
        confidence = _regime_confidence(
            {"a": min(1.0, (atr_change - 1.0) / 0.5), "b": vol_sep,
             "c": 0.5, "d": 0.5})
        reason = "atr_expansion"
    elif atr_change <= 0.8 and (vol_ratio <= 1.0 or volatility_state == "low"):
        regime = "volatility_compression"
        confidence = _regime_confidence(
            {"a": min(1.0, (1.0 - atr_change) / 0.3), "b": vol_sep,
             "c": 0.5, "d": 0.5})
        reason = "atr_compression"
    elif volatility_state == "high":
        regime = "high_volatility"
        confidence = _regime_confidence(
            {"a": min(1.0, (vol_ratio - 1.0) / 1.0), "b": 0.7,
             "c": agree, "d": 0.5})
        reason = "atr_above_median_mult"
    elif volatility_state == "low":
        regime = "low_volatility"
        confidence = _regime_confidence(
            {"a": min(1.0, (1.0 - vol_ratio) / 0.35), "b": 0.7,
             "c": agree, "d": 0.5})
        reason = "atr_below_median"
    elif trend_direction == 1:
        strong = abs(gap) >= max(trend_margin * 3.0, 0.0015) and structure == "bullish"
        regime = "strong_bullish_trend" if strong else "weak_trend"
        confidence = _regime_confidence({"a": sep, "b": agree,
                                         "c": 0.8, "d": 0.6})
        reason = "ema_up_and_price_above_slow"
    elif trend_direction == -1:
        strong = abs(gap) >= max(trend_margin * 3.0, 0.0015) and structure == "bearish"
        regime = "strong_bearish_trend" if strong else "weak_trend"
        confidence = _regime_confidence({"a": sep, "b": agree,
                                         "c": 0.8, "d": 0.6})
        reason = "ema_down_and_price_below_slow"
    elif abs(gap) <= trend_margin * 2.0:
        regime = "sideways_range"
        confidence = _regime_confidence(
            {"a": 1.0 - sep, "b": 0.8 if structure == "mixed" else 0.5,
             "c": 0.6, "d": 0.5})
        reason = "flat_ema_range"
    else:
        regime = "unstable_unclear"
        confidence = _regime_confidence(
            {"a": 0.3, "b": 0.4, "c": 0.4, "d": 0.5})
        reason = "conflicting_diagnostics"

    classified = regime != "unstable_unclear" and confidence >= confidence_threshold
    if not classified:
        regime = "unclear"
    confidence_label = ("heuristic_high" if confidence >= 0.75 else
                        "heuristic_medium" if confidence >= confidence_threshold else
                        "heuristic_low")
    return {
        "regime": regime, "classified": classified, "confidence": confidence,
        "confidence_label": confidence_label, "confidence_threshold": confidence_threshold,
        "reason": reason, "volatility_state": volatility_state,
        "trend_direction": trend_direction, "components": components,
        "evidence": evidence, "bars": len(clean), "as_of": clean[-1]["time"],
        **base,
    }


def regime_transitions(bars: list[dict], *, window: int = 120, step: int = 20) -> dict:
    """Classify rolling past-only windows and count observed regime transitions."""
    clean = si._valid_bars(bars)
    if clean is None or window < si.MIN_REGIME_BARS or step <= 0:
        return {"windows": 0, "series": [], "transitions": {},
                "diagnostic_only": True, "note": "insufficient_or_invalid_bars"}
    series = []
    for end in range(window, len(clean) + 1, step):
        label = classify_regime_detailed(clean[end - window:end])
        series.append({"as_of": clean[end - 1]["time"], "regime": label["regime"],
                       "confidence": label["confidence"],
                       "classified": label["classified"]})
    counts: dict[str, int] = {}
    for prev, cur in zip(series, series[1:]):
        key = f"{prev['regime']}->{cur['regime']}"
        counts[key] = counts.get(key, 0) + 1
    return {"windows": len(series), "series": series,
            "transitions": dict(sorted(counts.items())),
            "window": window, "step": step,
            "diagnostic_only": True, "avoid_future_information": True}


# ── Strategy degradation detection ──────────────────────────────────────────

def degradation_monitor(snapshot: dict | None, *, recent_window: int = 20,
                        min_trades: int = MIN_SAMPLE) -> dict:
    """Classify strategy health as HEALTHY/WARNING/DEGRADED/SUSPENDED/RESEARCH_REQUIRED.

    Diagnostic only: never rewrites parameters, never changes risk limits and
    never halts orders automatically (advisory flags only).
    """
    orders = _closed_orders(snapshot)
    if orders is None:
        return {"state": "RESEARCH_REQUIRED", "reasons": ["invalid_snapshot"],
                "n": 0, "no_auto_change": True,
                "production_change_allowed": False, "note": NOTE}
    values = [float(o["closed_r"]) for o in orders]
    n = len(values)
    if n == 0:
        return {"state": "RESEARCH_REQUIRED", "reasons": ["no_closed_trades"],
                "n": 0, "sample_sufficient": False, "no_auto_change": True,
                "production_change_allowed": False, "note": NOTE}
    recent = values[-min(recent_window, n):]
    baseline = values[:-len(recent)] if n > len(recent) else []
    recent_avg = round(statistics.fmean(recent), 4)
    recent_pf = _profit_factor(recent)
    recent_wr = _winrate_pct(recent)
    recent_dd = _max_drawdown(recent)
    recent_streak = _losing_streak(recent)
    base_avg = round(statistics.fmean(baseline), 4) if baseline else None
    base_wr = _winrate_pct(baseline) if baseline else None
    cost_values = [float(o["cost_r"]) for o in orders if _num(o.get("cost_r"))]
    cost_avg = round(statistics.fmean(cost_values), 4) if cost_values else None
    reasons: list[str] = []
    flags: list[str] = []
    if n < min_trades:
        flags.append("insufficient_sample")
    if recent_streak >= 8 or recent_dd >= 10.0 or (
            recent_avg <= -0.5 and recent_pf is not None and recent_pf < 0.4):
        state = "SUSPENDED"
        reasons.extend(["severe_loss_sequence", "drawdown_or_streak_threshold"])
    elif recent_streak >= 6 or recent_dd >= 6.0 or recent_avg <= -0.15 or (
            recent_pf is not None and recent_pf < 0.8):
        state = "DEGRADED"
        reasons.append("performance_deterioration")
    elif (base_avg is not None and base_avg > 0 and recent_avg < 0.5 * base_avg) or (
            base_wr is not None and recent_wr is not None
            and recent_wr - base_wr <= -20.0):
        state = "DEGRADED"
        reasons.append("statistical_drop_vs_baseline")
    elif recent_avg < 0.05 or (recent_pf is not None and recent_pf < 1.0):
        state = "WARNING"
        reasons.append("weak_recent_performance")
    else:
        state = "HEALTHY"
    if n < min_trades:
        if state == "HEALTHY":
            state = "WARNING"
        flags.append("insufficient_sample_for_confident_state")
    if recent_wr is not None and recent_wr < 45.0:
        flags.append("low_recent_winrate")
    if recent_streak >= 5:
        flags.append("abnormal_loss_sequence")
    if cost_values and cost_avg is not None and cost_avg > 0:
        if recent and baseline:
            recent_cost = [float(o["cost_r"]) for o in orders[-len(recent):]
                           if _num(o.get("cost_r"))]
            base_cost = [float(o["cost_r"]) for o in orders[:-len(recent)]
                         if _num(o.get("cost_r"))]
            if (recent_cost and base_cost
                    and statistics.fmean(recent_cost) >= 1.5 * statistics.fmean(base_cost)
                    and statistics.fmean(base_cost) > 0):
                flags.append("unexpected_execution_cost_increase")
                if state == "HEALTHY":
                    state = "WARNING"
                reasons.append("cost_increase_vs_baseline")
    signals = (snapshot.get("stats") or {}).get("signals") if isinstance(snapshot, dict) else None
    signal_frequency = None
    if isinstance(signals, dict):
        total = sum(v for v in signals.values()
                    if isinstance(v, int) and not isinstance(v, bool))
        signal_frequency = {"counts": dict(signals), "total": total}
    return {
        "state": state, "reasons": reasons, "flags": list(dict.fromkeys(flags)),
        "n": n, "sample_sufficient": n >= min_trades,
        "rolling": {
            "recent_window": len(recent),
            "recent_avg_r": recent_avg, "recent_profit_factor": recent_pf,
            "recent_winrate_pct": recent_wr, "recent_max_drawdown_r": recent_dd,
            "recent_consecutive_losses_max": recent_streak,
            "baseline_avg_r": base_avg, "baseline_winrate_pct": base_wr,
            "cost_avg_r": cost_avg, "signal_frequency": signal_frequency,
            "market_regime_distribution": None,
        },
        "market_regime_note": "требуется переданный attributed snapshot режимов",
        "no_auto_change": True, "production_change_allowed": False,
        "advisory_actions": ([] if state == "HEALTHY" else
                             ["identify_cause", "record_reason",
                              "require_independent_validation_before_change"]),
        "note": NOTE,
    }


# ── Portfolio / exposure intelligence ───────────────────────────────────────

def _currencies(symbol: str) -> list[str]:
    sym = str(symbol or "").upper()
    found = [c for c in CURRENCIES if c in sym]
    if len(found) >= 2:
        return found[:2]
    if sym == "DAX":
        return ["EUR"]
    return [sym or "UNKNOWN"]


def _returns(bars: list[dict], count: int = 60) -> list[float] | None:
    clean = si._valid_bars(bars)
    if clean is None:
        return None
    closes = [b["close"] for b in clean[-(count + 1):]]
    if len(closes) < 21:
        return None
    return [math.log(closes[i] / closes[i - 1])
            for i in range(1, len(closes)) if closes[i - 1] > 0 and closes[i] > 0]


def _correlation(a: list[float], b: list[float]) -> float | None:
    n = min(len(a), len(b))
    if n < 20:
        return None
    xa, xb = a[-n:], b[-n:]
    ma, mb = statistics.fmean(xa), statistics.fmean(xb)
    va = sum((v - ma) ** 2 for v in xa)
    vb = sum((v - mb) ** 2 for v in xb)
    if va <= 0 or vb <= 0:
        return None
    cov = sum((x - ma) * (y - mb) for x, y in zip(xa, xb))
    return max(-1.0, min(1.0, cov / math.sqrt(va * vb)))


def portfolio_exposure(open_orders: list[dict] | None, *,
                       bars_by_symbol: dict | None = None,
                       proposed: dict | None = None,
                       max_aggregate_risk_r: float = 3.0,
                       max_currency_risk_r: float = 2.0,
                       max_directional_risk_r: float = 2.5,
                       correlation_threshold: float = 0.8) -> dict:
    """Evaluate aggregate open exposure; advisory and side-effect free.

    Risk is measured in R units. Positions without an explicit `risk_r` are
    conservatively counted as 1R and flagged as `assumed_1R`.
    """
    orders = [copy.deepcopy(o) for o in (open_orders or [])
              if isinstance(o, dict)
              and o.get("status", "open") in ("open", "pending")]
    assumed = 0
    for o in orders:
        if _num(o.get("risk_r")) and float(o["risk_r"]) > 0:
            o["risk_r"] = float(o["risk_r"])
        else:
            o["risk_r"] = 1.0
            o["risk_r_source"] = "assumed_1R"
            assumed += 1
    include_proposed = isinstance(proposed, dict)
    if include_proposed:
        p = copy.deepcopy(proposed)
        if _num(p.get("risk_r")) and float(p["risk_r"]) > 0:
            p["risk_r"] = float(p["risk_r"])
        else:
            p["risk_r"] = 1.0
            p["risk_r_source"] = "assumed_1R"
            assumed += 1
        p["_proposed"] = True
        orders.append(p)
    aggregate = round(sum(o["risk_r"] for o in orders), 4)
    by_currency: dict[str, float] = {}
    by_direction: dict[str, float] = {"long": 0.0, "short": 0.0}
    by_symbol: dict[str, float] = {}
    for o in orders:
        sym = str(o.get("symbol") or "UNKNOWN").upper()
        side = str(o.get("side") or "").lower()
        direction = "long" if side == "buy" else "short" if side == "sell" else "other"
        if direction == "other":
            by_direction["other"] = by_direction.get("other", 0.0) + o["risk_r"]
        else:
            by_direction[direction] += o["risk_r"]
        by_symbol[sym] = by_symbol.get(sym, 0.0) + o["risk_r"]
        cur = _currencies(sym)
        for idx, ccy in enumerate(cur):
            sign = 1.0 if idx == 0 else -1.0
            if direction == "short":
                sign *= -1.0
            by_currency[ccy] = round(by_currency.get(ccy, 0.0) + sign * o["risk_r"], 4)
    currency_exposure = {k: round(v, 4) for k, v in sorted(by_currency.items())}
    currency_concentration = {k: round(abs(v), 4)
                              for k, v in currency_exposure.items()}
    duplicates = sorted(k for k, v in by_symbol.items()
                        if sum(1 for o in orders
                               if str(o.get("symbol") or "").upper() == k) > 1)
    correlated: list[dict] = []
    if isinstance(bars_by_symbol, dict):
        symbols = sorted(by_symbol)
        rets = {s: _returns(bars_by_symbol.get(s)) for s in symbols}
        for i, a in enumerate(symbols):
            for b in symbols[i + 1:]:
                if not rets[a] or not rets[b]:
                    continue
                corr = _correlation(rets[a], rets[b])
                if corr is not None and abs(corr) >= correlation_threshold:
                    correlated.append({"a": a, "b": b, "correlation": round(corr, 3),
                                       "severity": "high" if abs(corr) >= 0.9 else "medium"})
    flags: list[str] = []
    reasons: list[str] = []
    if aggregate > max_aggregate_risk_r:
        flags.append("aggregate_open_risk_excessive")
        reasons.append(f"aggregate {aggregate}R > {max_aggregate_risk_r}R")
    over_ccy = {k: v for k, v in currency_concentration.items()
                if v > max_currency_risk_r}
    if over_ccy:
        flags.append("currency_concentration")
        reasons.append(f"currency concentration {over_ccy} > {max_currency_risk_r}R")
    for direction in ("long", "short"):
        if by_direction[direction] > max_directional_risk_r:
            flags.append("directional_concentration")
            reasons.append(f"{direction} {by_direction[direction]}R > "
                           f"{max_directional_risk_r}R")
    if duplicates:
        flags.append("duplicate_symbol_exposure")
        reasons.append(f"duplicate symbols {duplicates}")
    if correlated:
        flags.append("correlated_instruments")
        reasons.append("correlated pairs: " + ", ".join(
            f"{c['a']}/{c['b']}={c['correlation']}" for c in correlated))
    proposed_related = []
    if include_proposed:
        psym = str(proposed.get("symbol") or "").upper()
        if psym in duplicates:
            proposed_related.append("duplicate_symbol")
        for pair in correlated:
            if psym in (pair["a"], pair["b"]):
                proposed_related.append(
                    f"correlated_with:{pair['b'] if psym == pair['a'] else pair['a']}")
        if aggregate > max_aggregate_risk_r:
            proposed_related.append("aggregate_risk")
    would_reject = bool(flags)
    return {
        "open_positions": len(open_orders or []),
        "evaluated_positions": len(orders) - (1 if include_proposed else 0),
        "proposed_included": include_proposed,
        "aggregate_risk_r": aggregate,
        "max_aggregate_risk_r": max_aggregate_risk_r,
        "by_currency": currency_exposure,
        "currency_concentration_r": currency_concentration,
        "by_direction_r": by_direction,
        "by_symbol_r": by_symbol,
        "duplicate_symbols": duplicates,
        "correlated_pairs": correlated,
        "flags": list(dict.fromkeys(flags)),
        "reasons": reasons,
        "would_reject": would_reject,
        "proposed_related_flags": proposed_related,
        "assumed_risk_r_count": assumed,
        "risk_unit": "R",
        "advisory_only": True,
        "production_change_allowed": False,
        "note": ("Portfolio diagnostic; risk_r по умолчанию 1R при отсутствии "
                 "данных. Не заменяет Risk Engine; production-лимиты не меняются."),
    }


# ── Capital growth simulation ───────────────────────────────────────────────

POLICIES = ("fixed_fractional", "conservative_equity", "volatility_adjusted",
            "drawdown_adjusted", "profit_retention")


def _policy_risk_frac(policy: str, base: float, equity: float, peak: float,
                      starting: float, trade: dict) -> float:
    if policy == "fixed_fractional":
        return base
    if policy == "conservative_equity":
        return base * 0.5
    if policy == "volatility_adjusted":
        atr_pct = trade.get("atr_pct")
        if _num(atr_pct) and float(atr_pct) > 0:
            scale = min(1.5, max(0.25, 0.005 / float(atr_pct)))
            return base * scale
        return base
    if policy == "drawdown_adjusted":
        dd_pct = max(0.0, (peak - equity) / peak * 100.0) if peak > 0 else 0.0
        return base * max(0.25, 1.0 - dd_pct / 20.0)
    if policy == "profit_retention":
        # Retain half of accumulated profits in risk sizing (conservative).
        if peak > starting:
            banked = starting + 0.5 * (peak - starting)
            return base * min(1.5, max(0.25, banked / max(equity, 1e-9)))
        return base
    raise ValueError(f"unknown policy: {policy}")


def simulate_capital_growth(trades: list[dict], *,
                            starting_balances=(100.0, 500.0, 1000.0, 10000.0),
                            policies: tuple[str, ...] = POLICIES,
                            base_risk_pct: float = 1.0,
                            max_drawdown_stop_pct: float = 25.0) -> dict:
    """Deterministic capital-growth comparison on the same trade R sequence."""
    if not isinstance(trades, list) or not trades:
        return {"ok": False, "reason": "trade sequence is empty", "policies": {},
                "complete": False, "production_change_allowed": False,
                "budget_usd": BUDGET_USD, "note": NOTE}
    for p in policies:
        if p not in POLICIES:
            return {"ok": False, "reason": f"unknown policy: {p}", "policies": {},
                    "complete": False, "note": NOTE}
    if not _num(base_risk_pct) or base_risk_pct <= 0 or base_risk_pct > 10:
        return {"ok": False, "reason": "base_risk_pct must be in (0, 10]",
                "policies": {}, "complete": False, "note": NOTE}
    rows: list[dict] = []
    missing: set[str] = set()
    for idx, t in enumerate(trades):
        if not isinstance(t, dict) or not _num(t.get("closed_r")):
            return {"ok": False, "reason": f"trade {idx} lacks numeric closed_r",
                    "policies": {}, "complete": False, "note": NOTE}
        row = copy.deepcopy(t)
        row["closed_r"] = float(row["closed_r"])
        for key in ("risk_per_lot_usd", "min_lot", "lot_step", "margin_per_lot_usd"):
            if not _num(row.get(key)) or float(row[key]) <= 0:
                missing.add(key)
        rows.append(row)
    complete = not missing
    base = float(base_risk_pct) / 100.0
    out: dict[str, list[dict]] = {}
    for policy in policies:
        runs = []
        for start in starting_balances:
            if not _num(start) or float(start) <= 0:
                return {"ok": False, "reason": "starting balances must be positive",
                        "policies": {}, "complete": False, "note": NOTE}
            equity = float(start)
            peak = equity
            ruin = False
            skipped = 0
            skipped_margin = 0
            trades_done = 0
            max_dd_pct = 0.0
            recovery_trades = 0
            since_peak = 0
            worst_streak_impact_usd = 0.0
            cur_streak_loss = 0.0
            equity_curve = [round(equity, 2)]
            for t in rows:
                if ruin:
                    break
                dd_pct = max(0.0, (peak - equity) / peak) if peak > 0 else 0.0
                max_dd_pct = max(max_dd_pct, dd_pct * 100.0)
                if dd_pct * 100.0 >= max_drawdown_stop_pct:
                    # Policy-level circuit breaker: stop new trades, no martingale.
                    skipped += 1
                    continue
                risk_frac = _policy_risk_frac(policy, base, equity, peak,
                                              float(start), t)
                if complete:
                    risk_usd = equity * risk_frac
                    raw_lots = risk_usd / float(t["risk_per_lot_usd"])
                    step = float(t["lot_step"])
                    lots = math.floor(raw_lots / step + 1e-12) * step
                    lots = round(lots, 8)
                    if lots < float(t["min_lot"]):
                        skipped += 1
                        equity_curve.append(round(equity, 2))
                        continue
                    if lots * float(t["margin_per_lot_usd"]) > equity:
                        skipped_margin += 1
                        skipped += 1
                        equity_curve.append(round(equity, 2))
                        continue
                    pnl = lots * float(t["risk_per_lot_usd"]) * t["closed_r"]
                else:
                    pnl = equity * risk_frac * t["closed_r"]
                equity += pnl
                trades_done += 1
                if pnl < 0:
                    cur_streak_loss += -pnl
                    worst_streak_impact_usd = max(worst_streak_impact_usd,
                                                  cur_streak_loss)
                else:
                    cur_streak_loss = 0.0
                if equity > peak:
                    peak = equity
                    if since_peak > recovery_trades:
                        recovery_trades = since_peak
                    since_peak = 0
                else:
                    since_peak += 1
                if equity <= 0:
                    ruin = True
                    equity = 0.0
                equity_curve.append(round(equity, 2))
            growth_pct = ((equity - float(start)) / float(start) * 100.0
                          if float(start) > 0 else 0.0)
            runs.append({
                "starting_balance": round(float(start), 2),
                "ending_equity": round(equity, 2),
                "capital_growth_usd": round(equity - float(start), 2),
                "capital_growth_pct": round(growth_pct, 2),
                "max_drawdown_pct": round(max_dd_pct, 2),
                "ruin_triggered": ruin,
                "recovery_time_trades": recovery_trades,
                "trades_executed": trades_done,
                "trades_skipped": skipped,
                "skipped_margin": skipped_margin,
                "max_consecutive_loss_impact_usd": round(worst_streak_impact_usd, 2),
                "equity_stability_pct": (round(statistics.pstdev(
                    equity_curve) / max(statistics.fmean(equity_curve), 1e-9) * 100.0, 2)
                    if len(equity_curve) > 1 and equity > 0 else None),
                "equity_curve": equity_curve,
            })
        out[policy] = runs
    return {
        "ok": True,
        "policies": out,
        "complete": complete,
        "approximate": not complete,
        "missing_inputs": sorted(missing),
        "starting_balances": [float(b) for b in starting_balances],
        "n_trades": len(rows),
        "base_risk_pct": float(base_risk_pct),
        "no_martingale": True,
        "deterministic_path_ruin_only": True,
        "production_change_allowed": False,
        "budget_usd": BUDGET_USD,
        "note": ("Сравнение risk-политик на одной последовательности сделок; "
                 "риск убежища — детерминированный факт пути, не вероятность. "
                 "Без instrument specs (min lot/contract/margin) результат "
                 "помечен approximate и не является реалистичной симуляцией. " + NOTE),
    }


# ── Entry quality & calibration ─────────────────────────────────────────────

def _rr_bucket(rr: float) -> str:
    if rr < 1.5:
        return "<1.5"
    if rr < 2.5:
        return "1.5-2.5"
    return ">=2.5"


def _trend_alignment(order: dict) -> int | None:
    sig = order.get("signal") if isinstance(order.get("signal"), dict) else {}
    feats = sig.get("features") if isinstance(sig.get("features"), dict) else {}
    side = str(order.get("side") or "").lower()
    if side not in ("buy", "sell"):
        return None
    up_tokens = {"up", "bull", "bullish", "buy", "long", "trend_up", "1", "true"}
    down_tokens = {"down", "bear", "bearish", "sell", "short", "trend_down", "-1", "false"}
    seen = 0
    aligned = 0
    for key in ("trend_h4", "trend_d1", "trend_w1"):
        token = str(feats.get(key) or "").lower()
        if token in up_tokens:
            seen += 1
            aligned += int(side == "buy")
        elif token in down_tokens:
            seen += 1
            aligned += int(side == "sell")
    return aligned if seen else None


def entry_quality_report(snapshot: dict | None, *, min_trades: int = MIN_SAMPLE,
                         n_buckets: int = 5) -> dict:
    """Measure entry quality objectively from closed paper trades.

    Heuristic `score`/RR are never treated as probabilities. Calibration
    (reliability/Brier/ECE) is only computed when trades carry a declared
    probability field; otherwise the report says calibration is not possible.
    """
    orders = _closed_orders(snapshot)
    if orders is None:
        return {"ok": False, "reason": "invalid_snapshot", "n": 0,
                "calibration_possible": False, "score_is_not_probability": True,
                "note": NOTE}
    rows = []
    for o in orders:
        rr = o.get("rr")
        if not _num(rr):
            entry, stop, tp = o.get("entry"), o.get("stop"), o.get("tp")
            if _num(entry) and _num(stop) and _num(tp) and float(entry) != float(stop):
                rr = abs(float(tp) - float(entry)) / abs(float(entry) - float(stop))
            else:
                rr = None
        sig = o.get("signal") if isinstance(o.get("signal"), dict) else {}
        prob = sig.get("calibrated_probability")
        if not _num(prob):
            prob = sig.get("probability")
        if _num(prob) and not (0.0 <= float(prob) <= 1.0):
            prob = None
        score = sig.get("quality_score")
        if not _num(score):
            dq = o.get("data_quality")
            if isinstance(dq, dict) and _num(dq.get("score")):
                score = dq.get("score")
        rows.append({
            "win": float(o["closed_r"]) > 0,
            "closed_r": float(o["closed_r"]),
            "rr": float(rr) if _num(rr) else None,
            "rr_bucket": _rr_bucket(float(rr)) if _num(rr) else "unknown",
            "alignment": _trend_alignment(o),
            "score": float(score) if _num(score) else None,
            "probability": float(prob) if _num(prob) else None,
            "symbol": str(o.get("symbol") or ""),
        })
    n = len(rows)
    by_rr: dict[str, dict] = {}
    for bucket in ("<1.5", "1.5-2.5", ">=2.5", "unknown"):
        subset = [r for r in rows if r["rr_bucket"] == bucket]
        if not subset:
            continue
        wins = sum(1 for r in subset if r["win"])
        lo, hi = wilson(wins, len(subset))
        by_rr[bucket] = {
            "n": len(subset), "wins": wins,
            "winrate_pct": round(100.0 * wins / len(subset), 2),
            "wilson_95": [round(lo * 100.0, 1), round(hi * 100.0, 1)],
            "avg_r": round(statistics.fmean(r["closed_r"] for r in subset), 4),
        }
    alignment_rows: dict[str, dict] = {}
    for key in ("0", "1", "2", "3", "unknown"):
        subset = [r for r in rows
                  if (key == "unknown" and r["alignment"] is None)
                  or (key != "unknown" and r["alignment"] == int(key))]
        if not subset:
            continue
        alignment_rows[key] = {
            "n": len(subset),
            "winrate_pct": round(100.0 * sum(1 for r in subset if r["win"]) / len(subset), 2),
            "avg_r": round(statistics.fmean(r["closed_r"] for r in subset), 4),
        }
    declared = [r for r in rows if r["probability"] is not None]
    calibration_possible = n >= min_trades and len(declared) >= min_trades
    reliability = []
    brier = None
    calibration_error = None
    if calibration_possible:
        bins: dict[int, list[tuple[float, int]]] = {}
        briers = []
        for r in declared:
            b = max(0, min(9, int(r["probability"] * 10)))
            bins.setdefault(b, []).append((r["probability"], int(r["win"])))
            briers.append((r["probability"] - int(r["win"])) ** 2)
        for b in sorted(bins):
            items = bins[b]
            hits = sum(y for _p, y in items)
            lo, hi = wilson(hits, len(items))
            mean_p = statistics.fmean(p for p, _y in items)
            reliability.append({
                "bin": f"{b * 10}-{(b + 1) * 10}",
                "declared_mean_pct": round(mean_p * 100.0, 1),
                "observed_pct": round(100.0 * hits / len(items), 1),
                "n": len(items),
                "wilson_95": [round(lo * 100.0, 1), round(hi * 100.0, 1)],
            })
        brier = round(statistics.fmean(briers), 5)
        total_declared = len(declared)
        calibration_error = round(sum(
            abs(row["observed_pct"] - row["declared_mean_pct"]) * row["n"]
            for row in reliability) / total_declared, 2)
    status = ("CALIBRATION_COMPUTED" if calibration_possible else
              "INSUFFICIENT_DATA" if n < min_trades else
              "NO_DECLARED_PROBABILITY")
    return {
        "ok": True,
        "n": n,
        "sample_sufficient": n >= min_trades,
        "calibration_possible": calibration_possible,
        "calibration_status": status,
        "calibration_reason": (
            None if calibration_possible else
            f"закрытых сделок {n} < {min_trades}" if n < min_trades else
            "сигналы не содержат объявленной вероятности; heuristic score не является probability"),
        "brier_score": brier,
        "expected_calibration_error_pct": calibration_error,
        "reliability_diagram": reliability,
        "by_rr_bucket": by_rr,
        "by_trend_alignment": alignment_rows,
        "n_declared_probability": len(declared),
        "score_is_not_probability": True,
        "production_change_allowed": False,
        "note": ("Entry-quality метрики считаются только по закрытым paper-сделкам; "
                 "score/RR — эвристики, не вероятность. " + NOTE),
    }


# ── Trade management comparison (reuse reversal_lab.payoff) ─────────────────

def compare_exit_policies(bars: list[dict], signals: list[dict], symbol: str, *,
                          tp: float = 2.0, sl: float = 1.0, horizon: int = 60,
                          trail: float = 1.5, time_horizon: int = 12,
                          cost_mult: float = 1.0, atr_p: int = 14,
                          min_sample: int = MIN_SAMPLE) -> dict:
    """Compare exit policies on identical entry signals (ATR units, paper-only)."""
    clean = si._valid_bars(bars)
    if clean is None or not isinstance(signals, list) or not signals:
        return {"ok": False, "reason": "insufficient_or_invalid_bars_or_signals",
                "production_change_allowed": False, "note": NOTE}
    sym = str(symbol or "").upper()
    if sym not in reversal_lab.SPECS:
        return {"ok": False, "reason": f"unknown instrument specs: {sym}",
                "production_change_allowed": False, "note": NOTE}
    variants = {
        "fixed_tp_sl": {"tp": tp, "sl": sl, "horizon": horizon, "trail": None},
        "trailing_stop": {"tp": 0, "sl": sl, "horizon": horizon, "trail": trail},
        "time_based_exit": {"tp": 0, "sl": sl, "horizon": time_horizon, "trail": None},
    }
    out: dict[str, dict] = {}
    for name, cfg in variants.items():
        agg = reversal_lab.payoff(clean, copy.deepcopy(signals), sym,
                                  cfg["tp"], cfg["sl"], cfg["horizon"],
                                  trail=cfg["trail"], cost_mult=cost_mult,
                                  atr_p=atr_p)
        out[name] = (agg if agg else {"n": 0, "exp_atr": None})
        out[name]["sample_sufficient"] = bool(agg and agg.get("n", 0) >= min_sample)
        out[name]["config"] = cfg
    unsupported = {
        "multiple_tp_levels": "нет исполнения частичных целей в OHLC-движке",
        "partial_profit_taking": "требует intrabar path assumptions; не доказано",
        "break_even_movement": "не реализовано в reversal_lab.payoff",
        "structure_based_exit": "требует отдельного тестируемого правила структуры",
        "volatility_based_exit": "не реализовано в reversal_lab.payoff",
    }
    return {
        "ok": True,
        "symbol": sym, "signals": len(signals),
        "unit": "ATR_R", "policies": out,
        "unsupported_policies": unsupported,
        "same_entry_signals": True,
        "isolates_exit_logic": True,
        "cost_mult": cost_mult, "costs_measured": False,
        "production_change_allowed": False,
        "note": ("Сравнение exit-политик на одних и тех же входах; оценочные "
                 "издержки measured=false; intrabar неопределённость и partial "
                 "fills не доказаны. " + NOTE),
    }


# ── Governance registry ─────────────────────────────────────────────────────

_GOVERNANCE_REQUIRED = (
    "strategy", "change_description", "previous_config", "new_config",
    "reason", "supporting_experiment", "validation_result",
)


def governance_preflight(change: dict) -> dict:
    """Advisory preflight for a proposed governance change; never activates it.

    Reports missing recommended review evidence (`supporting_run_id`,
    rollback config, test names, OOS reference, explicit cost provenance) as
    warnings without blocking registration of legacy-shaped paper proposals.
    """
    if not isinstance(change, dict):
        return {
            "ok": False, "ready_for_human_review": False,
            "errors": ["change must be an object"], "warnings": [],
            "missing_recommended": [],
            "production_change_allowed": False,
            "auto_activation_allowed": False, "requires_human_review": True,
        }
    errors: list[str] = []
    missing = [key for key in _GOVERNANCE_REQUIRED
               if change.get(key) in (None, "", [], {})]
    if missing:
        errors.append("missing governance fields: " + ", ".join(missing))
    strategy = str(change.get("strategy") or "").strip().lower()
    if strategy and strategy not in si.SUPPORTED_STRATEGIES:
        errors.append(f"unknown strategy: {strategy!r}")
    activation = str(change.get("activation_status") or "PROPOSED_NOT_APPLIED")
    if activation not in ALLOWED_ACTIVATION:
        errors.append(f"activation_status {activation!r} forbidden; allowed: "
                      f"{', '.join(ALLOWED_ACTIVATION)}")
    if "HOLDOUT" in json.dumps(change, ensure_ascii=False, default=str).upper():
        errors.append("sealed HOLDOUT запрещён в governance")

    warnings: list[str] = []
    missing_recommended: list[str] = []
    if not change.get("supporting_run_id"):
        warnings.append("missing_supporting_run_id")
        missing_recommended.append("supporting_run_id")
    if not change.get("rollback_config"):
        warnings.append("missing_rollback_config")
        missing_recommended.append("rollback_config")
    test_names = change.get("test_names")
    if not isinstance(test_names, list) or not test_names:
        warnings.append("missing_test_names")
        missing_recommended.append("test_names")
    validation_text = " ".join(str(change.get(k) or "") for k in (
        "validation_result", "supporting_experiment")).lower()
    if not any(token in validation_text for token in (
            "oos", "out_of_sample", "out-of-sample", "out of sample")):
        warnings.append("missing_oos_validation_reference")
        missing_recommended.append("oos_validation_reference")
    costs_measured = change.get("costs_measured")
    if costs_measured is None:
        warnings.append("costs_measured_not_declared")
        missing_recommended.append("costs_measured")
    elif costs_measured is False:
        warnings.append("costs_are_assumptions_measured_false")
    elif costs_measured is not True:
        errors.append("costs_measured must be boolean")
    elif not change.get("costs_source"):
        warnings.append("costs_measured_true_requires_source")
        missing_recommended.append("costs_source")
    blocking = [item for item in warnings
                if item != "costs_are_assumptions_measured_false"]
    return {
        "ok": not errors,
        "ready_for_human_review": not errors and not blocking,
        "errors": errors,
        "warnings": warnings,
        "missing_recommended": missing_recommended,
        "production_change_allowed": False,
        "auto_activation_allowed": False,
        "requires_human_review": True,
        "note": ("Advisory preflight only; не активирует изменение. "
                 "Любая активация через реестр запрещена."),
    }


def load_governance(path: Path | None = None) -> list[dict]:
    target = Path(path) if path is not None else GOVERNANCE_FILE
    if not target.is_file():
        return []
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"governance registry is unreadable: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("changes"), list):
        raise ValueError("governance registry has invalid schema")
    return copy.deepcopy(raw["changes"])


def register_governance_change(change: dict, path: Path | None = None,
                               now=None) -> dict:
    """Append an immutable governance record; never activates production change."""
    if not isinstance(change, dict):
        return {"ok": False, "reason": "change must be an object"}
    missing = [k for k in _GOVERNANCE_REQUIRED
               if change.get(k) in (None, "", [], {})]
    if missing:
        return {"ok": False, "reason": f"missing governance fields: {', '.join(missing)}"}
    strat = str(change["strategy"]).strip().lower()
    if strat not in si.SUPPORTED_STRATEGIES:
        return {"ok": False, "reason": f"unknown strategy: {strat!r}"}
    activation = str(change.get("activation_status") or "PROPOSED_NOT_APPLIED")
    if activation not in ALLOWED_ACTIVATION:
        return {"ok": False,
                "reason": f"activation_status {activation!r} forbidden; allowed: "
                          f"{', '.join(ALLOWED_ACTIVATION)}"}
    if "HOLDOUT" in json.dumps(change, ensure_ascii=False, default=str).upper():
        return {"ok": False, "reason": "sealed HOLDOUT запрещён в governance"}
    version_id = str(change.get("version_id") or "").strip() or _hash_id(
        "V", {"strategy": strat, "prev": change["previous_config"],
              "new": change["new_config"], "reason": change["reason"]})
    record = copy.deepcopy(change)
    record.update({
        "version_id": version_id, "strategy": strat,
        "strategy_version": si.strategy_version(strat),
        "activation_status": activation,
        "production_change_allowed": False,
        "preflight": governance_preflight(change),
        "created_at": _now(now),
    })
    target = Path(path) if path is not None else GOVERNANCE_FILE
    try:
        rows = load_governance(target)
    except ValueError as exc:
        return {"ok": False, "reason": str(exc)}
    comparable = ("strategy", "change_description", "previous_config", "new_config",
                  "reason", "supporting_experiment", "validation_result",
                  "activation_status")
    for existing in rows:
        if existing.get("version_id") != version_id:
            continue
        if all(existing.get(k) == record.get(k) for k in comparable):
            return {"ok": True, "duplicate": True, "change": existing}
        return {"ok": False, "reason": "version_id уже существует с другим содержимым"}
    rows.append(record)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".gov-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"changes": rows}, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
    except OSError as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return {"ok": False, "reason": f"governance write failed: {exc}"}
    return {"ok": True, "duplicate": False, "change": record}


# ── Oracle research feedback ────────────────────────────────────────────────

def oracle_feedback(single_snapshot: dict | None = None,
                    lot_snapshot: dict | None = None, *,
                    experiments: list[dict] | None = None,
                    previous_recommendations: list[dict] | None = None) -> dict:
    """Evidence-classified research feedback; AI never gains order authority."""
    facts: list[dict] = []
    findings: list[dict] = []
    hypotheses: list[dict] = []
    recommendations: list[dict] = []
    assumptions: list[dict] = []
    snapshots = {"single_entry": single_snapshot,
                 "lot_acceleration": lot_snapshot}
    for strategy, snap in snapshots.items():
        if not isinstance(snap, dict):
            facts.append({"id": _hash_id("F", {"s": strategy, "k": "missing"}),
                          "strategy": strategy, "statement": "paper snapshot отсутствует",
                          "source": "paper_snapshot"})
            recommendations.append({
                "id": _hash_id("R", {"s": strategy, "k": "collect"}),
                "strategy": strategy,
                "statement": f"{strategy}: получить read-only paper snapshot",
                "evidence_ids": [facts[-1]["id"]],
                "category": "RECOMMENDATION",
                "production_change_allowed": False,
            })
            continue
        diag = si.account_diagnostics(snap, n_boot=300)
        verdict = diag["verdict"]
        facts.append({
            "id": _hash_id("F", {"s": strategy, "n": diag["n"],
                                 "r": diag.get("avg_r")}),
            "strategy": strategy,
            "statement": (f"{strategy}: n={diag['n']}, avg_r={diag.get('avg_r')}, "
                          f"winrate={diag.get('winrate_pct')}%, PF={diag.get('profit_factor')}"),
            "source": "paper_snapshot+strategy_intelligence.account_diagnostics",
        })
        if diag["sample_sufficient"]:
            findings.append({
                "id": _hash_id("S", {"s": strategy, "v": verdict}),
                "strategy": strategy, "verdict": verdict,
                "statement": f"{strategy}: {verdict}; costs_measured={diag.get('costs_measured')}",
                "evidence_ids": [facts[-1]["id"]],
            })
        else:
            hypotheses.append({
                "id": _hash_id("H", {"s": strategy, "k": "sample"}),
                "strategy": strategy,
                "statement": f"{strategy}: набрать >= {MIN_SAMPLE} закрытых paper-сделок",
                "evidence_ids": [facts[-1]["id"]],
            })
            recommendations.append({
                "id": _hash_id("R", {"s": strategy, "k": "forward"}),
                "strategy": strategy,
                "statement": f"{strategy}: продолжать forward paper наблюдение без настройки",
                "evidence_ids": [facts[-1]["id"]],
                "category": "RECOMMENDATION",
                "production_change_allowed": False,
            })
        deg = degradation_monitor(snap)
        if deg["state"] != "HEALTHY":
            hypotheses.append({
                "id": _hash_id("H", {"s": strategy, "d": deg["state"]}),
                "strategy": strategy,
                "statement": f"{strategy}: degradation={deg['state']} "
                             f"({', '.join(deg['reasons']) or ', '.join(deg['flags'])})",
                "evidence_ids": [facts[-1]["id"]],
            })
        if diag.get("avg_r") is not None and diag["avg_r"] <= 0 and diag["sample_sufficient"]:
            recommendations.append({
                "id": _hash_id("R", {"s": strategy, "k": "cost"}),
                "strategy": strategy,
                "statement": (f"{strategy}: проверить издержки/правило входа "
                              "парным экспериментом; production не менять"),
                "evidence_ids": [facts[-1]["id"]],
                "category": "RECOMMENDATION",
                "production_change_allowed": False,
            })
    exp_rows = list(experiments or [])
    if isinstance(single_snapshot, dict) and isinstance(lot_snapshot, dict):
        cmp = si.compare_accounts(single_snapshot, lot_snapshot, n_boot=300)
        facts.append({
            "id": _hash_id("F", {"cmp": cmp["verdict"],
                                 "win": cmp.get("common_window")}),
            "strategy": "cross_strategy",
            "statement": (f"Comparison: {cmp['verdict']}, "
                          f"leader_by_avg_r={cmp.get('leader_by_avg_r')}, "
                          f"same_symbols={cmp.get('same_symbols')}"),
            "source": "strategy_intelligence.compare_accounts",
        })
        findings.append({
            "id": _hash_id("S", {"cmp": cmp["verdict"]}),
            "strategy": "cross_strategy", "verdict": cmp["verdict"],
            "statement": cmp["note"], "evidence_ids": [facts[-1]["id"]],
        })
    if exp_rows:
        facts.append({
            "id": _hash_id("F", {"exp": len(exp_rows)}),
            "strategy": "cross_strategy",
            "statement": f"Зарегистрировано экспериментов: {len(exp_rows)}",
            "source": "strategy_intelligence.experiment_registry",
        })
    else:
        assumptions.append({
            "id": _hash_id("A", {"k": "experiments"}),
            "statement": "Зарегистрированных экспериментов нет; выводы ограничены paper-наблюдением.",
            "category": "UNVERIFIED_ASSUMPTION",
        })
    assumptions.extend([
        {"id": _hash_id("A", {"k": "costs"}),
         "statement": "Издержки оценочные (costs_measured=false); spread/slippage/swap не измерены.",
         "category": "UNVERIFIED_ASSUMPTION"},
        {"id": _hash_id("A", {"k": "data"}),
         "statement": "H1 timestamp провайдеров консервативно трактуется как bar-open; "
                      "bid/ask/partial fills не доказаны.",
         "category": "UNVERIFIED_ASSUMPTION"},
    ])
    tracking = {"available": False,
                "reason": "history of previous recommendations with before/after metrics "
                          "is required to track improvement"}
    if isinstance(previous_recommendations, list) and previous_recommendations:
        tracked = []
        for rec in previous_recommendations:
            if not isinstance(rec, dict):
                continue
            before, after = rec.get("metric_before"), rec.get("metric_after")
            if _num(before) and _num(after):
                tracked.append({
                    "recommendation_id": rec.get("recommendation_id") or rec.get("id"),
                    "metric_before": before, "metric_after": after,
                    "improved": float(after) > float(before),
                })
        if tracked:
            tracking = {"available": True, "items": tracked}
    return {
        "ok": True,
        "authority": "deterministic_engine",
        "ai_order_authority": False,
        "production_change_allowed": False,
        "budget_usd": BUDGET_USD,
        "categories": {
            "observed_facts": facts,
            "statistical_findings": findings,
            "hypotheses": hypotheses,
            "recommendations": recommendations,
            "unverified_assumptions": assumptions,
        },
        "recommendation_tracking": tracking,
        "note": ("Oracle feedback — не факты автоматически: каждая рекомендация "
                 "имеет evidence_ids и не меняет production. " + NOTE),
    }
