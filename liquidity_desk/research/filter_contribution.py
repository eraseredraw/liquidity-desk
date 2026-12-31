"""filter_contribution.py — one-factor filter contribution harness (paper-only).

Controlled, deterministic evaluation of optional filters on an *identical*
offline candidate table: every variant reuses the same candidates, entry_ts,
cost model, exit assumptions and outcome (``net_r``). For each filter:

  - baseline + one filter (vs baseline)
  - baseline without one filter (vs full stack)

Safety-critical data-integrity and risk gates are mandatory and cannot be
removed in any variant. Event/timing controls are measured but flagged as
protected: a profitability statistic never authorizes disabling them.

Multiple testing is corrected with the canonical ``setups_backtest.holm_adjust``.
Sealed HOLDOUT is rejected. Nothing here modifies production strategies, risk
limits, paper state or orders; no profitability claim is made.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
from datetime import datetime, timezone

from liquidity_desk.research import research_lab
from liquidity_desk.trading import setups_backtest as sb

FILTERS = (
    "kill_zone",
    "news_veto",
    "fxssi",
    "m5_bos",
    "trend_filter",
    "market_regime",
    "liquidity_confirmation",
    "volatility",
)
MANDATORY_FILTERS = ("data_quality", "risk_engine")
PROTECTED_FILTERS = ("kill_zone", "news_veto")
ALL_FILTERS = FILTERS + MANDATORY_FILTERS
MIN_SAMPLE = 30
MIN_DELTA_R = 0.05
DEFAULT_N_BOOT = sb.DEFAULTS["bootstrap_n"]
DEFAULT_ALPHA = 0.05

CAVEATS = (
    "paper_diagnostic_only_not_independent_validation",
    "conditional_on_supplied_candidate_outcomes_not_a_new_backtest_engine",
    "costs_measured_false_unless_operator_supplies_validated_export",
    "bootstrap_assumes_fixed_candidate_pool_not_iid_across_live_sessions",
    "no_filter_removal_or_production_change_is_authorized",
    "safety_critical_data_quality_and_risk_gates_are_mandatory",
    "sealed_holdout_rejected",
    "budget_usd_0",
)


def _canonical(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(obj, n: int = 24) -> str:
    return hashlib.sha256(_canonical(obj).encode("utf-8")).hexdigest()[:n]


def _finite(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _ts(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _label(text) -> str:
    return str(text or "").strip().lower()


def validate_candidates(candidates, *, split=None, cost_model=None,
                        entry_exit_model=None, dataset_fingerprint=None
                        ) -> tuple[list[dict], dict | None, dict | None]:
    """Fail-closed validation of one shared, attributed candidate table."""
    if not isinstance(candidates, list) or len(candidates) < 2:
        return [], {"status": "invalid_data",
                    "reason": "нужна таблица из >=2 кандидатов на одном наборе данных"}, None
    top_split = _label(split)
    if "holdout" in top_split:
        return [], {"status": "holdout_rejected",
                    "reason": "sealed HOLDOUT запрещён для filter contribution"}, None
    constant_keys = ("split", "cost_model", "entry_exit_model", "dataset_fingerprint")
    declared = {"split": split, "cost_model": cost_model,
                "entry_exit_model": entry_exit_model,
                "dataset_fingerprint": dataset_fingerprint}
    observed: dict[str, set] = {k: set() for k in constant_keys}
    seen: set[str] = set()
    rows = []

    def bad(reason: str) -> tuple[list[dict], dict, None]:
        return [], {"status": "invalid_data", "reason": reason}, None

    for idx, raw in enumerate(candidates):
        if not isinstance(raw, dict):
            return bad(f"кандидат #{idx} не объект")
        cid = str(raw.get("candidate_id") or "").strip()
        sym = str(raw.get("symbol") or "").strip().upper()
        ts = raw.get("entry_ts")
        regime = str(raw.get("regime") or "").strip().lower()
        net_r = _finite(raw.get("net_r"))
        if not cid or cid in seen:
            return bad(f"кандидат #{idx}: пустой или дублированный candidate_id")
        if not sym or not regime or _ts(ts) is None or net_r is None:
            return bad(f"кандидат {cid}: нужны symbol, entry_ts, regime, конечный net_r")
        filters = raw.get("filters")
        if not isinstance(filters, dict) or set(filters) != set(ALL_FILTERS):
            return bad(f"кандидат {cid}: filters обязаны содержать ровно {', '.join(ALL_FILTERS)}")
        if any(not isinstance(v, bool) for v in filters.values()):
            return bad(f"кандидат {cid}: значения filters обязаны быть bool")
        if any(not filters[k] for k in MANDATORY_FILTERS):
            return bad(f"кандидат {cid}: обязательные фильтры {', '.join(MANDATORY_FILTERS)} не пройдены")
        for key in constant_keys:
            val = raw.get(key)
            if val is not None:
                observed[key].add(str(val))
            if declared[key] is not None:
                observed[key].add(str(declared[key]))
        seen.add(cid)
        rows.append({
            "candidate_id": cid,
            "symbol": sym,
            "entry_ts": ts,
            "regime": regime,
            "net_r": round(net_r, 6),
            "filters": dict(filters),
        })
    for key in constant_keys:
        if len(observed[key]) > 1:
            return bad(f"кандидаты различаются по {key}: все варианты обязаны использовать один срез")
        if "holdout" in _label(next(iter(observed[key]), "")):
            return [], {"status": "holdout_rejected",
                        "reason": "sealed HOLDOUT запрещён для filter contribution"}, None
    rows.sort(key=lambda r: (str(r["entry_ts"]), r["candidate_id"]))
    context = {
        "n_candidates": len(rows),
        "split": next(iter(observed["split"]), None),
        "cost_model": next(iter(observed["cost_model"]), None),
        "entry_exit_model": next(iter(observed["entry_exit_model"]), None),
        "dataset_fingerprint": next(iter(observed["dataset_fingerprint"]), None)
        or "candidates:" + _sha256(rows),
    }
    return rows, None, context


def _metrics(rows: list[dict], selected: set[str], *, n_boot: int, seed: int) -> dict:
    chosen = [r for r in rows if r["candidate_id"] in selected]
    chosen.sort(key=lambda r: (str(r["entry_ts"]), r["candidate_id"]))
    vals = [r["net_r"] for r in chosen]
    n = len(vals)
    seq = research_lab._sequence_metrics(vals, [r["entry_ts"] for r in chosen])
    ci = sb.bootstrap_ci(vals, n_boot=n_boot, seed=seed)
    p = sb.bootstrap_p_value(vals, n_boot=n_boot, seed=seed)
    timestamps = [_ts(r["entry_ts"]) for r in chosen]
    span_days = (max(timestamps) - min(timestamps)) / 86400.0 if n >= 2 else 0.0
    return {
        "n_signals": n,
        "exp_r": ci["mean"],
        "bootstrap_95": [ci["low"], ci["high"]],
        "p_value_one_sided": p,
        "winrate_pct": round(100.0 * sum(1 for v in vals if v > 0) / n, 2) if n else None,
        "max_drawdown_r": seq["max_drawdown_r"],
        "profit_factor": seq["profit_factor"],
        "consecutive_losses_max": seq["consecutive_losses_max"],
        "trade_frequency_per_day": round(n / span_days, 4) if span_days > 0 else None,
        "by_symbol": _groups(chosen, "symbol"),
        "by_regime": _groups(chosen, "regime"),
    }


def _groups(chosen: list[dict], key: str) -> dict:
    buckets: dict[str, list[float]] = {}
    for row in chosen:
        buckets.setdefault(row[key], []).append(row["net_r"])
    return {
        name: {"n_signals": len(vals),
               "exp_r": round(sum(vals) / len(vals), 4)}
        for name, vals in sorted(buckets.items())
    }


def _stability(ref: dict, var: dict, key: str) -> dict:
    out = {}
    for name in sorted(set(ref) | set(var)):
        r = ref.get(name, {"n_signals": 0, "exp_r": None})
        v = var.get(name, {"n_signals": 0, "exp_r": None})
        delta = (round(v["exp_r"] - r["exp_r"], 4)
                 if r["exp_r"] is not None and v["exp_r"] is not None else None)
        out[name] = {"ref": r, "variant": v, "delta_exp_r": delta,
                     "same_sign": bool(delta is not None and r["exp_r"] is not None
                                       and v["exp_r"] is not None
                                       and ((r["exp_r"] > 0) == (v["exp_r"] > 0)))}
    return out


def _delta_bootstrap(rows: list[dict], ref_ids: set[str], var_ids: set[str],
                     *, n_boot: int, seed: int) -> dict:
    """Paired bootstrap of the difference in selected-trade mean expectancy.

    Resamples the *same* candidate pool for both arms so the estimand matches
    ``delta_exp_r = mean(var.net_r) - mean(ref.net_r)`` exactly.
    """
    ys = [r["net_r"] for r in rows]
    ref_mask = [r["candidate_id"] in ref_ids for r in rows]
    var_mask = [r["candidate_id"] in var_ids for r in rows]
    n = len(rows)
    rng = random.Random(seed)
    diffs = []
    for _ in range(n_boot):
        vr = vs = 0.0
        vc = rc = 0
        for _i in range(n):
            idx = rng.randrange(n)
            y = ys[idx]
            if ref_mask[idx]:
                vr += y
                rc += 1
            if var_mask[idx]:
                vs += y
                vc += 1
        if rc and vc:
            diffs.append(round(vs / vc - vr / rc, 6))
    if not diffs:
        return {"delta_bootstrap_95": [None, None],
                "p_value_one_sided": 1.0, "p_value_harm_one_sided": 1.0,
                "p_value_two_sided": 1.0}
    ordered = sorted(diffs)
    lo_i = int(0.025 * (len(ordered) - 1))
    hi_i = int(0.975 * (len(ordered) - 1))
    p_improve = (sum(1 for d in diffs if d <= 0) + 1) / (len(diffs) + 1)
    p_harm = (sum(1 for d in diffs if d >= 0) + 1) / (len(diffs) + 1)
    return {
        "delta_bootstrap_95": [round(ordered[lo_i], 4), round(ordered[hi_i], 4)],
        "p_value_one_sided": round(p_improve, 5),
        "p_value_harm_one_sided": round(p_harm, 5),
        "p_value_two_sided": round(min(1.0, 2.0 * min(p_improve, p_harm)), 5),
    }


def _contrast(rows: list[dict], *, filter_name: str, mode: str,
              ref_ids: set[str], var_ids: set[str],
              n_boot: int, seed: int, min_sample: int) -> dict:
    ref = _metrics(rows, ref_ids, n_boot=n_boot, seed=seed)
    var = _metrics(rows, var_ids, n_boot=n_boot, seed=seed)
    by_id = {r["candidate_id"]: r["net_r"] for r in rows}
    removed = sorted(ref_ids - var_ids)
    added = sorted(var_ids - ref_ids)
    bd = _delta_bootstrap(rows, ref_ids, var_ids, n_boot=n_boot, seed=seed)
    delta_exp = round((var["exp_r"] or 0.0) - (ref["exp_r"] or 0.0), 4)
    delta_dd = round((var["max_drawdown_r"] or 0.0) - (ref["max_drawdown_r"] or 0.0), 4)
    delta_freq = (round((var["trade_frequency_per_day"] or 0.0)
                        - (ref["trade_frequency_per_day"] or 0.0), 4)
                  if var["trade_frequency_per_day"] is not None
                  and ref["trade_frequency_per_day"] is not None else None)
    enough = (len(rows) >= min_sample and ref["n_signals"] >= min_sample
              and var["n_signals"] >= min_sample)
    return {
        "filter": filter_name,
        "mode": mode,
        "reference": ref,
        "variant": var,
        "signals_removed": len(removed),
        "signals_added": len(added),
        "false_positives_prevented": sum(1 for cid in removed if by_id[cid] <= 0),
        "good_signals_rejected": sum(1 for cid in removed if by_id[cid] > 0),
        "false_positives_added": sum(1 for cid in added if by_id[cid] <= 0),
        "good_signals_recovered": sum(1 for cid in added if by_id[cid] > 0),
        "delta_exp_r": delta_exp,
        "delta_bootstrap_95": bd["delta_bootstrap_95"],
        "p_value_one_sided": bd["p_value_one_sided"],
        "p_value_harm_one_sided": bd["p_value_harm_one_sided"],
        "p_value_two_sided": bd["p_value_two_sided"],
        "delta_max_drawdown_r": delta_dd,
        "delta_trade_frequency_per_day": delta_freq,
        "stability_by_symbol": _stability(ref["by_symbol"], var["by_symbol"], "symbol"),
        "stability_by_regime": _stability(ref["by_regime"], var["by_regime"], "regime"),
        "sufficient_sample": enough,
        "safety_review_required": filter_name in PROTECTED_FILTERS or filter_name in MANDATORY_FILTERS,
        "holm_p_adjusted": None,
        "holm_rejected": None,
        "verdict": "PENDING_HOLM",
    }


def evaluate_filter_contribution(candidates, *, split=None, cost_model=None,
                                 entry_exit_model=None, dataset_fingerprint=None,
                                 n_boot=None, seed=None,
                                 alpha=DEFAULT_ALPHA, min_sample=MIN_SAMPLE,
                                 min_delta_r=MIN_DELTA_R) -> dict:
    """Run paired one-factor contrasts with Holm-Bonferroni FWER control."""
    rows, err, context = validate_candidates(
        candidates, split=split, cost_model=cost_model,
        entry_exit_model=entry_exit_model,
        dataset_fingerprint=dataset_fingerprint)
    if err is not None:
        return {"ok": False, **err, "production_change_allowed": False}
    if min_sample < 2 or not (0.0 < alpha < 1.0) or min_delta_r < 0:
        return {"ok": False, "status": "invalid_parameters",
                "reason": "min_sample>=2, 0<alpha<1, min_delta_r>=0 обязательны"}
    nb = int(n_boot if n_boot is not None else DEFAULT_N_BOOT)
    sd = int(seed if seed is not None else sb.DEFAULTS["bootstrap_seed"])
    if nb < 10:
        return {"ok": False, "status": "invalid_parameters",
                "reason": "n_boot>=10 обязательно"}
    base_ids = {r["candidate_id"] for r in rows
                if all(r["filters"][k] for k in MANDATORY_FILTERS)}
    full_ids = {r["candidate_id"] for r in rows
                if r["candidate_id"] in base_ids
                and all(r["filters"][f] for f in FILTERS)}
    contrasts = []
    for fname in FILTERS:
        add_ids = {r["candidate_id"] for r in rows
                   if r["candidate_id"] in base_ids and r["filters"][fname]}
        rem_ids = {r["candidate_id"] for r in rows
                   if r["candidate_id"] in base_ids
                   and all(r["filters"][g] for g in FILTERS if g != fname)}
        contrasts.append(_contrast(rows, filter_name=fname, mode="baseline_plus_one",
                                   ref_ids=base_ids, var_ids=add_ids,
                                   n_boot=nb, seed=sd, min_sample=min_sample))
        contrasts.append(_contrast(rows, filter_name=fname, mode="full_without_one",
                                   ref_ids=full_ids, var_ids=rem_ids,
                                   n_boot=nb, seed=sd, min_sample=min_sample))
    holm = sb.holm_adjust([c["p_value_two_sided"] for c in contrasts], alpha=alpha)
    for idx, c in enumerate(contrasts):
        c["holm_p_adjusted"] = holm["adjusted"][idx]
        c["holm_rejected"] = holm["rejected"][idx]
        delta = c["delta_exp_r"]
        if not c["sufficient_sample"]:
            c["verdict"] = "INSUFFICIENT_SAMPLE"
        elif c["holm_rejected"] and delta < 0:
            c["verdict"] = "CANDIDATE_HARM"
        elif c["holm_rejected"] and delta > 0:
            c["verdict"] = "CANDIDATE_VALUE_PAPER_ONLY"
        elif abs(delta) < min_delta_r:
            c["verdict"] = "NO_MEASURABLE_VALUE"
        else:
            c["verdict"] = "NOT_STATISTICALLY_CREDIBLE"
        c["production_change_allowed"] = False
        if c["mode"] == "baseline_plus_one":
            c["interpretation"] = {
                "CANDIDATE_VALUE_PAPER_ONLY": "filter_appears_valuable",
                "CANDIDATE_HARM": "filter_appears_harmful",
                "NO_MEASURABLE_VALUE": "no_measurable_value",
            }.get(c["verdict"], "inconclusive")
        else:
            c["interpretation"] = {
                "CANDIDATE_VALUE_PAPER_ONLY": "removal_appears_valuable_filter_harmful",
                "CANDIDATE_HARM": "removal_appears_harmful_filter_valuable",
                "NO_MEASURABLE_VALUE": "no_measurable_value",
            }.get(c["verdict"], "inconclusive")
        c["note"] = ("Protected event/timing control: diagnostic only, never "
                     "disable based on profitability."
                     if c["safety_review_required"] else
                     "Diagnostic contrast only; no production change authorized.")

    by_filter = {}
    for fname in FILTERS:
        pair = [c for c in contrasts if c["filter"] == fname]
        value = any(c["interpretation"] in ("filter_appears_valuable",
                                            "removal_appears_harmful_filter_valuable")
                    for c in pair)
        harm = any(c["interpretation"] in ("filter_appears_harmful",
                                           "removal_appears_valuable_filter_harmful")
                   for c in pair)
        if value and not harm:
            combined = "CANDIDATE_VALUE_PAPER_ONLY"
        elif harm and not value:
            combined = "CANDIDATE_HARM"
        elif value and harm:
            combined = "INCONSISTENT_ACROSS_CONTRASTS"
        elif all(c["verdict"] == "NO_MEASURABLE_VALUE" for c in pair):
            combined = "NO_MEASURABLE_VALUE"
        else:
            combined = "INCONCLUSIVE"
        by_filter[fname] = {
            "safety_review_required": fname in PROTECTED_FILTERS,
            "mandatory": fname in MANDATORY_FILTERS,
            "baseline_plus_one": pair[0],
            "full_without_one": pair[1],
            "verdict": combined,
        }
    verdicts = [c["verdict"] for c in contrasts]
    return {
        "ok": True,
        "diagnostic_only": True,
        "production_change_allowed": False,
        "budget_usd": 0.0,
        "independent_validation": False,
        "costs_measured": False,
        "sealed_holdout_rejected": True,
        "dataset_fingerprint": rows and _sha256(rows) or None,
        "shared_context": {
            **context,
            "symbols": sorted({r["symbol"] for r in rows}),
            "regimes": sorted({r["regime"] for r in rows}),
        },
        "mandatory_filters": list(MANDATORY_FILTERS),
        "protected_filters": list(PROTECTED_FILTERS),
        "n_boot": nb,
        "seed": sd,
        "multiple_testing": {
            "method": "holm_bonferroni",
            "p_value_basis": "two_sided_from_paired_bootstrap",
            "alpha": alpha,
            "k_tests": holm["k_tests"],
            "adjusted": holm["adjusted"],
            "rejected": holm["rejected"],
        },
        "baseline": _metrics(rows, base_ids, n_boot=nb, seed=sd),
        "full_stack": _metrics(rows, full_ids, n_boot=nb, seed=sd),
        "contrasts": contrasts,
        "by_filter": by_filter,
        "summary": {
            "n_filters": len(FILTERS),
            "n_contrasts": len(contrasts),
            "by_verdict": {v: verdicts.count(v) for v in sorted(set(verdicts))},
            "holm_rejected": sum(1 for r in holm["rejected"] if r),
            "no_measurable_value_filters": [k for k, v in by_filter.items()
                                            if v["verdict"] == "NO_MEASURABLE_VALUE"],
            "candidate_value_filters": [k for k, v in by_filter.items()
                                        if v["verdict"] == "CANDIDATE_VALUE_PAPER_ONLY"],
            "candidate_harm_filters": [k for k, v in by_filter.items()
                                       if v["verdict"] == "CANDIDATE_HARM"],
        },
        "caveats": list(CAVEATS),
    }
