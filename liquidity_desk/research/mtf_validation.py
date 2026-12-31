# -*- coding: utf-8 -*-
"""mtf_validation.py — honest OOS validation for the H4/H1/M15 scanner models.

The live scanner (``trading.mtf_signals``) emits research/paper candidates from
three mechanical detectors: H4 EMA pullback, H1 Zone Liquidity engine and M15
ORB / EMA pullback. This module re-runs the detector family on longer history
where Yahoo allows it (H1 2y -> H4, M15 60d) and produces the same kind of
descriptive scorecard as ``research.d1_validation``:

  * train / OOS split by time, costs as explicit assumption (0.05R per trade);
  * 2x and 3x cost sensitivity on OOS;
  * per-symbol OOS breakdown and positive-symbol count;
  * optional isolated paper-engine replay of OOS events.

It is a descriptive check, not a profitability guarantee.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from liquidity_desk.core.symbols import YAHOO_SYMBOLS
from liquidity_desk.research import m15_strategies as m15
from liquidity_desk.trading.mtf_signals import COST_R_ASSUMPTION, _resample_h4

HERE = Path(__file__).resolve().parents[2]
CACHE_DIR = HERE / "var" / "cache" / "candles"
MAX_HOLD_BARS = 32
H1_SPLIT_UTC = "2026-01-01T00:00:00+00:00"

# Model definitions: the live M15 ORB model plus the research-only models
# that were previously scanned live (H4 EMA pullback with its old scanner
# params, H1 EMA pullback, M15 EMA pullback with the research defaults).
H4_EMA_PARAMS = {"fast": 20, "slow": 50, "touch_atr": 0.15,
                 "stop_buffer_atr": 0.1, "tp_r": 2.0, "cooldown_bars": 4}
MODELS = {
    "h4_ema_pullback": {
        "timeframe": "4h",
        "strategy": "ema_pullback_m15",
        "params": dict(H4_EMA_PARAMS),
        "data": "h1_2y_resampled_h4",
        "max_hold_bars": MAX_HOLD_BARS,
    },
    "h1_ema_pullback": {
        "timeframe": "1h",
        "strategy": "ema_pullback_m15",
        "params": dict(m15.STRATEGIES["ema_pullback_m15"]["defaults"]),
        "data": "h1_2y",
        "max_hold_bars": MAX_HOLD_BARS,
    },
    "m15_orb": {
        "timeframe": "15m",
        "strategy": "orb_m15",
        "params": dict(m15.STRATEGIES["orb_m15"]["defaults"]),
        "data": "m15_60d",
        "max_hold_bars": MAX_HOLD_BARS,
    },
    "m15_ema_pullback": {
        "timeframe": "15m",
        "strategy": "ema_pullback_m15",
        "params": dict(m15.STRATEGIES["ema_pullback_m15"]["defaults"]),
        "data": "m15_60d",
        "max_hold_bars": MAX_HOLD_BARS,
    },
}


def _rows_from_df(df: pd.DataFrame | None) -> list[dict]:
    if df is None or len(df) == 0:
        return []
    out = []
    for ts, row in df.iterrows():
        try:
            t = int(pd.Timestamp(ts).timestamp())
            o, h, l, c = (float(row["open"]), float(row["high"]),
                          float(row["low"]), float(row["close"]))
        except Exception:
            continue
        if all(math.isfinite(v) and v > 0 for v in (o, h, l, c)):
            out.append({"time": t, "open": o, "high": h, "low": l, "close": c})
    return m15._clean_rows(out)


def _cached_rows(symbol: str, interval: str, range_: str) -> list[dict]:
    path = CACHE_DIR / f"{symbol}_{interval}_{range_}.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    candles = data.get("candles") if isinstance(data, dict) else data
    return m15._clean_rows(candles or [])


def load_h1_bars(symbols: list[str], *, fetcher=None, offline: bool = False,
                 range_: str = "2y") -> dict[str, list[dict]]:
    """Load H1 bars per symbol; falls back to the cached 6mo slice offline."""
    from liquidity_desk.trading.strategy import fetch_candles_yahoo

    bars: dict[str, list[dict]] = {}
    for sym in symbols:
        yahoo = YAHOO_SYMBOLS.get(sym, sym)
        rows: list[dict] = []
        if not offline:
            try:
                df = (fetcher or fetch_candles_yahoo)(yahoo, "1h", range_)
                rows = _rows_from_df(df)
            except Exception:
                rows = []
        if not rows:
            rows = _cached_rows(sym, "1h", "6mo") or _cached_rows(sym, "1h", "2y")
        if rows:
            bars[sym] = rows
    return bars


def resample_h4_rows(rows: list[dict]) -> list[dict]:
    if not rows:
        return []
    df = pd.DataFrame(rows)
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    df = df.set_index("time").sort_index()
    h4 = _resample_h4(df)
    return _rows_from_df(h4)


def load_m15_bars(symbols: list[str], *, offline: bool = False,
                  fetcher=None) -> dict[str, list[dict]]:
    from liquidity_desk.trading.strategy import fetch_candles_yahoo

    bars: dict[str, list[dict]] = {}
    for sym in symbols:
        rows = _cached_rows(sym, "15m", "60d")
        if not rows and not offline:
            try:
                yahoo = YAHOO_SYMBOLS.get(sym, sym)
                rows = _rows_from_df((fetcher or fetch_candles_yahoo)(yahoo, "15m", "60d"))
            except Exception:
                rows = []
        if rows:
            bars[sym] = rows
    return bars


def bars_for_model(model: str, symbols: list[str], *, h1_bars=None,
                   m15_bars=None, offline: bool = False, fetcher=None) -> dict[str, list[dict]]:
    spec = MODELS[model]
    if spec["data"].startswith("h1"):
        h1 = h1_bars if h1_bars is not None else load_h1_bars(
            symbols, fetcher=fetcher, offline=offline)
        if spec["data"].endswith("resampled_h4"):
            return {sym: resample_h4_rows(rows) for sym, rows in h1.items()}
        return dict(h1)
    m15b = m15_bars if m15_bars is not None else load_m15_bars(
        symbols, offline=offline, fetcher=fetcher)
    return dict(m15b)


def _stats(trades: list[dict]) -> dict:
    if not trades:
        return {"n": 0, "avg": 0.0, "wr": 0.0, "pf": 0.0}
    r = np.array([float(t.get("net_r") or 0.0) for t in trades], float)
    win = float(r[r > 0].sum())
    loss = float(-r[r < 0].sum())
    return {
        "n": int(len(r)),
        "avg": round(float(r.mean()), 4),
        "wr": round(float((r > 0).mean()), 3),
        "pf": round(win / loss, 3) if loss > 0 else 99.0,
    }


def run_model(bars: dict[str, list[dict]], model: str, *,
              cost_mult: float = 1.0) -> tuple[list[dict], dict]:
    spec = MODELS[model]
    cost = COST_R_ASSUMPTION * float(cost_mult)
    trades: list[dict] = []
    events_by_symbol: dict[str, list[dict]] = {}
    for sym, rows in bars.items():
        if not rows:
            continue
        bt = m15.backtest(rows, spec["strategy"], spec["params"], cost_r=cost,
                          max_hold_bars=spec["max_hold_bars"])
        events_by_symbol[sym] = bt["events"]
        for t in bt["trades"]:
            item = dict(t)
            item["symbol"] = sym
            trades.append(item)
    trades.sort(key=lambda t: (t.get("entry_time") or 0, t.get("symbol") or ""))
    return trades, events_by_symbol


def split_time(trades: list[dict], train_frac: float = 0.7) -> int:
    times = sorted(float(t["entry_time"]) for t in trades if t.get("entry_time"))
    if not times:
        return 0
    idx = min(len(times) - 1, max(0, int(round(len(times) * train_frac)) - 1))
    return int(times[idx]) + 1


def paper_replay_model(bars: dict[str, list[dict]], events_by_symbol: dict[str, list[dict]],
                       *, split_ts: int, model: str, risk_pct: float = 0.25,
                       max_trades: int = 80) -> dict:
    from liquidity_desk.research.paper_replay import replay_events

    closed_r: list[float] = []
    cost_r_values: list[float] = []
    vetoed = 0
    opened = 0
    for sym, rows in bars.items():
        events = []
        for ev in events_by_symbol.get(sym) or []:
            eb = int(ev.get("entry_bar", -1))
            if eb < 0 or eb >= len(rows) or int(rows[eb]["time"]) < split_ts:
                continue
            events.append({
                "side": ev["side"], "signal_bar": ev.get("signal_bar"),
                "entry_bar": eb, "stop": ev["stop"], "tp_r": ev.get("tp_r", 2.0),
                "strategy": MODELS[model]["strategy"],
            })
        if not events:
            continue
        rec = replay_events(
            sym, rows, events, strategy_name=model, risk_pct=risk_pct,
            max_trades=max_trades, max_hold_bars=MODELS[model]["max_hold_bars"],
            prices={sym: float(rows[-1]["close"])}, equity=100000.0,
        )
        opened += int(rec["opened"])
        vetoed += int(rec["vetoed"])
        closed_r.extend(rec["closed_r"])
        cost_r_values.extend(rec["cost_r"])
    summary = _stats([{"net_r": r} for r in closed_r])
    summary["opened"] = opened
    summary["vetoed"] = vetoed
    summary["avg_cost_r"] = round(float(np.mean(cost_r_values)), 4) if cost_r_values else None
    return summary


def scorecard(full: dict, train: dict, oos: dict, cost2: dict, cost3: dict,
              per_symbol: dict, paper: dict) -> dict:
    pos_symbols = sum(1 for v in per_symbol.values()
                      if v.get("n", 0) >= 3 and v.get("avg", 0) > 0)
    checks = {
        "full_avg_positive": full.get("avg", 0) > 0,
        "train_avg_positive": train.get("avg", 0) > 0,
        "oos_avg_positive": oos.get("avg", 0) > 0,
        "oos_pf_above_1_1": oos.get("pf", 0) > 1.1,
        "oos_wr_above_40pct": oos.get("wr", 0) > 0.40,
        "oos_cost_2x_positive": cost2.get("avg", 0) > 0,
        "oos_cost_3x_positive": cost3.get("avg", 0) > 0,
        "oos_positive_symbols_ge_7_of_10": pos_symbols >= 7,
        "oos_trades_ge_100": oos.get("n", 0) >= 100,
        "paper_replay_oos_positive": paper.get("n", 0) >= 30 and paper.get("avg", 0) > 0,
    }
    return {
        "checks": checks,
        "passed": sum(1 for v in checks.values() if v),
        "total": len(checks),
        "positive_symbols": pos_symbols,
        "target": "8/10 positive",
    }


def validate_model(bars: dict[str, list[dict]], model: str, *,
                   split_ts: int | None = None, include_paper: bool = True) -> dict:
    full, events = run_model(bars, model)
    if split_ts is None:
        split_ts = int(dt.datetime.fromisoformat(H1_SPLIT_UTC).timestamp()) \
            if MODELS[model]["data"].startswith("h1") else split_time(full)
    train = [t for t in full if float(t["entry_time"]) < split_ts]
    oos = [t for t in full if float(t["entry_time"]) >= split_ts]
    cost2, _ = run_model(bars, model, cost_mult=2.0)
    cost3, _ = run_model(bars, model, cost_mult=3.0)
    cost2 = [t for t in cost2 if float(t["entry_time"]) >= split_ts]
    cost3 = [t for t in cost3 if float(t["entry_time"]) >= split_ts]
    per_symbol = {sym: _stats([t for t in oos if t["symbol"] == sym]) for sym in bars}
    paper = (paper_replay_model(bars, events, split_ts=split_ts, model=model)
             if include_paper else {"n": 0, "avg": 0.0})
    result = {
        "model": model,
        "timeframe": MODELS[model]["timeframe"],
        "strategy": MODELS[model]["strategy"],
        "params": MODELS[model]["params"],
        "max_hold_bars": MODELS[model]["max_hold_bars"],
        "split_ts": int(split_ts),
        "split_utc": dt.datetime.fromtimestamp(int(split_ts), dt.timezone.utc).isoformat(),
        "costs": {"cost_r": COST_R_ASSUMPTION, "measured": False, "source": "assumption"},
        "symbols": sorted(bars),
        "full": _stats(full),
        "train": _stats(train),
        "oos": _stats(oos),
        "oos_cost_2x": _stats(cost2),
        "oos_cost_3x": _stats(cost3),
        "per_symbol_oos": per_symbol,
        "paper_replay_oos": paper,
    }
    result["scorecard"] = scorecard(
        result["full"], result["train"], result["oos"],
        result["oos_cost_2x"], result["oos_cost_3x"], per_symbol, paper,
    )
    return result


def validate(symbols: list[str] | None = None, *, models: list[str] | None = None,
             offline: bool = False, include_paper: bool = True) -> dict:
    symbols = symbols or list(YAHOO_SYMBOLS)
    models = models or list(MODELS)
    h1_bars = load_h1_bars(symbols, offline=offline) if any(
        MODELS[m]["data"].startswith("h1") for m in models) else {}
    m15_bars = load_m15_bars(symbols, offline=offline) if any(
        not MODELS[m]["data"].startswith("h1") for m in models) else {}
    out = {
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(),
        "note": ("Descriptive OOS check of the scanner's mechanical detectors; "
                 "costs are assumption (measured=false); not a profitability guarantee."),
        "models": {},
    }
    for model in models:
        bars = bars_for_model(model, symbols, h1_bars=h1_bars, m15_bars=m15_bars,
                              offline=offline)
        if not bars:
            out["models"][model] = {"error": "no bars available"}
            continue
        out["models"][model] = validate_model(bars, model, include_paper=include_paper)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate H4/H1/M15 scanner models")
    ap.add_argument("--out", default="", help="optional JSON report path")
    ap.add_argument("--symbols", default="")
    ap.add_argument("--models", default="", help="comma-separated model ids")
    ap.add_argument("--offline", action="store_true", help="use cached bars only")
    ap.add_argument("--no-paper", action="store_true")
    args = ap.parse_args(argv)
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] or None
    models = [m.strip() for m in args.models.split(",") if m.strip()] or None
    result = validate(symbols, models=models, offline=args.offline,
                      include_paper=not args.no_paper)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
