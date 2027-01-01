"""accuracy.py — таблица точности rule × symbol × tf по закрытым прогнозам.

Считается только по реальным закрытым сигналам журнала (status closed_*,
outcome.r не null). Мало выборки / нет OOS — честный insufficient/probation
с обязательной оговоркой, никаких выдуманных процентов.
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timezone
from typing import Any

from liquidity_desk.desk.models import (
    CLOSED_STATUSES, finite, iso_utc, utc_now,
)

MIN_N = 30
MIN_OOS_N = 10
OOS_FRACTION = 0.7


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def bootstrap_ci(rs: list[float], *, resamples: int = 200,
                 seed: int = 12345) -> list[float | None]:
    """Детерминированный bootstrap 95% CI среднего R (перцентили)."""
    vals = [float(x) for x in rs if finite(x)]
    n = len(vals)
    if n == 0:
        return [None, None]
    if n == 1:
        return [round(vals[0], 4), round(vals[0], 4)]
    rng = random.Random(seed + n)
    means = []
    for _ in range(resamples):
        means.append(sum(rng.choices(vals, k=n)) / n)
    means.sort()
    lo = means[int(0.025 * (resamples - 1))]
    hi = means[int(0.975 * (resamples - 1))]
    return [round(lo, 4), round(hi, 4)]


def verdict_for(n: int, oos_n: int, avg_r: float | None,
                hit_rate: float | None, oos_hit_rate: float | None = None,
                *, oos_avg_r: float | None = None,
                avg_r_ci_low: float | None = None) -> str:
    """Контракт v1.2: insufficient (n<30 или oos_n<10); no_edge (avg_r<=0);
    active (n>=30, oos_n>=10, avg_r>0, oos_avg_r>0, hit_rate>0,
    нижняя граница bootstrap 95% CI avg_r > 0); иначе probation."""
    if n <= 0 or n < MIN_N or oos_n < MIN_OOS_N:
        return "insufficient"
    if avg_r is not None and avg_r <= 0:
        return "no_edge"
    if (avg_r is not None and avg_r > 0
            and oos_avg_r is not None and oos_avg_r > 0
            and hit_rate is not None and hit_rate > 0
            and avg_r_ci_low is not None and avg_r_ci_low > 0):
        return "active"
    return "probation"


def _signal_source(sig: dict) -> str:
    return str(sig.get("source") or "backtest")


def _source_match(sig: dict, source: str) -> bool:
    src = _signal_source(sig)
    if str(source or "backtest") == "backtest":
        return src == "backtest"
    return src != "backtest"


def _closed(signals: list[dict]) -> list[dict]:
    out = []
    for sig in signals or []:
        if not isinstance(sig, dict):
            continue
        outcome = sig.get("outcome")
        if sig.get("status") not in CLOSED_STATUSES or not isinstance(outcome, dict):
            continue
        if not finite(outcome.get("r")) or not outcome.get("reason"):
            continue
        out.append(sig)
    return out


def _is_hit(sig: dict) -> bool:
    outcome = sig.get("outcome") or {}
    return outcome.get("reason") == "tp"


def _chrono_key(sig: dict):
    outcome = sig.get("outcome") or {}
    return (
        str(sig.get("known_at_utc") or sig.get("created_at_utc") or ""),
        str(outcome.get("exit_at_utc") or ""),
        str(sig.get("id") or ""),
    )


def _mean(values: list[float]) -> float | None:
    vals = [float(v) for v in values if finite(v)]
    return sum(vals) / len(vals) if vals else None


def group_stats(records: list[dict], *, source: str = "backtest") -> dict:
    """Метрики одной группы закрытых сигналов (хронологический OOS-split)."""
    ordered = sorted(records, key=_chrono_key)
    n = len(ordered)
    hits = sum(1 for s in ordered if _is_hit(s))
    hit_rate = hits / n if n else None
    lo, hi = wilson(hits, n)
    if n >= 2:
        split_idx = max(1, int(n * OOS_FRACTION))
    else:
        split_idx = n
    oos = ordered[split_idx:]
    oos_n = len(oos)
    oos_hits = sum(1 for s in oos if _is_hit(s))
    oos_hit_rate = oos_hits / oos_n if oos_n else None
    rs = [float((s.get("outcome") or {}).get("r")) for s in ordered
          if finite((s.get("outcome") or {}).get("r"))]
    avg_r = _mean(rs)
    ci95 = bootstrap_ci(rs)
    oos_rs = [float((s.get("outcome") or {}).get("r")) for s in oos
              if finite((s.get("outcome") or {}).get("r"))]
    oos_avg_r = _mean(oos_rs)
    equity = peak = dd = 0.0
    for r in rs:
        equity += r
        peak = max(peak, equity)
        dd = min(dd, equity - peak)
    tt = [float((s.get("outcome") or {}).get("bars_to_target")) for s in ordered
          if _is_hit(s) and finite((s.get("outcome") or {}).get("bars_to_target"))]
    avg_tt = _mean(tt)
    streak = best = 0
    for s in ordered:
        if _is_hit(s):
            streak = 0
        else:
            streak += 1
            best = max(best, streak)
    false_rate = (1.0 - hit_rate) if hit_rate is not None else None
    verdict = verdict_for(n, oos_n, avg_r, hit_rate, oos_hit_rate,
                          oos_avg_r=oos_avg_r,
                          avg_r_ci_low=ci95[0])
    measured_flags = [(s.get("outcome") or {}).get("costs_measured") for s in ordered]
    all_measured = bool(measured_flags) and all(f is True for f in measured_flags)
    caveats = []
    if n < MIN_N:
        caveats.append(f"выборка n={n} < {MIN_N} — недостаточно для решения")
    elif oos_n < MIN_OOS_N:
        caveats.append(f"OOS n={oos_n} < {MIN_OOS_N} — предварительно")
    if verdict == "no_edge":
        if avg_r is not None and avg_r <= 0:
            caveats.append(f"avg_r {avg_r:.3f} <= 0 после издержек")
        if oos_hit_rate is not None and hit_rate and oos_hit_rate < 0.5 * hit_rate:
            caveats.append("OOS-хитрейт ниже половины in-sample")
    elif verdict == "probation":
        if hit_rate is not None and hit_rate <= 0:
            caveats.append("hit_rate=0 — ни одной цели не достигнуто")
        if oos_avg_r is not None and oos_avg_r <= 0:
            caveats.append(f"OOS avg_r {oos_avg_r:.3f} <= 0")
        if ci95[0] is not None and ci95[0] <= 0:
            caveats.append("нижняя граница 95% CI avg_r <= 0 — край не подтверждён")
    if not all_measured:
        caveats.append("издержки: assumption (measured=false)")
    caveats.append(f"выборка {n}, OOS {oos_n}")
    return {
        "source": source,
        "n": n,
        "hit_rate": round(hit_rate, 4) if hit_rate is not None else None,
        "hit_rate_ci": [round(lo, 4), round(hi, 4)] if n else [0.0, 1.0],
        "oos_n": oos_n,
        "oos_hit_rate": round(oos_hit_rate, 4) if oos_hit_rate is not None else None,
        "avg_r": round(avg_r, 4) if avg_r is not None else None,
        "avg_r_ci95": ci95,
        "oos_avg_r": round(oos_avg_r, 4) if oos_avg_r is not None else None,
        "max_dd_r": round(dd, 4),
        "avg_time_to_target_bars": round(avg_tt, 2) if avg_tt is not None else None,
        "false_rate": round(false_rate, 4) if false_rate is not None else None,
        "max_losing_streak": best,
        "verdict": verdict,
        "caveat": "; ".join(caveats),
        "costs_measured": all_measured,
    }


def _calibration(records: list[dict]) -> dict | None:
    """Калибровка заявленной силы (strength/conviction): strong vs weak."""
    valued = [s for s in records if finite(s.get("strength"))]
    if len(valued) < 4:
        return None
    vals = sorted(float(s["strength"]) for s in valued)
    mid = vals[len(vals) // 2]
    strong = [s for s in valued if float(s["strength"]) >= mid]
    weak = [s for s in valued if float(s["strength"]) < mid]
    if not strong or not weak:
        return {
            "n": len(valued), "strong_n": len(strong), "weak_n": len(weak),
            "strong_hit_rate": None, "weak_hit_rate": None,
            "calibrated": None,
            "note": "все сигналы одной заявленной силы — калибровка невозможна",
        }
    strong_hit = sum(1 for s in strong if _is_hit(s)) / len(strong)
    weak_hit = sum(1 for s in weak if _is_hit(s)) / len(weak)
    calibrated = bool(strong_hit > weak_hit) if len(strong) >= 3 and len(weak) >= 3 else None
    return {
        "n": len(valued),
        "threshold": round(mid, 4),
        "strong_n": len(strong), "weak_n": len(weak),
        "strong_hit_rate": round(strong_hit, 4),
        "weak_hit_rate": round(weak_hit, 4),
        "calibrated": calibrated,
        "note": ("сильные сигналы точнее слабых" if calibrated is True
                 else "сильные не точнее слабых — градацию убрать" if calibrated is False
                 else "мало данных в корзинах — предварительно"),
    }


def build_accuracy(signals: list[dict], *, rule_id: str | None = None,
                   symbol: str | None = None, tf: str | None = None,
                   source: str = "backtest", now: Any = None) -> dict:
    src = "backtest" if str(source or "backtest") == "backtest" else "forward"
    closed = [s for s in _closed(signals) if _source_match(s, src)]
    if rule_id:
        closed = [s for s in closed if s.get("rule_id") == rule_id]
    if symbol:
        closed = [s for s in closed if str(s.get("symbol") or "").upper() == symbol.upper()]
    if tf:
        closed = [s for s in closed if str(s.get("tf") or "").lower() == tf.lower()]
    groups: dict[tuple, list[dict]] = {}
    for sig in closed:
        key = (
            str(sig.get("rule_id") or ""),
            str(sig.get("rule_version") or "1"),
            str(sig.get("setup_name") or ""),
            str(sig.get("symbol") or "").upper(),
            str(sig.get("tf") or "").lower(),
        )
        groups.setdefault(key, []).append(sig)
    out_groups = []
    calibration = []
    for key in sorted(groups):
        rid, rver, setup, sym, group_tf = key
        records = groups[key]
        stats = group_stats(records, source=src)
        out_groups.append({
            "rule_id": rid, "rule_version": rver, "setup_name": setup,
            "symbol": sym, "tf": group_tf, **stats,
        })
        cal = _calibration(records)
        if cal is not None:
            calibration.append({"rule_id": rid, "symbol": sym, "tf": group_tf, **cal})
    return {
        "generated_at_utc": iso_utc(now or datetime.now(timezone.utc)),
        "source": src,
        "groups": out_groups,
        "calibration": calibration,
    }


def aggregate_by_rule(signals: list[dict], *, source: str = "backtest") -> dict[str, dict]:
    """Сводка по rule_id (все символы/ТФ) для rulebook (по backtest)."""
    src = "backtest" if str(source or "backtest") == "backtest" else "forward"
    closed = [s for s in _closed(signals) if _source_match(s, src)]
    by_rule: dict[str, list[dict]] = {}
    for sig in closed:
        by_rule.setdefault(str(sig.get("rule_id") or ""), []).append(sig)
    return {rid: group_stats(records, source=src)
            for rid, records in by_rule.items()}


def group_verdicts(signals: list[dict], rule_id: str, *,
                   source: str = "backtest") -> list[dict]:
    """Вердикты групп rule × symbol × tf по backtest для агрегации rulebook."""
    src = "backtest" if str(source or "backtest") == "backtest" else "forward"
    groups: dict[tuple, list[dict]] = {}
    for sig in _closed(signals):
        if not _source_match(sig, src):
            continue
        if str(sig.get("rule_id") or "") != rule_id:
            continue
        key = (str(sig.get("symbol") or "").upper(),
               str(sig.get("tf") or "").lower())
        groups.setdefault(key, []).append(sig)
    out = []
    for (sym, tf), recs in sorted(groups.items()):
        st = group_stats(recs, source=src)
        out.append({"symbol": sym, "tf": tf, "n": st["n"],
                    "verdict": st["verdict"]})
    return out


def calibration_rows(signals: list[dict]) -> list[dict]:
    """Калибровка заявленной силы (strength) vs фактический hit rate."""
    closed = _closed(signals)
    groups: dict[tuple, list[dict]] = {}
    for sig in closed:
        if not finite(sig.get("strength")):
            continue
        strength = float(sig["strength"])
        key = (str(sig.get("rule_id") or ""),
               str(sig.get("symbol") or "").upper(),
               str(sig.get("tf") or "").lower(), strength)
        groups.setdefault(key, []).append(sig)
    rows = []
    for (rid, sym, tf, strength), recs in sorted(groups.items()):
        hits = sum(1 for s in recs if _is_hit(s))
        actual = hits / len(recs) if recs else None
        claimed = (round(min(1.0, max(0.0, strength / 5.0)), 4)
                   if 0 < strength <= 5 else None)
        rows.append({
            "rule_id": rid, "symbol": sym, "tf": tf,
            "bucket": f"{strength:g}", "claimed_strength": strength,
            "claimed_hit_rate": claimed,
            "n": len(recs),
            "actual_hit_rate": round(actual, 4) if actual is not None else None,
        })
    return rows
