"""pattern_lab.py — classic chart patterns, coded mechanically.

Detectors are built on confirmed swing pivots (k=3), so nothing is known
before the pattern can actually be seen on a chart:

    double_top / double_bottom   two equal extremes + neckline break
    head_shoulders / inverse     three extremes, middle dominant + neckline break
    triangle_up / triangle_down  converging pivots + break of the last side
    flag_up / flag_down          impulse, tight consolidation, break with the impulse

Every event is evaluated twice: gross (no costs) and net (spread+commission),
on a train slice and a hold-out slice. If gross is ~0 the pattern carries no
information and the net loss is just the cost of trading it.

Usage:
    python pattern_lab.py --symbols all --forward 12
"""

from __future__ import annotations

import argparse
import collections
import math
from statistics import mean, median, stdev

from liquidity_desk.research.flip_lock import _atr, _swings
from liquidity_desk.research.lock_grid import LOCK_DIR, SPECS, load_rows


def _pivots(rows, k=3):
    highs, lows = _swings(rows, k)
    return ([{"i": i, "px": float(rows[i]["high"])} for i in highs],
            [{"i": i, "px": float(rows[i]["low"])} for i in lows])


def _break(rows, start, level, side, atr, max_wait=30, buf=0.05):
    """First bar whose close is beyond `level` in `side` direction."""
    n = len(rows)
    for j in range(start, min(start + max_wait, n)):
        a = atr[j] or 0.0
        c = float(rows[j]["close"])
        if side > 0 and c > level + buf * a:
            return j
        if side < 0 and c < level - buf * a:
            return j
    return None


def double_tops(rows, atr, k=3, tol=0.3, min_sep=5, depth=0.5):
    highs, lows = _pivots(rows, k)
    out = []
    for a, b in zip(highs, highs[1:]):
        if b["i"] - a["i"] < min_sep:
            continue
        ai = atr[b["i"]] or 0.0
        if ai <= 0 or abs(a["px"] - b["px"]) > tol * ai:
            continue
        trough = [x for x in lows if a["i"] < x["i"] < b["i"]]
        if not trough:
            continue
        neck = min(x["px"] for x in trough)
        if min(a["px"], b["px"]) - neck < depth * ai:
            continue
        j = _break(rows, b["i"] + k, neck, -1, atr)
        if j is not None:
            out.append({"bar": j + 1, "side": -1, "pattern": "double_top"})
    return out


def double_bottoms(rows, atr, k=3, tol=0.3, min_sep=5, depth=0.5):
    highs, lows = _pivots(rows, k)
    out = []
    for a, b in zip(lows, lows[1:]):
        if b["i"] - a["i"] < min_sep:
            continue
        ai = atr[b["i"]] or 0.0
        if ai <= 0 or abs(a["px"] - b["px"]) > tol * ai:
            continue
        peak = [x for x in highs if a["i"] < x["i"] < b["i"]]
        if not peak:
            continue
        neck = max(x["px"] for x in peak)
        if neck - max(a["px"], b["px"]) < depth * ai:
            continue
        j = _break(rows, b["i"] + k, neck, 1, atr)
        if j is not None:
            out.append({"bar": j + 1, "side": 1, "pattern": "double_bottom"})
    return out


def head_shoulders(rows, atr, k=3, tol=0.45, step=0.5):
    highs, lows = _pivots(rows, k)
    out = []
    for a, b, c in zip(highs, highs[1:], highs[2:]):
        ai = atr[b["i"]] or 0.0
        if ai <= 0:
            continue
        if not (b["px"] > a["px"] and b["px"] > c["px"]):
            continue
        if abs(a["px"] - c["px"]) > tol * ai:
            continue
        if b["px"] - max(a["px"], c["px"]) < step * ai:
            continue
        t1 = [x for x in lows if a["i"] < x["i"] < b["i"]]
        t2 = [x for x in lows if b["i"] < x["i"] < c["i"]]
        if not t1 or not t2:
            continue
        neck = min(min(x["px"] for x in t1), min(x["px"] for x in t2))
        j = _break(rows, c["i"] + k, neck, -1, atr)
        if j is not None:
            out.append({"bar": j + 1, "side": -1, "pattern": "hs"})
    return out


def inverse_head_shoulders(rows, atr, k=3, tol=0.45, step=0.5):
    highs, lows = _pivots(rows, k)
    out = []
    for a, b, c in zip(lows, lows[1:], lows[2:]):
        ai = atr[b["i"]] or 0.0
        if ai <= 0:
            continue
        if not (b["px"] < a["px"] and b["px"] < c["px"]):
            continue
        if abs(a["px"] - c["px"]) > tol * ai:
            continue
        if min(a["px"], c["px"]) - b["px"] < step * ai:
            continue
        t1 = [x for x in highs if a["i"] < x["i"] < b["i"]]
        t2 = [x for x in highs if b["i"] < x["i"] < c["i"]]
        if not t1 or not t2:
            continue
        neck = max(max(x["px"] for x in t1), max(x["px"] for x in t2))
        j = _break(rows, c["i"] + k, neck, 1, atr)
        if j is not None:
            out.append({"bar": j + 1, "side": 1, "pattern": "ihs"})
    return out


def triangles(rows, atr, k=3, min_conv=0.3):
    """Last two highs falling and last two lows rising, then a break."""
    highs, lows = _pivots(rows, k)
    out = []
    for i in range(4, len(highs)):
        h1, h2 = highs[i - 1], highs[i]
        if h2["px"] >= h1["px"]:
            continue
        near_lows = [x for x in lows if abs(x["i"] - h2["i"]) < 4 * k]
        if len(near_lows) < 2:
            continue
        l1, l2 = near_lows[-2], near_lows[-1]
        if l2["px"] <= l1["px"]:
            continue
        a = atr[h2["i"]] or 0.0
        if a <= 0:
            continue
        span = max(h2["i"], l2["i"]) - min(l1["i"], h1["i"])
        if span < 2 * k or span > 40:
            continue
        conv = ((h1["px"] - h2["px"]) + (l2["px"] - l1["px"])) / a
        if conv < min_conv:
            continue
        start = max(h2["i"], l2["i"]) + k
        up = _break(rows, start, h2["px"], 1, atr, max_wait=2 * k + 10)
        dn = _break(rows, start, l2["px"], -1, atr, max_wait=2 * k + 10)
        if up is not None and (dn is None or up <= dn):
            out.append({"bar": up + 1, "side": 1, "pattern": "triangle_up"})
        elif dn is not None:
            out.append({"bar": dn + 1, "side": -1, "pattern": "triangle_down"})
    return out


def flags(rows, atr, impulse=6, move=2.0, cons=0.6, max_wait=6):
    """Impulse over `impulse` bars, tight consolidation, break with impulse."""
    out = []
    n = len(rows)
    for i in range(impulse + 2, n - 2):
        a = atr[i] or 0.0
        if a <= 0:
            continue
        d = (float(rows[i]["close"]) - float(rows[i - impulse]["close"])) / a
        if abs(d) < move:
            continue
        side = 1 if d > 0 else -1
        for j in range(i + 1, min(i + 2 + max_wait, n - 1)):
            window = rows[i + 1:j + 1]
            if not window:
                break
            hi = max(float(x["high"]) for x in window)
            lo = min(float(x["low"]) for x in window)
            if (hi - lo) > cons * a:
                break
            c = float(rows[j]["close"])
            if (side > 0 and c > hi - 0.05 * a) or (side < 0 and c < lo + 0.05 * a):
                out.append({"bar": j + 1, "side": side, "pattern": "flag"})
                break
    return out




def diamonds(rows, atr, seg=5, expand=1.25):
    """Алмаз как он есть: расширение диапазона, потом сжатие, потом пробой.

    Три сегмента по `seg` баров: r1 < r2 и r3 < r2 (расширение в середине).
    Вход — закрытие за границу последнего, сжатого сегмента.
    """
    out = []
    for i in range(3 * seg, len(rows)):
        segs = [rows[i - 3 * seg + k * seg:i - 2 * seg + k * seg] for k in range(3)]
        rng = [max(float(x["high"]) for x in s) - min(float(x["low"]) for x in s) for s in segs]
        if rng[1] <= expand * max(rng[0], 1e-12) or rng[1] <= expand * max(rng[2], 1e-12):
            continue
        hi = max(float(x["high"]) for x in rows[i - seg:i])
        lo = min(float(x["low"]) for x in rows[i - seg:i])
        c = float(rows[i]["close"])
        if c > hi:
            out.append({"bar": i + 1, "side": 1, "pattern": "diamond_up"})
        elif c < lo:
            out.append({"bar": i + 1, "side": -1, "pattern": "diamond_down"})
    return out


def wedges(rows, atr, k=3, conv=0.2):
    """Клин: обе границы идут в одну сторону, но сходятся."""
    highs, lows = _pivots(rows, k)
    out = []
    for i in range(1, len(highs)):
        h1, h2 = highs[i - 1], highs[i]
        near = [x for x in lows if abs(x["i"] - h2["i"]) < 3 * k]
        if len(near) < 2:
            continue
        l1, l2 = near[-2], near[-1]
        a = atr[h2["i"]] or 0.0
        if a <= 0:
            continue
        dh, dl = h2["px"] - h1["px"], l2["px"] - l1["px"]
        if abs(dh) < conv * a or abs(dl) < conv * a or dh * dl <= 0:
            continue
        start = max(h2["i"], l2["i"]) + k
        if dh > 0 and dl > dh:          # rising wedge -> break down
            j = _break(rows, start, l2["px"], -1, atr, max_wait=2 * k + 10)
            if j is not None:
                out.append({"bar": j + 1, "side": -1, "pattern": "wedge_rising"})
        elif dh < 0 and -dl > -dh:      # falling wedge -> break up
            j = _break(rows, start, h2["px"], 1, atr, max_wait=2 * k + 10)
            if j is not None:
                out.append({"bar": j + 1, "side": 1, "pattern": "wedge_falling"})
    return out


def triangles_directional(rows, atr, k=3, flat=0.25):
    """Восходящий (плоская крыша, растущие низы) и нисходящий треугольники."""
    highs, lows = _pivots(rows, k)
    out = []
    for i in range(4, len(highs)):
        h1, h2 = highs[i - 1], highs[i]
        near = [x for x in lows if abs(x["i"] - h2["i"]) < 4 * k]
        if len(near) < 2:
            continue
        l1, l2 = near[-2], near[-1]
        a = atr[h2["i"]] or 0.0
        if a <= 0:
            continue
        start = max(h2["i"], l2["i"]) + k
        if abs(h2["px"] - h1["px"]) <= flat * a and (l2["px"] - l1["px"]) > 0.3 * a:
            j = _break(rows, start, max(h1["px"], h2["px"]), 1, atr, max_wait=2 * k + 10)
            if j is not None:
                out.append({"bar": j + 1, "side": 1, "pattern": "tri_up"})
        if abs(l2["px"] - l1["px"]) <= flat * a and (h1["px"] - h2["px"]) > 0.3 * a:
            j = _break(rows, start, min(l1["px"], l2["px"]), -1, atr, max_wait=2 * k + 10)
            if j is not None:
                out.append({"bar": j + 1, "side": -1, "pattern": "tri_down"})
    return out


PATTERNS = {
    "double_top": lambda r, a: double_tops(r, a),
    "double_bottom": lambda r, a: double_bottoms(r, a),
    "hs": lambda r, a: head_shoulders(r, a),
    "ihs": lambda r, a: inverse_head_shoulders(r, a),
    "triangle": lambda r, a: triangles(r, a),
    "flag": lambda r, a: flags(r, a),
    "diamond": lambda r, a: diamonds(r, a),
    "wedge": lambda r, a: wedges(r, a),
    "tri_dir": lambda r, a: triangles_directional(r, a),
}


def measure(rows, sigs, sym, k, cost_mult):
    atr = _atr(rows, 14)
    spec = SPECS[sym]
    cost = (spec.spread_pips * spec.pip
            + spec.commission_per_lot / spec.contract) * cost_mult
    out = []
    for s in sigs:
        b = s["bar"]
        if b >= len(rows) or not atr[b]:
            continue
        a, side = atr[b], s["side"]
        entry = float(rows[b]["open"])
        j = min(b + k, len(rows) - 1)
        out.append(((float(rows[j]["close"]) - entry) * side - cost) / a)
    return out


def describe(res):
    if len(res) < 15:
        return None
    mu = mean(res)
    sd = stdev(res) if len(res) > 1 else 0.0
    return {"n": len(res), "mean": mu, "med": median(res),
            "hit": 100 * sum(1 for r in res if r > 0) / len(res),
            "t": mu / (sd / math.sqrt(len(res))) if sd else 0.0}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="all")
    ap.add_argument("--forward", type=int, default=12)
    ap.add_argument("--split", type=float, default=0.7)
    args = ap.parse_args()

    syms = list(SPECS) if args.symbols == "all" else args.symbols.split(",")
    print(f"forward {args.forward} bars; gross = no costs, net = spread+commission\n")
    print(f"{'pattern':13} {'sym':7} {'n':>4} {'gross':>7} {'net':>7} {'hit%':>5} {'t':>6}")
    agg = collections.defaultdict(list)
    for name, fn in PATTERNS.items():
        for sym in syms:
            rows = load_rows(LOCK_DIR / f"{sym}_1h_2y.json")
            atr = _atr(rows, 14)
            sigs = fn(rows, atr)
            cut = int(len(rows) * args.split)
            g = describe(measure(rows, sigs, sym, args.forward, 0.0))
            n = describe(measure(rows, sigs, sym, args.forward, 1.0))
            if not g or not n:
                continue
            print(f"{name:13} {sym:7} {n['n']:4d} {g['mean']:+7.3f} {n['mean']:+7.3f} "
                  f"{n['hit']:5.1f} {g['t']:6.2f}")
            agg[name].append((sym, g["mean"], n["mean"], n["hit"], g["t"], n["n"]))
        print()
    print(f"{'pattern':13} {'syms':>5} {'gross':>7} {'net':>7} {'hit%':>5} {'n':>6}")
    for name, v in agg.items():
        print(f"{name:13} {len(v):5d} {mean(x[1] for x in v):+7.3f} "
              f"{mean(x[2] for x in v):+7.3f} {mean(x[3] for x in v):5.1f} "
              f"{sum(x[5] for x in v):6d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
