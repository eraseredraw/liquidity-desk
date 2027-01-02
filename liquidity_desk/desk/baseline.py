"""baseline.py — random-baseline harness for the hypothesis engine.

Every hypothesis metric must be shown next to its random baseline: for a
hypothesis with ``n`` trades we build ``N`` random variants that keep the same
symbols, the same number of trades per symbol, the same sides, the same
time-of-day (hour UTC) as the observed signal bars, the same risk geometry
(stop/target rule evaluated point-in-time at the random bar), the same costs
and the same stop-first grading.  The metric is the share of random variants
whose mean net R is at least the observed mean net R (p-value) and the mean
random net R.

The harness reuses the engine's own primitives (``compute_geometry``,
``_simulate_exit``, ``_trade_record``) so costs, next-open entry, limit fills,
stop-first and timeouts are identical to the observed backtest.
"""
from __future__ import annotations

import argparse
import json
import math
import time
import zlib
from pathlib import Path
from typing import Any, Callable

import numpy as np

from liquidity_desk.desk import hypotheses as hyp

DEFAULT_VARIANTS = 200
DEFAULT_SEED = hyp.DEFAULT_SEED
BASELINE_SCHEMA = "hyp_baseline_v1"


def _make_fast_cost_fn() -> Callable[..., dict]:
    """Cost function matching hypotheses.default_trade_cost (market/maker_both).

    ``core.costs.symbol_costs`` reloads config on every call; caching the
    per-symbol parameters keeps the baseline loop fast while using exactly the
    same formulas as the engine.
    """
    cache: dict[str, dict] = {}

    def fn(symbol: str, entry: float, stop: float, days: float,
           execution: str = "market") -> dict:
        sym = str(symbol or "").strip().upper()
        c = cache.get(sym)
        if c is None:
            from liquidity_desk.core.costs import symbol_costs
            c = dict(symbol_costs(sym))
            cache[sym] = c
        risk = abs(float(entry) - float(stop))
        days_f = max(0.0, float(days or 0.0))
        spread = float(c.get("spread_pct") or 0.0)
        commission = float(c.get("commission_pct") or 0.0)
        swap = float(c.get("swap_pct_per_day") or 0.0) * days_f
        slippage = float(c.get("slippage_pct") or 0.0)
        source = str(c.get("source") or "assumption")
        measured = bool(c.get("measured"))
        if execution == "maker_both":
            total_pct = max(0.0, 0.5 * spread + 0.5 * commission + swap + slippage)
            cost_r = abs(float(entry)) * total_pct / risk if risk > 0 else 0.0
            return {"cost_r": cost_r, "total_pct": total_pct, "measured": measured,
                    "source": f"maker_both_v1:{source}", "cost_model": "maker_both_v1"}
        total_pct = spread + commission + swap + slippage
        cost_r = abs(float(entry)) * total_pct / risk if risk > 0 else 0.0
        return {"cost_r": cost_r, "total_pct": total_pct, "measured": measured,
                "source": f"market:{source}", "cost_model": "market"}

    return fn


def _as_prep(bars_or_prep: Any, tf: str) -> dict:
    if isinstance(bars_or_prep, dict) and "n" in bars_or_prep and "times" in bars_or_prep:
        return bars_or_prep
    return hyp.prepare_bars(list(bars_or_prep or []), tf)


def candidate_outcomes(prep: dict, defn: dict, symbol: str, side: int, *,
                       cost_fn=None) -> dict[int, list[float]]:
    """Net R of one independent trade at every valid signal bar, grouped by hour UTC.

    Entry timing, risk geometry, exit grading and costs are the engine's own
    (next open or limit fill, stop-first, gap fills, timeout, hold_bars).
    """
    n = int(prep["n"])
    out: dict[int, list[float]] = {}
    if n < 2:
        return out
    if cost_fn is None:
        cost_fn = _make_fast_cost_fn()
    tf_sec = int(prep["tf_sec"])
    hold = int(defn["hold_bars"])
    times = prep["times"]
    w_series = hyp._vol_scale_series(prep, defn)
    is_limit = defn["entry"].get("type") in hyp.LIMIT_ENTRY_TYPES
    window_bars = 1
    if is_limit:
        window_hours = float(defn["entry"].get("window_hours", 24))
        window_bars = max(1, int(round(window_hours * 3600.0 / tf_sec)))
    for i in range(1, n):
        if w_series is not None and not (np.isfinite(w_series[i]) and w_series[i] > 0):
            continue
        if is_limit:
            limit_price = hyp._limit_price_at(prep, defn, i, side)
            if limit_price is None:
                continue
            end_k = min(i + window_bars, n - 1)
            fill_idx = None
            for k in range(i + 1, end_k + 1):
                if side == 1 and float(prep["l"][k]) <= limit_price:
                    fill_idx = k
                    break
                if side == -1 and float(prep["h"][k]) >= limit_price:
                    fill_idx = k
                    break
            if fill_idx is None:
                continue
            entry_idx = fill_idx
            entry = float(limit_price)
        else:
            if i + 1 >= n:
                continue
            entry_idx = i + 1
            entry = float(prep["o"][entry_idx])
        geo = hyp.compute_geometry(prep, defn, i, side, entry)
        if geo is None:
            continue
        ex = hyp._simulate_exit(
            prep, geo["side"], geo["stop"], geo["target"], entry_idx, hold,
            limit_fill=is_limit, entry=entry, breakeven=defn.get("breakeven"))
        if ex["reason"] == "open":
            ex = {**ex, "reason": "end_of_data"}
        rec = hyp._trade_record(defn, symbol, prep, i, geo, ex,
                                cost_fn=cost_fn, entry_idx=entry_idx)
        net_r = rec.get("net_r")
        if net_r is None or not math.isfinite(float(net_r)):
            continue
        hour = int(times[i]) // 3600 % 24
        out.setdefault(hour, []).append(float(net_r))
    return out


def _trade_side(trade: dict) -> int:
    side = trade.get("side")
    if side in (1, -1):
        return int(side)
    direction = str(trade.get("direction") or "").lower()
    if direction == "short":
        return -1
    return 1


def _trade_hour(trade: dict) -> int:
    return int(trade.get("signal_bar_time") or 0) // 3600 % 24


def random_baseline(defn: dict, trades: list[dict],
                    bars_or_preps: dict[str, Any], *,
                    n_variants: int = DEFAULT_VARIANTS,
                    seed: int = DEFAULT_SEED,
                    match_hour: bool = True,
                    cost_fn=None) -> dict:
    """Random baseline for one hypothesis.

    ``bars_or_preps`` maps symbol -> raw bars or prepared bars (for defn['tf']).
    Returns observed mean net R, the random distribution summary and the
    one-sided p-value ``(1 + #{random mean >= observed mean}) / (N + 1)``.
    """
    n_obs = len(trades or [])
    base = {
        "hypothesis_id": defn.get("id"),
        "tf": defn.get("tf"),
        "n_observed": int(n_obs),
        "observed_avg_r_net": None,
        "n_variants": int(n_variants),
        "seed": int(seed),
        "match_hour": bool(match_hour),
        "p_value": None,
        "share_ge": None,
        "random_mean_r": None,
        "random_std_r": None,
        "random_p05_r": None,
        "random_p95_r": None,
        "random_min_r": None,
        "random_max_r": None,
        "edge_r": None,
        "key_counts": {},
        "pool_sizes": {},
        "variant_means": [],
        "reason": None,
    }
    if n_obs == 0:
        base["reason"] = "no_observed_trades"
        return base
    if n_variants < 1:
        base["reason"] = "no_variants"
        return base
    nets = [float(t["net_r"]) for t in trades if t.get("net_r") is not None]
    if len(nets) != n_obs:
        base["reason"] = "missing_net_r"
        return base
    observed_mean = float(sum(nets) / n_obs)
    base["observed_avg_r_net"] = round(observed_mean, 6)

    if cost_fn is None:
        cost_fn = _make_fast_cost_fn()

    counts: dict[tuple[str, int, int | None], int] = {}
    for tr in trades:
        sym = str(tr.get("symbol") or "").upper()
        side = _trade_side(tr)
        hour = _trade_hour(tr) if match_hour else None
        key = (sym, side, hour)
        counts[key] = counts.get(key, 0) + 1
    base["key_counts"] = {
        f"{sym}|{side}|{hour if hour is not None else 'any'}": int(cnt)
        for (sym, side, hour), cnt in sorted(counts.items(), key=lambda kv: str(kv[0]))
    }

    prep_cache: dict[str, dict] = {}
    outcome_cache: dict[tuple[str, int], dict[int, list[float]]] = {}
    pools: dict[tuple[str, int, int | None], np.ndarray] = {}
    pool_sizes: dict[str, int] = {}
    for key, cnt in counts.items():
        sym, side, hour = key
        if sym not in prep_cache:
            if sym not in bars_or_preps:
                base["reason"] = f"missing_bars:{sym}"
                return base
            prep_cache[sym] = _as_prep(bars_or_preps[sym], defn["tf"])
        prep = prep_cache[sym]
        if prep["n"] < 2:
            base["reason"] = f"insufficient_bars:{sym}"
            return base
        oc_key = (sym, side)
        if oc_key not in outcome_cache:
            outcome_cache[oc_key] = candidate_outcomes(
                prep, defn, sym, side, cost_fn=cost_fn)
        by_hour = outcome_cache[oc_key]
        if match_hour:
            values = by_hour.get(int(hour), [])
        else:
            values = [v for h in sorted(by_hour) for v in by_hour[h]]
        if not values:
            base["reason"] = f"empty_pool:{sym}|{side}|{hour}"
            return base
        pools[key] = np.asarray(values, dtype=float)
        pool_sizes[f"{sym}|{side}|{hour if hour is not None else 'any'}"] = len(values)
    base["pool_sizes"] = pool_sizes

    rng = np.random.default_rng(int(seed))
    keys = sorted(pools, key=lambda k: (str(k[0]), k[1], -1 if k[2] is None else k[2]))
    means = np.empty(int(n_variants), dtype=float)
    for v in range(int(n_variants)):
        total = 0.0
        for key in keys:
            pool = pools[key]
            k = counts[key]
            idx = rng.integers(0, len(pool), size=k)
            total += float(pool[idx].sum())
        means[v] = total / n_obs
    ge = int(np.sum(means >= observed_mean - 1e-12))
    p_value = (1.0 + ge) / (float(n_variants) + 1.0)
    base.update({
        "p_value": round(float(p_value), 6),
        "share_ge": round(ge / float(n_variants), 6),
        "random_mean_r": round(float(means.mean()), 6),
        "random_std_r": round(float(means.std(ddof=1)) if n_variants > 1 else 0.0, 6),
        "random_p05_r": round(float(np.quantile(means, 0.05)), 6),
        "random_p95_r": round(float(np.quantile(means, 0.95)), 6),
        "random_min_r": round(float(means.min()), 6),
        "random_max_r": round(float(means.max()), 6),
        "edge_r": round(observed_mean - float(means.mean()), 6),
        "variant_means": [round(float(x), 6) for x in means],
    })
    return base


def _seed_for(hid: str, seed: int) -> int:
    return int(seed) + int(zlib.crc32(str(hid).encode("utf-8")) % 1_000_000)


def run_registry_baseline(registry: str | Path | None = None, *,
                          symbols: list[str] | None = None,
                          n_variants: int = DEFAULT_VARIANTS,
                          seed: int = DEFAULT_SEED,
                          match_hour: bool = True,
                          allow_network: bool = False,
                          refresh: bool = False,
                          bars_provider: Callable[[str, str], list[dict]] | None = None,
                          funding_provider: Callable[[str], list[dict]] | None = None,
                          cost_fn=None,
                          now: Any = None) -> dict:
    """Backtest every registry hypothesis and attach its random baseline."""
    started = time.time()
    defs = hyp.load_registry(registry)
    now_dt = hyp.utc_now(now) if now is not None else None
    cli_symbols = None
    if symbols:
        cli_symbols = {str(s).strip().upper() for s in symbols if str(s).strip()}
    if bars_provider is None:
        def _bars(symbol: str, tf: str) -> list[dict]:
            return hyp.load_hyp_bars(symbol, tf, allow_network=allow_network,
                                     refresh=refresh, now=now_dt)
        bars_provider = _bars
    if funding_provider is None:
        def _funding(symbol: str) -> list[dict]:
            return hyp.load_funding(symbol, allow_network=allow_network)
        funding_provider = _funding
    prep_cache: dict[tuple[str, str], dict] = {}
    funding_cache: dict[str, list[dict]] = {}

    def _prep(symbol: str, tf: str) -> dict | None:
        key = (symbol, tf)
        if key not in prep_cache:
            try:
                bars = bars_provider(symbol, tf)
            except Exception:
                bars = []
            bars = bars or []
            if now_dt is not None:
                bars = hyp._normalize_bars(bars, tf, now=now_dt)
            prep_cache[key] = hyp.prepare_bars(bars, tf)
        prep = prep_cache[key]
        return prep if prep["n"] >= 2 else None

    def _funding_for(symbol: str) -> list[dict]:
        if symbol not in funding_cache:
            try:
                funding_cache[symbol] = funding_provider(symbol) or []
            except Exception:
                funding_cache[symbol] = []
        return funding_cache[symbol]

    results: list[dict] = []
    for defn in defs:
        hid = str(defn["id"])
        raw_symbols = defn["symbols"]
        target = list(hyp.ALL_SYMBOLS) if raw_symbols == ["ALL"] else list(raw_symbols)
        if cli_symbols is not None:
            target = [s for s in target if s in cli_symbols]
        is_funding = defn["entry"].get("type") == "funding_extreme"
        trades: list[dict] = []
        preps: dict[str, dict] = {}
        for symbol in target:
            prep = _prep(symbol, defn["tf"])
            if prep is None:
                continue
            preps[symbol] = prep
            funding = _funding_for(symbol) if is_funding else None
            res = hyp.run_symbol(defn, symbol, prep, funding=funding,
                                 cost_fn=cost_fn, allow_last=False, close_at_end=True)
            trades.extend(res["trades"])
        trades.sort(key=lambda t: (int(t["signal_bar_time"]), str(t["symbol"]),
                                   int(t["entry_bar_time"] or 0)))
        bl = random_baseline(defn, trades, preps, n_variants=n_variants,
                             seed=_seed_for(hid, seed), match_hour=match_hour,
                             cost_fn=cost_fn)
        bl["title"] = defn.get("title")
        bl["family"] = defn.get("family")
        bl["horizon"] = defn.get("horizon")
        bl["n_symbols"] = len(preps)
        results.append(bl)

    with_baseline = [r for r in results if r.get("p_value") is not None]
    summary = {
        "total": len(results),
        "with_baseline": len(with_baseline),
        "without_baseline": len(results) - len(with_baseline),
        "p_le_005": sum(1 for r in with_baseline if (r.get("p_value") or 1.0) <= 0.05),
        "p_le_010": sum(1 for r in with_baseline if (r.get("p_value") or 1.0) <= 0.10),
        "observed_positive": sum(1 for r in with_baseline
                                 if (r.get("observed_avg_r_net") or 0.0) > 0),
        "beats_random_mean": sum(1 for r in with_baseline
                                 if (r.get("edge_r") or 0.0) > 0),
    }
    return {
        "schema": BASELINE_SCHEMA,
        "n_variants": int(n_variants),
        "seed": int(seed),
        "match_hour": bool(match_hour),
        "summary": summary,
        "hypotheses": results,
        "elapsed_sec": round(time.time() - started, 3),
    }


def _fmt(v: Any, nd: int = 3) -> str:
    if v is None:
        return "—"
    if isinstance(v, (int, float)):
        return f"{float(v):.{nd}f}"
    return str(v)


def _print_summary(result: dict) -> None:
    s = result.get("summary") or {}
    print(f"baseline: hypotheses={s.get('total')} with_baseline={s.get('with_baseline')} "
          f"without={s.get('without_baseline')} p<=0.05={s.get('p_le_005')} "
          f"p<=0.10={s.get('p_le_010')} beats_random_mean={s.get('beats_random_mean')} "
          f"variants={result.get('n_variants')} elapsed={result.get('elapsed_sec')}s")
    header = (f"{'ID':<32} {'N':>5} {'AVG_R':>8} {'RAND_R':>8} {'EDGE':>8} "
              f"{'P':>7} {'SHARE':>7}")
    print(header)
    print("-" * len(header))
    for r in result.get("hypotheses") or []:
        print(f"{str(r.get('hypothesis_id'))[:32]:<32} {int(r.get('n_observed') or 0):>5} "
              f"{_fmt(r.get('observed_avg_r_net')):>8} {_fmt(r.get('random_mean_r')):>8} "
              f"{_fmt(r.get('edge_r')):>8} {_fmt(r.get('p_value')):>7} "
              f"{_fmt(r.get('share_ge')):>7}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Random-baseline harness for hypotheses")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="run registry and attach random baselines")
    p_run.add_argument("--registry", default=None)
    p_run.add_argument("--symbols", default="")
    p_run.add_argument("--variants", type=int, default=DEFAULT_VARIANTS)
    p_run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_run.add_argument("--no-match-hour", action="store_true")
    p_run.add_argument("--offline", action="store_true")
    p_run.add_argument("--refresh", action="store_true")
    p_run.add_argument("--json", action="store_true")
    p_run.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    if args.command != "run":
        return 1
    syms = [s.strip() for s in args.symbols.split(",") if s.strip()] if args.symbols else None
    try:
        result = run_registry_baseline(
            args.registry, symbols=syms, n_variants=args.variants, seed=args.seed,
            match_hour=not args.no_match_hour, allow_network=not args.offline,
            refresh=args.refresh, now=hyp.utc_now())
    except hyp.HypothesisRegistryError as exc:
        print("ошибка реестра:")
        for err in exc.errors:
            print(f"  - {err}")
        return 2
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                            encoding="utf-8")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        _print_summary(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
