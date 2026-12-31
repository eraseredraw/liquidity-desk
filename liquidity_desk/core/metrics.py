"""metrics.py — shared, deterministic research metrics and session analysis.

One definition of expectancy, profit factor, drawdown, Sharpe, Sortino,
exposure and session/strategy/regime breakdown for paper, shadow and research
layers. Never implies validated profitability: every summary carries
``costs_measured``, ``independently_validated=False`` and sample-size verdicts.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone

MIN_SAMPLE = 30
H1_BARS_PER_YEAR = 24 * 365
MFE_MAE_CONVENTION = "positive_magnitude_in_R"
CAVEATS = (
    "paper_or_shadow_diagnostics_only",
    "no_independent_oos_validation",
    "costs_measured_false_unless_operator_export",
    "mfe_mae_positive_magnitude_in_R_from_real_closed_bars_only",
)


def session_of(timestamp) -> str | None:
    """UTC session bucket of an integer epoch or ISO-8601 timestamp."""
    if timestamp is None:
        return None
    hour = None
    if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
        if math.isfinite(float(timestamp)):
            hour = datetime.fromtimestamp(float(timestamp), timezone.utc).hour
    elif isinstance(timestamp, str):
        try:
            hour = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).hour
        except ValueError:
            return None
    if hour is None:
        return None
    if 0 <= hour < 6:
        return "asia"
    if 6 <= hour < 12:
        return "europe"
    if 12 <= hour < 16:
        return "europe_us_overlap"
    if 16 <= hour < 21:
        return "us"
    return "rolling"


def _num(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def max_drawdown(series: list[float]) -> float:
    """Maximum peak-to-trough decline of a cumulative series (positive number)."""
    peak = -math.inf
    worst = 0.0
    for value in series:
        peak = max(peak, value)
        if peak > 0:
            worst = max(worst, (peak - value) / peak)
        else:
            worst = max(worst, peak - value)
    return round(worst, 6)


def sharpe_sortino(returns: list[float], *, periods_per_year: float | None = None,
                   risk_free: float = 0.0) -> dict:
    """Sharpe and Sortino from a sequence of period returns or R multiples.

    ``periods_per_year=None`` (default for per-trade R) leaves the ratio
    unannualized; pass ``H1_BARS_PER_YEAR`` for hourly equity returns.
    """
    vals = [v for v in (_num(x) for x in returns) if v is not None]
    n = len(vals)
    if n < 2:
        return {"n": n, "sharpe": None, "sortino": None, "mean": None,
                "stdev": None, "downside_dev": None}
    mean = statistics.fmean(vals) - risk_free
    stdev = statistics.stdev(vals)
    downside = math.sqrt(statistics.fmean(min(v - risk_free, 0.0) ** 2 for v in vals))
    scale = math.sqrt(float(periods_per_year)) if periods_per_year else 1.0
    return {
        "n": n,
        "sharpe": round(mean / stdev * scale, 4) if stdev > 0 else None,
        "sortino": round(mean / downside * scale, 4) if downside > 0 else None,
        "mean": round(mean, 6),
        "stdev": round(stdev, 6),
        "downside_dev": round(downside, 6),
    }


def _group_stats(groups: dict[str, list[dict]]) -> dict:
    out = {}
    for label, rows in sorted(groups.items()):
        rs = [r["net_r"] for r in rows if r.get("net_r") is not None]
        wins = sum(1 for v in rs if v > 0)
        out[label] = {
            "n": len(rs),
            "expectancy_r": round(statistics.fmean(rs), 4) if rs else None,
            "win_rate": round(wins / len(rs), 4) if rs else None,
        }
    return out


def summarize_trades(trades: list[dict], *, periods_per_year: float | None = None) -> dict:
    """Canonical trade-level metrics with honest sample-size limits."""
    clean = []
    for t in trades or []:
        if not isinstance(t, dict):
            continue
        net_r = _num(t.get("net_r"))
        if net_r is None:
            continue
        row = dict(t)
        row["net_r"] = net_r
        ts = t.get("entry_ts") or t.get("closed_at") or t.get("exit_ts")
        if not row.get("session"):
            row["session"] = session_of(ts) or "unknown"
        clean.append(row)
    n = len(clean)
    rs = [r["net_r"] for r in clean]
    usd = [v for v in (_num(r.get("net_usd")) for r in clean) if v is not None]
    wins = [v for v in rs if v > 0]
    losses = [v for v in rs if v < 0]
    gross_win, gross_loss = sum(wins), abs(sum(losses))
    cum_r = []
    total = 0.0
    peak_r = dd_r = 0.0
    for v in rs:
        total += v
        cum_r.append(total)
        peak_r = max(peak_r, total)
        dd_r = max(dd_r, peak_r - total)
    cum_usd = []
    total_usd = 0.0
    peak_usd = dd_usd = 0.0
    for v in usd:
        total_usd += v
        cum_usd.append(total_usd)
        peak_usd = max(peak_usd, total_usd)
        dd_usd = max(dd_usd, peak_usd - total_usd)
    streak = max_streak = 0
    for v in rs:
        if v <= 0:
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0
    bars = [_num(r.get("bars_in_market")) for r in clean]
    bars = [b for b in bars if b is not None and b > 0]
    mfe = [v for v in (_num(r.get("mfe_r")) for r in clean) if v is not None]
    mae = [v for v in (_num(r.get("mae_r")) for r in clean) if v is not None]
    days = [v for v in (_num(r.get("holding_days")) for r in clean) if v is not None]
    costs_r = [v for v in (_num(r.get("cost_r")) for r in clean) if v is not None]
    if n == 0:
        verdict = "NO_TRADES"
    elif n < MIN_SAMPLE:
        verdict = "INSUFFICIENT_SAMPLE"
    elif statistics.fmean(rs) > 0 and (max(cum_r) - min(cum_r)) > 0:
        verdict = "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED"
    else:
        verdict = "NO_EDGE_PROVEN_PAPER_ONLY"
    by_session = _group_stats(defaultdict(list, {
        k: [r for r in clean if r["session"] == k]
        for k in sorted({r["session"] for r in clean})}))
    by_strategy = _group_stats(defaultdict(list, {
        k: [r for r in clean if r.get("strategy") == k]
        for k in sorted({str(r.get("strategy") or "unknown") for r in clean})}))
    by_regime = _group_stats(defaultdict(list, {
        k: [r for r in clean if r.get("regime") == k]
        for k in sorted({str(r.get("regime") or "unknown") for r in clean})}))
    return {
        "n": n,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / n, 4) if n else None,
        "expectancy_r": round(statistics.fmean(rs), 4) if n else None,
        "total_r": round(sum(rs), 4) if n else None,
        "profit_factor": round(gross_win / gross_loss, 4) if gross_loss > 0 else None,
        "net_usd": round(sum(usd), 2) if usd else None,
        "max_drawdown_r": round(dd_r, 4) if cum_r else None,
        "max_drawdown_pct": max_drawdown([0.0] + cum_r) if cum_r else None,
        "max_drawdown_usd": round(dd_usd, 2) if cum_usd else None,
        "consecutive_losses_max": max_streak,
        "avg_win_r": round(statistics.fmean(wins), 4) if wins else None,
        "avg_loss_r": round(statistics.fmean(losses), 4) if losses else None,
        "mfe_r_mean": round(statistics.fmean(mfe), 4) if mfe else None,
        "mae_r_mean": round(statistics.fmean(mae), 4) if mae else None,
        "mfe_mae_observations": min(len(mfe), len(mae)),
        "mfe_mae_convention": MFE_MAE_CONVENTION,
        "holding_days_mean": round(statistics.fmean(days), 4) if days else None,
        "cost_r_total": round(sum(costs_r), 4) if costs_r else None,
        "sharpe": sharpe_sortino(rs, periods_per_year=periods_per_year),
        "exposure_bars": sum(bars) if bars else None,
        "by_session": by_session,
        "by_strategy": by_strategy,
        "by_regime": by_regime,
        "costs_measured": all(bool(r.get("costs_measured", False)) for r in clean) and n > 0,
        "independently_validated": False,
        "min_sample": MIN_SAMPLE,
        "sufficient_sample": n >= MIN_SAMPLE,
        "verdict": verdict,
        "caveats": list(CAVEATS),
    }


def equity_metrics(points: list, *, periods_per_year: float | None = H1_BARS_PER_YEAR) -> dict:
    """Equity-curve returns, Sharpe/Sortino, drawdown and time-in-market."""
    equities, in_market = [], []
    for p in points or []:
        if isinstance(p, dict):
            value = _num(p.get("equity"))
            flag = p.get("in_market")
            if flag is not None:
                in_market.append(bool(flag))
        else:
            value = _num(p)
        if value is None or value <= 0:
            raise ValueError("equity points must be finite positive numbers")
        equities.append(value)
    if len(equities) < 2:
        return {"n": len(equities), "period_returns": 0, "total_return_pct": None,
                "max_drawdown_pct": None, "sharpe": None, "sortino": None,
                "exposure_pct": None}
    returns = [(equities[i] / equities[i - 1] - 1.0) for i in range(1, len(equities))]
    ss = sharpe_sortino(returns, periods_per_year=periods_per_year)
    return {
        "n": len(equities),
        "period_returns": len(returns),
        "total_return_pct": round((equities[-1] / equities[0] - 1.0) * 100, 4),
        "max_drawdown_pct": round(max_drawdown(equities) * 100, 4),
        "sharpe": ss["sharpe"],
        "sortino": ss["sortino"],
        "exposure_pct": (round(statistics.fmean(in_market) * 100, 2)
                         if in_market else None),
        "independently_validated": False,
    }


def from_paper_orders(orders: list[dict]) -> list[dict]:
    """Adapt closed paper orders to the canonical trade metrics schema."""
    out = []
    for o in orders or []:
        if not isinstance(o, dict) or o.get("status") != "closed":
            continue
        net_r = _num(o.get("closed_r"))
        if net_r is None:
            continue
        opened = o.get("opened_at") or o.get("created_at")
        closed = o.get("closed_at")
        ts = None
        for candidate in (closed, opened):
            if candidate is None:
                continue
            if isinstance(candidate, (int, float)):
                ts = candidate
                break
            try:
                ts = datetime.fromisoformat(str(candidate).replace("Z", "+00:00")).timestamp()
                break
            except ValueError:
                continue
        out.append({
            "signal_id": o.get("signal_id"),
            "symbol": o.get("symbol"),
            "strategy": o.get("strategy"),
            "entry_ts": opened,
            "exit_ts": closed,
            "session": session_of(ts),
            "net_r": net_r,
            "gross_r": _num(o.get("gross_r")),
            "cost_r": _num(o.get("cost_r")),
            "net_usd": _num(o.get("pnl_usd")),
            "costs_measured": bool(o.get("costs_measured", False)),
            "bars_in_market": _num(o.get("bars_in_market")),
            "holding_days": _num(o.get("holding_days")),
            "mfe_r": _num(o.get("mfe_r")),
            "mae_r": _num(o.get("mae_r")),
            "mfe_mae_source": o.get("mfe_mae_source"),
            "close_reason": o.get("close_reason"),
        })
    return out


def from_shadow_observations(observations) -> list[dict]:
    """Adapt evaluated shadow observations to the canonical schema (gross R)."""
    rows = observations.values() if isinstance(observations, dict) else observations
    out = []
    for rec in rows or []:
        if not isinstance(rec, dict):
            continue
        outcome = rec.get("outcome")
        if not isinstance(outcome, dict):
            continue
        snap = rec.get("snapshot") or {}
        # A barrier hit realizes its barrier R, not the barrier bar's close.
        net_r = outcome.get("final_close_r")
        if outcome.get("outcome") == "tp_hit":
            target_r = _num(outcome.get("target_r"))
            if target_r is not None:
                net_r = target_r
        elif outcome.get("outcome") == "sl_hit":
            net_r = -1.0
        out.append({
            "signal_id": rec.get("signal_id"),
            "symbol": snap.get("symbol"),
            "strategy": snap.get("strategy"),
            "regime": (snap.get("regime") or {}).get("regime")
            if isinstance(snap.get("regime"), dict) else None,
            "entry_ts": snap.get("source_timestamp") or snap.get("bar_time"),
            "session": snap.get("session") or session_of(
                snap.get("source_timestamp") or snap.get("bar_time")),
            "net_r": net_r,
            "bars_in_market": outcome.get("bars_evaluated"),
            "mfe_r": outcome.get("mfe_r"),
            "mae_r": outcome.get("mae_r"),
            "outcome": outcome.get("outcome"),
            "costs_measured": False,
        })
    return out


def combined_report(paper_orders: list[dict] | None = None,
                    shadow_observations=None,
                    equity_points: list | None = None) -> dict:
    """One shared summary across paper and shadow, with explicit caveats."""
    from liquidity_desk.core.exit_diagnostics import exit_efficiency, open_order_excursions
    paper_rows = from_paper_orders(paper_orders)
    paper = summarize_trades(paper_rows)
    shadow = summarize_trades(from_shadow_observations(shadow_observations))
    return {
        "paper": paper,
        "shadow": shadow,
        "exit_efficiency": exit_efficiency(paper_rows),
        "open_order_excursions": open_order_excursions(paper_orders),
        "equity": equity_metrics(equity_points) if equity_points else None,
        "shared_definitions": True,
        "mfe_mae_convention": MFE_MAE_CONVENTION,
        "min_sample": MIN_SAMPLE,
        "independently_validated": False,
        "no_order_execution_in_shadow": True,
        "caveats": list(CAVEATS),
    }
