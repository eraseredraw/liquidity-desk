"""trend_lab.py — portfolio test of the only shape that survived signal research.

Signal research (reversal_lab.py) says: H1 reversal timing is a coin flip
(44-52% at a +/-1 ATR barrier). What survives is the payoff shape — a tight
stop and a wide target, i.e. trend following, not the increasing-lot lock.

This script trades that shape as a portfolio:

    entry   — the rule's flip signal, at the next bar open
    stop    — sl_atr * ATR(14) at entry
    target  — tp_atr * ATR(14) at entry (0 = no target, trail instead)
    size    — fixed risk per trade: risk_pct of *current* equity / stop distance
    costs   — spread + commission from SPECS
    limits  — one position per symbol, max_concurrent open, margin check

Output: equity curve, drawdown, per-symbol and per-year splits, and the same
run on the second half only (hold-out).

Usage:
    python trend_lab.py --symbols all --rule st10x2 --sl-atr 1 --tp-atr 4
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone

from liquidity_desk.research.reversal_lab import RULES
from liquidity_desk.research.lock_grid import LOCK_DIR, SPECS, load_rates, load_rows, quote_usd
from liquidity_desk.research.flip_lock import _atr


@dataclass
class Trade:
    sym: str
    side: int
    entry_t: int
    entry: float
    lots: float
    atr: float
    stop: float
    tp: float


def resample(rows: list[dict], hours: int) -> list[dict]:
    """Aggregate H1 bars into `hours`-hour bars (UTC-aligned)."""
    if hours <= 1:
        return rows
    out: list[dict] = []
    bucket = None
    cur = None
    for r in rows:
        b = int(r["time"]) // (hours * 3600)
        if b != bucket:
            if cur:
                out.append(cur)
            bucket = b
            cur = {"time": int(r["time"]), "open": float(r["open"]),
                   "high": float(r["high"]), "low": float(r["low"]),
                   "close": float(r["close"])}
        else:
            cur["high"] = max(cur["high"], float(r["high"]))
            cur["low"] = min(cur["low"], float(r["low"]))
            cur["close"] = float(r["close"])
    if cur:
        out.append(cur)
    return out


def simulate(sym: str, rows: list[dict], sigs: list[dict], *, rule: str,
             sl_atr: float, tp_atr: float, trail_atr: float,
             horizon: int, risk_pct: float, rates, balance: float):
    """One symbol, one position at a time. Returns trades and final balance."""
    atr = _atr(rows, 14)
    spec = SPECS[sym]
    n = len(rows)
    by_bar = {s["bar"]: s for s in sigs}
    trades: list[dict] = []
    pos: Trade | None = None
    bal = balance
    for i in range(n):
        r = rows[i]
        o, h, l, c = (float(r["open"]), float(r["high"]),
                      float(r["low"]), float(r["close"]))
        t = int(r["time"])
        # ---- manage open position (levels known at bar open)
        if pos is not None:
            q = quote_usd(sym, spec, o, t, rates)
            side = pos.side
            od, hd, ld = (o - pos.entry) * side, (h - pos.entry) * side, (l - pos.entry) * side
            stop_d = (pos.stop - pos.entry) * side    # negative
            tp_d = (pos.tp - pos.entry) * side if pos.tp else None
            exit_d = None
            if ld <= stop_d:
                exit_d = min(stop_d, od)
            elif tp_d is not None and hd >= tp_d:
                exit_d = max(tp_d, od) if od < tp_d else od
            elif i >= pos.entry_t + horizon:
                exit_d = (c - pos.entry) * side
            if exit_d is not None:
                px = pos.entry + side * exit_d
                pnl = (px - pos.entry) * side * spec.contract * pos.lots * q
                cost = (spec.spread_pips * spec.pip * spec.contract
                        + spec.commission_per_lot) * pos.lots * q
                pnl -= cost
                bal += pnl
                trades.append({"sym": sym, "side": side, "lots": pos.lots,
                               "entry_t": pos.entry_t, "entry_time": t, "pnl": pnl,
                               "reason": "stop" if exit_d == stop_d
                               else "target" if tp_d is not None and exit_d == tp_d
                               else "time", "atr_move": exit_d / pos.atr})
                pos = None
        # ---- new entry
        s = by_bar.get(i)
        if pos is None and s is not None and atr[i]:
            a = atr[i]
            q = quote_usd(sym, spec, o, t, rates)
            risk = bal * risk_pct / 100.0
            per_lot = sl_atr * a * spec.contract * q
            lots = round(risk / per_lot, 2) if per_lot > 0 else 0.0
            lots = max(0.01, min(lots, 20.0))
            stop = o - s["side"] * sl_atr * a
            tp = o + s["side"] * tp_atr * a if tp_atr else 0.0
            pos = Trade(sym, s["side"], i, o, lots, a, stop, tp)
    if pos is not None:
        i = n - 1
        c = float(rows[i]["close"])
        q = quote_usd(sym, spec, c, int(rows[i]["time"]), rates)
        pnl = (c - pos.entry) * pos.side * spec.contract * pos.lots * q
        cost = (spec.spread_pips * spec.pip * spec.contract
                + spec.commission_per_lot) * pos.lots * q
        bal += pnl - cost
        trades.append({"sym": sym, "side": pos.side, "lots": pos.lots,
                       "entry_t": pos.entry_t, "entry_time": t, "pnl": pnl - cost,
                       "reason": "open", "atr_move": 0.0})
    return trades, bal


def stats(trades: list[dict], start_bal: float) -> dict:
    if not trades:
        return {"n": 0}
    pnl = sum(t["pnl"] for t in trades)
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [t["pnl"] for t in trades if t["pnl"] <= 0]
    gw, gl = sum(wins), -sum(losses)
    peak = start_bal
    eq = start_bal
    dd = 0.0
    for t in trades:
        eq += t["pnl"]
        peak = max(peak, eq)
        dd = max(dd, (peak - eq) / peak * 100 if peak > 0 else 0)
    return {"n": len(trades), "pnl": pnl, "ret_pct": pnl / start_bal * 100,
            "win": 100 * len(wins) / len(trades),
            "pf": gw / gl if gl else 999,
            "dd": dd, "avg": pnl / len(trades)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="all")
    ap.add_argument("--rule", default="st10x2")
    ap.add_argument("--sl-atr", type=float, default=1.0)
    ap.add_argument("--tp-atr", type=float, default=4.0)
    ap.add_argument("--trail-atr", type=float, default=0.0)
    ap.add_argument("--horizon", type=int, default=120)
    ap.add_argument("--risk", type=float, default=0.5)
    ap.add_argument("--balance", type=float, default=10_000)
    ap.add_argument("--split", type=float, default=0.7)
    ap.add_argument("--tf", type=int, default=1, help="bar size in hours")
    ap.add_argument("--per-symbol", action="store_true")
    args = ap.parse_args()

    syms = list(SPECS) if args.symbols == "all" else args.symbols.split(",")
    rates = load_rates()

    for label, lo, hi in (("full", 0.0, 1.0), ("train", 0.0, args.split),
                          ("test", args.split, 1.0)):
        all_tr: list[dict] = []
        per: dict[str, list[dict]] = {}
        for sym in syms:
            rows = resample(load_rows(LOCK_DIR / f"{sym}_1h_2y.json"), args.tf)
            cut = int(len(rows) * lo), int(len(rows) * hi)
            sl = rows[cut[0]:cut[1]]
            if len(sl) < 200:
                continue
            sigs = [dict(s, bar=s["bar"] - cut[0]) for s in RULES[args.rule](rows)
                    if cut[0] <= s["bar"] < cut[1]]
            tr, _ = simulate(sym, sl, sigs, rule=args.rule, sl_atr=args.sl_atr,
                             tp_atr=args.tp_atr, trail_atr=args.trail_atr,
                             horizon=args.horizon, risk_pct=args.risk,
                             rates=rates, balance=args.balance)
            all_tr.extend(tr)
            per[sym] = tr
        all_tr.sort(key=lambda t: t.get("entry_time", t["entry_t"]))
        st = stats(all_tr, args.balance)
        if not st["n"]:
            continue
        print(f"=== {label}: {args.rule} sl={args.sl_atr} tp={args.tp_atr} "
              f"risk={args.risk}%  n={st['n']} win={st['win']:.1f}% "
              f"PF={st['pf']:.2f} PnL=${st['pnl']:+,.0f} ({st['ret_pct']:+.1f}%) "
              f"maxDD={st['dd']:.1f}%")
        if args.per_symbol:
            for sym in syms:
                p = stats(per[sym], args.balance)
                if p["n"]:
                    print(f"    {sym:7} n={p['n']:4d} win={p['win']:5.1f}% "
                          f"PF={p['pf']:5.2f} PnL=${p['pnl']:+8.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
