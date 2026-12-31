# -*- coding: utf-8 -*-
"""d1_validation.py — reproducible D1 breakout validation and 10-check scorecard.

Runs the same causal rules as ``trading.d1_breakout``:
  * only closed daily bars;
  * long when close > prior 20-day high, short when close < prior 20-day low;
  * next-open entry, stop-first, 2×ATR(14) stop, 4R target, 20-day hold;
  * costs from ``core.costs.cost_r`` (assumption, measured=False).

The scorecard is deliberately explicit; it is not a profitability guarantee.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from liquidity_desk.core.costs import cost_r
from liquidity_desk.core.symbols import YAHOO_SYMBOLS

HERE = Path(__file__).resolve().parents[2]
LOOKBACK = 20
ATR_PERIOD = 14
STOP_ATR = 2.0
TARGET_R = 4.0
MAX_HOLD = 20


def _prep(df: pd.DataFrame) -> pd.DataFrame:
    bad = (
        (df["high"] < df["low"])
        | (df["high"] < df[["open", "close"]].max(axis=1))
        | (df["low"] > df[["open", "close"]].min(axis=1))
        | (df["close"] <= 0)
    )
    return df[~bad].copy()


def _atr(df: pd.DataFrame, period: int = ATR_PERIOD) -> pd.Series:
    high, low, close = df["high"], df["low"], df["close"]
    tr = pd.concat(
        [high - low, (high - close.shift()).abs(), (low - close.shift()).abs()],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


def simulate_symbol(symbol: str, df: pd.DataFrame, *, cost_mult: float = 1.0,
                    start: str | None = None, end: str | None = None) -> list[dict]:
    df = _prep(df)
    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    open_ = df["open"].to_numpy(float)
    atr = _atr(df).to_numpy(float)
    n = len(df)
    trades: list[dict] = []
    next_allowed = 1
    i = LOOKBACK + 1
    while i < n - 1:
        if i < next_allowed:
            i += 1
            continue
        prior_high = high[i - LOOKBACK:i].max()
        prior_low = low[i - LOOKBACK:i].min()
        side = 1 if close[i] > prior_high else -1 if close[i] < prior_low else 0
        if not side:
            i += 1
            continue
        ei = i + 1
        entry = float(open_[ei])
        av = float(atr[i])
        if not math.isfinite(av) or av <= 0 or entry <= 0:
            i += 1
            continue
        stop = entry - side * STOP_ATR * av
        risk = abs(entry - stop)
        if risk <= 0:
            i += 1
            continue
        target = entry + side * TARGET_R * risk
        exit_price = None
        exit_idx = None
        reason = None
        end_i = min(n - 1, ei + MAX_HOLD - 1)
        for j in range(ei, end_i + 1):
            if side == 1:
                if low[j] <= stop:
                    exit_price = open_[j] if open_[j] < stop else stop
                    exit_idx, reason = j, "stop"
                    break
                if high[j] >= target:
                    exit_price, exit_idx, reason = target, j, "target"
                    break
            else:
                if high[j] >= stop:
                    exit_price = open_[j] if open_[j] > stop else stop
                    exit_idx, reason = j, "stop"
                    break
                if low[j] <= target:
                    exit_price, exit_idx, reason = target, j, "target"
                    break
        if exit_price is None:
            exit_idx = end_i
            exit_price = float(close[end_i])
            reason = "time"
        days = max(1, (df.index[exit_idx] - df.index[ei]).days)
        cost_r_value = cost_r(symbol, entry, stop, days)["cost_r"] * cost_mult
        gross = (exit_price - entry) * side / risk
        entry_date = str(df.index[ei].date())
        trades.append({
            "symbol": symbol, "entry_date": entry_date,
            "exit_date": str(df.index[exit_idx].date()), "side": side,
            "entry_bar": ei, "signal_bar": i, "entry": entry, "stop": stop,
            "target": target, "gross_r": gross, "cost_r": cost_r_value,
            "net_r": gross - cost_r_value, "reason": reason,
        })
        next_allowed = exit_idx + 1
        i = ei + 1
    if start:
        trades = [t for t in trades if t["entry_date"] >= start]
    if end:
        trades = [t for t in trades if t["entry_date"] < end]
    return trades


def stats(trades: list[dict]) -> dict:
    if not trades:
        return {"n": 0, "avg": 0.0, "wr": 0.0, "pf": 0.0}
    r = np.array([t["net_r"] for t in trades], float)
    win = float(r[r > 0].sum())
    loss = float(-r[r < 0].sum())
    return {
        "n": int(len(r)),
        "avg": round(float(r.mean()), 4),
        "wr": round(float((r > 0).mean()), 3),
        "pf": round(win / loss, 3) if loss > 0 else 99.0,
    }


def to_paper_bars(df: pd.DataFrame) -> list[dict]:
    out = []
    for ts, row in _prep(df).iterrows():
        out.append({
            "time": int(ts.timestamp()), "open": float(row["open"]),
            "high": float(row["high"]), "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row.get("volume", 0) or 0),
        })
    return out


def paper_replay(bars: dict[str, pd.DataFrame], *, equity: float = 100000.0,
                 risk_pct: float = 0.5) -> dict:
    """Replay OOS D1 events through the real isolated paper engine."""
    from liquidity_desk.research.paper_replay import replay_events

    prices = {sym: float(df["close"].iloc[-1]) for sym, df in bars.items()}
    closed_r: list[float] = []
    cost_r_values: list[float] = []
    per_symbol = {}
    vetoed = 0
    for sym, df in bars.items():
        events = []
        for t in simulate_symbol(sym, df, start="2023-01-01"):
            events.append({
                "side": t["side"], "signal_bar": t["signal_bar"],
                "entry_bar": t["entry_bar"], "stop": t["stop"],
                "tp_r": TARGET_R, "strategy": "d1_breakout",
            })
        rec = replay_events(
            sym, to_paper_bars(df), events, strategy_name="d1_breakout",
            risk_pct=risk_pct, max_trades=60, max_hold_bars=MAX_HOLD,
            equity=equity, prices=prices,
        )
        closed_r.extend(rec["closed_r"])
        cost_r_values.extend(rec["cost_r"])
        vetoed += int(rec["vetoed"])
        per_symbol[sym] = {
            "events": len(events), "opened": rec["opened"],
            "vetoed": rec["vetoed"], "closed": rec["closed"],
            "avg_r": round(float(np.mean(rec["closed_r"])), 4) if rec["closed_r"] else None,
        }
    summary = stats([{"net_r": r} for r in closed_r])
    summary["avg_cost_r"] = round(float(np.mean(cost_r_values)), 4) if cost_r_values else None
    summary["vetoed"] = vetoed
    summary["per_symbol"] = per_symbol
    return summary


def scorecard(full: dict, train: dict, oos: dict, cost2: dict, cost3: dict,
              yearly: dict, per_symbol: dict, paper: dict) -> dict:
    pos_symbols = sum(1 for v in per_symbol.values() if v.get("n", 0) >= 3 and v.get("avg", 0) > 0)
    pos_years = sum(1 for v in yearly.values() if v.get("n", 0) > 0 and v.get("avg", 0) > 0)
    checks = {
        "full_avg_positive": full.get("avg", 0) > 0,
        "train_avg_positive": train.get("avg", 0) > 0,
        "oos_avg_positive": oos.get("avg", 0) > 0,
        "oos_pf_above_1_1": oos.get("pf", 0) > 1.1,
        "oos_wr_above_40pct": oos.get("wr", 0) > 0.40,
        "oos_cost_2x_positive": cost2.get("avg", 0) > 0,
        "oos_cost_3x_positive": cost3.get("avg", 0) > 0,
        "oos_positive_symbols_ge_7_of_10": pos_symbols >= 7,
        "oos_positive_years_ge_3_of_4": pos_years >= 3,
        "paper_replay_oos_positive": paper.get("n", 0) >= 100 and paper.get("avg", 0) > 0,
    }
    return {
        "checks": checks,
        "passed": sum(1 for v in checks.values() if v),
        "total": len(checks),
        "positive_symbols": pos_symbols,
        "positive_years": pos_years,
        "target": "8/10 positive",
    }


def validate(bars: dict[str, pd.DataFrame], *, include_paper: bool = True) -> dict:
    bars = {sym: _prep(df) for sym, df in bars.items() if df is not None and len(df)}
    all_trades = [t for sym, df in bars.items() for t in simulate_symbol(sym, df)]
    train = [t for t in all_trades if t["entry_date"] < "2023-01-01"]
    oos = [t for t in all_trades if t["entry_date"] >= "2023-01-01"]
    cost2 = [t for sym, df in bars.items() for t in simulate_symbol(sym, df, cost_mult=2.0)
             if t["entry_date"] >= "2023-01-01"]
    cost3 = [t for sym, df in bars.items() for t in simulate_symbol(sym, df, cost_mult=3.0)
             if t["entry_date"] >= "2023-01-01"]
    yearly = {}
    for year in range(2023, 2027):
        yearly[str(year)] = stats([t for t in oos if t["entry_date"].startswith(str(year))])
    per_symbol = {sym: stats([t for t in oos if t["symbol"] == sym]) for sym in bars}
    paper = paper_replay(bars) if include_paper else {"n": 0, "avg": 0.0}
    result = {
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(),
        "rules": {"lookback": LOOKBACK, "atr_period": ATR_PERIOD,
                  "stop_atr": STOP_ATR, "target_r": TARGET_R, "max_hold": MAX_HOLD},
        "costs": "assumption, measured=false",
        "full": stats(all_trades), "train": stats(train), "oos": stats(oos),
        "oos_cost_2x": stats(cost2), "oos_cost_3x": stats(cost3),
        "yearly_oos": yearly, "per_symbol_oos": per_symbol,
        "paper_replay_oos": paper,
    }
    result["scorecard"] = scorecard(
        result["full"], result["train"], result["oos"],
        result["oos_cost_2x"], result["oos_cost_3x"],
        yearly, per_symbol, paper,
    )
    return result


def fetch_bars(symbols: list[str] | None = None) -> dict[str, pd.DataFrame]:
    from liquidity_desk.trading.strategy import fetch_candles_yahoo
    symbols = symbols or list(YAHOO_SYMBOLS)
    bars = {}
    for sym in symbols:
        try:
            bars[sym] = fetch_candles_yahoo(YAHOO_SYMBOLS.get(sym, sym), "1d", "10y")
        except Exception:
            continue
    return bars


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate D1 breakout and print scorecard")
    ap.add_argument("--out", default="", help="optional JSON report path")
    ap.add_argument("--no-paper", action="store_true")
    ap.add_argument("--symbols", default="")
    args = ap.parse_args(argv)
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] or None
    result = validate(fetch_bars(symbols), include_paper=not args.no_paper)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
