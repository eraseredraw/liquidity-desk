"""lifecycle_comparison.py — read-only comparison of paper account ledgers.

Compares the real ``single_entry`` and ``lot_acceleration`` paper ledgers using
shared definitions from ``core.metrics``, ``core.exit_diagnostics`` and
``research.lifecycle_audit``. Purely descriptive: no order creation, no capital
reservation, no parameter change, no tuning on sealed HOLDOUT, and no claim of
trading effectiveness or profitability.
"""

from __future__ import annotations

import math
import statistics

from liquidity_desk.core import metrics
from liquidity_desk.core.exit_diagnostics import exit_efficiency
from liquidity_desk.research.lifecycle_audit import audit_paper_lifecycle

ACCOUNTS = ("single_entry", "lot_acceleration")
CAVEATS = (
    "descriptive_comparison_of_paper_ledgers_only",
    "no_independent_oos_validation",
    "costs_measured_false_unless_validated_operator_export",
    "no_automatic_parameter_change",
    "mfe_mae_positive_magnitude_in_R_from_real_closed_bars_only",
)


def _num(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _by_signal(rows: list[dict]) -> dict:
    out = {}
    for row in rows:
        sid = row.get("signal_id")
        if sid is None or str(sid).strip() == "":
            continue
        key = str(sid)
        # Ambiguous duplicate signal_id in one ledger cannot form a clean pair.
        out.setdefault(key, []).append(row)
    return {k: v[0] for k, v in out.items() if len(v) == 1}


def _account_view(acct: dict, *, min_sample: int = metrics.MIN_SAMPLE) -> dict:
    rows = metrics.from_paper_orders((acct or {}).get("orders") or [])
    return {
        "rows": rows,
        "metrics": metrics.summarize_trades(rows),
        "exit_efficiency": exit_efficiency(rows, min_sample=min_sample),
        "equity": {k: _num((acct or {}).get(k))
                   for k in ("cash", "equity", "realized_pnl", "realized_r")},
        "orders_total": len((acct or {}).get("orders") or []),
    }


def paired_deltas(single_rows: list[dict], lot_rows: list[dict],
                  *, min_sample: int = metrics.MIN_SAMPLE) -> dict:
    """Paired comparison on unique common ``signal_id`` closed trades only."""
    one, two = _by_signal(single_rows), _by_signal(lot_rows)
    common = sorted(set(one) & set(two))
    net, gross, cost, mfe, mae, days = [], [], [], [], [], []
    sign_flips = 0
    for sid in common:
        a, b = one[sid], two[sid]
        d = _num(b.get("net_r"))
        s = _num(a.get("net_r"))
        if d is None or s is None:
            continue
        delta = d - s
        net.append(delta)
        if (s > 0) != (d > 0):
            sign_flips += 1
        for key, bucket in (("gross_r", gross), ("cost_r", cost),
                            ("holding_days", days)):
            x, y = _num(a.get(key)), _num(b.get(key))
            if x is not None and y is not None:
                bucket.append(y - x)
        am, bm = _num(a.get("mfe_r")), _num(b.get("mfe_r"))
        if am is not None and bm is not None:
            mfe.append(bm - am)
        am, bm = _num(a.get("mae_r")), _num(b.get("mae_r"))
        if am is not None and bm is not None:
            mae.append(bm - am)

    n = len(net)
    if n == 0:
        verdict = "NO_PAIRED_CLOSED_TRADES"
    elif n < min_sample:
        verdict = "INSUFFICIENT_SAMPLE"
    else:
        verdict = "DESCRIPTIVE_ONLY_NOT_INDEPENDENTLY_VALIDATED"

    def mean(vals):
        return round(statistics.fmean(vals), 4) if vals else None

    return {
        "paired_n": n,
        "mean_net_r_delta_lot_minus_single": mean(net),
        "total_net_r_delta_lot_minus_single": round(sum(net), 4) if net else None,
        "sign_flips": sign_flips,
        "mean_gross_r_delta": mean(gross),
        "mean_cost_r_delta": mean(cost),
        "mean_mfe_r_delta": mean(mfe),
        "mean_mae_r_delta": mean(mae),
        "mean_holding_days_delta": mean(days),
        "mfe_delta_observations": len(mfe),
        "mae_delta_observations": len(mae),
        "verdict": verdict,
        "min_sample": min_sample,
        "sufficient_sample": n >= min_sample,
        "independently_validated": False,
    }


def compare_paper_accounts(state: dict, *, min_sample: int = metrics.MIN_SAMPLE) -> dict:
    """Compare the two real paper ledgers; never mutates state or creates orders."""
    if not isinstance(state, dict):
        raise ValueError("paper state must be a dict")
    accounts = state.get("accounts")
    if not isinstance(accounts, dict):
        raise ValueError("paper state has no accounts mapping")
    views = {name: _account_view(accounts.get(name) or {}, min_sample=min_sample)
             for name in ACCOUNTS}
    coverage = audit_paper_lifecycle({
        name: {"orders": (accounts.get(name) or {}).get("orders") or []}
        for name in ACCOUNTS
    })
    if not coverage.get("ok"):
        raise ValueError("paper lifecycle audit failed: " + str(coverage.get("reason")))

    s, l = views["single_entry"], views["lot_acceleration"]
    paired = paired_deltas(s["rows"], l["rows"], min_sample=min_sample)
    total_closed = s["metrics"]["n"] + l["metrics"]["n"]
    if total_closed == 0:
        verdict = "NO_CLOSED_ORDERS"
    elif paired["paired_n"] == 0:
        verdict = "NO_PAIRED_CLOSED_TRADES"
    elif paired["paired_n"] < min_sample:
        verdict = "INSUFFICIENT_SAMPLE"
    else:
        verdict = "DESCRIPTIVE_ONLY_NOT_INDEPENDENTLY_VALIDATED"

    return {
        "ok": True,
        "read_only": True,
        "production_change_allowed": False,
        "no_order_execution": True,
        "diagnostic_only": True,
        "independently_validated": False,
        "costs_measured": bool(s["metrics"]["costs_measured"]
                               and l["metrics"]["costs_measured"]),
        "mfe_mae_convention": metrics.MFE_MAE_CONVENTION,
        "accounts": {
            name: {
                "orders_total": views[name]["orders_total"],
                "closed_n": views[name]["metrics"]["n"],
                "expectancy_r": views[name]["metrics"]["expectancy_r"],
                "total_r": views[name]["metrics"]["total_r"],
                "win_rate": views[name]["metrics"]["win_rate"],
                "profit_factor": views[name]["metrics"]["profit_factor"],
                "max_drawdown_r": views[name]["metrics"]["max_drawdown_r"],
                "consecutive_losses_max": views[name]["metrics"]["consecutive_losses_max"],
                "mfe_r_mean": views[name]["metrics"]["mfe_r_mean"],
                "mae_r_mean": views[name]["metrics"]["mae_r_mean"],
                "mfe_mae_observations": views[name]["metrics"]["mfe_mae_observations"],
                "costs_measured": views[name]["metrics"]["costs_measured"],
                "exit_efficiency": views[name]["exit_efficiency"],
                "equity": views[name]["equity"],
                "verdict": views[name]["metrics"]["verdict"],
            }
            for name in ACCOUNTS
        },
        "paired": paired,
        "paired_common_signal_ids": paired["paired_n"],
        "delta_expectancy_r": _num(l["metrics"]["expectancy_r"]) - _num(s["metrics"]["expectancy_r"])
        if (_num(l["metrics"]["expectancy_r"]) is not None
            and _num(s["metrics"]["expectancy_r"]) is not None) else None,
        "delta_max_drawdown_r": _num(l["metrics"]["max_drawdown_r"]) - _num(s["metrics"]["max_drawdown_r"])
        if (_num(l["metrics"]["max_drawdown_r"]) is not None
            and _num(s["metrics"]["max_drawdown_r"]) is not None) else None,
        "lifecycle_audit": {
            "orders_total": coverage.get("orders_total"),
            "closed_orders": coverage.get("closed_orders"),
            "anomaly_counts": coverage.get("anomaly_counts"),
        },
        "verdict": verdict,
        "min_sample": min_sample,
        "caveats": list(CAVEATS),
    }
