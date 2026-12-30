"""Autonomous Research Lab (Phase 3): reproducible, paper-only experiment runs.

The lab is an orchestration and provenance layer over the *existing* research
engines (`reversal_lab`, `reversion_lab`) and the canonical regime classifier
(`strategy_intelligence.classify_regime`). It does not implement a second signal
or backtest engine, does not fetch data, never touches broker/live execution,
never mutates production strategies or risk limits, and never writes paper
orders.

Properties:
  - offline only: callers must supply attributed 1h OHLC bars + provenance;
  - fail-closed: missing/misattributed/invalid data is rejected, not filled in;
  - deterministic: run_id = hash(spec, dataset fingerprint, seed, lab version);
  - append-only JSONL results; re-running a completed run_id is a no-op;
  - opt-in cycle control (`LD_RESEARCH_LAB=1` or explicit `enabled=True`);
  - budget is always zero; no network calls are made by this module;
  - sealed HOLDOUT is rejected for any spec.

Verdicts are paper-only research signals. Nothing here is independent validation
or a claim of profitability. Costs are model assumptions (`measured=false`).
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import statistics
import threading
from datetime import datetime, timezone
from pathlib import Path

from liquidity_desk.core import costs as cost_model
from liquidity_desk.core.symbols import SYMBOL_PARAMS
from liquidity_desk.research import reversal_lab, reversion_lab
from liquidity_desk.trading import setups_backtest as sb
from liquidity_desk.trading import strategy_intelligence as si

HERE = Path(__file__).resolve().parents[2]
RESULTS_FILE = Path(os.environ.get("LD_RESEARCH_RESULTS",
                                   str(HERE / "var" / "research_results.jsonl")))
LAB_VERSION = "research-lab-v2"
LAB_AUTO_ENV = "LD_RESEARCH_LAB"

MIN_BARS = 120
MIN_SAMPLE = 30
DEFAULT_N_BOOT = 500
MAX_N_BOOT = 5000
SUPPORTED_KINDS = ("reversal_payoff", "reversion_forward", "regime_profile")
ALLOWED_PROVIDERS = ("yahoo", "twelvedata", "finnhub", "kraken")
# Chronological split modes. DEV/train = first 70% of bars, OOS/test = last 30%.
# "paper"/"full" runs on the whole attributed dataset and is labelled as such.
ALLOWED_SPLITS = ("paper", "full", "dev", "train", "oos", "test", "validation")
DEV_FRACTION = 0.7
DESIGN_ROLES = ("control", "experimental", "exploratory")
COST_MODEL_NOTE = ("spread+commission from lock_grid SPECS; swap_per_lot_day not "
                   "applied; measured=false, source=assumption")
NOTE = ("Research lab result for paper/offline diagnostics only. Not independent "
        "validation and not a profitability claim; F9/F9b remain NO-GO.")
_LOCK = threading.Lock()


def cost_provenance(kind: str) -> dict:
    """Structured cost provenance attached to every research result.

    The lab never silently treats model assumptions as measured execution
    costs. Even when an operator export exists via ``LD_MEASURED_COSTS``, this
    research path remains assumption-based until the evaluator explicitly
    integrates and validates measured costs.
    """
    if kind == "regime_profile":
        return {
            "measured": False,
            "source": "none",
            "model": "diagnostic classification only; no cost model applied",
            "operator_export_required": False,
            "operator_export_env": None,
            "operator_export_used": False,
            "caveat": "Diagnostic profile only; costs are not applied.",
        }
    return {
        "measured": False,
        "source": "assumption",
        "model": COST_MODEL_NOTE,
        "operator_export_required": True,
        "operator_export_env": cost_model.MEASURED_COSTS_ENV,
        "operator_export_used": False,
        "caveat": ("Costs are model assumptions (spread+commission from lock_grid "
                   "SPECS, swap not applied), not validated execution measurements."),
    }


def auto_research_enabled(enabled: bool | None = None) -> bool:
    """Explicit opt-in only; research cycles never run implicitly."""
    if enabled is not None:
        return bool(enabled)
    return os.environ.get(LAB_AUTO_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def _iso_now(now=None) -> str:
    if now is None:
        dt = datetime.now(timezone.utc)
    elif isinstance(now, (int, float)) and not isinstance(now, bool):
        dt = datetime.fromtimestamp(float(now), tz=timezone.utc)
    elif isinstance(now, str):
        dt = datetime.fromisoformat(now.replace("Z", "+00:00"))
    else:
        raise ValueError("now must be epoch seconds, ISO timestamp or None")
    return dt.astimezone(timezone.utc).isoformat()


def _canonical(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(obj, n: int = 20) -> str:
    return hashlib.sha256(_canonical(obj).encode("utf-8")).hexdigest()[:n]


def dataset_fingerprint(symbol: str, bars: list[dict]) -> str:
    """Stable fingerprint of the exact OHLC series used by a run."""
    clean = si._valid_bars(bars)
    if clean is None:
        raise ValueError("bars are not valid sequential OHLC data")
    payload = {"symbol": str(symbol).strip().upper(), "interval": "1h", "bars": clean}
    return _sha256(payload, 24)


def _validated_bars(bars) -> tuple[list[dict] | None, dict | None]:
    clean = si._valid_bars(bars)
    if clean is None:
        return None, {"status": "invalid_data",
                      "reason": "нужны >=60 корректных последовательных OHLC-баров"}
    if len(clean) < MIN_BARS:
        return None, {"status": "invalid_data",
                      "reason": f"недостаточно баров: {len(clean)} < {MIN_BARS}"}
    return clean, None


def _validated_provenance(provenance, symbol: str) -> tuple[dict | None, dict | None]:
    if not isinstance(provenance, dict):
        return None, {"status": "invalid_provenance",
                      "reason": "не передана атрибуция источника данных"}
    if provenance.get("symbol") != symbol:
        return None, {"status": "invalid_provenance",
                      "reason": "символ атрибуции не совпадает с символом данных"}
    if provenance.get("interval") != "1h":
        return None, {"status": "invalid_provenance",
                      "reason": "источник не подтверждает интервал 1h"}
    if provenance.get("instrument_fidelity") != "exact":
        return None, {"status": "invalid_provenance",
                      "reason": "инструмент источника не подтверждён как exact"}
    provider = provenance.get("provider")
    if not isinstance(provider, str) or provider not in ALLOWED_PROVIDERS:
        return None, {"status": "invalid_provenance",
                      "reason": "неизвестный или неатрибутированный провайдер"}
    source_symbol = provenance.get("source_symbol")
    if not isinstance(source_symbol, str) or not source_symbol.strip():
        return None, {"status": "invalid_provenance",
                      "reason": "не атрибутирован символ источника"}
    return copy.deepcopy(provenance), None


def _positive_float(value, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be positive number")
    v = float(value)
    if not math.isfinite(v) or v <= 0:
        raise ValueError(f"{name} must be positive finite number")
    return v


def _positive_int(value, name: str, *, minimum: int = 1, maximum: int = 100_000) -> int:
    if isinstance(value, bool) or isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{name} must be integer")
    v = int(value)
    if v < minimum or v > maximum:
        raise ValueError(f"{name} out of range [{minimum}, {maximum}]")
    return v


def _validate_spec(spec) -> tuple[dict | None, dict | None]:
    if not isinstance(spec, dict):
        return None, {"status": "rejected", "reason": "spec must be an object"}
    experiment_id = str(spec.get("experiment_id") or "").strip()
    hypothesis = str(spec.get("hypothesis") or "").strip()
    if not experiment_id or not hypothesis:
        return None, {"status": "rejected",
                      "reason": "experiment_id и hypothesis обязательны"}
    kind = str(spec.get("kind") or "").strip()
    if kind not in SUPPORTED_KINDS:
        return None, {"status": "rejected",
                      "reason": f"неизвестный kind: {kind!r}; доступно: {', '.join(SUPPORTED_KINDS)}"}
    symbol = str(spec.get("symbol") or "").strip().upper()
    if not symbol:
        return None, {"status": "rejected", "reason": "symbol обязателен"}
    if kind == "regime_profile":
        if symbol not in SYMBOL_PARAMS:
            return None, {"status": "rejected", "reason": f"символ вне вселенной: {symbol}"}
    elif symbol not in reversal_lab.SPECS:
        return None, {"status": "rejected",
                      "reason": f"символ не поддерживается cost-моделью research lab: {symbol}"}
    split = str(spec.get("split") or "paper").strip().lower()
    if "holdout" in split:
        return None, {"status": "rejected",
                      "reason": "sealed HOLDOUT запрещён для research lab"}
    if split not in ALLOWED_SPLITS:
        return None, {"status": "rejected",
                      "reason": f"неизвестный split: {split!r}; доступно: {', '.join(ALLOWED_SPLITS)}"}
    strategy = str(spec.get("strategy") or "single_entry").strip().lower()
    if strategy not in si.SUPPORTED_STRATEGIES:
        return None, {"status": "rejected",
                      "reason": f"неизвестная стратегия: {strategy!r}"}
    hypothesis_id = spec.get("hypothesis_id")
    if hypothesis_id is not None:
        if not isinstance(hypothesis_id, str):
            return None, {"status": "rejected",
                          "reason": "hypothesis_id должен быть строкой"}
        hypothesis_id = hypothesis_id.strip()
        if len(hypothesis_id) > 128 or any(ord(ch) < 32 for ch in hypothesis_id):
            return None, {"status": "rejected",
                          "reason": "hypothesis_id некорректен"}
    raw_design = spec.get("design")
    if raw_design is None:
        design = {"role": "exploratory", "pair_id": "", "factor": ""}
    elif not isinstance(raw_design, dict):
        return None, {"status": "rejected", "reason": "design должен быть объектом"}
    else:
        role = str(raw_design.get("role") or "exploratory").strip().lower()
        if role not in DESIGN_ROLES:
            return None, {"status": "rejected",
                          "reason": f"неизвестная роль эксперимента: {role!r}"}
        design = {
            "role": role,
            "pair_id": str(raw_design.get("pair_id") or "").strip()[:128],
            "factor": str(raw_design.get("factor") or "").strip()[:64],
        }
    try:
        seed = _positive_int(spec.get("seed", 0), "seed", minimum=0, maximum=2**31 - 1)
        n_boot = _positive_int(spec.get("n_boot", DEFAULT_N_BOOT), "n_boot",
                               minimum=1, maximum=MAX_N_BOOT)
    except (TypeError, ValueError) as exc:
        return None, {"status": "rejected", "reason": str(exc)}

    raw_params = spec.get("params") or {}
    if not isinstance(raw_params, dict):
        return None, {"status": "rejected", "reason": "params must be an object"}
    try:
        if kind == "reversal_payoff":
            rule = str(raw_params.get("rule") or "").strip()
            if rule not in reversal_lab.RULES:
                return None, {"status": "rejected",
                              "reason": f"неизвестное правило: {rule!r}"}
            params = {
                "rule": rule,
                "tp": _positive_float(raw_params.get("tp", 2.0), "tp"),
                "sl": _positive_float(raw_params.get("sl", 1.0), "sl"),
                "horizon": _positive_int(raw_params.get("horizon", 60), "horizon",
                                         minimum=5, maximum=1000),
                "trail": (None if raw_params.get("trail") in (None, "", 0)
                          else _positive_float(raw_params.get("trail"), "trail")),
                "cost_mult": _positive_float(raw_params.get("cost_mult", 1.0), "cost_mult"),
                "atr_p": _positive_int(raw_params.get("atr_p", 14), "atr_p",
                                       minimum=5, maximum=200),
            }
        elif kind == "reversion_forward":
            params = {
                "m": _positive_int(raw_params.get("m", 12), "m", minimum=2, maximum=500),
                "n": _positive_float(raw_params.get("n", 1.0), "n"),
                "k": _positive_int(raw_params.get("k", 12), "k", minimum=1, maximum=500),
                "cost_mult": _positive_float(raw_params.get("cost_mult", 1.0), "cost_mult"),
                "atr_p": _positive_int(raw_params.get("atr_p", 14), "atr_p",
                                       minimum=5, maximum=200),
            }
        else:  # regime_profile
            window = _positive_int(raw_params.get("window", 120), "window",
                                   minimum=60, maximum=5000)
            step = _positive_int(raw_params.get("step", window), "step",
                                 minimum=1, maximum=5000)
            params = {"window": window, "step": step}
    except (TypeError, ValueError) as exc:
        return None, {"status": "rejected", "reason": str(exc)}

    return {
        "experiment_id": experiment_id,
        "hypothesis_id": hypothesis_id or "",
        "strategy": strategy,
        "kind": kind,
        "symbol": symbol,
        "hypothesis": hypothesis,
        "split": split,
        "params": params,
        "design": design,
        "seed": seed,
        "n_boot": n_boot,
        "strategy_version": si.strategy_version(strategy),
    }, None


def run_identity(spec: dict, symbol: str, bars: list[dict]) -> tuple[str, str]:
    """Return (dataset_fingerprint, run_id) for a validated spec and bars."""
    fp = dataset_fingerprint(symbol, bars)
    run_id = _sha256({"spec": spec, "dataset": fp, "lab_version": LAB_VERSION}, 24)
    return fp, run_id


def _prepare(spec, bars_by_symbol, provenance_by_symbol):
    normalized, err = _validate_spec(spec)
    if err is not None:
        return None, err
    symbol = normalized["symbol"]
    bars_raw = bars_by_symbol.get(symbol) if isinstance(bars_by_symbol, dict) else None
    prov_raw = (provenance_by_symbol.get(symbol)
                if isinstance(provenance_by_symbol, dict) else None)
    full_bars, err = _validated_bars(bars_raw)
    if err is not None:
        return None, err
    split = normalized["split"]
    if split in ("dev", "train"):
        bars = full_bars[:int(len(full_bars) * DEV_FRACTION)]
    elif split in ("oos", "test", "validation"):
        bars = full_bars[int(len(full_bars) * DEV_FRACTION):]
    else:
        bars = full_bars
    bars, err = _validated_bars(bars)
    if err is not None:
        return None, {**err, "reason": f"после split={split}: {err['reason']}"}
    provenance, err = _validated_provenance(prov_raw, symbol)
    if err is not None:
        return None, err
    fp, run_id = run_identity(normalized, symbol, bars)
    return {"spec": normalized, "symbol": symbol, "bars": bars,
            "provenance": provenance, "dataset_fingerprint": fp,
            "run_id": run_id,
            "data_range": {"start": bars[0]["time"], "end": bars[-1]["time"],
                           "bars": len(bars), "source_bars": len(full_bars),
                           "timeframe": "1h"}}, None


def _verdict(*, n: int, boot_low, estimate) -> str:
    if n == 0:
        return "NO_TRADES"
    if n < MIN_SAMPLE:
        return "INSUFFICIENT_SAMPLE"
    if estimate is not None and estimate > 0 and boot_low is not None and boot_low > 0:
        return "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED"
    return "NO_EDGE_PROVEN_PAPER_ONLY"


def _sequence_metrics(values: list[float], timestamps: list | None = None) -> dict:
    """Reuse the canonical setups_backtest metric engine for per-trade R values."""
    vals = [float(v) for v in values]
    if not vals:
        return {"profit_factor": None, "max_drawdown_r": None,
                "recovery_factor": None, "consecutive_losses_max": None}
    ts = (timestamps if timestamps is not None and len(timestamps) == len(vals)
          else list(range(len(vals))))
    trades = [{"result": "win" if v > 0 else "loss", "net_r": v,
               "entry_ts": str(t)} for t, v in zip(ts, vals)]
    summ = sb.summarize(trades)
    streak = max_streak = 0
    for value in vals:
        if value <= 0:
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0
    net = sum(vals)
    dd = float(summ.get("max_drawdown_r") or 0.0)
    return {
        "profit_factor": summ.get("profit_factor"),
        "max_drawdown_r": round(dd, 3),
        "recovery_factor": round(net / dd, 3) if dd > 0 else None,
        "consecutive_losses_max": max_streak,
    }


def _halves(values: list[float]) -> dict:
    if len(values) < 2:
        return {"first_half_exp_atr": None, "second_half_exp_atr": None,
                "same_sign": None, "both_positive": None,
                "note": "недостаточно сделок для проверки стабильности по половинам"}
    mid = len(values) // 2
    first = statistics.fmean(values[:mid])
    second = statistics.fmean(values[mid:])
    return {
        "first_half_exp_atr": round(first, 4),
        "second_half_exp_atr": round(second, 4),
        "same_sign": bool((first > 0 and second > 0) or (first <= 0 and second <= 0)),
        "both_positive": bool(first > 0 and second > 0),
    }


def _regime_breakdown(bars: list[dict], paired: list[tuple[int, float]]) -> dict:
    """Diagnostic performance by regime using only bars strictly before entry."""
    groups: dict[str, list[float]] = {}
    for bar_idx, value in paired:
        idx = int(bar_idx)
        if idx <= 0 or idx > len(bars) or idx - 60 < 0:
            label = "unknown"
        else:
            window = bars[max(0, idx - 120):idx]
            label = si.classify_regime(window)["regime"]
        groups.setdefault(label, []).append(float(value))
    return {
        label: {"n": len(vals), "exp_atr": round(statistics.fmean(vals), 4)}
        for label, vals in sorted(groups.items())
    }


def _eval_reversal(spec: dict, bars: list[dict]) -> dict:
    p = spec["params"]
    symbol = spec["symbol"]
    sigs = reversal_lab.RULES[p["rule"]](bars)
    agg = reversal_lab.payoff(
        bars, sigs, symbol, p["tp"], p["sl"], p["horizon"],
        trail=p["trail"], cost_mult=p["cost_mult"], atr_p=p["atr_p"])
    per_trade: list[float] = []
    paired: list[tuple[int, float]] = []
    for sig in sigs:
        one = reversal_lab.payoff(
            bars, [sig], symbol, p["tp"], p["sl"], p["horizon"],
            trail=p["trail"], cost_mult=p["cost_mult"], atr_p=p["atr_p"])
        if one is not None:
            value = float(one["exp_atr"])
            per_trade.append(value)
            paired.append((int(sig.get("bar") or 0), value))
    n = len(per_trade)
    boot = (sb.bootstrap_ci(per_trade, n_boot=spec["n_boot"], seed=spec["seed"])
            if per_trade else {"mean": None, "low": None, "high": None, "n_boot": 0})
    pval = (sb.bootstrap_p_value(per_trade, n_boot=spec["n_boot"], seed=spec["seed"])
            if per_trade else None)
    estimate = (float(agg["exp_atr"]) if agg else None)
    seq = _sequence_metrics(per_trade, [bars[b]["time"] for b, _ in paired
                                        if 0 <= b < len(bars)])
    stress = reversal_lab.payoff(
        bars, sigs, symbol, p["tp"], p["sl"], p["horizon"],
        trail=p["trail"], cost_mult=p["cost_mult"] * 2.0, atr_p=p["atr_p"])
    stress_exp = float(stress["exp_atr"]) if stress else None
    return {
        "unit": "ATR_R",
        "n": n,
        "n_signals": len(sigs),
        "metrics": {
            "exp_atr": estimate,
            "med_atr": (float(agg["med_atr"]) if agg else None),
            "win_pct": (float(agg["win"]) if agg else None),
            "avg_win_atr": (float(agg["avg_w"]) if agg else None),
            "avg_loss_atr": (float(agg["avg_l"]) if agg else None),
            "bootstrap_95": ([boot["low"], boot["high"]] if per_trade else None),
            "p_value_one_sided": pval,
            "profit_factor": seq["profit_factor"],
            "max_drawdown_r": seq["max_drawdown_r"],
            "recovery_factor": seq["recovery_factor"],
            "consecutive_losses_max": seq["consecutive_losses_max"],
            "trade_frequency_per_1000_bars": (round(1000.0 * n / len(bars), 2)
                                              if bars else None),
            "cost_2x_exp_atr": stress_exp,
            "cost_2x_positive": (stress_exp > 0) if stress_exp is not None else None,
            "stability_halves": _halves(per_trade),
            "by_regime_diagnostic": _regime_breakdown(bars, paired),
            "by_instrument": {symbol: {"n": n, "exp_atr": estimate}},
            "by_timeframe": {"1h": {"n": n, "exp_atr": estimate}},
            "bars_used": len(bars),
        },
        "sample_sufficient": n >= MIN_SAMPLE,
        "verdict": _verdict(n=n, boot_low=boot["low"], estimate=estimate),
        "cost_model": COST_MODEL_NOTE,
        "costs_measured": False,
        "cost_mult": p["cost_mult"],
        "timeframe": "1h",
        "regime_breakdown_diagnostic_only": True,
    }


def _eval_reversion(spec: dict, bars: list[dict]) -> dict:
    p = spec["params"]
    events = reversion_lab.events(bars, p["m"], p["n"], p["atr_p"])
    walked = copy.deepcopy(events)
    values = reversion_lab.forward(bars, walked, spec["symbol"],
                                   p["k"], p["cost_mult"], p["atr_p"])
    paired = [(int(e.get("bar") or 0), float(e["res"]))
              for e in walked if isinstance(e.get("res"), (int, float))]
    n = len(values)
    boot = (sb.bootstrap_ci(values, n_boot=spec["n_boot"], seed=spec["seed"])
            if values else {"mean": None, "low": None, "high": None, "n_boot": 0})
    pval = (sb.bootstrap_p_value(values, n_boot=spec["n_boot"], seed=spec["seed"])
            if values else None)
    estimate = round(statistics.fmean(values), 4) if values else None
    seq = _sequence_metrics(values, [bars[b]["time"] for b, _ in paired
                                     if 0 <= b < len(bars)])
    stress_events = copy.deepcopy(events)
    stress_values = reversion_lab.forward(
        bars, stress_events, spec["symbol"], p["k"], p["cost_mult"] * 2.0, p["atr_p"])
    stress_exp = round(statistics.fmean(stress_values), 4) if stress_values else None
    return {
        "unit": "ATR_R",
        "n": n,
        "n_signals": len(events),
        "metrics": {
            "mean_atr": estimate,
            "median_atr": round(statistics.median(values), 4) if values else None,
            "hit_pct": (round(100.0 * sum(1 for v in values if v > 0) / n, 2)
                        if n else None),
            "bootstrap_95": ([boot["low"], boot["high"]] if values else None),
            "p_value_one_sided": pval,
            "profit_factor": seq["profit_factor"],
            "max_drawdown_r": seq["max_drawdown_r"],
            "recovery_factor": seq["recovery_factor"],
            "consecutive_losses_max": seq["consecutive_losses_max"],
            "trade_frequency_per_1000_bars": (round(1000.0 * n / len(bars), 2)
                                              if bars else None),
            "cost_2x_exp_atr": stress_exp,
            "cost_2x_positive": (stress_exp > 0) if stress_exp is not None else None,
            "stability_halves": _halves(values),
            "by_regime_diagnostic": _regime_breakdown(bars, paired),
            "by_instrument": {spec["symbol"]: {"n": n, "mean_atr": estimate}},
            "by_timeframe": {"1h": {"n": n, "mean_atr": estimate}},
            "bars_used": len(bars),
        },
        "sample_sufficient": n >= MIN_SAMPLE,
        "verdict": _verdict(n=n, boot_low=boot["low"], estimate=estimate),
        "cost_model": COST_MODEL_NOTE,
        "costs_measured": False,
        "cost_mult": p["cost_mult"],
        "timeframe": "1h",
        "regime_breakdown_diagnostic_only": True,
    }


def _eval_regime(spec: dict, bars: list[dict]) -> dict:
    p = spec["params"]
    counts: dict[str, int] = {}
    windows = 0
    for start in range(0, len(bars) - p["window"] + 1, p["step"]):
        label = si.classify_regime(bars[start:start + p["window"]])["regime"]
        counts[label] = counts.get(label, 0) + 1
        windows += 1
    return {
        "unit": "diagnostic",
        "n": windows,
        "n_signals": 0,
        "metrics": {
            "regime_counts": dict(sorted(counts.items())),
            "window": p["window"], "step": p["step"],
            "as_of": bars[-1]["time"],
            "bars_used": len(bars),
        },
        "sample_sufficient": windows >= MIN_SAMPLE,
        "verdict": ("DIAGNOSTIC_ONLY_NO_TRADING_SIGNAL" if windows
                    else "INSUFFICIENT_DATA"),
        "cost_model": "none (diagnostic classification only)",
        "costs_measured": False,
        "cost_mult": None,
        "timeframe": "1h",
    }


_EVALUATORS = {
    "reversal_payoff": _eval_reversal,
    "reversion_forward": _eval_reversion,
    "regime_profile": _eval_regime,
}


def _evaluate_and_store(prepared: dict, results_path: Path, now=None) -> dict:
    spec = prepared["spec"]
    metrics = _EVALUATORS[spec["kind"]](spec, prepared["bars"])
    result = {
        "run_id": prepared["run_id"],
        "experiment_id": spec["experiment_id"],
        "hypothesis_id": spec.get("hypothesis_id") or "",
        "strategy": spec.get("strategy") or "single_entry",
        "kind": spec["kind"],
        "symbol": spec["symbol"],
        "hypothesis": spec["hypothesis"],
        "split": spec["split"],
        "design": copy.deepcopy(spec.get("design") or {
            "role": "exploratory", "pair_id": "", "factor": ""}),
        "params": spec["params"],
        "seed": spec["seed"],
        "n_boot": spec["n_boot"],
        "strategy_version": spec["strategy_version"],
        "lab_version": LAB_VERSION,
        "dataset_fingerprint": prepared["dataset_fingerprint"],
        "data_range": prepared["data_range"],
        "bars": len(prepared["bars"]),
        "provenance": prepared["provenance"],
        "status": "completed",
        "created_at": _iso_now(now),
        "paper_only": True,
        "broker_execution": False,
        "auto_order_execution": False,
        "budget_usd": 0.0,
        "note": NOTE,
        "cost_provenance": cost_provenance(spec["kind"]),
        **metrics,
    }
    _append_result(result, results_path)
    return result


def _append_result(result: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(result, ensure_ascii=False, sort_keys=True) + "\n"
    with _LOCK:
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())


def load_results(path: Path | None = None) -> list[dict]:
    path = Path(path) if path is not None else RESULTS_FILE
    if not path.is_file():
        return []
    rows: list[dict] = []
    seen: set[str] = set()
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as exc:
            raise ValueError(f"research results line {lineno} is unreadable: {exc}") from exc
        if not isinstance(row, dict) or not isinstance(row.get("run_id"), str) or not row["run_id"]:
            raise ValueError(f"research results line {lineno} has invalid schema")
        if row["run_id"] in seen:
            continue
        seen.add(row["run_id"])
        rows.append(row)
    return rows


def results_summary(rows: list[dict] | None = None, path: Path | None = None) -> dict:
    rows = load_results(path) if rows is None else rows
    verdicts: dict[str, int] = {}
    kinds: dict[str, int] = {}
    strategies: dict[str, int] = {}
    p_values: list[float] = []
    p_run_ids: list[str] = []
    failed: list[str] = []
    for row in rows:
        verdict = row.get("verdict") or "UNKNOWN"
        verdicts[verdict] = verdicts.get(verdict, 0) + 1
        kind = row.get("kind") or "unknown"
        kinds[kind] = kinds.get(kind, 0) + 1
        strategy = row.get("strategy") or "unknown"
        strategies[strategy] = strategies.get(strategy, 0) + 1
        if verdict in ("NO_TRADES", "INSUFFICIENT_SAMPLE",
                       "NO_EDGE_PROVEN_PAPER_ONLY", "INSUFFICIENT_DATA"):
            failed.append(str(row.get("run_id") or ""))
        value = (row.get("metrics") or {}).get("p_value_one_sided")
        if verdict != "DIAGNOSTIC_ONLY_NO_TRADING_SIGNAL" and isinstance(
                value, (int, float)) and not isinstance(value, bool):
            p_values.append(float(value))
            p_run_ids.append(str(row.get("run_id") or ""))
    multiple = {"k_tests": len(p_values), "method": "holm_bonferroni",
                "alpha": 0.05, "adjusted": [], "rejected": [], "run_ids": p_run_ids}
    if p_values:
        holm = sb.holm_adjust(p_values)
        multiple.update({"adjusted": holm["adjusted"], "rejected": holm["rejected"],
                         "alpha": holm["alpha"], "k_tests": holm["k_tests"]})
    measured_costs = sum(1 for row in rows if row.get("costs_measured") is True)
    return {
        "runs": len(rows),
        "by_verdict": dict(sorted(verdicts.items())),
        "by_kind": dict(sorted(kinds.items())),
        "by_strategy": dict(sorted(strategies.items())),
        "failed_or_inconclusive_run_ids": failed,
        "multiple_testing": multiple,
        "costs_measured": bool(rows) and measured_costs == len(rows),
        "costs_measured_runs": measured_costs,
        "assumption_cost_runs": len(rows) - measured_costs,
        "budget_usd": 0.0,
        "note": NOTE,
    }


def run_experiment(spec: dict, bars_by_symbol: dict, provenance_by_symbol: dict,
                   *, results_path: Path | None = None, now=None,
                   record: bool = True) -> dict:
    """Run one validated experiment; idempotent by run_id when recording."""
    path = Path(results_path) if results_path is not None else RESULTS_FILE
    prepared, err = _prepare(spec, bars_by_symbol, provenance_by_symbol)
    if err is not None:
        return {"ok": False, "experiment_id": (spec.get("experiment_id")
                                               if isinstance(spec, dict) else None), **err}
    if record:
        for existing in load_results(path):
            if existing.get("run_id") == prepared["run_id"]:
                return {"ok": True, "status": "skipped_duplicate",
                        "run_id": prepared["run_id"], "result": existing}
    try:
        result = _evaluate_and_store(prepared, path, now)
    except Exception as exc:  # reported, never silently swallowed
        return {"ok": False, "status": "error", "run_id": prepared["run_id"],
                "experiment_id": prepared["spec"]["experiment_id"],
                "reason": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "status": "completed", "run_id": prepared["run_id"],
            "result": result}


def autonomous_cycle(specs: list[dict], bars_by_symbol: dict,
                     provenance_by_symbol: dict, *,
                     results_path: Path | None = None, now=None,
                     enabled: bool | None = None) -> dict:
    """One resumable research cycle over registered specs.

    Disabled unless opted in (`enabled=True` or `LD_RESEARCH_LAB=1`). No
    network access, no paper-state mutation, no orders. Completed run_ids are
    skipped; invalid specs are rejected; missing/invalid data is deferred so a
    later cycle may retry it.
    """
    if not auto_research_enabled(enabled):
        return {"ok": True, "status": "disabled", "enabled": False,
                "ran": [], "skipped_duplicate": [], "rejected": [], "deferred": [],
                "errors": [], "budget_usd": 0.0,
                "reason": f"research lab выключен ({LAB_AUTO_ENV}=1 для включения)"}
    path = Path(results_path) if results_path is not None else RESULTS_FILE
    ran, skipped, rejected, deferred, errors = [], [], [], [], []
    existing = {row["run_id"]: row for row in load_results(path)}
    ordered = sorted(specs or [], key=lambda s: str(s.get("experiment_id") or "")
                     if isinstance(s, dict) else "")
    for spec in ordered:
        exp_id = spec.get("experiment_id") if isinstance(spec, dict) else None
        prepared, err = _prepare(spec, bars_by_symbol, provenance_by_symbol)
        if err is not None:
            bucket = rejected if err["status"] == "rejected" else deferred
            bucket.append({"experiment_id": exp_id, **err})
            continue
        if prepared["run_id"] in existing:
            skipped.append({"experiment_id": prepared["spec"]["experiment_id"],
                            "run_id": prepared["run_id"], "status": "skipped_duplicate"})
            continue
        try:
            result = _evaluate_and_store(prepared, path, now)
        except Exception as exc:  # fail loud in the cycle output
            errors.append({"experiment_id": exp_id, "run_id": prepared["run_id"],
                           "error": f"{type(exc).__name__}: {exc}"})
            continue
        existing[prepared["run_id"]] = result
        ran.append({"experiment_id": result["experiment_id"],
                    "run_id": result["run_id"], "verdict": result["verdict"]})
    return {
        "ok": not errors,
        "status": "completed" if not errors else "completed_with_errors",
        "enabled": True,
        "ran": ran,
        "skipped_duplicate": skipped,
        "rejected": rejected,
        "deferred": deferred,
        "errors": errors,
        "budget_usd": 0.0,
        "results_file": str(path),
    }
