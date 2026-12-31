"""lifecycle_audit.py — read-only Phase E/F lifecycle audit and growth comparison.

Two pure, deterministic diagnostics over caller-supplied snapshots (no file I/O,
no paper-state mutation, no order creation or risk-state change):

1. ``audit_paper_lifecycle`` checks field coverage and internal consistency of
   SINGLE ENTRY / LOT ACCELERATION paper orders against the documented lifecycle
   contract (entry, SL, TP, sizing, risk in account currency, R-multiple, gross
   and net PnL, cost attribution, holding time, exit reason, strategy version,
   data provenance, MFE/MAE). MFE/MAE are derived only from real ``marked_bars``;
   otherwise explicitly reported as unavailable, never fabricated.

2. ``compare_single_vs_acceleration`` runs a controlled, bounded comparison of
   fixed-fractional SINGLE ENTRY and win-gated LOT ACCELERATION over an identical
   offline closed-R sequence, same starting equity, same risk cap and same
   drawdown circuit breaker. It reports tail-risk and ruin diagnostics and flags
   disproportionate tail risk. It is a paper-only diagnostic, not validation of
   trading effectiveness.
"""
from __future__ import annotations

import statistics
from collections import Counter

from liquidity_desk.core import metrics
from liquidity_desk.research import filter_contribution as fc

REQUIRED_FIELDS = (
    "id", "opened_at", "status", "strategy", "strategy_version",
    "signal_id", "data_quality", "symbol", "side", "entry", "stop", "tp",
    "lots", "rr", "risk_pct", "risk_money", "cost_r", "cost_money",
    "costs_measured", "costs_source", "closed_at", "exit", "close_reason",
    "gross_r", "closed_r", "holding_days", "gross_pnl_usd", "pnl_usd",
)
PROVENANCE_FIELDS = ("data_quality", "signal_id", "plan_source", "hypothesis_source")
OPTIONAL_FIELDS = ("mfe_r", "mae_r", "marked_bars", "session", "regime",
                   "data_provenance", "setup_id", "execution_seq")
SEVERE_DRAWDOWN_PCT = 25.0
MIN_SAMPLE = metrics.MIN_SAMPLE

CAVEATS = (
    "read_only_diagnostic_over_caller_supplied_snapshot",
    "no_order_creation_or_risk_state_mutation",
    "no_independent_oos_validation_of_trading_effectiveness",
    "costs_measured_false_unless_validated_operator_export",
    "mfe_mae_unavailable_without_marked_bars_never_fabricated",
    "growth_comparison_is_deterministic_path_not_ruin_probability",
    "sealed_holdout_rejected",
    "budget_usd_0",
)


def _num(value) -> float | None:
    return metrics._num(value)


def _label(value) -> str:
    return str(value or "").strip().lower()


def _mfe_mae_from_bars(order: dict) -> tuple[float | None, float | None]:
    bars = order.get("marked_bars")
    entry, stop, side = _num(order.get("entry")), _num(order.get("stop")), _label(order.get("side"))
    if not isinstance(bars, list) or not bars or entry is None or stop is None or side not in ("buy", "sell"):
        return None, None
    risk = abs(entry - stop)
    if risk <= 0:
        return None, None
    mfe, mae = None, None
    for bar in bars:
        if not isinstance(bar, dict):
            continue
        high, low = _num(bar.get("high")), _num(bar.get("low"))
        if high is None or low is None:
            continue
        if side == "buy":
            fav, adv = (high - entry) / risk, (entry - low) / risk
        else:
            fav, adv = (entry - low) / risk, (high - entry) / risk
        mfe = fav if mfe is None else max(mfe, fav)
        mae = adv if mae is None else max(mae, adv)
    if mfe is None or mae is None:
        return None, None
    return round(mfe, 4), round(mae, 4)


def audit_paper_lifecycle(accounts: dict) -> dict:
    """Read-only field coverage and invariant check over paper account orders."""
    if not isinstance(accounts, dict) or not accounts:
        return {"ok": False, "status": "invalid_data",
                "reason": "нужен снимок словаря счетов {account: {'orders': [...]}}",
                "production_change_allowed": False}
    seen_ids: set[str] = set()
    anomalies: list[dict] = []
    present = Counter()
    optional_present = Counter()
    status_counts = Counter()
    mfe_mae_available = 0
    closed_orders = 0
    total_orders = 0
    per_account = {}

    for acct_name, acct in sorted(accounts.items()):
        if not isinstance(acct, dict):
            return {"ok": False, "status": "invalid_data",
                    "reason": f"счёт {acct_name} не объект",
                    "production_change_allowed": False}
        orders = acct.get("orders") or []
        if not isinstance(orders, list):
            return {"ok": False, "status": "invalid_data",
                    "reason": f"счёт {acct_name}: orders не список",
                    "production_change_allowed": False}
        for idx, order in enumerate(orders):
            if not isinstance(order, dict):
                return {"ok": False, "status": "invalid_data",
                        "reason": f"счёт {acct_name} ордер #{idx} не объект",
                        "production_change_allowed": False}
            total_orders += 1
            oid = str(order.get("id") or "").strip()
            if not oid or oid in seen_ids:
                anomalies.append({"account": acct_name, "order": oid or f"#{idx}",
                                  "code": "duplicate_or_missing_order_id"})
            else:
                seen_ids.add(oid)
            status = _label(order.get("status"))
            status_counts[status] += 1
            for field in REQUIRED_FIELDS:
                if order.get(field) is not None:
                    present[field] += 1
            for field in OPTIONAL_FIELDS:
                if order.get(field) is not None:
                    optional_present[field] += 1
            mfe, mae = _mfe_mae_from_bars(order)
            if mfe is not None and mae is not None:
                mfe_mae_available += 1
            if status != "closed":
                continue
            closed_orders += 1
            gross_r, cost_r, closed_r = (_num(order.get("gross_r")),
                                         _num(order.get("cost_r")),
                                         _num(order.get("closed_r")))
            if gross_r is None or cost_r is None or closed_r is None:
                anomalies.append({"account": acct_name, "order": oid,
                                  "code": "missing_r_attribution"})
            elif abs(closed_r - (gross_r - cost_r)) > 0.01:
                anomalies.append({"account": acct_name, "order": oid,
                                  "code": "r_attribution_mismatch",
                                  "gross_r": gross_r, "cost_r": cost_r,
                                  "closed_r": closed_r})
            if order.get("costs_measured") is True and _label(order.get("costs_source")) == "assumption":
                anomalies.append({"account": acct_name, "order": oid,
                                  "code": "assumption_marked_as_measured"})
            if _num(order.get("risk_money")) is None:
                anomalies.append({"account": acct_name, "order": oid,
                                  "code": "missing_risk_in_account_currency"})
            days = _num(order.get("holding_days"))
            if days is not None and days < 0:
                anomalies.append({"account": acct_name, "order": oid,
                                  "code": "negative_holding_days"})
            entry, stop, side = _num(order.get("entry")), _num(order.get("stop")), _label(order.get("side"))
            if entry is not None and stop is not None and side in ("buy", "sell"):
                if (side == "buy" and stop >= entry) or (side == "sell" and stop <= entry):
                    anomalies.append({"account": acct_name, "order": oid,
                                      "code": "invalid_stop_geometry"})
        per_account[acct_name] = {
            "orders_total": len(orders),
            "closed": sum(1 for o in orders if isinstance(o, dict)
                          and _label(o.get("status")) == "closed"),
        }
    denom = max(total_orders, 1)
    coverage = {field: round(present[field] / denom, 4) for field in REQUIRED_FIELDS}
    return {
        "ok": True,
        "read_only": True,
        "production_change_allowed": False,
        "budget_usd": 0.0,
        "orders_total": total_orders,
        "closed_orders": closed_orders,
        "status_counts": dict(status_counts),
        "per_account": per_account,
        "required_field_coverage": coverage,
        "overall_coverage_pct": round(100.0 * sum(present.values()) / (len(REQUIRED_FIELDS) * denom), 2),
        "missing_required_fields": [f for f in REQUIRED_FIELDS if present[f] < total_orders],
        "optional_field_presence": {f: round(optional_present[f] / denom, 4) for f in OPTIONAL_FIELDS},
        "mfe_mae_available_orders": mfe_mae_available,
        "mfe_mae_unavailable_orders": total_orders - mfe_mae_available,
        "provenance_coverage": {f: round(present[f] / denom, 4) for f in PROVENANCE_FIELDS},
        "anomalies": anomalies,
        "anomaly_counts": dict(Counter(a["code"] for a in anomalies)),
        "caveats": list(CAVEATS),
    }


def _percentiles(vals: list[float]) -> dict:
    if not vals:
        return {"n": 0, "min": None, "p25": None, "median": None,
                "p75": None, "max": None}
    ordered = sorted(vals)
    q = lambda p: round(ordered[min(len(ordered) - 1, int(p * (len(ordered) - 1)))], 4)
    return {"n": len(ordered), "min": q(0.0), "p25": q(0.25),
            "median": q(0.5), "p75": q(0.75), "max": q(1.0)}


def _simulate(rows: list[dict], *, starting_equity: float, base_risk_pct: float,
              growth_cap: float, max_risk_pct: float,
              max_drawdown_stop_pct: float, accelerate: bool) -> dict:
    equity = starting_equity
    peak = equity
    risk_frac = base_risk_pct / 100.0
    curve = [round(equity, 2)]
    pnls = []
    risk_fracs = []
    executed = 0
    skipped_dd = 0
    ruin = False
    max_dd_pct = 0.0
    max_dd_usd = 0.0
    for row in rows:
        dd_pct = max(0.0, (peak - equity) / peak) * 100.0
        max_dd_pct = max(max_dd_pct, dd_pct)
        max_dd_usd = max(max_dd_usd, peak - equity)
        if ruin or dd_pct >= max_drawdown_stop_pct:
            skipped_dd += 1
            risk_fracs.append(0.0)
            curve.append(round(equity, 2))
            continue
        pnl = equity * risk_frac * row["closed_r"]
        equity += pnl
        executed += 1
        pnls.append(round(pnl, 2))
        risk_fracs.append(risk_frac)
        if equity > peak:
            peak = equity
        if equity <= 0:
            ruin = True
            equity = 0.0
        if accelerate:
            # Win-gated anti-martingale: growth ONLY after a win, hard reset after
            # a loss, hard cap max_risk_pct. Never a martingale.
            risk_frac = (min(max_risk_pct / 100.0, risk_frac * growth_cap)
                         if pnl > 0 else base_risk_pct / 100.0)
        curve.append(round(equity, 2))
    returns = [(curve[i] / curve[i - 1] - 1.0) for i in range(1, len(curve))
               if curve[i - 1] > 0]
    ss = metrics.sharpe_sortino(returns)
    trade_ss = metrics.sharpe_sortino([r["closed_r"] for r in rows])
    net_usd = equity - starting_equity
    max_dd_pct = max(max_dd_pct, metrics.max_drawdown(curve) * 100.0)
    curve_peak = curve[0]
    for value in curve:
        curve_peak = max(curve_peak, value)
        max_dd_usd = max(max_dd_usd, curve_peak - value)
    cum_r = []
    total_r = 0.0
    peak_r = dd_r = 0.0
    streak = worst_streak = 0
    for row in rows:
        total_r += row["closed_r"]
        cum_r.append(total_r)
        peak_r = max(peak_r, total_r)
        dd_r = max(dd_r, peak_r - total_r)
        if row["closed_r"] <= 0:
            streak += 1
            worst_streak = max(worst_streak, streak)
        else:
            streak = 0
    timestamps = [fc._ts(r.get("entry_ts") or r.get("closed_at")) for r in rows]
    timestamps = [t for t in timestamps if t is not None]
    span_days = (max(timestamps) - min(timestamps)) / 86400.0 if len(timestamps) >= 2 else 0.0
    return {
        "ending_equity": round(equity, 2),
        "net_return_pct": round(net_usd / starting_equity * 100.0, 4),
        "net_usd": round(net_usd, 2),
        "max_drawdown_pct": round(max_dd_pct, 4),
        "max_drawdown_usd": round(max_dd_usd, 2),
        "recovery_factor": (round(net_usd / max_dd_usd, 4)
                            if max_dd_usd > 0 and net_usd > 0 else None),
        "expectancy_r": round(statistics.fmean([r["closed_r"] for r in rows]), 4) if rows else None,
        "profit_factor": (round(sum(r["closed_r"] for r in rows if r["closed_r"] > 0)
                                / abs(sum(r["closed_r"] for r in rows if r["closed_r"] < 0)), 4)
                          if sum(r["closed_r"] for r in rows if r["closed_r"] < 0) < 0 else None),
        "sharpe_equity_curve": ss["sharpe"],
        "sortino_equity_curve": ss["sortino"],
        "sharpe_trade_r": trade_ss["sharpe"],
        "sortino_trade_r": trade_ss["sortino"],
        "consecutive_losses_max": worst_streak,
        "capital_utilization_pct_mean": round(statistics.fmean(risk_fracs) * 100.0, 4) if risk_fracs else None,
        "capital_utilization_pct_max": round(max(risk_fracs) * 100.0, 4) if risk_fracs else None,
        "ruin_triggered": ruin,
        "severe_drawdown_triggered": max_dd_pct >= SEVERE_DRAWDOWN_PCT,
        "trades_executed": executed,
        "trades_skipped_by_dd_stop": skipped_dd,
        "trade_frequency_per_day": round(executed / span_days, 4) if span_days > 0 else None,
        "return_distribution_r": _percentiles([r["closed_r"] for r in rows]),
        "max_drawdown_r": round(dd_r, 4) if cum_r else None,
        "sufficient_sample": len(rows) >= MIN_SAMPLE,
        "equity_curve": curve,
    }


def compare_single_vs_acceleration(sequence: list[dict], *,
                                   starting_equity: float = 1000.0,
                                   base_risk_pct: float = 1.0,
                                   growth_cap: float = 1.25,
                                   max_risk_pct: float = 2.0,
                                   max_drawdown_stop_pct: float = 25.0,
                                   split=None, cost_model=None,
                                   dataset_fingerprint=None,
                                   measured_costs_validated: bool = False) -> dict:
    """Controlled, bounded SINGLE ENTRY vs LOT ACCELERATION paper diagnostic."""
    if not isinstance(sequence, list) or len(sequence) < 2:
        return {"ok": False, "status": "invalid_data",
                "reason": "нужна последовательность из >=2 закрытых сделок",
                "production_change_allowed": False}
    for label in (split, cost_model, dataset_fingerprint):
        if "holdout" in _label(label):
            return {"ok": False, "status": "holdout_rejected",
                    "reason": "sealed HOLDOUT запрещён для growth comparison",
                    "production_change_allowed": False}
    if (starting_equity <= 0 or not (0 < base_risk_pct <= max_risk_pct <= 25)
            or growth_cap < 1.0 or not (0 < max_drawdown_stop_pct <= 100)):
        return {"ok": False, "status": "invalid_parameters",
                "reason": "нужны 0<base_risk_pct<=max_risk_pct<=25, growth_cap>=1, 0<dd_stop<=100",
                "production_change_allowed": False}
    declared_map = {"split": split, "cost_model": cost_model,
                    "dataset_fingerprint": dataset_fingerprint}
    rows = []
    measured_flags = []
    for idx, raw in enumerate(sequence):
        if not isinstance(raw, dict):
            return {"ok": False, "status": "invalid_data",
                    "reason": f"сделка #{idx} не объект",
                    "production_change_allowed": False}
        for key, expected in declared_map.items():
            if expected is not None and _label(raw.get(key)) != _label(expected):
                return {"ok": False, "status": "invalid_data",
                        "reason": f"сделка #{idx}: нарушено условие идентичного среза/модели ({key})",
                        "production_change_allowed": False}
        if "holdout" in _label(raw.get("split")):
            return {"ok": False, "status": "holdout_rejected",
                    "reason": "sealed HOLDOUT запрещён для growth comparison",
                    "production_change_allowed": False}
        val = _num(raw.get("closed_r"))
        if val is None:
            return {"ok": False, "status": "invalid_data",
                    "reason": f"сделка #{idx}: нужен числовой closed_r",
                    "production_change_allowed": False}
        measured_flags.append(bool(raw.get("costs_measured", False)))
        rows.append({"closed_r": val, "entry_ts": raw.get("entry_ts"),
                     "closed_at": raw.get("closed_at"),
                     "symbol": raw.get("symbol"), "strategy": raw.get("strategy"),
                     "session": metrics.session_of(raw.get("entry_ts") or raw.get("closed_at")),
                     "regime": raw.get("regime"),
                     "net_usd": _num(raw.get("net_usd")),
                     "costs_measured": measured_flags[-1]})
    common = dict(starting_equity=starting_equity, base_risk_pct=base_risk_pct,
                  growth_cap=growth_cap, max_risk_pct=max_risk_pct,
                  max_drawdown_stop_pct=max_drawdown_stop_pct)
    single = _simulate(rows, accelerate=False, **common)
    accel = _simulate(rows, accelerate=True, **common)
    single_dd = single["max_drawdown_pct"]
    accel_dd = accel["max_drawdown_pct"]
    tail_ratio = (round(accel_dd / single_dd, 4) if single_dd > 0 else None)
    per_dd_single = (round(single["net_return_pct"] / single_dd, 4) if single_dd > 0 else None)
    per_dd_accel = (round(accel["net_return_pct"] / accel_dd, 4) if accel_dd > 0 else None)
    sum_stats = metrics.summarize_trades([{**r, "net_r": r["closed_r"]} for r in rows])
    costs_measured = bool(measured_costs_validated and all(measured_flags) and rows)
    return {
        "ok": True,
        "diagnostic_only": True,
        "production_change_allowed": False,
        "independent_validation": False,
        "no_order_execution": True,
        "no_martingale": True,
        "sealed_holdout_rejected": True,
        "costs_measured": costs_measured,
        "budget_usd": 0.0,
        "shared_context": {
            "n_trades": len(rows),
            "starting_equity": starting_equity,
            "base_risk_pct": base_risk_pct,
            "growth_cap": growth_cap,
            "max_risk_pct": max_risk_pct,
            "max_drawdown_stop_pct": max_drawdown_stop_pct,
            "split": split,
            "cost_model": cost_model,
            "dataset_fingerprint": dataset_fingerprint or "sequence:" + fc._sha256(rows),
        },
        "identical_inputs": True,
        "expectancy_r_identical_by_construction": True,
        "single_entry": single,
        "lot_acceleration": accel,
        "canonical_trade_stats": sum_stats,
        "delta_return_pct": round(accel["net_return_pct"] - single["net_return_pct"], 4),
        "delta_max_drawdown_pct": round(accel_dd - single_dd, 4),
        "tail_risk_ratio": tail_ratio,
        "tail_risk_disproportionate": bool(
            tail_ratio is not None and tail_ratio > 1.2
            and (per_dd_accel is None or per_dd_single is None
                 or per_dd_accel < per_dd_single)),
        "return_per_unit_drawdown_single": per_dd_single,
        "return_per_unit_drawdown_acceleration": per_dd_accel,
        "caveats": list(CAVEATS),
    }
