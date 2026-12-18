"""flip_lock.py — reversal-flip lock simulator (paper only).

The discretionary sequence from the brief:

  buy 0.01 -> price runs up -> at the top open sell 0.03 ->
  price falls through the buy entry -> the buy is closed at breakeven ->
  at the bottom open buy 0.05 -> the sell is closed at breakeven on the way up.

So the previous leg is a temporary hedge with a breakeven limit; the newest,
largest leg is the one that carries the cycle. The whole basket is trailed to
a minimum plus and hard-stopped at a fixed loss.

The lock mechanics do not create the edge. The only edge is the reversal
point. This module therefore runs three signal sources:

  oracle  — exact H1 swing high/low, executed next open. Look-ahead: this is
            the upper bound, not a tradable result.
  lagged  — the same swing confirmed `k` bars later. Closer to real time.
  ema     — fast/slow EMA cross, a plain trend flip with no discretion.

If the oracle is not profitable after costs, the sequence is dead. If the
oracle is profitable but the lagged version is not, the edge is entirely in
the timing and the EA cannot supply it.
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from liquidity_desk.research.lock_grid import (HERE, LOCK_DIR, SPECS, Leg, RateBook, fmt_ts,
                       load_rates, load_rows, quote_usd)


@dataclass
class FlipConfig:
    balance: float = 1_000.0
    leverage: int = 100
    lots: tuple[float, ...] = (0.01, 0.03, 0.05, 0.08, 0.13, 0.21, 0.34)
    max_legs: int = 7
    max_total_lot: float = 1.0
    trail_activate: float = 5.0
    trail_giveback: float = 3.0
    min_plus: float = 1.0
    max_loss: float = 40.0
    stop_slip_pips: float = 2.0
    margin_mode: str = "max"
    hedged_margin_rate: float = 0.0
    max_margin_use: float = 0.8
    signal: str = "lagged"          # oracle | lagged | ema
    swing_k: int = 2
    min_gap_bars: int = 6
    min_move_atr: float = 0.5
    atr_period: int = 14
    ema_fast: int = 20
    ema_slow: int = 50
    flip_min_profit: float = 0.0   # only flip when the old leg is in profit


@dataclass
class FlipCycle:
    start: int
    end: int | None = None
    pnl: float = 0.0
    peak_pnl: float = 0.0
    trough_pnl: float = 0.0
    max_legs: int = 0
    max_lots: float = 0.0
    max_margin: float = 0.0
    flips: int = 0
    be_exits: int = 0
    positive_risk_bars: int = 0
    underfunded: bool = False
    reason: str = ""
    legs_log: list[dict] = field(default_factory=list)


def _ema(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < period:
        return out
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    k = 2.0 / (period + 1)
    for i in range(period, len(values)):
        out[i] = values[i] * k + out[i - 1] * (1 - k)
    return out


def _atr(rows: list[dict], period: int) -> list[float | None]:
    trs: list[float] = []
    out: list[float | None] = [None] * len(rows)
    for i, r in enumerate(rows):
        hi, lo = float(r["high"]), float(r["low"])
        if i == 0:
            tr = hi - lo
        else:
            prev = float(rows[i - 1]["close"])
            tr = max(hi - lo, abs(hi - prev), abs(lo - prev))
        trs.append(tr)
        if len(trs) >= period:
            out[i] = sum(trs[-period:]) / period
    return out


def _swings(rows: list[dict], k: int) -> tuple[list[int], list[int]]:
    highs, lows = [], []
    for i in range(k, len(rows) - k):
        window = rows[i - k:i + k + 1]
        hi = float(rows[i]["high"])
        lo = float(rows[i]["low"])
        if hi >= max(float(x["high"]) for x in window):
            if not highs or i - highs[-1] > k:
                highs.append(i)
        if lo <= min(float(x["low"]) for x in window):
            if not lows or i - lows[-1] > k:
                lows.append(i)
    return highs, lows


def build_signals(rows: list[dict], cfg: FlipConfig) -> list[dict]:
    """Signals as {bar, side}: act at this bar's open, side +1 buy / -1 sell."""
    signals: list[dict] = []
    if cfg.signal == "ema":
        closes = [float(r["close"]) for r in rows]
        fast, slow = _ema(closes, cfg.ema_fast), _ema(closes, cfg.ema_slow)
        last = 0
        for i in range(1, len(rows)):
            if fast[i] is None or slow[i] is None or fast[i - 1] is None or slow[i - 1] is None:
                continue
            side = 1 if fast[i] > slow[i] else -1
            prev = 1 if fast[i - 1] > slow[i - 1] else -1
            if side != prev and side != last:
                signals.append({"bar": i + 1, "side": side})
                last = side
        return [s for s in signals if s["bar"] < len(rows)]

    highs, lows = _swings(rows, cfg.swing_k)
    atr = _atr(rows, cfg.atr_period)
    raw = []
    for i in highs:
        raw.append((i, -1))
    for i in lows:
        raw.append((i, 1))
    raw.sort()

    if cfg.signal == "oracle":
        exec_shift = 1
    else:  # lagged: the swing is only known k bars after the fact
        exec_shift = cfg.swing_k + 1

    last_bar, last_price, last_side = -10**9, None, 0
    for i, side in raw:
        bar = i + exec_shift
        if bar >= len(rows):
            continue
        if side == last_side:
            continue
        if bar - last_bar < cfg.min_gap_bars:
            continue
        price = float(rows[i]["close"])
        if last_price is not None and atr[i]:
            if abs(price - last_price) < cfg.min_move_atr * atr[i]:
                continue
        signals.append({"bar": bar, "side": side, "swing_bar": i, "price": price})
        last_bar, last_price, last_side = bar, price, side
    return signals


class FlipSim:
    def __init__(self, sym: str, rows: list[dict], cfg: FlipConfig,
                 rates: RateBook | None = None):
        self.sym = sym
        self.spec = SPECS[sym]
        self.rows = sorted(rows, key=lambda r: r["time"])
        self.cfg = cfg
        self.rates = rates or RateBook({})
        self.signals = {s["bar"]: s for s in build_signals(self.rows, cfg)}
        self.balance = cfg.balance
        self.active: Leg | None = None
        self.hedges: list[tuple[Leg, float]] = []
        self.cycle: FlipCycle | None = None
        self.seq = 0
        self.peak = 0.0
        self.trail = False
        self.cycles: list[FlipCycle] = []
        self.equity: list[tuple[int, float]] = []
        self.margin_calls = 0
        self.halted = False
        self.max_margin_pct = 0.0
        self.missed_flips = 0
        self._cycle_start_balance = cfg.balance

    # ── money ──────────────────────────────────────────────────────────────
    def leg_pnl(self, leg: Leg, price: float, t: int) -> float:
        move = (price - leg.entry) if leg.side > 0 else (leg.entry - price)
        return move * leg.lots * self.spec.contract * quote_usd(
            self.sym, self.spec, price, t, self.rates)

    def all_legs(self) -> list[Leg]:
        return ([self.active] if self.active else []) + [leg for leg, _ in self.hedges]

    def unrealized(self, price: float, t: int) -> float:
        return sum(self.leg_pnl(leg, price, t) for leg in self.all_legs())

    def used_margin(self, price: float, t: int) -> float:
        q = quote_usd(self.sym, self.spec, price, t, self.rates)
        longs = sum(l.lots for l in self.all_legs() if l.side > 0)
        shorts = sum(l.lots for l in self.all_legs() if l.side < 0)
        if self.cfg.margin_mode == "sum":
            lots = longs + shorts
        else:
            lots = max(longs, shorts) + min(longs, shorts) * self.cfg.hedged_margin_rate
        return lots * self.spec.contract * price * q / max(1, self.cfg.leverage)

    def can_open(self, lots: float, price: float, t: int) -> bool:
        q = quote_usd(self.sym, self.spec, price, t, self.rates)
        extra = lots * self.spec.contract * price * q / max(1, self.cfg.leverage)
        equity = self.balance + self.unrealized(price, t)
        return self.used_margin(price, t) + extra <= max(0.0, equity) * self.cfg.max_margin_use

    def cycle_pnl(self, price: float, t: int) -> float:
        return (self.balance - self._cycle_start_balance) + self.unrealized(price, t)

    # ── fills ──────────────────────────────────────────────────────────────
    def open_leg(self, side: int, raw: float, lots: float, t: int, bar: int,
                 reason: str) -> Leg:
        half = self.spec.spread_pips * self.spec.pip / 2
        entry = raw + half if side > 0 else raw - half
        return Leg(side, lots, entry, t, bar, reason)

    def close_leg(self, leg: Leg, raw: float, t: int, slip_pips: float = 0.0) -> float:
        half = self.spec.spread_pips * self.spec.pip / 2 + slip_pips * self.spec.pip
        fill = raw - half if leg.side > 0 else raw + half
        gross = self.leg_pnl(leg, fill, t)
        days = max(0.0, (t - leg.opened_at) / 86_400)
        net = gross - self.spec.commission_per_lot * leg.lots
        net -= self.spec.swap_per_lot_day * leg.lots * days
        self.balance += net
        return net

    def close_all(self, raw: float, t: int, bar: int, reason: str,
                  slip_pips: float = 0.0) -> None:
        legs = self.all_legs()
        for leg in legs:
            self.close_leg(leg, raw, t, slip_pips)
        self.active = None
        self.hedges = []
        self._finish_cycle(t, bar, reason)

    # ── cycle lifecycle ────────────────────────────────────────────────────
    def _start_cycle(self, t: int, bar: int) -> None:
        self.cycle = FlipCycle(start=t)
        self.seq = 0
        self.peak = 0.0
        self.trail = False
        self._cycle_start_balance = self.balance

    def _finish_cycle(self, t: int, bar: int, reason: str) -> None:
        if not self.cycle:
            return
        c = self.cycle
        c.end = t
        c.pnl = self.balance - self._cycle_start_balance
        c.reason = reason
        self.cycles.append(c)
        self.cycle = None

    # ── main loop ──────────────────────────────────────────────────────────
    def run(self) -> dict:
        cfg, spec = self.cfg, self.spec
        spread_price = spec.spread_pips * spec.pip

        for bar, row in enumerate(self.rows):
            t = int(row["time"])
            o, h, l, c = (float(row["open"]), float(row["high"]),
                          float(row["low"]), float(row["close"]))
            signal = self.signals.get(bar)
            if self.halted or self.balance <= 0:
                self.equity.append((t, max(0.0, self.balance)))
                continue

            # 1. a signal while flat starts a new cycle
            if self.active is None and signal:
                lot = cfg.lots[0]
                if self.can_open(lot, o, t):
                    self._start_cycle(t, bar)
                    self.active = self.open_leg(signal["side"], o, lot, t, bar, "base")
                    self.seq = 1
                    if self.cycle:
                        self.cycle.max_legs = 1
                        self.cycle.max_lots = lot
                        self.cycle.legs_log.append(
                            {"side": signal["side"], "lots": lot, "entry": round(self.active.entry, 6),
                             "bar": bar, "reason": "base", "signal": cfg.signal})
                else:
                    self.equity.append((t, self.balance))
                    continue

            # 2. an opposite signal flips size into the other direction
            elif self.active is not None and signal and signal["side"] == -self.active.side:
                if self.leg_pnl(self.active, o, t) <= cfg.flip_min_profit:
                    self.missed_flips += 1
                    self.equity.append((t, self.balance + self.unrealized(c, t)))
                    continue
                lots_now = sum(x.lots for x in self.all_legs())
                lot = cfg.lots[min(self.seq, len(cfg.lots) - 1)]
                if (self.seq < cfg.max_legs and lots_now + lot <= cfg.max_total_lot + 1e-9
                        and self.can_open(lot, o, t)):
                    self.hedges.append((self.active, self._be_target(self.active, spread_price)))
                    self.active = self.open_leg(signal["side"], o, lot, t, bar, "flip")
                    self.seq += 1
                    if self.cycle:
                        self.cycle.flips += 1
                        self.cycle.max_legs = max(self.cycle.max_legs, len(self.all_legs()))
                        self.cycle.max_lots = max(self.cycle.max_lots, sum(x.lots for x in self.all_legs()))
                        self.cycle.legs_log.append(
                            {"side": signal["side"], "lots": lot, "entry": round(self.active.entry, 6),
                             "bar": bar, "reason": "flip", "signal": cfg.signal})
                elif self.cycle:
                    self.cycle.underfunded = True

            # 3. hedges are closed at breakeven (spread-adjusted) on the way back
            still: list[tuple[Leg, float]] = []
            for leg, target in self.hedges:
                hit = h >= target if leg.side > 0 else l <= target
                if not hit:
                    still.append((leg, target))
                    continue
                # closing a long is a sell stop: a gap below fills worse (lower);
                # closing a short is a buy stop: a gap above fills worse (higher)
                raw = min(target, o) if leg.side > 0 else max(target, o)
                self.close_leg(leg, raw, t)
                if self.cycle:
                    self.cycle.be_exits += 1
            self.hedges = still

            # 4. net PnL, positive-risk diagnostic, margin
            price = c
            unreal = self.unrealized(price, t)
            cyc = (self.balance - self._cycle_start_balance) + unreal
            if self.cycle:
                self.cycle.peak_pnl = max(self.cycle.peak_pnl, cyc)
                self.cycle.trough_pnl = min(self.cycle.trough_pnl, cyc)
                pnls = [self.leg_pnl(x, price, t) for x in self.all_legs()]
                winners = sum(p for p in pnls if p > 0)
                losers = -sum(p for p in pnls if p < 0)
                if losers > 0 and winners >= losers:
                    self.cycle.positive_risk_bars += 1
            self.peak = max(self.peak, cyc)
            margin = self.used_margin(price, t)
            equity_now = self.balance + unreal
            if margin > 0 and equity_now > 0:
                self.max_margin_pct = max(self.max_margin_pct, margin / equity_now * 100)
            if self.cycle:
                self.cycle.max_margin = max(self.cycle.max_margin, margin)

            # 5. exits
            if self.active is None:
                self.equity.append((t, self.balance))
                continue
            if margin > 0 and equity_now < margin * 0.5:
                self.margin_calls += 1
                self.halted = True
                self.close_all(c, t, bar, "margin_call", cfg.stop_slip_pips)
            elif cyc <= -cfg.max_loss:
                self.close_all(c, t, bar, "hard_stop", cfg.stop_slip_pips)
            elif cyc >= cfg.trail_activate:
                self.trail = True
                if cyc <= max(cfg.min_plus, self.peak - cfg.trail_giveback):
                    self.close_all(c, t, bar, "trail")
            elif self.trail:
                if cyc <= max(cfg.min_plus, self.peak - cfg.trail_giveback):
                    self.close_all(c, t, bar, "trail")

            self.equity.append((t, self.balance + self.unrealized(c, t)))

        if self.active is not None:
            last = self.rows[-1]
            self.close_all(float(last["close"]), int(last["time"]),
                           len(self.rows) - 1, "end")
        return self.summary()

    @staticmethod
    def _be_target(leg: Leg, spread_price: float) -> float:
        """Raw price at which the hedge's net PnL is zero after the exit spread."""
        return leg.entry + spread_price if leg.side > 0 else leg.entry - spread_price

    # ── statistics ─────────────────────────────────────────────────────────
    def summary(self) -> dict:
        pnls = [c.pnl for c in self.cycles]
        wins = [p for p in pnls if p > 1e-9]
        losses = [p for p in pnls if p < -1e-9]
        total = sum(pnls)
        gw, gl = sum(wins), -sum(losses)
        avg_win = gw / len(wins) if wins else 0.0
        avg_loss = gl / len(losses) if losses else 0.0
        req = avg_loss / (avg_win + avg_loss) * 100 if (avg_win + avg_loss) > 0 else None

        peak, max_dd, max_dd_pct = self.cfg.balance, 0.0, 0.0
        for _, eq in self.equity:
            peak = max(peak, eq)
            dd = peak - eq
            if dd > max_dd:
                max_dd = dd
                max_dd_pct = dd / peak * 100 if peak > 0 else 0.0

        reasons: dict[str, int] = {}
        for c in self.cycles:
            reasons[c.reason] = reasons.get(c.reason, 0) + 1

        return {
            "symbol": self.sym,
            "signal": self.cfg.signal,
            "bars": len(self.rows),
            "start": self.rows[0]["time"] if self.rows else None,
            "end": self.rows[-1]["time"] if self.rows else None,
            "balance_start": self.cfg.balance,
            "balance_end": round(self.balance, 2),
            "total_pnl": round(total, 2),
            "return_pct": round(total / self.cfg.balance * 100, 2),
            "cycles": len(self.cycles),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(len(wins) / len(pnls) * 100, 1) if pnls else None,
            "avg_win": round(avg_win, 2),
            "avg_loss": round(avg_loss, 2),
            "profit_factor": round(gw / gl, 2) if gl > 1e-9 else None,
            "expectancy": round(total / len(pnls), 2) if pnls else None,
            "required_win_rate": round(req, 1) if req is not None else None,
            "max_dd": round(max_dd, 2),
            "max_dd_pct": round(max_dd_pct, 1),
            "worst_cycle": round(min(pnls), 2) if pnls else None,
            "best_cycle": round(max(pnls), 2) if pnls else None,
            "max_legs": max((c.max_legs for c in self.cycles), default=0),
            "max_lots": round(max((c.max_lots for c in self.cycles), default=0.0), 2),
            "max_margin_pct": round(self.max_margin_pct, 1),
            "margin_calls": self.margin_calls,
            "flips": sum(c.flips for c in self.cycles),
            "be_exits": sum(c.be_exits for c in self.cycles),
            "positive_risk_pct": round(
                sum(c.positive_risk_bars for c in self.cycles)
                / max(1, sum((c.end or c.start) - c.start for c in self.cycles) // 3600) * 100, 1),
            "underfunded_cycles": sum(1 for c in self.cycles if c.underfunded),
            "missed_flips": self.missed_flips,
            "reasons": reasons,
            "halted": self.halted,
            "cycles_detail": [
                {"start": c.start, "end": c.end, "pnl": round(c.pnl, 2),
                 "peak": round(c.peak_pnl, 2), "trough": round(c.trough_pnl, 2),
                 "max_legs": c.max_legs, "max_lots": round(c.max_lots, 2),
                 "flips": c.flips, "be_exits": c.be_exits,
                 "positive_risk_bars": c.positive_risk_bars,
                 "reason": c.reason, "underfunded": c.underfunded,
                 "legs": c.legs_log}
                for c in self.cycles
            ],
            "equity": self.equity[::24],
        }


def run_symbol(sym: str, cfg: FlipConfig, rates: RateBook) -> dict:
    path = LOCK_DIR / f"{sym}_1h_2y.json"
    if not path.exists():
        raise FileNotFoundError(path)
    return FlipSim(sym, load_rows(path), cfg, rates).run()


def print_table(results: list[dict]) -> None:
    head = (f"{'symbol':7} {'signal':7} {'cycles':>6} {'win%':>6} {'req%':>6} "
            f"{'avgW':>7} {'avgL':>7} {'PF':>5} {'total':>9} {'dd%':>6} "
            f"{'flips':>5} {'be':>4} {'MC':>3}")
    print(head)
    print("-" * len(head))
    for r in results:
        print(f"{r['symbol']:7} {r['signal']:7} {r['cycles']:6d} "
              f"{r['win_rate'] if r['win_rate'] is not None else 0:6.1f} "
              f"{r['required_win_rate'] if r['required_win_rate'] is not None else 0:6.1f} "
              f"{r['avg_win']:7.2f} {r['avg_loss']:7.2f} "
              f"{r['profit_factor'] if r['profit_factor'] is not None else 0:5.2f} "
              f"{r['total_pnl']:9.2f} {r['max_dd_pct']:6.1f} "
              f"{r['flips']:5d} {r['be_exits']:4d} {r['margin_calls']:3d}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="EURUSD,GBPJPY,XAUUSD,BTCUSD")
    ap.add_argument("--signals", default="oracle,lagged,ema")
    ap.add_argument("--balance", type=float, default=1000.0)
    ap.add_argument("--lots", default="0.01,0.03,0.05,0.08,0.13,0.21,0.34")
    ap.add_argument("--max-loss", type=float, default=40.0)
    ap.add_argument("--trail", type=float, default=3.0)
    ap.add_argument("--min-plus", type=float, default=1.0)
    ap.add_argument("--swing-k", type=int, default=2)
    ap.add_argument("--min-gap", type=int, default=6)
    ap.add_argument("--min-move", type=float, default=0.5)
    ap.add_argument("--flip-min-profit", type=float, default=0.0)
    ap.add_argument("--max-legs", type=int, default=7)
    ap.add_argument("--max-total-lot", type=float, default=1.0)
    ap.add_argument("--margin-mode", choices=["max", "sum"], default="max")
    ap.add_argument("--json", default=str(HERE / "var" / "flip_lock_results.json"))
    args = ap.parse_args()

    rates = load_rates()
    results = []
    for mode in args.signals.split(","):
        cfg = FlipConfig(balance=args.balance, max_loss=args.max_loss,
                         lots=tuple(float(x) for x in args.lots.split(",")),
                         trail_giveback=args.trail, min_plus=args.min_plus,
                         signal=mode.strip(), swing_k=args.swing_k,
                         min_gap_bars=args.min_gap, min_move_atr=args.min_move,
                         flip_min_profit=args.flip_min_profit,
                         max_legs=args.max_legs, max_total_lot=args.max_total_lot,
                         margin_mode=args.margin_mode)
        for sym in [s.strip() for s in args.symbols.split(",") if s.strip()]:
            try:
                r = run_symbol(sym, cfg, rates)
                results.append(r)
                print(f"{sym:7} {mode:7} cycles={r['cycles']:4d} win={r['win_rate']}% "
                      f"pnl={r['total_pnl']:+.2f} dd={r['max_dd_pct']}% "
                      f"flips={r['flips']} be={r['be_exits']} mc={r['margin_calls']}")
            except Exception as exc:
                print(f"{sym} {mode}: ERROR {exc}")
    print()
    print_table(results)
    Path(args.json).write_text(json.dumps(
        {"generated": datetime.now(timezone.utc).isoformat(),
         "balance": args.balance, "lots": args.lots,
         "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nsaved {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
