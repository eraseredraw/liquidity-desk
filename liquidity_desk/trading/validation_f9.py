"""validation_f9.py — full F9 validation protocol for event-driven setups.

Builds on F4 ``setups_backtest.py``: same event-driven detectors and net costs,
but adds explicit chronological DEV / OOS / HOLDOUT slices, PF, required WR,
1000-draw bootstrap CIs, buy & hold benchmark, Holm + BH multiple-testing,
12m x 3m walk-forward stability, Wilson kill gate, GO gate and H70 verdict.

All outputs carry honest cost metadata:
``costs_measured=false``, ``costs_source="assumption"``, ``measured=false``
until F1 is unblocked with measured MT5 costs.

CLI writes ``reports/f9_validation_report.json``. No live config is touched.
"""
from __future__ import annotations

import json
import os
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import liquidity_desk.core.costs as costs
import liquidity_desk.trading.setups_backtest as sb

HERE = Path(__file__).resolve().parents[2]
REPORT_PATH = HERE / "reports" / "f9_validation_report.json"
CACHE_DIR = HERE / "var" / "cache" / "f9"
LOCK_CACHE = HERE / "var" / "cache" / "lock"
AGENT_EVENTS = HERE / "var" / "agent_events.jsonl"
SCHEMA_VERSION = "f9.validation.v1"
TIERS = ("A", "B", "C", "D")

DEFAULTS = {
    "dev_frac": 0.50,
    "oos_frac": 0.25,
    "holdout_frac": 0.25,
    "bootstrap_n": 1000,
    "bootstrap_seed": 42,
    "min_holdout_n": 20,
    "min_holdout_exp": 0.3,
    "h70_min_n": 50,
    "h70_min_wr": 70.0,
    "h70_min_wilson_low": 60.0,
    "alpha": 0.05,
    "walk_forward_train_months": 12,
    "walk_forward_test_months": 3,
    "h1_hold_bars": 24,
    "h1_bars_per_day": 24,
    "m5_hold_bars": 24,
    "m5_bars_per_day": 24 * 12,
}

H70_FALLBACK = {
    "stop_atr": 1.0,
    "target_atr": [3.0, 4.0],
    "expected_wr_pct": [30, 45],
    "expectancy": "positive net expectancy",
    "condition": "positive net expectancy must be measured on holdout after F1 unblock",
}


def _cost_flags() -> dict:
    meta = costs.load_costs().get("_meta") or {}
    return {
        "costs_measured": bool(meta.get("measured", False)),
        "costs_source": meta.get("source", "assumption"),
        "measured": bool(meta.get("measured", False)),
    }


def _net_values(trades: list[dict]) -> list[float]:
    return [float(t["net_r"]) for t in trades
            if t.get("result") in ("win", "loss") and "net_r" in t]


def split_dev_oos_holdout(trades: list[dict], dev_frac: float | None = None,
                          oos_frac: float | None = None) -> dict:
    """Chronological 50/25/25 trade-index split: dev -> oos -> holdout."""
    df = float(DEFAULTS["dev_frac"] if dev_frac is None else dev_frac)
    of = float(DEFAULTS["oos_frac"] if oos_frac is None else oos_frac)
    rows = sorted(trades or [], key=lambda t: str(t.get("entry_ts") or ""))
    n = len(rows)
    if n >= 3:
        k1 = max(1, min(n - 2, int(n * df)))
        k2 = max(k1 + 1, min(n - 1, int(n * (df + of))))
    elif n:
        k1, k2 = n, n
    else:
        k1 = k2 = 0
    chunks = {"dev": rows[:k1], "oos": rows[k1:k2], "holdout": rows[k2:]}
    ranges = {}
    for name, part in chunks.items():
        ranges[name] = {
            "n": len(part),
            "start": part[0].get("entry_ts") if part else None,
            "end": part[-1].get("entry_ts") if part else None,
        }
    return {**chunks, "ranges": ranges,
            "boundaries": {"k_dev": k1, "k_oos": k2, "total": n}}


def table_metrics(trades: list[dict]) -> dict:
    """F9 table row metrics: n, WR [Wilson 95%], expR net, PF, maxDD, req WR."""
    s = sb.summarize(trades)
    n = int(s.get("n_closed") or 0)
    flags = _cost_flags()
    return {
        "n": n,
        "winrate": s.get("winrate_net"),
        "wilson_low": s.get("ci_low") if n else None,
        "wilson_high": s.get("ci_high") if n else None,
        "wilson_95": ([s.get("ci_low"), s.get("ci_high")] if n else None),
        "expR_net": s.get("net_exp"),
        "PF": s.get("profit_factor"),
        "maxDD": s.get("max_drawdown_r"),
        "required_win_rate": s.get("required_win_rate"),
        **flags,
    }


def tier_tables(trades: list[dict]) -> dict[str, dict]:
    """Metrics grouped by setup tier A-D (absent tiers still reported with n=0)."""
    out: dict[str, dict] = {}
    for tier in TIERS:
        rows = [t for t in trades if str(t.get("tier") or "B") == tier]
        out[tier] = {"tier": tier, **table_metrics(rows)}
    return out


def evaluate_split(trades: list[dict]) -> dict:
    """Metrics + bootstrap + kill + GO gates for one slice."""
    summary = sb.summarize(trades)
    boot = sb.bootstrap_stats(trades, n_boot=DEFAULTS["bootstrap_n"],
                              seed=DEFAULTS["bootstrap_seed"])
    kill = sb.kill_criteria(summary)
    go = sb.go_criteria(summary, claim_wr70=False)
    go_h70 = sb.go_criteria(summary, claim_wr70=True)
    p_value = sb.bootstrap_p_value(_net_values(trades),
                                   n_boot=DEFAULTS["bootstrap_n"],
                                   seed=DEFAULTS["bootstrap_seed"])
    flags = _cost_flags()
    return {
        "summary": summary,
        "tiers": tier_tables(trades),
        "bootstrap": boot,
        "p_value": p_value,
        "kill": kill,
        "go": go,
        "go_h70_claim": go_h70,
        **flags,
    }


def walk_forward_stability(wf: dict) -> dict:
    windows = wf.get("windows") or []
    tests = [w for w in windows
             if (w.get("test_summary") or {}).get("n_closed", 0) > 0]
    exps = [float(w["test_summary"]["net_exp"]) for w in tests
            if w["test_summary"].get("net_exp") is not None]
    median = None
    if exps:
        ordered = sorted(exps)
        mid = len(ordered) // 2
        median = (ordered[mid] if len(ordered) % 2
                  else (ordered[mid - 1] + ordered[mid]) / 2)
    test_n = sum(int((w.get("test_summary") or {}).get("n_closed") or 0)
                 for w in windows)
    return {
        "windows_count": len(windows),
        "windows_with_trades": len(tests),
        "positive_test_windows": sum(1 for e in exps if e > 0),
        "test_trades_total": test_n,
        "test_exp_min": round(min(exps), 4) if exps else None,
        "test_exp_max": round(max(exps), 4) if exps else None,
        "test_exp_mean": round(sum(exps) / len(exps), 4) if exps else None,
        "test_exp_median": round(median, 4) if median is not None else None,
    }


def buy_and_hold_benchmark(trades: list[dict], df: pd.DataFrame | None = None,
                           start: str | None = None, end: str | None = None,
                           n_boot: int | None = None,
                           seed: int | None = None) -> dict:
    """Compare strategy net-R total on holdout with B&H in R-equivalent units."""
    nb = int(DEFAULTS["bootstrap_n"] if n_boot is None else n_boot)
    sd = int(DEFAULTS["bootstrap_seed"] if seed is None else seed)
    closed = [t for t in trades if t.get("result") in ("win", "loss")]
    net = _net_values(closed)
    window = df
    if window is not None and (start is not None or end is not None):
        try:
            mask = pd.Series(True, index=window.index)
            if start is not None:
                mask &= window.index >= pd.Timestamp(start)
            if end is not None:
                mask &= window.index <= pd.Timestamp(end)
            window = window.loc[mask]
        except Exception:
            window = df
    bh = sb.buy_and_hold(window) if window is not None else {
        "return_pct": None, "max_drawdown_pct": None}
    risks = [abs(float(t["entry"]) - float(t["sl"])) / abs(float(t["entry"])) * 100
             for t in closed
             if isinstance(t.get("entry"), (int, float))
             and isinstance(t.get("sl"), (int, float)) and float(t["entry"]) != 0]
    avg_risk_pct = sum(risks) / len(risks) if risks else None
    bh_return = bh.get("return_pct")
    bh_equiv_r = None
    if (isinstance(bh_return, (int, float)) and not isinstance(bh_return, bool)
            and avg_risk_pct and avg_risk_pct > 0):
        bh_equiv_r = round(float(bh_return) / avg_risk_pct, 3)
    total_r = round(sum(net), 3) if net else None
    diff_r = (round(total_r - bh_equiv_r, 3)
              if total_r is not None and bh_equiv_r is not None else None)
    p_gt = None
    if net and bh_equiv_r is not None:
        rng = random.Random(sd)
        m = len(net)
        hits = 0
        for _ in range(nb):
            sample_sum = sum(net[rng.randrange(m)] for _ in range(m))
            if sample_sum <= bh_equiv_r:
                hits += 1
        p_gt = round((hits + 1) / (nb + 1), 5)
    return {
        "n_closed": len(closed),
        "strategy_exp_r": round(sum(net) / len(net), 4) if net else None,
        "strategy_net_total_r": total_r,
        "bh_return_pct": bh_return,
        "bh_max_drawdown_pct": bh.get("max_drawdown_pct"),
        "bh_start_ts": bh.get("start_ts"),
        "bh_end_ts": bh.get("end_ts"),
        "avg_risk_pct_per_trade": (round(avg_risk_pct, 4)
                                   if avg_risk_pct is not None else None),
        "bh_equiv_r": bh_equiv_r,
        "diff_r": diff_r,
        "p_value_strategy_gt_bh": p_gt,
        "n_boot": nb,
        "seed": sd,
        "note": "B&H return_pct converted to R via mean entry-to-SL risk %",
    }


def lookahead_audit(df: pd.DataFrame, kind: str, symbol: str,
                    hold_bars: int = 24, bars_per_day: float = 24.0,
                    k: int = 2, cutoff_idx: int | None = None,
                    exit_shape: dict | None = None) -> dict:
    """Causality audit: truncation + future perturbation must not alter past.

    Also checks that every simulated entry is the open of the bar at entry_ts.
    """
    if df is None or len(df) < 60:
        return {"passed": False, "reason": "insufficient_bars",
                "bars": len(df) if df is not None else 0}
    n = len(df)
    cutoff = int(cutoff_idx if cutoff_idx is not None else int(n * 0.65))
    cutoff = max(45, min(n - 2, cutoff))
    prefix = df.iloc[:cutoff]
    zones_full = sb.build_swing_zones(df, k=k)
    zones_prefix = sb.build_swing_zones(prefix, k=k)
    zones_match = all(zones_full.get(ts) == zones_prefix.get(ts)
                      for ts in prefix.index)

    full_trades = sb.run_event_backtest(
        df, kind, symbol, lambda ts: zones_full.get(ts, []),
        hold_bars=hold_bars, bars_per_day=bars_per_day,
        exit_shape=exit_shape)
    pref_trades = sb.run_event_backtest(
        prefix, kind, symbol, lambda ts: zones_prefix.get(ts, []),
        hold_bars=hold_bars, bars_per_day=bars_per_day,
        exit_shape=exit_shape)
    idx_of = {ts: i for i, ts in enumerate(df.index)}

    def _comparable(rows: list[dict]) -> dict[str, dict]:
        out = {}
        for row in rows:
            ts = pd.Timestamp(row["entry_ts"])
            idx = idx_of.get(ts)
            if idx is not None and idx + hold_bars <= cutoff:
                out[row["entry_ts"]] = row
        return out

    full_cmp = _comparable(full_trades)
    pref_cmp = _comparable(pref_trades)
    trades_match = (set(full_cmp) == set(pref_cmp)
                    and all(full_cmp[key] == pref_cmp[key] for key in full_cmp))

    df_future = df.copy()
    future = df_future.iloc[cutoff:]
    if len(future):
        for col, mult in (("high", 1.7), ("low", 0.3), ("close", 1.3),
                          ("open", 1.25)):
            df_future.iloc[cutoff:, df_future.columns.get_loc(col)] = (
                future[col].astype(float) * mult)
    zones_future = sb.build_swing_zones(df_future, k=k)
    fut_trades = sb.run_event_backtest(
        df_future, kind, symbol, lambda ts: zones_future.get(ts, []),
        hold_bars=hold_bars, bars_per_day=bars_per_day,
        exit_shape=exit_shape)
    fut_cmp = _comparable(fut_trades)
    future_match = (set(full_cmp) == set(fut_cmp)
                    and all(full_cmp[key] == fut_cmp[key] for key in full_cmp))
    zones_future_match = all(zones_future.get(ts) == zones_full.get(ts)
                             for ts in df.index[:cutoff])

    entries_next_open = True
    for row in full_trades:
        try:
            bar_open = float(df.loc[pd.Timestamp(row["entry_ts"]), "open"])
            if abs(float(row["entry"]) - bar_open) > 1e-9:
                entries_next_open = False
                break
        except Exception:
            entries_next_open = False
            break
    passed = (zones_match and trades_match and future_match
              and zones_future_match and entries_next_open)
    return {
        "passed": bool(passed),
        "bars": n,
        "cutoff_idx": cutoff,
        "cutoff_ts": df.index[cutoff].isoformat(),
        "zones_match": bool(zones_match),
        "zones_future_match": bool(zones_future_match),
        "trades_match": bool(trades_match),
        "future_perturbation_match": bool(future_match),
        "entry_is_bar_open": bool(entries_next_open),
        "trades_compared": len(full_cmp),
    }


def survivorship_audit(universe: list[str], included: list[str],
                       filtered_out: list[str] | None = None) -> dict:
    missing = [s for s in universe if s not in set(included)]
    dropped = list(filtered_out or [])
    return {
        "universe": list(universe),
        "included": list(included),
        "missing": missing,
        "filtered_out": dropped,
        "passed": not missing and not dropped,
    }


def evaluate_h70(cells: list[dict]) -> dict:
    confirmed: list[dict] = []
    partial: list[dict] = []
    candidates: list[dict] = []
    for cell in cells:
        hold = (cell.get("splits") or {}).get("holdout") or {}
        summary = hold.get("summary") or {}
        n = int(summary.get("n_closed") or 0)
        wr = summary.get("winrate_net")
        low = summary.get("ci_low")
        exp = summary.get("net_exp")
        claim = sb.go_criteria(summary, claim_wr70=True,
                               min_n=DEFAULTS["min_holdout_n"],
                               min_net_exp=DEFAULTS["min_holdout_exp"])
        info = {
            "setup": cell.get("setup"), "symbol": cell.get("symbol"),
            "n": n, "winrate": wr, "wilson_low": low, "net_exp": exp,
            "claim_checks": claim["checks"],
        }
        if claim["go"]:
            confirmed.append(info)
        elif isinstance(wr, (int, float)) and wr >= DEFAULTS["h70_min_wr"]:
            partial.append(info)
        if ((isinstance(wr, (int, float)) and wr >= DEFAULTS["h70_min_wr"])
                or (isinstance(low, (int, float))
                    and low >= DEFAULTS["h70_min_wilson_low"])
                or (isinstance(exp, (int, float))
                    and exp >= DEFAULTS["min_holdout_exp"])):
            candidates.append(info)
    if confirmed:
        status, verdict = "Y", "confirmed"
    else:
        status, verdict = "N", "rejected"
    return {
        "hypothesis": "H70: WR>=70% on selective setups with honest holdout",
        "confirmed": bool(confirmed),
        "status": status,
        "verdict": verdict,
        "confirmed_cells": confirmed,
        "partial_cells": partial,
        "evidence_cells": candidates,
        "criteria": {
            "min_n": DEFAULTS["h70_min_n"],
            "min_wr": DEFAULTS["h70_min_wr"],
            "min_wilson_low": DEFAULTS["h70_min_wilson_low"],
            "min_holdout_exp": DEFAULTS["min_holdout_exp"],
        },
        "fallback_form": dict(H70_FALLBACK),
    }


def evaluate_cell(kind: str, symbol: str, trades: list[dict],
                  df: pd.DataFrame | None = None,
                  lookahead: bool = True,
                  hold_bars: int = 24,
                  bars_per_day: float = 24.0) -> dict:
    split = split_dev_oos_holdout(trades)
    splits = {}
    for name in ("dev", "oos", "holdout"):
        block = evaluate_split(split[name])
        block["range"] = split["ranges"][name]
        splits[name] = block
    wf = sb.walk_forward(trades,
                         train_months=DEFAULTS["walk_forward_train_months"],
                         test_months=DEFAULTS["walk_forward_test_months"])
    wf_block = {
        "params": {"train_months": DEFAULTS["walk_forward_train_months"],
                   "test_months": DEFAULTS["walk_forward_test_months"]},
        "windows": wf.get("windows") or [],
        "oos_summary": wf.get("oos_summary") or sb.summarize([]),
        "stability": walk_forward_stability(wf),
    }
    sell = split["holdout"] or []
    bh_start = sell[0].get("entry_ts") if sell else None
    bh_end = df.index[-1].isoformat() if df is not None and len(df) else None
    bh = buy_and_hold_benchmark(sell, df, start=bh_start, end=bh_end)
    kind_live = "breakout" if kind == "breakout_h1" else "reversal"
    if lookahead and df is not None and len(df) >= 60:
        if len(df) > 1000:
            mid = len(df) // 2
            lo = max(0, mid - 500)
            hi = min(len(df), lo + 1000)
            audit_df = df.iloc[lo:hi]
        else:
            audit_df = df
        la = lookahead_audit(audit_df, kind_live, symbol, hold_bars=hold_bars,
                             bars_per_day=bars_per_day)
    else:
        la = {"passed": False, "reason": "no_data"}
    flags = _cost_flags()
    return {
        "setup": kind,
        "symbol": symbol,
        "tier": "B",
        "tier_note": ("event-backtest has no live news veto/confluence context; "
                      "B = setup exists, A conditions not evaluated"),
        "summary": sb.summarize(trades),
        "splits": splits,
        "walk_forward": wf_block,
        "buy_and_hold": bh,
        "lookahead": la,
        **flags,
    }


def _read_cache(path: Path) -> pd.DataFrame | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data.get("rows") if isinstance(data, dict) else data
        if not rows:
            return None
        df = pd.DataFrame(rows)
        if "time" in df.columns:
            df["ts"] = pd.to_datetime(df["time"], unit="s", utc=True)
        elif "ts" in df.columns:
            df["ts"] = pd.to_datetime(df["ts"], utc=True)
        else:
            return None
        df = df.set_index("ts")[["open", "high", "low", "close"]].astype(float)
        df = df[~df.index.duplicated(keep="last")].sort_index()
        return df
    except Exception:
        return None


def _write_cache(df: pd.DataFrame, path: Path) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [{"time": int(ts.timestamp()), "open": float(r["open"]),
                 "high": float(r["high"]), "low": float(r["low"]),
                 "close": float(r["close"])}
                for ts, r in df.iterrows()]
        path.write_text(json.dumps({"rows": rows}), encoding="utf-8")
    except Exception:
        pass


def load_market_data(symbol: str, yahoo: str, kind: str) -> tuple[pd.DataFrame, str]:
    if kind == "breakout_h1":
        interval, range_ = "1h", "2y"
        fallback = LOCK_CACHE / f"{symbol}_1h_2y.json"
        cache = LOCK_CACHE / f"{symbol}_1h_2y.json"
    else:
        interval, range_ = "5m", "1mo"
        fallback = CACHE_DIR / f"{symbol}_5m_1mo.json"
        cache = CACHE_DIR / f"{symbol}_5m_1mo.json"
    min_bars = sb.DEFAULTS["min_bars"] + 2
    prefer_cache = os.environ.get("LD_F9_PREFER_CACHE", "").lower() in (
        "1", "true", "yes")
    if prefer_cache:
        cached = _read_cache(cache)
        if cached is not None and len(cached) >= min_bars:
            return cached, "cache"
    try:
        df = sb._fetch_for_backtest(yahoo, interval, range_)
        if df is not None and len(df) >= min_bars:
            if kind != "breakout_h1":
                _write_cache(df, cache)
            return df, "live"
    except Exception:
        pass
    cached = _read_cache(fallback)
    if cached is not None and len(cached) >= min_bars:
        return cached, "cache"
    raise RuntimeError(f"no {kind} data for {symbol} (network unavailable and no cache)")


def run_validation(symbols: dict[str, str] | None = None,
                   kinds: tuple[str, ...] = ("breakout_h1", "reversal_m5")) -> dict:
    from liquidity_desk.trading.strategy import YAHOO_SYMBOLS
    universe = dict(symbols or YAHOO_SYMBOLS)
    cells: list[dict] = []
    symbols_out: dict[str, dict] = {}
    data_ranges: list[str] = []
    for sym, yahoo in universe.items():
        symbols_out[sym] = {}
        for kind in kinds:
            try:
                df, source = load_market_data(sym, yahoo, kind)
                hold_bars = (DEFAULTS["h1_hold_bars"] if kind == "breakout_h1"
                             else DEFAULTS["m5_hold_bars"])
                bpd = (DEFAULTS["h1_bars_per_day"] if kind == "breakout_h1"
                       else DEFAULTS["m5_bars_per_day"])
                zones = sb.build_swing_zones(df, k=2)
                trades = sb.run_event_backtest(
                    df, "breakout" if kind == "breakout_h1" else "reversal",
                    sym, lambda ts, z=zones: z.get(ts, []),
                    hold_bars=hold_bars, bars_per_day=bpd)
                # tier B: setup exists, live A-conditions (holdout gate, news
                # veto, confluence) are not evaluated by the historical engine.
                for t in trades:
                    t.setdefault("tier", "B")
                cell = evaluate_cell(kind, sym, trades, df,
                                     hold_bars=hold_bars, bars_per_day=bpd)
                cell["data"] = {
                    "source": source, "bars": len(df),
                    "start": df.index[0].isoformat(),
                    "end": df.index[-1].isoformat(),
                    "zone_count": len(zones),
                    "trades_total": len(trades),
                }
                cells.append(cell)
                symbols_out[sym][kind] = cell
                data_ranges.append(
                    f"{sym}:{kind} {df.index[0].date()}..{df.index[-1].date()} "
                    f"({len(df)} bars, {source})")
            except Exception as exc:
                err = {"setup": kind, "symbol": sym, "error": str(exc),
                       **_cost_flags()}
                symbols_out[sym][kind] = err
                cells.append(err)

    valid_cells = [c for c in cells if "splits" in c]
    labels, pvals = [], []
    for cell in valid_cells:
        hold = (cell["splits"].get("holdout") or {})
        p = hold.get("p_value")
        labels.append(f"{cell['symbol']}:{cell['setup']}")
        pvals.append(1.0 if p is None else float(p))
    holm = sb.holm_adjust(pvals, alpha=DEFAULTS["alpha"]) if pvals else {
        "alpha": DEFAULTS["alpha"], "adjusted": [], "rejected": [], "k_tests": 0}
    bonf = sb.bonferroni_adjust(pvals, alpha=DEFAULTS["alpha"]) if pvals else {
        "alpha": DEFAULTS["alpha"], "adjusted": [], "rejected": [], "k_tests": 0}
    bh = sb.bh_adjust(pvals, alpha=DEFAULTS["alpha"]) if pvals else {
        "alpha": DEFAULTS["alpha"], "adjusted": [], "rejected": [], "k_tests": 0}
    mt_tests = []
    for idx, label in enumerate(labels):
        cell = valid_cells[idx]
        hold = cell["splits"]["holdout"]["summary"]
        mt_tests.append({
            "cell": label,
            "setup": cell["setup"], "symbol": cell["symbol"],
            "n": hold.get("n_closed"),
            "raw_p": round(pvals[idx], 5),
            "bonferroni_adj_p": bonf["adjusted"][idx],
            "bonferroni_rejected": bool(bonf["rejected"][idx]),
            "holm_adj_p": holm["adjusted"][idx],
            "holm_rejected": bool(holm["rejected"][idx]),
            "bh_adj_p": bh["adjusted"][idx],
            "bh_rejected": bool(bh["rejected"][idx]),
        })

    table_rows = []
    flags = _cost_flags()
    for cell in valid_cells:
        for split_name in ("dev", "oos", "holdout"):
            block = cell["splits"][split_name]
            for tier in TIERS:
                row = block.get("tiers", {}).get(tier) or {}
                table_rows.append({
                    "symbol": cell["symbol"], "setup": cell["setup"],
                    "tier": tier, "split": split_name,
                    "n": row.get("n", 0),
                    "winrate": row.get("winrate"),
                    "wilson_95": row.get("wilson_95"),
                    "wilson_low": row.get("wilson_low"),
                    "wilson_high": row.get("wilson_high"),
                    "expR_net": row.get("expR_net"),
                    "PF": row.get("PF"),
                    "maxDD": row.get("maxDD"),
                    "required_win_rate": row.get("required_win_rate"),
                    "costs_measured": row.get("costs_measured", flags["costs_measured"]),
                    "costs_source": row.get("costs_source", flags["costs_source"]),
                })

    kill_hold_cells = []
    alive_hold_cells = []
    go_cells = []
    for cell in valid_cells:
        hold = cell["splits"]["holdout"]
        label = f"{cell['symbol']}:{cell['setup']}"
        if hold["kill"]["killed"]:
            kill_hold_cells.append({"cell": label, "kind": "holdout_kill",
                                    "reasons": hold["kill"]["reasons"]})
        else:
            alive_hold_cells.append({"cell": label, "kind": "holdout_alive"})
        if hold["go"]["go"]:
            go_cells.append({
                "cell": label,
                "holdout_exp": hold["summary"].get("net_exp"),
                "n": hold["summary"].get("n_closed"),
            })
    h70 = evaluate_h70(valid_cells)
    la_all = ({c["symbol"] + ":" + c["setup"]: c["lookahead"]
               for c in valid_cells})
    la_passed = bool(valid_cells) and all(
        (v or {}).get("passed") for v in la_all.values())
    surv = survivorship_audit(list(universe.keys()), list(symbols_out.keys()))
    if go_cells:
        verdict_status = "GO (conditional on measured costs)"
        conditional = True
        reasons = [f"{len(go_cells)} holdout cell(s) pass exp>=+0.3R & n>=20"]
    else:
        verdict_status = "NO-GO"
        conditional = False
        reasons = ["no holdout cell passes exp>=+0.3R and n>=20 under assumption costs"]
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated": datetime.now(timezone.utc).isoformat(),
        "phase": "F9",
        "universe": list(universe.keys()),
        "setup_kinds": list(kinds),
        "params": dict(DEFAULTS),
        "costs": {**(costs.load_costs().get("_meta") or {}), **flags},
        "split": {
            "method": "chronological trade-index split",
            "dev_frac": DEFAULTS["dev_frac"],
            "oos_frac": DEFAULTS["oos_frac"],
            "holdout_frac": DEFAULTS["holdout_frac"],
        },
        "cells_count": len(labels),
        "data_ranges": data_ranges,
        "symbols": symbols_out,
        "tables": table_rows,
        "tables_note": ("tier B = setup exists, live A-conditions not evaluated "
                        "by historical engine; absent tiers have n=0"),
        "multiple_testing": {
            "cells_count": len(labels),
            "alpha": DEFAULTS["alpha"],
            "bonferroni": bonf,
            "holm": holm,
            "bh": bh,
            "tests": mt_tests,
        },
        "kill_summary": {
            "criterion": ("n<10 or net_exp<=0 or Wilson-upper WR < required WR "
                          "-> reject"),
            "killed_cells": kill_hold_cells,
            "alive_cells": alive_hold_cells,
            "killed_count": len(kill_hold_cells),
            "alive_count": len(alive_hold_cells),
        },
        "go_summary": {
            "criterion": "holdout net_exp>=+0.3R & n>=20; WR>=70% claim requires Wilson-low>=60% & n>=50",
            "go_cells": go_cells,
            "go_count": len(go_cells),
        },
        "h70": h70,
        "lookahead": {
            "all_passed": la_passed,
            "cells": la_all,
        },
        "survivorship": surv,
        "oracle_comparison": oracle_comparison(),
        "verdict": {
            "f9": verdict_status,
            "conditional_on_measured_costs": conditional,
            "h70": h70["verdict"],
            "h70_status": h70["status"],
            "reasons": reasons,
            "costs_measured": flags["costs_measured"],
            "costs_source": flags["costs_source"],
            "measured": flags["measured"],
        },
    }
    return report


def oracle_comparison() -> dict:
    """F9 is historical; live-forecast oracle grading is not applicable."""
    return {
        "applicable": False,
        "status": "not_applicable",
        "reason": ("F9 validates historical setups; oracle.py grades live advice "
                   "and F1 measured costs are BLOCKED"),
    }


def validate_report_schema(report: dict) -> list[str]:
    """Return schema errors (empty list when valid)."""
    errors: list[str] = []
    required = (
        "schema_version", "generated", "phase", "universe", "setup_kinds",
        "params", "costs", "split", "cells_count", "symbols", "tables",
        "multiple_testing", "kill_summary", "go_summary", "h70",
        "lookahead", "survivorship", "oracle_comparison", "verdict",
    )
    for key in required:
        if key not in report:
            errors.append(f"missing {key}")
    if report.get("schema_version") != SCHEMA_VERSION:
        errors.append("bad schema_version")
    if report.get("phase") != "F9":
        errors.append("bad phase")
    costs = report.get("costs") or {}
    for key in ("costs_measured", "costs_source", "measured"):
        if key not in costs:
            errors.append(f"missing costs.{key}")
    verdict = report.get("verdict") or {}
    if verdict.get("f9") not in ("GO (conditional on measured costs)", "NO-GO"):
        errors.append("bad verdict.f9")
    if not verdict.get("f9") == "GO (conditional on measured costs)":
        if verdict.get("conditional_on_measured_costs") is not False:
            errors.append("NO-GO must not be conditional")
    h70 = report.get("h70") or {}
    if h70.get("verdict") not in ("confirmed", "rejected"):
        errors.append("bad h70.verdict")
    mt = report.get("multiple_testing") or {}
    for key in ("bonferroni", "holm", "bh", "tests"):
        if key not in mt:
            errors.append(f"missing multiple_testing.{key}")
    if mt.get("cells_count") != report.get("cells_count"):
        errors.append("multiple_testing cells_count mismatch")
    for row in report.get("tables") or []:
        for key in ("symbol", "setup", "tier", "split", "n", "winrate",
                    "wilson_95", "expR_net", "PF", "maxDD",
                    "required_win_rate", "costs_measured", "costs_source"):
            if key not in row:
                errors.append(f"table row missing {key}")
                break
    return errors


def _events_path() -> Path:
    env = os.environ.get("LD_AGENT_EVENTS")
    return Path(env) if env else AGENT_EVENTS


def emit_validation_event(report: dict, path: Path | None = None) -> dict:
    """Write one validation event line to var/agent_events.jsonl (F7 schema)."""
    target = path or _events_path()
    verdict = report.get("verdict") or {}
    h70 = report.get("h70") or {}
    kill = report.get("kill_summary") or {}
    go = report.get("go_summary") or {}
    event = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "seat": "CHIEF",
        "kind": "validation_f9",
        "text": (f"F9 validation: {verdict.get('f9')} | H70 {h70.get('verdict')} "
                 f"| killed {kill.get('killed_count', 0)} "
                 f"| go {go.get('go_count', 0)}"),
        "artifact": {
            "verdict": verdict.get("f9"),
            "h70": h70.get("verdict"),
            "cells_count": report.get("cells_count"),
            "killed_count": kill.get("killed_count"),
            "go_count": go.get("go_count"),
            "costs_measured": verdict.get("costs_measured"),
            "costs_source": verdict.get("costs_source"),
        },
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def main() -> int:
    report = run_validation()
    errors = validate_report_schema(report)
    if errors:
        print("SCHEMA ERRORS:", errors)
        return 1
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    emit_validation_event(report)
    print(f"F9 cells={report['cells_count']} "
          f"killed={report['kill_summary']['killed_count']} "
          f"go={report['go_summary']['go_count']} "
          f"h70={report['h70']['status']} "
          f"lookahead={report['lookahead']['all_passed']} "
          f"verdict={report['verdict']['f9']}")
    print("Saved:", REPORT_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
