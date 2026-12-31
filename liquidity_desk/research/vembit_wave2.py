# -*- coding: utf-8 -*-
"""vembit_wave2.py — second-wave offline research on Vembit-style rules.

Tests the 15 research-only Vembit-style strategies with wider parameter grids
(wider stops, larger targets, trend/session filters), per-symbol assumption
costs via ``core.costs.cost_r`` (measured=false), chronological train / OOS /
holdout splits, and Benjamini–Hochberg correction over every tested trial.

Rules of honesty:
  * parameters are selected on TRAIN only; OOS and holdout are evaluation
    windows, never selection inputs;
  * trades crossing a split boundary are purged from both sides, so no split
    ever consumes prices from a later window;
  * the holdout window is reported for transparency and is never tuned on;
  * a strategy is promoted only if it passes strict criteria (positive train
    and OOS, OOS n >= 100, PF > 1.1, WR > 40%, >= 7/10 positive symbols,
    BH q < 0.05 and positive holdout); otherwise the verdict stays
    ``research_only_no_promotion``;
  * this module never writes signals, orders, alerts or the paper ledger.
"""

from __future__ import annotations

import argparse
import datetime as dt
import itertools
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCHF", "GBPJPY",
           "EURJPY", "XAUUSD", "DAX", "BTCUSD"]
MIN_TRAIN_TRADES = 30
H1_TRAIN_END = "2025-11-01T00:00:00+00:00"
H1_OOS_END = "2026-07-01T00:00:00+00:00"
VERDICT_NO_PROMOTION = "research_only_no_promotion"


def load_bars(tf: str, *, root: Path | str | None = None) -> dict[str, list[dict]]:
    """Load cached closed bars offline (H1 2y or M15 60d); no network."""
    from liquidity_desk.research import m15_strategies as m15

    base = Path(root) if root is not None else ROOT
    out: dict[str, list[dict]] = {}
    for sym in SYMBOLS:
        if tf == "h1":
            path = base / "var" / "cache" / "lock" / f"{sym}_1h_2y.json"
            if not path.is_file():
                continue
            try:
                rows = m15._clean_rows(json.loads(path.read_text(encoding="utf-8"))["rows"])
            except (OSError, KeyError, ValueError):
                continue
        elif tf == "m15":
            path = base / "var" / "cache" / "candles" / f"{sym}_15m_60d.json"
            if not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                rows = m15._clean_rows(data.get("candles") or [])
            except (OSError, ValueError):
                continue
        else:
            raise ValueError("tf must be 'h1' or 'm15'")
        if rows:
            out[sym] = rows
    return out


def grids(tf: str) -> dict[str, dict[str, list]]:
    """Expanded grids; H1 excludes M15-only session rules and uses wider stops."""
    from liquidity_desk.research import vembit_layer as vl

    out: dict[str, dict[str, list]] = {}
    for name, base in vl.VEMBIT_SWEEP_GRIDS.items():
        if tf == "h1" and name in ("v_session_range_breakout", "v_ict_silver_bullet"):
            continue
        d = {k: list(v) for k, v in base.items()}
        if name == "v_session_range_breakout":
            d["buffer_atr"] = [0.0, 0.1, 0.5]
        elif tf == "h1":
            d["stop_buffer_atr"] = [0.5, 1.0]
        else:
            d["stop_buffer_atr"] = [0.1, 0.5, 1.0]
        if "tp_r" in d:
            d["tp_r"] = [2.0, 3.0, 4.0] if tf == "h1" else [1.5, 2.0, 3.0, 4.0]
        if name == "v_rsi_reversal":
            d.pop("oversold", None)
            d.pop("overbought", None)
            d["levels"] = [(25.0, 75.0), (30.0, 70.0)]
        if name == "v_golden_cross":
            d["fast"] = [20, 50]
            d["slow"] = [100, 200]
        if name == "v_macd_momentum":
            d["fast"] = [8, 12]
            d["slow"] = [21, 26]
        out[name] = d
    return out


def iter_combos(grid: dict[str, list]):
    keys = list(grid)
    values = []
    for key in keys:
        val = grid[key]
        if key == "levels":
            values.append([{"oversold": a, "overbought": b} for a, b in val])
        else:
            values.append(list(val))
    for combo in itertools.product(*values):
        params = {}
        for key, val in zip(keys, combo):
            if key == "levels":
                params.update(val)
            else:
                params[key] = val
        if params.get("fast") and params.get("slow") and params["fast"] >= params["slow"]:
            continue
        yield params


def splits(tf: str, bars: dict[str, list[dict]]) -> tuple[int, int]:
    if tf == "h1":
        train_end = int(dt.datetime.fromisoformat(H1_TRAIN_END).timestamp())
        oos_end = int(dt.datetime.fromisoformat(H1_OOS_END).timestamp())
        return train_end, oos_end
    times = sorted(b["time"] for rows in bars.values() for b in rows)
    if not times:
        return 0, 0
    return times[int(len(times) * 0.50)], times[int(len(times) * 0.75)]


def _ema(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < period:
        return out
    k = 2.0 / (period + 1.0)
    ema = sum(values[:period]) / period
    out[period - 1] = ema
    for i in range(period, len(values)):
        ema = values[i] * k + ema * (1 - k)
        out[i] = ema
    return out


def stats(trades: list[dict]) -> dict:
    if not trades:
        return {"n": 0, "avg": 0.0, "gross": 0.0, "pf": 0.0, "wr": 0.0, "total": 0.0}
    nets = [float(t["net_r"]) for t in trades]
    gross = [float(t["gross_r"]) for t in trades]
    wins = [x for x in nets if x > 0]
    losses = [-x for x in nets if x < 0]
    return {
        "n": len(nets),
        "avg": round(sum(nets) / len(nets), 4),
        "gross": round(sum(gross) / len(gross), 4),
        "pf": round(sum(wins) / sum(losses), 3) if losses else 99.0,
        "wr": round(len(wins) / len(nets), 3),
        "total": round(sum(nets), 2),
    }


def pvalue(values: list[float]) -> float:
    n = len(values)
    if n < 3:
        return 1.0
    mean = sum(values) / n
    var = sum((x - mean) ** 2 for x in values) / (n - 1)
    if var <= 0:
        return 1.0 if mean <= 0 else 0.0
    t = mean / math.sqrt(var / n)
    return max(0.0, min(1.0, math.erfc(abs(t) / math.sqrt(2.0))))


def _filters(tf: str):
    flt = {
        "all": lambda t: True,
        "trend": lambda t: (t["ema200"] is not None and (
            (t["side"] == 1 and t["close_at_sig"] > t["ema200"]) or
            (t["side"] == -1 and t["close_at_sig"] < t["ema200"]))),
        "session": lambda t: 7 <= t["hour"] < 20,
    }
    if tf == "m15":
        flt["trend+session"] = lambda t: (flt["trend"](t) and flt["session"](t))
    return flt


def evaluate_strategy(bars_by_sym: dict[str, list[dict]], ctx: dict,
                      name: str, params: dict, bar_hours: float) -> list[dict]:
    from liquidity_desk.core import costs as core_costs
    from liquidity_desk.research import m15_strategies as m15
    from liquidity_desk.research import vembit_layer as vl

    fn = vl.VEMBIT_STRATEGIES[name]["fn"]
    trades: list[dict] = []
    for sym, rows in bars_by_sym.items():
        try:
            events = fn(rows, **params)
        except Exception:
            continue
        if not events:
            continue
        raw = m15.evaluate_events(rows, events, cost_r=0.0, max_hold_bars=32)
        ema200, hours = ctx[sym]
        for t in raw:
            sb = t.get("signal_bar")
            if sb is None or sb >= len(rows):
                continue
            days = max(0.0, t["bars_held"] * bar_hours / 24.0)
            try:
                c = core_costs.cost_r(sym, t["entry"], t["stop"], days)["cost_r"]
            except Exception as exc:
                raise ValueError(
                    f"cost configuration failed for {sym}: "
                    f"{type(exc).__name__}: {exc}") from exc
            t["cost_r"] = round(c, 4)
            t["net_r"] = round(t["gross_r"] - c, 4)
            t["symbol"] = sym
            t["close_at_sig"] = rows[sb]["close"]
            t["ema200"] = ema200[sb]
            t["hour"] = hours[sb]
            trades.append(t)
    trades.sort(key=lambda t: (t["entry_time"], t["symbol"]))
    return trades


def _ctx(bars_by_sym: dict[str, list[dict]]) -> dict:
    out = {}
    for sym, rows in bars_by_sym.items():
        closes = [b["close"] for b in rows]
        hours = [dt.datetime.fromtimestamp(b["time"], dt.timezone.utc).hour for b in rows]
        out[sym] = (_ema(closes, 200), hours)
    return out


def split_trades(trades: list[dict], train_end: int,
                 oos_end: int) -> tuple[list[dict], list[dict], list[dict]]:
    """Chronological train / OOS / holdout split with boundary purging.

    A trade belongs to a split only when BOTH its entry and its exit bar are
    inside that split's window. Trades whose holding period crosses a split
    boundary are purged from both sides, so train statistics never consume
    OOS prices and OOS statistics never consume holdout prices.
    """
    tr, oo, ho = [], [], []
    for t in trades:
        et, xt = t.get("entry_time"), t.get("exit_time")
        if et is None or xt is None:
            continue
        if et < train_end and xt < train_end:
            tr.append(t)
        elif train_end <= et < oos_end and xt < oos_end:
            oo.append(t)
        elif et >= oos_end:
            ho.append(t)
    return tr, oo, ho


def run_tf(tf: str, *, root: Path | str | None = None, min_train: int = MIN_TRAIN_TRADES) -> dict:
    from liquidity_desk.research import quant_audit as qa

    bar_hours = 1.0 if tf == "h1" else 0.25
    bars_by_sym = load_bars(tf, root=root)
    ctx = _ctx(bars_by_sym)
    train_end, oos_end = splits(tf, bars_by_sym)
    flt = _filters(tf)
    trials = []
    for name, grid in grids(tf).items():
        for params in iter_combos(grid):
            trades = evaluate_strategy(bars_by_sym, ctx, name, params, bar_hours)
            if not trades:
                continue
            for fname, ffn in flt.items():
                sub = [t for t in trades if ffn(t)]
                tr, oo, ho = split_trades(sub, train_end, oos_end)
                per_sym: dict[str, list[float]] = {}
                for t in oo:
                    per_sym.setdefault(t["symbol"], []).append(t["net_r"])
                pos_syms = sum(1 for v in per_sym.values()
                               if len(v) >= 3 and sum(v) / len(v) > 0)
                trials.append({
                    "strategy": name, "filter": fname, "params": params,
                    "train": stats(tr), "oos": stats(oo), "holdout": stats(ho),
                    "p_oos": round(pvalue([t["net_r"] for t in oo]) if len(oo) >= 10 else 1.0, 5),
                    "oos_pos_symbols": pos_syms, "oos_symbols": len(per_sym),
                })
    bh = qa.benjamini_hochberg([t["p_oos"] for t in trials], alpha=0.05)
    for t, rr in zip(trials, bh.get("results") or []):
        t["q_oos"] = round(float(rr["p_adjusted"]), 5)
    eligible = [t for t in trials if t["train"]["n"] >= int(min_train)
                and t["train"]["avg"] > 0]
    best_by: dict[tuple[str, str], dict] = {}
    for t in eligible:
        key = (t["strategy"], t["filter"])
        if key not in best_by or t["train"]["avg"] > best_by[key]["train"]["avg"]:
            best_by[key] = t
    selected = sorted(best_by.values(), key=lambda x: -x["train"]["avg"])
    strict = [t for t in selected if passes_strict(t)]
    watch = watchlist_candidates(selected)
    return {
        "tf": tf, "generated": dt.datetime.now(dt.timezone.utc).isoformat(),
        "bar_hours": bar_hours,
        "splits": {
            "train_end": train_end, "oos_end": oos_end,
            "train_end_utc": dt.datetime.fromtimestamp(train_end, dt.timezone.utc).isoformat()
            if train_end else None,
            "oos_end_utc": dt.datetime.fromtimestamp(oos_end, dt.timezone.utc).isoformat()
            if oos_end else None,
        },
        "costs": "per-symbol assumption cost_r via core.costs.cost_r (measured=false)",
        "symbols": sorted(bars_by_sym),
        "trials": len(trials),
        "eligible_train_positive": len(eligible),
        "selected": selected,
        "strict_survivors": strict,
        "watchlist": watch,
        "top_oos_among_eligible": sorted(eligible, key=lambda x: -x["oos"]["avg"])[:25],
    }


def passes_strict(t: dict) -> bool:
    oo = t.get("oos") or {}
    ho = t.get("holdout") or {}
    return bool(
        t.get("train", {}).get("avg", 0) > 0
        and oo.get("n", 0) >= 100 and oo.get("avg", 0) > 0
        and oo.get("pf", 0) > 1.1 and oo.get("wr", 0) > 0.40
        and t.get("oos_pos_symbols", 0) >= 7
        and t.get("q_oos", 1.0) < 0.05
        and ho.get("n", 0) >= 30 and ho.get("avg", 0) > 0
    )


def watchlist_candidates(selected: list[dict]) -> list[dict]:
    """Weak-but-consistent candidates: train, OOS and holdout all positive."""
    out = []
    for t in selected:
        tr, oo, ho = t.get("train") or {}, t.get("oos") or {}, t.get("holdout") or {}
        if (tr.get("n", 0) >= 100 and oo.get("n", 0) >= 100 and ho.get("n", 0) >= 50
                and tr.get("avg", 0) > 0 and oo.get("avg", 0) > 0 and ho.get("avg", 0) > 0):
            out.append(t)
    return sorted(out, key=lambda x: -(x["oos"]["avg"] + x["holdout"]["avg"]))


def compact_report(result: dict) -> dict:
    strict = result.get("strict_survivors") or []
    return {
        "tf": result.get("tf"),
        "generated": result.get("generated"),
        "splits": result.get("splits"),
        "costs": result.get("costs"),
        "symbols": result.get("symbols"),
        "trials": result.get("trials"),
        "eligible_train_positive": result.get("eligible_train_positive"),
        "strict_survivors": strict,
        "promotion": VERDICT_NO_PROMOTION if not strict else "candidate_for_review",
        "watchlist": result.get("watchlist") or [],
        "selected": result.get("selected") or [],
        "top_oos_among_eligible": result.get("top_oos_among_eligible") or [],
        "note": ("Offline research only: train-only parameter selection, per-symbol "
                 "assumption costs (measured=false), BH across all trials, holdout "
                 "reported not tuned. No signals/orders/alerts are created."),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vembit wave-2 offline research")
    parser.add_argument("--tf", choices=["h1", "m15", "both"], default="both")
    parser.add_argument("--out", type=Path, default=ROOT / "reports" / "vembit_wave2.json")
    parser.add_argument("--min-train", type=int, default=MIN_TRAIN_TRADES)
    args = parser.parse_args(argv)
    tfs = ["h1", "m15"] if args.tf == "both" else [args.tf]
    out = {
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(),
        "promotion": VERDICT_NO_PROMOTION,
        "note": ("Second-wave Vembit-style research: parameter/filter search with "
                 "train-only selection, OOS and holdout reporting, assumption costs "
                 "(measured=false), BH multiple-testing correction. Nothing is wired "
                 "to live/paper/alerts."),
        "results": {},
    }
    for tf in tfs:
        res = run_tf(tf, min_train=args.min_train)
        out["results"][tf] = compact_report(res)
        strict = out["results"][tf]["strict_survivors"]
        print(f"[{tf}] trials={res['trials']} eligible={res['eligible_train_positive']} "
              f"strict={len(strict)} watchlist={len(out['results'][tf]['watchlist'])}")
    if any(r["strict_survivors"] for r in out["results"].values()):
        out["promotion"] = "candidate_for_review"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
