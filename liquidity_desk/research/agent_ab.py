"""agent_ab.py — preregistered agent A/B evaluation harness (advisory, offline).

Compares an identical offline candidate table under:

    baseline (no advisory agents)  vs  each individual agent
                                   vs  declared agent combinations

Agent roles follow ``llm_review.parse_judge_stance``: ``AGREED`` allows the
candidate, ``NEUTRAL`` abstains, ``DISAGREE`` vetoes the candidate. Agents can
only *remove* candidates; they never create signals, prices, orders or approvals.
Every arm reuses the same candidates, ``entry_ts``, cost model, exit assumptions
and realized ``net_r``. No LLM or network call is made; budget is $0.

Separate DEV and OOS evaluations are reported, each with Holm-Bonferroni FWER
correction over its own arm family. Sealed HOLDOUT is always rejected. Complexity
(latency and optional USD cost) is reported alongside incremental expectancy so
an agent that adds latency without demonstrable OOS value can be identified.

Nothing here modifies production strategies, risk limits, paper state or orders.
"""
from __future__ import annotations

import itertools
from collections import Counter

from liquidity_desk.research import filter_contribution as fc
from liquidity_desk.trading import setups_backtest as sb

STANCES = ("AGREED", "DISAGREE", "NEUTRAL")
ALLOWED_SPLITS = ("dev", "oos")
MIN_SAMPLE = fc.MIN_SAMPLE
MIN_DELTA_R = fc.MIN_DELTA_R
DEFAULT_ALPHA = 0.05
DEFAULT_N_BOOT = sb.DEFAULTS["bootstrap_n"]
MAX_COMBO_AGENTS = 5

CAVEATS = (
    "advisory_diagnostic_only_not_independent_validation",
    "agents_can_only_veto_candidates_never_create_orders_or_levels",
    "no_llm_or_network_calls_budget_usd_0",
    "conditional_on_supplied_candidate_outcomes_not_a_new_backtest_engine",
    "bootstrap_assumes_fixed_candidate_pool_not_iid_across_live_sessions",
    "sealed_holdout_rejected",
    "no_agent_enable_or_disable_action_is_authorized",
)


def _stance(value) -> str:
    return str(value or "").strip().upper()


def validate_candidates(candidates, *, cost_model=None, entry_exit_model=None,
                        dataset_fingerprint=None, agent_profile=None
                        ) -> tuple[list[dict], dict | None, dict | None]:
    """Fail-closed validation of one shared, agent-annotated candidate table."""
    if not isinstance(candidates, list) or len(candidates) < 2:
        return [], {"status": "invalid_data",
                    "reason": "нужна таблица из >=2 кандидатов на одном наборе данных"}, None
    for label in (cost_model, entry_exit_model, dataset_fingerprint):
        if "holdout" in fc._label(label):
            return [], {"status": "holdout_rejected",
                        "reason": "sealed HOLDOUT запрещён для agent A/B"}, None
    constant_keys = ("cost_model", "entry_exit_model", "dataset_fingerprint")
    declared = {"cost_model": cost_model, "entry_exit_model": entry_exit_model,
                "dataset_fingerprint": dataset_fingerprint}
    observed: dict[str, set] = {k: set() for k in constant_keys}
    splits: set[str] = set()
    agent_keys: set[str] | None = None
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
        split = fc._label(raw.get("split"))
        regime = str(raw.get("regime") or "").strip().lower()
        net_r = fc._finite(raw.get("net_r"))
        agents = raw.get("agents")
        if not cid or cid in seen:
            return bad(f"кандидат #{idx}: пустой или дублированный candidate_id")
        if not sym or not regime or fc._ts(ts) is None or net_r is None:
            return bad(f"кандидат {cid}: нужны symbol, entry_ts, regime, конечный net_r")
        if split not in ALLOWED_SPLITS:
            if "holdout" in split:
                return [], {"status": "holdout_rejected",
                            "reason": "sealed HOLDOUT запрещён для agent A/B"}, None
            return bad(f"кандидат {cid}: split обязан быть dev или oos")
        if not isinstance(agents, dict) or not agents:
            return bad(f"кандидат {cid}: нужны голоса agents (Agree/Disagree/Neutral)")
        keys = frozenset(agents)
        if agent_keys is None:
            agent_keys = set(keys)
        elif agent_keys != keys:
            return bad(f"кандидат {cid}: набор агентов отличается от остальных")
        for name, vote in agents.items():
            if _stance(vote) not in STANCES:
                return bad(f"кандидат {cid}: голос {name} должен быть AGREED/DISAGREE/NEUTRAL")
        for key in constant_keys:
            val = raw.get(key)
            if val is not None:
                observed[key].add(str(val))
            if declared[key] is not None:
                observed[key].add(str(declared[key]))
        splits.add(split)
        seen.add(cid)
        rows.append({
            "candidate_id": cid,
            "symbol": sym,
            "entry_ts": ts,
            "regime": regime,
            "split": split,
            "net_r": round(net_r, 6),
            "agents": {k: _stance(v) for k, v in agents.items()},
        })
    for key in constant_keys:
        if len(observed[key]) > 1:
            return bad(f"кандидаты различаются по {key}: все Frequency обязаны использовать один срез")
        if "holdout" in fc._label(next(iter(observed[key]), "")):
            return [], {"status": "holdout_rejected",
                        "reason": "sealed HOLDOUT запрещён для agent A/B"}, None
    if agent_profile is not None:
        if not isinstance(agent_profile, dict):
            return bad("agent_profile обязан быть объектом")
        for name, prof in agent_profile.items():
            if name not in (agent_keys or set()):
                return bad(f"agent_profile: неизвестный агент {name}")
            if not isinstance(prof, dict):
                return bad(f"agent_profile[{name}] обязан быть объектом")
            for field in ("latency_ms", "cost_usd"):
                if field in prof and fc._finite(prof[field]) is None:
                    return bad(f"agent_profile[{name}][{field}] должен быть конечным числом")
                if field in prof and float(prof[field]) < 0:
                    return bad(f"agent_profile[{name}][{field}] не может быть отрицательным")
    context = {
        "n_candidates": len(rows),
        "split": "+".join(sorted(splits)),
        "cost_model": next(iter(observed["cost_model"]), None),
        "entry_exit_model": next(iter(observed["entry_exit_model"]), None),
        "dataset_fingerprint": next(iter(observed["dataset_fingerprint"]), None)
        or "candidates:" + fc._sha256(rows),
        "agents": sorted(agent_keys or set()),
    }
    return rows, None, context


def _arms(agent_names: list[str]) -> list[tuple[str, tuple[str, ...]]]:
    out = [("baseline", ())]
    for name in agent_names:
        out.append((name, (name,)))
    if len(agent_names) <= MAX_COMBO_AGENTS:
        for size in range(2, len(agent_names) + 1):
            for combo in itertools.combinations(agent_names, size):
                label = "+".join(combo)
                out.append((label, tuple(combo)))
    else:
        out.append(("all", tuple(agent_names)))
    return out


def _arm_stats(rows: list[dict], arm: tuple[str, ...], agent_profile: dict | None) -> dict:
    selected = {r["candidate_id"] for r in rows
                if all(r["agents"].get(a) != "DISAGREE" for a in arm)}
    votes = Counter(vote for r in rows for a in arm
                    if (vote := r["agents"].get(a)) in STANCES)
    latency = sum(float((agent_profile or {}).get(a, {}).get("latency_ms") or 0.0)
                  for a in arm)
    cost = sum(float((agent_profile or {}).get(a, {}).get("cost_usd") or 0.0)
               for a in arm)
    prof_complete = all(
        a in (agent_profile or {})
        and (agent_profile or {})[a].get("latency_ms") is not None
        and (agent_profile or {})[a].get("cost_usd") is not None
        for a in arm
    )
    return {
        "selected": selected,
        "votes": dict(votes),
        "latency_ms_total": round(latency, 3) if arm else 0.0,
        "cost_usd_total": round(cost, 6) if arm else 0.0,
        "complexity_measured": prof_complete if arm else True,
    }


def _evaluate_family(rows: list[dict], arms: list[tuple[str, tuple[str, ...]]],
                     *, agent_profile: dict | None, n_boot: int, seed: int,
                     alpha: float, min_sample: int, min_delta_r: float) -> dict:
    base_ids = {r["candidate_id"] for r in rows}
    base_stats = fc._metrics(rows, base_ids, n_boot=n_boot, seed=seed)
    results = []
    for label, arm in arms:
        st = _arm_stats(rows, arm, agent_profile)
        var = fc._metrics(rows, st["selected"], n_boot=n_boot, seed=seed)
        by_id = {r["candidate_id"]: r["net_r"] for r in rows}
        removed = sorted(base_ids - st["selected"])
        bd = fc._delta_bootstrap(rows, base_ids, st["selected"],
                                 n_boot=n_boot, seed=seed)
        delta = round((var["exp_r"] or 0.0) - (base_stats["exp_r"] or 0.0), 4)
        enough = (len(rows) >= min_sample and var["n_signals"] >= min_sample
                  and base_stats["n_signals"] >= min_sample)
        results.append({
            "arm": label,
            "agents": list(arm),
            "baseline": {"n_signals": base_stats["n_signals"],
                         "exp_r": base_stats["exp_r"],
                         "max_drawdown_r": base_stats["max_drawdown_r"],
                         "profit_factor": base_stats["profit_factor"],
                         "trade_frequency_per_day": base_stats["trade_frequency_per_day"]},
            "variant": {"n_signals": var["n_signals"],
                        "exp_r": var["exp_r"],
                        "bootstrap_95": var["bootstrap_95"],
                        "winrate_pct": var["winrate_pct"],
                        "max_drawdown_r": var["max_drawdown_r"],
                        "profit_factor": var["profit_factor"],
                        "consecutive_losses_max": var["consecutive_losses_max"],
                        "trade_frequency_per_day": var["trade_frequency_per_day"]},
            "signals_removed": len(removed),
            "false_positives_prevented": sum(1 for cid in removed if by_id[cid] <= 0),
            "good_signals_rejected": sum(1 for cid in removed if by_id[cid] > 0),
            "delta_exp_r": delta,
            "delta_bootstrap_95": bd["delta_bootstrap_95"],
            "p_value_one_sided": bd["p_value_one_sided"],
            "p_value_harm_one_sided": bd["p_value_harm_one_sided"],
            "p_value_two_sided": bd["p_value_two_sided"],
            "delta_max_drawdown_r": round((var["max_drawdown_r"] or 0.0)
                                          - (base_stats["max_drawdown_r"] or 0.0), 4),
            "delta_trade_frequency_per_day": (
                round((var["trade_frequency_per_day"] or 0.0)
                      - (base_stats["trade_frequency_per_day"] or 0.0), 4)
                if var["trade_frequency_per_day"] is not None
                and base_stats["trade_frequency_per_day"] is not None else None),
            "stability_by_symbol": fc._stability(base_stats["by_symbol"],
                                                 var["by_symbol"], "symbol"),
            "stability_by_regime": fc._stability(base_stats["by_regime"],
                                                 var["by_regime"], "regime"),
            "votes": st["votes"],
            "latency_ms_total": st["latency_ms_total"],
            "cost_usd_total": st["cost_usd_total"],
            "complexity_measured": st["complexity_measured"],
            "sufficient_sample": enough,
            "holm_p_adjusted": None,
            "holm_rejected": None,
            "verdict": "PENDING_HOLM",
            "production_change_allowed": False,
        })
    # Holm across non-baseline arms only (baseline is the reference, not a test).
    tested = [r for r in results if r["arm"] != "baseline"]
    holm = sb.holm_adjust([r["p_value_two_sided"] for r in tested], alpha=alpha)
    for i, r in enumerate(tested):
        r["holm_p_adjusted"] = holm["adjusted"][i]
        r["holm_rejected"] = holm["rejected"][i]
        delta = r["delta_exp_r"]
        if not r["sufficient_sample"]:
            r["verdict"] = "INSUFFICIENT_SAMPLE"
        elif r["holm_rejected"] and delta > 0:
            r["verdict"] = "CANDIDATE_VALUE_PAPER_ONLY"
        elif r["holm_rejected"] and delta < 0:
            r["verdict"] = "CANDIDATE_HARM"
        elif abs(delta) < min_delta_r:
            r["verdict"] = "NO_MEASURABLE_VALUE"
        else:
            r["verdict"] = "NOT_STATISTICALLY_CREDIBLE"
        r["note"] = "Advisory A/B contrast only; no agent enable/disable is authorized."
    return {
        "n_candidates": len(rows),
        "baseline": {"n_signals": base_stats["n_signals"],
                     "exp_r": base_stats["exp_r"],
                     "bootstrap_95": base_stats["bootstrap_95"],
                     "winrate_pct": base_stats["winrate_pct"],
                     "max_drawdown_r": base_stats["max_drawdown_r"],
                     "profit_factor": base_stats["profit_factor"],
                     "trade_frequency_per_day": base_stats["trade_frequency_per_day"]},
        "multiple_testing": {
            "method": "holm_bonferroni",
            "p_value_basis": "two_sided_from_paired_bootstrap",
            "alpha": alpha,
            "k_tests": holm["k_tests"],
            "adjusted": holm["adjusted"],
            "rejected": holm["rejected"],
        },
        "arms": results,
    }


def evaluate_agent_ab(candidates, *, cost_model=None, entry_exit_model=None,
                      dataset_fingerprint=None, agent_profile=None,
                      n_boot=None, seed=None, alpha=DEFAULT_ALPHA,
                      min_sample=MIN_SAMPLE, min_delta_r=MIN_DELTA_R) -> dict:
    """Run preregistered baseline / single-agent / combination contrasts."""
    rows, err, context = validate_candidates(
        candidates, cost_model=cost_model, entry_exit_model=entry_exit_model,
        dataset_fingerprint=dataset_fingerprint, agent_profile=agent_profile)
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
    arms = _arms(context["agents"])
    common = dict(agent_profile=agent_profile, n_boot=nb, seed=sd, alpha=alpha,
                  min_sample=min_sample, min_delta_r=min_delta_r)
    dev_rows = [r for r in rows if r["split"] == "dev"]
    oos_rows = [r for r in rows if r["split"] == "oos"]
    full = _evaluate_family(rows, arms, **common)
    dev = _evaluate_family(dev_rows, arms, **common) if len(dev_rows) >= 2 else None
    oos = _evaluate_family(oos_rows, arms, **common) if len(oos_rows) >= 2 else None
    decision_family = oos or dev or full
    valuable = [r["arm"] for r in decision_family["arms"]
                if r["verdict"] == "CANDIDATE_VALUE_PAPER_ONLY"]
    harmful = [r["arm"] for r in decision_family["arms"]
               if r["verdict"] == "CANDIDATE_HARM"]
    if valuable and not harmful:
        recommendation = "CANDIDATE_VALUE_KEEP_MINIMAL_ARM_PAPER_ONLY"
    elif harmful:
        recommendation = "RECOMMEND_SIMPLIFY_OR_DISABLE_HARMFUL_AGENTS"
    else:
        recommendation = "NO_DEMONSTRABLE_INCREMENTAL_VALUE_SIMPLIFY_OR_DISABLE"
    weighted = [r for r in decision_family["arms"]
                if r["verdict"] == "CANDIDATE_VALUE_PAPER_ONLY"]
    if weighted:
        minimal = min(weighted, key=lambda r: (r["latency_ms_total"],
                                               r["cost_usd_total"], len(r["agents"])))
        if len(minimal["agents"]) < len(context["agents"]):
            recommendation = "RECOMMEND_SIMPLIFY_TO_MINIMAL_ARM_PAPER_ONLY"
    return {
        "ok": True,
        "diagnostic_only": True,
        "advisory_agents_only": True,
        "no_llm_or_network_calls": True,
        "production_change_allowed": False,
        "independent_validation": False,
        "costs_measured": False,
        "sealed_holdout_rejected": True,
        "budget_usd": 0.0,
        "dataset_fingerprint": context["dataset_fingerprint"],
        "shared_context": {
            **context,
            "n_dev": len(dev_rows),
            "n_oos": len(oos_rows),
            "symbols": sorted({r["symbol"] for r in rows}),
            "regimes": sorted({r["regime"] for r in rows}),
        },
        "n_boot": nb,
        "seed": sd,
        "veto_rule": "any agent DISAGREE removes candidate; NEUTRAL abstains; AGREED allows",
        "full": full,
        "dev": dev,
        "oos": oos,
        "decision_basis": "oos" if oos else "dev" if dev else "full",
        "recommendation": recommendation,
        "candidate_value_arms": [r["arm"] for r in decision_family["arms"]
                                 if r["verdict"] == "CANDIDATE_VALUE_PAPER_ONLY"],
        "candidate_harm_arms": harmful,
        "caveats": list(CAVEATS),
    }
