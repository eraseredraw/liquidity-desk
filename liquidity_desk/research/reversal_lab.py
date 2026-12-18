"""reversal_lab.py — signal research bench for the flip mechanic.

Stage 1 `quality`: symmetric ±1 ATR barrier — is there any directional edge?
Stage 2 `payoff`:  asymmetric TP/SL and trailing exits, in ATR units, after
                  spread and commission. This is the stage that matters: the
                  lock's required win rate is set by the payoff ratio, not by
                  the signal alone.

Rules are plain and verifiable. Nothing is fitted except the parameters that
are printed in the table.

Usage:
    python reversal_lab.py --stage quality --symbols EURUSD,XAUUSD
    python reversal_lab.py --stage payoff  --symbols EURUSD,XAUUSD --split 0.7
"""

from __future__ import annotations

import argparse
from statistics import mean, median

from liquidity_desk.research.flip_lock import FlipConfig, FlipSim, _atr, _ema, _swings
from liquidity_desk.research.lock_grid import LOCK_DIR, SPECS, load_rows


# ---------------------------------------------------------------- rules

def rule_donchian(rows, n: int, buf_atr: float = 0.0, atr_p: int = 14):
    """Flip long when close breaks the N-bar high, short on the N-bar low."""
    atr = _atr(rows, atr_p)
    sig, last_side = [], 0
    for i in range(n + 1, len(rows)):
        hi = max(float(r["high"]) for r in rows[i - n:i])
        lo = min(float(r["low"]) for r in rows[i - n:i])
        c = float(rows[i]["close"])
        buf = buf_atr * (atr[i] or 0.0)
        side = 1 if c > hi + buf else -1 if c < lo - buf else 0
        if side and side != last_side:
            sig.append({"bar": i + 1, "side": side})
            last_side = side
    return sig


def rule_supertrend(rows, period: int = 10, mult: float = 3.0):
    atr = _atr(rows, period)
    sig, trend, upper, lower = [], 0, None, None
    for i in range(period + 1, len(rows)):
        a = atr[i]
        if not a:
            continue
        c = float(rows[i]["close"])
        mid = (float(rows[i]["high"]) + float(rows[i]["low"])) / 2
        bu, bl = mid + mult * a, mid - mult * a
        if trend >= 0:
            lower = max(bl, lower) if lower is not None else bl
            if c < lower:
                trend, upper = -1, bu
                sig.append({"bar": i + 1, "side": -1})
        else:
            upper = min(bu, upper) if upper is not None else bu
            if c > upper:
                trend, lower = 1, bl
                sig.append({"bar": i + 1, "side": 1})
        if trend == 0:
            trend = 1 if c > mid else -1
    return sig


def rule_swing_bos(rows, k: int = 5, buf_atr: float = 0.0, atr_p: int = 14):
    """Break of the last confirmed swing high/low (market structure shift)."""
    highs, lows = _swings(rows, k)
    atr = _atr(rows, atr_p)
    events = [(i, -1, float(rows[i]["high"])) for i in highs]
    events += [(i, 1, float(rows[i]["low"])) for i in lows]
    events.sort()
    sig, last_side = [], 0
    for bar, side, level in events:
        confirm = bar + k
        if confirm >= len(rows):
            continue
        buf = buf_atr * (atr[confirm] or 0.0)
        hit = None
        for j in range(confirm, min(confirm + 2 * k + 24, len(rows))):
            c = float(rows[j]["close"])
            if (side > 0 and c > level + buf) or (side < 0 and c < level - buf):
                hit = j
                break
        if hit is None or side == last_side:
            continue
        sig.append({"bar": hit + 1, "side": side})
        last_side = side
    return sig


def rule_ema_cross(rows, fast_p: int = 20, slow_p: int = 50,
                   min_atr: float = 0.5):
    closes = [float(r["close"]) for r in rows]
    atr = _atr(rows, 14)
    fast, slow = _ema(closes, fast_p), _ema(closes, slow_p)
    sig, last_side, cross_i = [], 0, None
    for i in range(1, len(rows)):
        if None in (fast[i], slow[i], fast[i - 1], slow[i - 1], atr[i]):
            continue
        side = 1 if fast[i] > slow[i] else -1
        prev = 1 if fast[i - 1] > slow[i - 1] else -1
        if side != prev:
            cross_i = (i, closes[i])
            continue
        if cross_i is None or side == last_side or atr[i] <= 0:
            continue
        if (closes[i] - cross_i[1]) * side >= min_atr * atr[i]:
            sig.append({"bar": i + 1, "side": side})
            last_side = side
    return sig


def rule_squeeze_break(rows, look: int = 12, squeeze: float = 0.6,
                       atr_p: int = 14):
    """Range compression over `look` bars, then a break of that range."""
    atr = _atr(rows, atr_p)
    sig, last_side = [], 0
    start = max(look, atr_p) + 1
    for i in range(start, len(rows) - 1):
        a = atr[i]
        if not a:
            continue
        hi = max(float(r["high"]) for r in rows[i - look:i])
        lo = min(float(r["low"]) for r in rows[i - look:i])
        if (hi - lo) > squeeze * a * (look ** 0.5):
            continue
        nxt = float(rows[i + 1]["open"])
        c = float(rows[i]["close"])
        side = 0
        if c > hi and nxt >= c:
            side = 1
        elif c < lo and nxt <= c:
            side = -1
        if side and side != last_side:
            sig.append({"bar": i + 1, "side": side})
            last_side = side
    return sig


def rule_pullback_trend(rows, ema_p: int = 100, atr_p: int = 14,
                        touch: float = 0.25):
    """Trend up (close > EMA100 and EMA100 rising), buy a dip to the EMA."""
    closes = [float(r["close"]) for r in rows]
    ema = _ema(closes, ema_p)
    atr = _atr(rows, atr_p)
    sig, last_side = [], 0
    for i in range(ema_p + 5, len(rows)):
        if None in (ema[i], ema[i - 5], atr[i]) or atr[i] <= 0:
            continue
        slope = ema[i] - ema[i - 5]
        c = float(rows[i]["close"])
        side = 0
        if slope > 0 and c > ema[i] * 1.001:
            if float(rows[i]["low"]) <= ema[i] + touch * atr[i] and c > ema[i]:
                side = 1
        elif slope < 0 and c < ema[i] * 0.999:
            if float(rows[i]["high"]) >= ema[i] - touch * atr[i] and c < ema[i]:
                side = -1
        if side and side != last_side:
            sig.append({"bar": i + 1, "side": side})
            last_side = side
    return sig


RULES = {
    "donch24": lambda r: rule_donchian(r, 24),
    "donch48": lambda r: rule_donchian(r, 48),
    "donch48_buf": lambda r: rule_donchian(r, 48, 0.25),
    "st10x3": lambda r: rule_supertrend(r, 10, 3.0),
    "st10x2": lambda r: rule_supertrend(r, 10, 2.0),
    "bos5": lambda r: rule_swing_bos(r, 5),
    "ema20_50_atr": lambda r: rule_ema_cross(r, 20, 50, 0.5),
    "squeeze12": lambda r: rule_squeeze_break(r, 12, 0.6),
    "pull_ema100": lambda r: rule_pullback_trend(r, 100),
}


# ---------------------------------------------------------------- stage 1

def quality(rows, sigs, horizon: int, atr_p: int = 14):
    atr = _atr(rows, atr_p)
    n = len(rows)
    mfe_l, mae_l, out = [], [], []
    for s in sigs:
        b = s["bar"]
        if b >= n or not atr[b]:
            continue
        a, entry = atr[b], float(rows[b]["open"])
        best = worst = 0.0
        res = 0
        for j in range(b, min(b + horizon, n)):
            up = (float(rows[j]["high"]) - entry) * s["side"]
            dn = (entry - float(rows[j]["low"])) * s["side"]
            best, worst = max(best, up), max(worst, dn)
            if best >= a and worst < a:
                res = 1
                break
            if worst >= a:
                res = -1
                break
        mfe_l.append(best / a)
        mae_l.append(worst / a)
        out.append(res)
    if not out:
        return None
    wins = out.count(1)
    dec = wins + out.count(-1)
    return {"n": len(out), "mfe": round(median(mfe_l), 2),
            "mae": round(median(mae_l), 2),
            "hit": round(100.0 * wins / dec, 1) if dec else 0.0,
            "no_hit": out.count(0)}


# ---------------------------------------------------------------- stage 2

def payoff(rows, sigs, sym: str, tp: float, sl: float, horizon: int,
           trail: float | None = None, cost_mult: float = 1.0,
           atr_p: int = 14):
    """Per-trade result in ATR units, net of spread and commission.

    Bar-by-bar, no look-ahead: the trailing level is moved only after a bar
    closes, and an exit is checked against the level that existed when the bar
    opened. Gaps fill at the open if it is worse than the stop level. When a
    bar contains both the stop and the target, the stop is assumed first.
    """
    atr = _atr(rows, atr_p)
    spec = SPECS[sym]
    cost = (spec.spread_pips * spec.pip
            + spec.commission_per_lot / spec.contract) * cost_mult
    n = len(rows)
    res = []
    for sig in sigs:
        b = sig["bar"]
        if b >= n or not atr[b]:
            continue
        a, side = atr[b], sig["side"]
        entry = float(rows[b]["open"])
        stop_d = -sl * a
        tp_d = tp * a if tp else None
        trail_d = None
        best = 0.0
        pnl = None
        for j in range(b, min(b + horizon, n)):
            o, h, l = (float(rows[j]["open"]), float(rows[j]["high"]),
                       float(rows[j]["low"]))
            od, hd, ld = (o - entry) * side, (h - entry) * side, (l - entry) * side
            if trail_d is not None and ld <= trail_d:
                pnl = min(trail_d, od)
                break
            if ld <= stop_d:
                pnl = min(stop_d, od)
                break
            if tp_d is not None and hd >= tp_d:
                pnl = max(tp_d, od) if od < tp_d else od
                break
            best = max(best, hd)
            if trail is not None and best >= trail * a:
                lvl = best - trail * a
                trail_d = lvl if trail_d is None else max(trail_d, lvl)
        if pnl is None:
            j = min(b + horizon, n) - 1
            pnl = (float(rows[j]["close"]) - entry) * side
        res.append((pnl - cost) / a)
    if not res:
        return None
    wins = [r for r in res if r > 0]
    losses = [r for r in res if r <= 0]
    return {"n": len(res),
            "exp_atr": round(mean(res), 3),
            "med_atr": round(median(res), 3),
            "win": round(100.0 * len(wins) / len(res), 1),
            "avg_w": round(mean(wins), 2) if wins else 0.0,
            "avg_l": round(mean(losses), 2) if losses else 0.0}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="EURUSD,GBPJPY,XAUUSD,BTCUSD")
    ap.add_argument("--stage", choices=["quality", "payoff"], default="quality")
    ap.add_argument("--rules", default=",".join(RULES))
    ap.add_argument("--horizon", type=int, default=120)
    ap.add_argument("--split", type=float, default=0.7)
    ap.add_argument("--tp", default="1,2,3,4")
    ap.add_argument("--sl", default="1.0")
    ap.add_argument("--trail", default="")
    ap.add_argument("--cost-mult", type=float, default=1.0)
    args = ap.parse_args()

    syms = [s for s in args.symbols.split(",") if s]
    rules = [r for r in args.rules.split(",") if r]

    if args.stage == "quality":
        print(f"{'symbol':7} {'rule':14} {'n':>5} {'mfe':>5} {'mae':>5} {'hit%':>5} {'flat':>5}")
        for sym in syms:
            rows = load_rows(LOCK_DIR / f"{sym}_1h_2y.json")
            for name in rules:
                q = quality(rows, RULES[name](rows), args.horizon)
                if q:
                    print(f"{sym:7} {name:14} {q['n']:5d} {q['mfe']:5.2f} "
                          f"{q['mae']:5.2f} {q['hit']:5.1f} {q['no_hit']:5d}")
            print()
        return 0

    tps = [float(x) for x in args.tp.split(",") if x]
    sls = [float(x) for x in args.sl.split(",") if x]
    trails = [float(x) for x in args.trail.split(",") if x] or [None]
    for sym in syms:
        rows = load_rows(LOCK_DIR / f"{sym}_1h_2y.json")
        cut = int(len(rows) * args.split)
        train, test = rows[:cut], rows[cut:]
        print(f"=== {sym}   train={len(train)}  test={len(test)} ===")
        print(f"{'rule':13} {'tp/sl':9} {'n':>5} {'exp':>7} {'win%':>5} {'avgW':>5} "
              f"{'avgL':>5} | {'n':>5} {'exp':>7} {'win%':>5}")
        for name in rules:
            all_sigs = RULES[name](rows)
            for tp in tps:
                for sl in sls:
                    for tr in trails:
                        lbl = f"{tp:g}/{sl:g}" + (f"T{tr:g}" if tr else "")
                        tr_sigs = [s for s in all_sigs if s["bar"] < cut]
                        te_sigs = [dict(s, bar=s["bar"] - cut) for s in all_sigs
                                   if s["bar"] >= cut]
                        a = payoff(train, tr_sigs, sym, tp, sl, args.horizon,
                                   tr, args.cost_mult)
                        b = payoff(test, te_sigs, sym, tp, sl, args.horizon,
                                   tr, args.cost_mult)
                        if not a or not b:
                            continue
                        print(f"{name:13} {lbl:9} {a['n']:5d} {a['exp_atr']:7.3f} "
                              f"{a['win']:5.1f} {a['avg_w']:5.2f} {a['avg_l']:5.2f} | "
                              f"{b['n']:5d} {b['exp_atr']:7.3f} {b['win']:5.1f}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
