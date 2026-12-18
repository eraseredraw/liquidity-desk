"""reversion_lab.py — does price actually revert after an extension?

The user's shape (many small wins, rare large losses) is a mean-reversion bet:
target close, stop far. That only works if an extended move has a measurable
tendency to come back. This script measures exactly that, no indicator soup:

    displacement = (close[i] - close[i-M]) / ATR14[i]
    if |displacement| >= N  ->  bet against it for the next K bars
    result      = signed forward move in ATR units, minus spread+commission

Overlapping events are suppressed (one event per M bars), so the sample is not
a single trade counted twenty times. Reports mean, median, hit rate and the
t-statistic of the mean, on train and hold-out slices.

Usage:
    python reversion_lab.py --symbols all --lookbacks 6,12,24 --levels 2,3
"""

from __future__ import annotations

import argparse
import math
from statistics import mean, median, stdev

from liquidity_desk.research.flip_lock import _atr
from liquidity_desk.research.lock_grid import LOCK_DIR, SPECS, load_rows


def events(rows: list[dict], m: int, n: float, atr_p: int = 14):
    atr = _atr(rows, atr_p)
    out = []
    last = -10**9
    for i in range(max(m, atr_p) + 1, len(rows)):
        if i - last < m:
            continue
        a = atr[i]
        if not a:
            continue
        disp = (float(rows[i]["close"]) - float(rows[i - m]["close"])) / a
        if abs(disp) < n:
            continue
        out.append({"bar": i + 1, "side": -1 if disp > 0 else 1,
                    "disp": round(disp, 2)})
        last = i
    return out


def forward(rows: list[dict], sigs, sym: str, k: int, cost_mult: float = 1.0,
            atr_p: int = 14):
    atr = _atr(rows, atr_p)
    spec = SPECS[sym]
    cost = (spec.spread_pips * spec.pip
            + spec.commission_per_lot / spec.contract) * cost_mult
    res = []
    for s in sigs:
        b = s["bar"]
        if b >= len(rows) or not atr[b]:
            continue
        a, side = atr[b], s["side"]
        entry = float(rows[b]["open"])
        j = min(b + k, len(rows) - 1)
        pnl = (float(rows[j]["close"]) - entry) * side - cost
        res.append(pnl / a)
        s["res"] = res[-1]
    return res


def describe(res: list[float]) -> dict | None:
    if len(res) < 20:
        return None
    mu = mean(res)
    sd = stdev(res) if len(res) > 1 else 0.0
    t = mu / (sd / math.sqrt(len(res))) if sd else 0.0
    return {"n": len(res), "mean": round(mu, 3), "med": round(median(res), 3),
            "hit": round(100 * sum(1 for r in res if r > 0) / len(res), 1),
            "t": round(t, 2)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="all")
    ap.add_argument("--lookbacks", default="6,12,24")
    ap.add_argument("--levels", default="1.5,2,2.5,3")
    ap.add_argument("--forward", default="6,12,24")
    ap.add_argument("--split", type=float, default=0.7)
    ap.add_argument("--cost-mult", type=float, default=1.0)
    args = ap.parse_args()

    syms = list(SPECS) if args.symbols == "all" else args.symbols.split(",")
    ms = [int(x) for x in args.lookbacks.split(",")]
    ns = [float(x) for x in args.levels.split(",")]
    ks = [int(x) for x in args.forward.split(",")]

    for m in ms:
        for n in ns:
            print(f"--- lookback {m}h, extension >= {n} ATR ---")
            print(f"{'sym':7} {'K':>3} {'train n':>7} {'mean':>6} {'hit':>5} {'t':>6} | "
                  f"{'test n':>6} {'mean':>6} {'hit':>5} {'t':>6}")
            for sym in syms:
                rows = load_rows(LOCK_DIR / f"{sym}_1h_2y.json")
                cut = int(len(rows) * args.split)
                ev = events(rows, m, n)
                tr = [e for e in ev if e["bar"] < cut]
                te = [dict(e, bar=e["bar"] - cut) for e in ev if e["bar"] >= cut]
                for k in ks:
                    a = describe(forward(rows[:cut], tr, sym, k, args.cost_mult))
                    b = describe(forward(rows[cut:], te, sym, k, args.cost_mult))
                    if not a or not b:
                        continue
                    print(f"{sym:7} {k:3d} {a['n']:7d} {a['mean']:6.3f} {a['hit']:5.1f} "
                          f"{a['t']:6.2f} | {b['n']:6d} {b['mean']:6.3f} {b['hit']:5.1f} "
                          f"{b['t']:6.2f}")
            print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
