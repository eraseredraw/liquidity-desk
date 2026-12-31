"""quant_audit.py — small dependency-free statistical audit for research trades.

Pure Python, deterministic (explicit seed), research-only. It does not fetch
data, place orders, or change any production/paper state. The purpose is to
put honest uncertainty around a trade list instead of reporting a single
average R: bootstrap confidence interval, normal-approximation t-stat and
Monte Carlo drawdown distribution.

Caveats: assumes trades are independent and identically distributed; serial
correlation, regime shifts and multiple testing are not corrected here. A
positive interval is still not proof of future edge.
"""

from __future__ import annotations

import math
import random
import statistics

NOTE = (
    "Descriptive statistical audit of a trade list only; independence and "
    "stationarity are assumptions, multiple testing is not corrected, and "
    "past R multiples do not guarantee future results."
)


def _clean(values) -> list[float]:
    out = []
    for value in values or []:
        try:
            x = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(x):
            out.append(x)
    return out


def bootstrap_ci(values, *, iterations: int = 1000, seed: int = 42,
                 confidence: float = 0.95) -> dict:
    """Percentile bootstrap CI for the mean and P(mean > 0)."""
    xs = _clean(values)
    if not xs:
        return {"n": 0, "mean": None, "ci_low": None, "ci_high": None,
                "prob_mean_positive": None, "iterations": int(iterations),
                "confidence": float(confidence), "seed": int(seed),
                "note": NOTE}
    if int(iterations) < 1:
        raise ValueError("iterations must be >= 1")
    if not (0 < float(confidence) < 1):
        raise ValueError("confidence must be between 0 and 1")
    rng = random.Random(int(seed))
    n = len(xs)
    means = []
    for _ in range(int(iterations)):
        sample = [xs[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    alpha = (1.0 - float(confidence)) / 2.0
    lo_idx = max(0, min(len(means) - 1, int(alpha * len(means))))
    hi_idx = max(0, min(len(means) - 1, int((1.0 - alpha) * len(means)) - 1))
    mean = sum(xs) / n
    positive = sum(1 for m in means if m > 0) / len(means)
    return {
        "n": n, "mean": round(mean, 4),
        "ci_low": round(means[lo_idx], 4), "ci_high": round(means[hi_idx], 4),
        "prob_mean_positive": round(positive, 4),
        "iterations": int(iterations), "confidence": float(confidence),
        "seed": int(seed), "note": NOTE,
    }


def monte_carlo_drawdown(values, *, iterations: int = 1000, seed: int = 42) -> dict:
    """Bootstrap-resample the trade sequence and describe max drawdown in R."""
    xs = _clean(values)
    if not xs:
        return {"n": 0, "observed_max_dd_r": 0.0, "p50_max_dd_r": None,
                "p95_max_dd_r": None, "worst_max_dd_r": None,
                "iterations": int(iterations), "seed": int(seed), "note": NOTE}
    if int(iterations) < 1:
        raise ValueError("iterations must be >= 1")
    rng = random.Random(int(seed))
    n = len(xs)
    dds = []
    for _ in range(int(iterations)):
        cum = peak = dd = 0.0
        for _ in range(n):
            cum += xs[rng.randrange(n)]
            if cum > peak:
                peak = cum
            if peak - cum > dd:
                dd = peak - cum
        dds.append(dd)
    dds.sort()
    cum = peak = observed = 0.0
    for x in xs:
        cum += x
        peak = max(peak, cum)
        observed = max(observed, peak - cum)
    return {
        "n": n, "observed_max_dd_r": round(observed, 4),
        "p50_max_dd_r": round(dds[int(0.50 * (len(dds) - 1))], 4),
        "p95_max_dd_r": round(dds[int(0.95 * (len(dds) - 1))], 4),
        "worst_max_dd_r": round(dds[-1], 4),
        "iterations": int(iterations), "seed": int(seed), "note": NOTE,
    }


def benjamini_hochberg(p_values, *, alpha: float = 0.05) -> dict:
    """Benjamini-Hochberg FDR adjustment for a list of p-values.

    Preserves input order; returns adjusted p-values and reject flags.
    This corrects only the supplied family — callers must state which
    hypotheses belong to it.
    """
    try:
        ps = [float(p) for p in (p_values or [])]
    except (TypeError, ValueError) as exc:
        raise ValueError("p-values must be numeric") from exc
    if any(not math.isfinite(p) or not (0.0 <= p <= 1.0) for p in ps):
        raise ValueError("p-values must be finite and between 0 and 1")
    if not (math.isfinite(float(alpha)) and 0.0 < float(alpha) < 1.0):
        raise ValueError("alpha must be between 0 and 1")
    m = len(ps)
    if m == 0:
        return {"m": 0, "alpha": float(alpha), "results": [],
                "any_significant": False, "note": NOTE}
    order = sorted(range(m), key=lambda i: (ps[i], i))
    adjusted = [0.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        idx = order[rank - 1]
        running = min(running, ps[idx] * m / rank)
        adjusted[idx] = min(1.0, running)
    results = [
        {"index": i, "p": round(ps[i], 6),
         "p_adjusted": round(adjusted[i], 6),
         "reject": adjusted[i] <= float(alpha)}
        for i in range(m)
    ]
    return {
        "m": m, "alpha": float(alpha), "results": results,
        "any_significant": any(r["reject"] for r in results),
        "note": "BH FDR adjustment applies only to the supplied p-value family; " + NOTE,
    }


def audit(values, *, iterations: int = 1000, seed: int = 42) -> dict:
    """Combine mean, bootstrap CI, t-stat and Monte Carlo drawdown."""
    xs = _clean(values)
    if not xs:
        return {"n": 0, "mean_r": None, "std_r": None, "t_stat": None,
                "p_value_normal": None, "bootstrap": bootstrap_ci([], iterations=iterations, seed=seed),
                "drawdown": monte_carlo_drawdown([], iterations=iterations, seed=seed),
                "note": NOTE}
    mean = sum(xs) / len(xs)
    std = statistics.pstdev(xs) if len(xs) > 1 else 0.0
    if std > 0:
        t_stat = mean / (std / math.sqrt(len(xs)))
        p_value = math.erfc(abs(t_stat) / math.sqrt(2.0))
    else:
        t_stat = None if mean == 0 else math.copysign(float("inf"), mean)
        p_value = None
    return {
        "n": len(xs), "mean_r": round(mean, 4),
        "std_r": round(std, 4),
        "t_stat": None if t_stat is None or not math.isfinite(t_stat) else round(t_stat, 3),
        "p_value_normal": None if p_value is None else round(p_value, 5),
        "bootstrap": bootstrap_ci(xs, iterations=iterations, seed=seed),
        "drawdown": monte_carlo_drawdown(xs, iterations=iterations, seed=seed),
        "note": NOTE,
    }
