"""lock_grid.py — hedge-lock grid simulator (paper only, never sends orders).

The scheme keeps both sides in the market. When the floating profit of the
winning legs covers the floating loss of the losing legs plus a target, the
losing legs are closed (the lock collapses), the winners stay, and the whole
position is trailed to a minimum plus. If the cover does not happen, the next
leg is added with a larger size after `step` against the net position.

This is deliberately a simulator, not an executor. H1 bars are the
resolution, so intrabar order is approximate: grid levels trigger on
high/low, cover/trail/hard-stop on the bar close. Tick-level results will
differ, always for the worse around gaps and spreads.

What it measures is the distribution, not the equity curve's last point:
cycle win rate, average win/loss, the win rate required to break even, the
worst cycle, margin usage, and margin calls. A lock that looks smooth and
dies once is not a strategy.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

HERE = Path(__file__).resolve().parents[2]
LOCK_DIR = HERE / "var" / "cache" / "lock"


# ── instrument geometry ─────────────────────────────────────────────────────
@dataclass(frozen=True)
class Spec:
    pip: float          # price unit called "pip" for this instrument
    contract: float     # units per 1.00 lot
    quote: str          # currency the PnL is denominated in
    spread_pips: float  # round-trip spread, in pips
    step_pips: float    # grid spacing, in pips
    commission_per_lot: float = 7.0   # round-trip commission, account currency
    swap_per_lot_day: float = 0.0     # positive = cost per lot per day


SPECS: dict[str, Spec] = {
    "EURUSD": Spec(0.0001, 100_000, "USD", 1.2, 20),
    "GBPUSD": Spec(0.0001, 100_000, "USD", 1.5, 25),
    "USDJPY": Spec(0.01, 100_000, "JPY", 1.2, 20),
    "AUDUSD": Spec(0.0001, 100_000, "USD", 1.2, 20),
    "USDCHF": Spec(0.0001, 100_000, "CHF", 1.6, 25),
    "EURJPY": Spec(0.01, 100_000, "JPY", 1.8, 30),
    "GBPJPY": Spec(0.01, 100_000, "JPY", 2.5, 40),
    "XAUUSD": Spec(0.1, 100, "USD", 3.0, 300),
    "DAX": Spec(1.0, 1, "EUR", 2.0, 40),
    "BTCUSD": Spec(1.0, 1, "USD", 30.0, 500),
}


@dataclass
class Config:
    balance: float = 1_000.0
    leverage: int = 100
    lots: tuple[float, ...] = (0.01, 0.03, 0.05, 0.08, 0.13, 0.21, 0.34)
    max_legs: int = 7
    max_total_lot: float = 1.0
    cover_target: float = 2.0       # USD profit at the moment the lock collapses
    trail_activate: float = 5.0     # start trailing after this cycle PnL
    trail_giveback: float = 3.0     # close after giving back this much from peak
    min_plus: float = 1.0           # never trail below this cycle PnL
    max_loss: float = 40.0          # hard stop for the whole basket
    stop_slip_pips: float = 2.0     # extra slippage when the hard stop fires
    reopen: str = "trend"           # trend | last | none
    sizing: str = "sequence"        # sequence | cover
    lot_step: float = 0.01
    min_lot: float = 0.01
    max_lot_per_leg: float = 0.5
    start_side: int = 1             # +1 long, -1 short, 0 = by trend
    cover_mode: str = "close_all"   # close_all | keep_winners
    margin_mode: str = "max"        # max (hedged) | sum (worst case)
    hedged_margin_rate: float = 0.0
    max_margin_use: float = 0.8     # refuse a leg above this share of equity


# ── reference rates for quote-currency conversion ───────────────────────────
class RateBook:
    def __init__(self, series: dict[str, list[tuple[int, float]]]):
        self.series = {k: ([t for t, _ in rows], [v for _, v in rows])
                       for k, rows in series.items() if rows}

    def at(self, name: str, t: int, fallback: float) -> float:
        item = self.series.get(name)
        if not item:
            return fallback
        times, values = item
        i = bisect.bisect_right(times, t) - 1
        return values[i] if i >= 0 else fallback


def quote_usd(sym: str, spec: Spec, price: float, t: int, rates: RateBook) -> float:
    """Convert one unit of the quote currency into USD."""
    if spec.quote == "USD":
        return 1.0
    if spec.quote == "JPY":
        if sym == "USDJPY":
            return 1.0 / price if price else 1 / 150.0
        return 1.0 / rates.at("USDJPY", t, 150.0)
    if spec.quote == "CHF":
        if sym == "USDCHF":
            return 1.0 / price if price else 1 / 0.9
        return 1.0 / rates.at("USDCHF", t, 0.9)
    if spec.quote == "EUR":
        return rates.at("EURUSD", t, 1.1)
    return 1.0


def price_at_pnl(leg, target_pnl: float, spec: Spec, sym: str, t: int,
                 rates: RateBook) -> float | None:
    """Price at which this leg's gross PnL equals target_pnl."""
    factor = leg.lots * spec.contract * quote_usd(sym, spec, leg.entry, t, rates)
    if not factor:
        return None
    move = target_pnl / factor
    return leg.entry + move if leg.side > 0 else leg.entry - move


# ── legs and cycles ─────────────────────────────────────────────────────────
@dataclass
class Leg:
    side: int
    lots: float
    entry: float
    opened_at: int
    opened_bar: int
    reason: str


@dataclass
class Cycle:
    start: int
    end: int | None = None
    start_bar: int = 0
    end_bar: int = 0
    pnl: float = 0.0
    peak_pnl: float = 0.0
    trough_pnl: float = 0.0
    max_legs: int = 0
    max_lots: float = 0.0
    max_net: float = 0.0
    max_margin: float = 0.0
    covers: int = 0
    adds: int = 0
    underfunded: bool = False
    reason: str = ""
    legs: list[Leg] = field(default_factory=list)


class LockSim:
    def __init__(self, sym: str, rows: list[dict], cfg: Config,
                 rates: RateBook | None = None):
        if sym not in SPECS:
            raise KeyError(f"no spec for {sym}")
        self.sym = sym
        self.spec = SPECS[sym]
        self.rows = sorted(rows, key=lambda r: r["time"])
        self.cfg = cfg
        self.rates = rates or RateBook({})
        self.balance = cfg.balance
        self.legs: list[Leg] = []
        self.cycle: Cycle | None = None
        self.pending_side: int | None = cfg.start_side if cfg.start_side in (1, -1) else 0
        self.add_index = 0
        self.seq_index = 1
        self.trail_active = False
        self.peak_pnl = 0.0
        self.cycles: list[Cycle] = []
        self.equity: list[tuple[int, float]] = []
        self.ema = self._ema([float(r["close"]) for r in self.rows], 200)
        self.bars_in_market = 0
        self.max_margin_pct = 0.0
        self.margin_calls = 0
        self.halted = False
        self._last_closed_side = cfg.start_side if cfg.start_side in (1, -1) else 1

    @staticmethod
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

    # ── money ──────────────────────────────────────────────────────────────
    def leg_pnl(self, leg: Leg, price: float, t: int) -> float:
        move = (price - leg.entry) if leg.side > 0 else (leg.entry - price)
        return move * leg.lots * self.spec.contract * quote_usd(
            self.sym, self.spec, price, t, self.rates)

    def unrealized(self, price: float, t: int) -> float:
        return sum(self.leg_pnl(leg, price, t) for leg in self.legs)

    def used_margin(self, price: float, t: int) -> float:
        q = quote_usd(self.sym, self.spec, price, t, self.rates)
        longs = sum(l.lots for l in self.legs if l.side > 0)
        shorts = sum(l.lots for l in self.legs if l.side < 0)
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
        base = self.cycle.pnl if self.cycle else 0.0
        return base + self.unrealized(price, t)

    # ── fills ──────────────────────────────────────────────────────────────
    def open_leg(self, side: int, raw: float, lots: float, t: int, bar: int,
                 reason: str) -> None:
        half = self.spec.spread_pips * self.spec.pip / 2
        entry = raw + half if side > 0 else raw - half
        self.legs.append(Leg(side, lots, entry, t, bar, reason))

    def close_leg(self, leg: Leg, raw: float, t: int, slip_pips: float = 0.0) -> float:
        half = self.spec.spread_pips * self.spec.pip / 2 + slip_pips * self.spec.pip
        fill = raw - half if leg.side > 0 else raw + half
        gross = self.leg_pnl(leg, fill, t)
        days = max(0.0, (t - leg.opened_at) / 86_400)
        fees = self.spec.commission_per_lot * leg.lots
        fees += self.spec.swap_per_lot_day * leg.lots * days
        net = gross - fees
        self.balance += net
        if self.cycle:
            self.cycle.pnl += net
        return net

    def close_all(self, raw: float, t: int, bar: int, reason: str,
                  slip_pips: float = 0.0) -> None:
        for leg in list(self.legs):
            self.close_leg(leg, raw, t, slip_pips)
        self.legs = []
        self.finish_cycle(t, bar, reason)

    # ── cycle lifecycle ────────────────────────────────────────────────────
    def start_cycle(self, raw: float, t: int, bar: int, side: int) -> None:
        self.cycle = Cycle(start=t, start_bar=bar)
        self.legs = []
        self.add_index = 0
        self.seq_index = 1
        self.trail_active = False
        self.peak_pnl = 0.0
        self.open_leg(side, raw, self.cfg.lots[0], t, bar, "base")

    def finish_cycle(self, t: int, bar: int, reason: str) -> None:
        if not self.cycle:
            return
        c = self.cycle
        c.end = t
        c.end_bar = bar
        c.reason = reason
        c.underfunded = c.underfunded
        c.legs = []
        self.cycles.append(c)
        self.cycle = None
        self.legs = []
        self.trail_active = False
        self.peak_pnl = 0.0
        self.add_index = 0
        self.seq_index = 1
        if self.cfg.reopen == "none":
            self.pending_side = None
        elif self.cfg.reopen == "last":
            self.pending_side = getattr(self, "_last_closed_side", None)
        else:  # trend is decided at the next bar's open
            self.pending_side = 0

    def choose_reopen_side(self, bar: int, raw: float) -> int:
        if self.cfg.reopen == "last":
            return getattr(self, "_last_closed_side", None) or self.cfg.start_side or 1
        ema = self.ema[bar]
        if ema is None:
            return self.cfg.start_side or 1
        return 1 if raw >= ema else -1

    # ── sizing ─────────────────────────────────────────────────────────────
    def next_lot(self, bar: int, raw: float, level: float, side: int) -> tuple[float, bool]:
        cfg, spec = self.cfg, self.spec
        if cfg.sizing == "cover":
            t = self.rows[bar]["time"]
            loser_loss = 0.0
            for leg in self.legs:
                pnl = self.leg_pnl(leg, level, t)
                if pnl < 0:
                    loser_loss -= pnl
            step_money = spec.step_pips * spec.pip * spec.contract * quote_usd(
                self.sym, spec, level, t, self.rates)
            need = (loser_loss + cfg.cover_target) / step_money if step_money else 0.0
            lot = math.ceil(need / cfg.lot_step) * cfg.lot_step
            lot = max(cfg.min_lot, min(lot, cfg.max_lot_per_leg))
            under = need > cfg.max_lot_per_leg + 1e-9
            return round(lot, 2), under
        idx = min(self.seq_index, len(cfg.lots) - 1)
        return cfg.lots[idx], False

    # ── main loop ──────────────────────────────────────────────────────────
    def run(self) -> dict:
        cfg, spec = self.cfg, self.spec
        step_price = spec.step_pips * spec.pip
        start_bar = 0

        for bar, row in enumerate(self.rows):
            t = int(row["time"])
            o, h, l, c = (float(row["open"]), float(row["high"]),
                          float(row["low"]), float(row["close"]))

            if self.halted or self.balance <= 0:
                self.equity.append((t, max(0.0, self.balance)))
                continue

            if not self.legs:
                if self.pending_side is not None:
                    side = self.choose_reopen_side(bar, o) if self.pending_side == 0 else self.pending_side
                    if not self.can_open(self.cfg.lots[0], o, t):
                        self.equity.append((t, self.balance))
                        continue
                    self.start_cycle(o, t, bar, side)
                    self.pending_side = None if cfg.reopen != "none" else self.pending_side
                    start_bar = bar
                else:
                    self.equity.append((t, self.balance))
                    continue

            # 1. grid add: only one per bar, on the level touch
            net = sum(leg.side * leg.lots for leg in self.legs)
            if abs(net) > 1e-9 and len(self.legs) < cfg.max_legs:
                last = self.legs[-1]
                level = last.entry - step_price if net > 0 else last.entry + step_price
                touched = l <= level if net > 0 else h >= level
                if touched:
                    raw = min(level, o) if net > 0 else max(level, o)
                    side = -1 if net > 0 else 1
                    lot, under = self.next_lot(bar, raw, level, side)
                    total = sum(x.lots for x in self.legs)
                    if (lot > 0 and total + lot <= cfg.max_total_lot + 1e-9
                            and self.can_open(lot, raw, t)):
                        self.open_leg(side, raw, lot, t, bar, "grid")
                        self.add_index += 1
                        self.seq_index += 1
                        if under and self.cycle:
                            self.cycle.underfunded = True
                    elif self.cycle:
                        self.cycle.underfunded = True

            # 2. cover: winners pay for losers, close the losers, keep winners
            pnls = [(leg, self.leg_pnl(leg, c, t)) for leg in self.legs]
            winners = sum(p for _, p in pnls if p > 0)
            losers = -sum(p for _, p in pnls if p < 0)
            if losers > 1e-9 and winners >= losers + cfg.cover_target:
                self._last_closed_side = self.legs[-1].side if self.legs else 1
                self.cycles and None
                if cfg.cover_mode == "close_all":
                    self.close_all(c, t, bar, "cover")
                    self.equity.append((t, self.balance))
                    continue
                keep = []
                for leg, pnl in pnls:
                    if pnl < 0:
                        self.close_leg(leg, c, t)
                    else:
                        keep.append(leg)
                self.legs = keep
                if self.cycle:
                    self.cycle.covers += 1
                self.trail_active = True
                pnls = [(leg, self.leg_pnl(leg, c, t)) for leg in self.legs]

            if not self.legs:
                self._last_closed_side = self.legs[-1].side if self.legs else self._last_closed_side
                self.finish_cycle(t, bar, "cover_all")
                self.equity.append((t, self.balance))
                continue

            # 3. bookkeeping at the close
            unreal = sum(p for _, p in pnls)
            cyc = (self.cycle.pnl if self.cycle else 0.0) + unreal
            if self.cycle:
                self.cycle.max_legs = max(self.cycle.max_legs, len(self.legs))
                self.cycle.max_lots = max(self.cycle.max_lots, sum(x.lots for x in self.legs))
                self.cycle.max_net = max(self.cycle.max_net, abs(net))
                self.cycle.peak_pnl = max(self.cycle.peak_pnl, cyc)
                self.cycle.trough_pnl = min(self.cycle.trough_pnl, cyc)
                self.cycle.adds = max(self.cycle.adds, self.add_index)
            self.peak_pnl = max(self.peak_pnl, cyc)
            margin = self.used_margin(c, t)
            equity_now = self.balance + unreal
            if self.cycle:
                self.cycle.max_margin = max(self.cycle.max_margin, margin)
            if margin > 0 and equity_now > 0:
                self.max_margin_pct = max(self.max_margin_pct, margin / equity_now * 100)

            # 4. exits: margin call, hard stop, trailing floor
            if margin > 0 and equity_now < margin * 0.5:
                self.margin_calls += 1
                self.halted = True
                self._last_closed_side = self.legs[-1].side if self.legs else 1
                self.close_all(c, t, bar, "margin_call", cfg.stop_slip_pips)
            elif cyc <= -cfg.max_loss:
                self._last_closed_side = self.legs[-1].side if self.legs else 1
                self.close_all(c, t, bar, "hard_stop", cfg.stop_slip_pips)
            elif cyc >= cfg.trail_activate:
                self.trail_active = True
                floor = max(cfg.min_plus, self.peak_pnl - cfg.trail_giveback)
                if cyc <= floor:
                    self._last_closed_side = self.legs[-1].side if self.legs else 1
                    self.close_all(c, t, bar, "trail")
            elif self.trail_active:
                floor = max(cfg.min_plus, self.peak_pnl - cfg.trail_giveback)
                if cyc <= floor:
                    self._last_closed_side = self.legs[-1].side if self.legs else 1
                    self.close_all(c, t, bar, "trail")

            if self.legs:
                self.bars_in_market += 1
            self.equity.append((t, self.balance + self.unrealized(c, t)))

        if self.legs:
            last = self.rows[-1]
            self._last_closed_side = self.legs[-1].side
            self.close_all(float(last["close"]), int(last["time"]), len(self.rows) - 1, "end")

        return self.summary()

    # ── statistics ─────────────────────────────────────────────────────────
    def summary(self) -> dict:
        pnls = [c.pnl for c in self.cycles]
        wins = [p for p in pnls if p > 1e-9]
        losses = [p for p in pnls if p < -1e-9]
        flats = [p for p in pnls if abs(p) <= 1e-9]
        total = sum(pnls)
        gw = sum(wins)
        gl = -sum(losses)
        pf = gw / gl if gl > 1e-9 else (math.inf if gw > 0 else 0.0)
        avg_win = gw / len(wins) if wins else 0.0
        avg_loss = gl / len(losses) if losses else 0.0
        req_wr = avg_loss / (avg_win + avg_loss) * 100 if (avg_win + avg_loss) > 0 else None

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
            "flats": len(flats),
            "win_rate": round(len(wins) / len(pnls) * 100, 1) if pnls else None,
            "avg_win": round(avg_win, 2),
            "avg_loss": round(avg_loss, 2),
            "profit_factor": round(pf, 2) if math.isfinite(pf) else None,
            "expectancy": round(total / len(pnls), 2) if pnls else None,
            "required_win_rate": round(req_wr, 1) if req_wr is not None else None,
            "max_dd": round(max_dd, 2),
            "max_dd_pct": round(max_dd_pct, 1),
            "worst_cycle": round(min(pnls), 2) if pnls else None,
            "best_cycle": round(max(pnls), 2) if pnls else None,
            "max_legs": max((c.max_legs for c in self.cycles), default=0),
            "max_lots": round(max((c.max_lots for c in self.cycles), default=0.0), 2),
            "max_margin_pct": round(self.max_margin_pct, 1),
            "margin_calls": self.margin_calls,
            "covers": sum(c.covers for c in self.cycles),
            "underfunded_cycles": sum(1 for c in self.cycles if c.underfunded),
            "reasons": reasons,
            "time_in_market_pct": round(self.bars_in_market / max(1, len(self.rows)) * 100, 1),
            "halted": self.halted,
            "cycles_detail": [
                {"start": c.start, "end": c.end, "pnl": round(c.pnl, 2),
                 "peak": round(c.peak_pnl, 2), "trough": round(c.trough_pnl, 2),
                 "max_legs": c.max_legs, "max_lots": round(c.max_lots, 2),
                 "max_margin": round(c.max_margin, 2), "covers": c.covers,
                 "adds": c.adds, "reason": c.reason, "underfunded": c.underfunded}
                for c in self.cycles
            ],
            "equity": self.equity[::24],
        }


def load_rows(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("rows") or data


def load_rates() -> RateBook:
    series = {}
    for name in ("USDJPY", "EURUSD", "USDCHF"):
        path = LOCK_DIR / f"{name}_1h_2y.json"
        if path.exists():
            rows = load_rows(path)
            series[name] = [(int(r["time"]), float(r["close"])) for r in rows]
    return RateBook(series)


def fmt_ts(ts: int | None) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M")


def print_table(results: list[dict]) -> None:
    head = (f"{'symbol':7} {'cycles':>6} {'win%':>6} {'req%':>6} {'avgW':>7} "
            f"{'avgL':>7} {'PF':>5} {'total':>9} {'dd%':>6} {'margin%':>7} "
            f"{'MC':>3} {'maxLeg':>6} {'maxLot':>6}")
    print(head)
    print("-" * len(head))
    for r in results:
        print(f"{r['symbol']:7} {r['cycles']:6d} {r['win_rate'] if r['win_rate'] is not None else 0:6.1f} "
              f"{r['required_win_rate'] if r['required_win_rate'] is not None else 0:6.1f} "
              f"{r['avg_win']:7.2f} {r['avg_loss']:7.2f} "
              f"{r['profit_factor'] if r['profit_factor'] is not None else 0:5.2f} "
              f"{r['total_pnl']:9.2f} {r['max_dd_pct']:6.1f} {r['max_margin_pct']:7.1f} "
              f"{r['margin_calls']:3d} {r['max_legs']:6d} {r['max_lots']:6.2f}")


def run_symbol(sym: str, cfg: Config, rates: RateBook) -> dict:
    path = LOCK_DIR / f"{sym}_1h_2y.json"
    if not path.exists():
        raise FileNotFoundError(path)
    return LockSim(sym, load_rows(path), cfg, rates).run()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="EURUSD,GBPJPY,XAUUSD,BTCUSD,EURJPY,DAX")
    ap.add_argument("--balance", type=float, default=1000.0)
    ap.add_argument("--lots", default="0.01,0.03,0.05,0.08,0.13,0.21,0.34")
    ap.add_argument("--max-loss", type=float, default=40.0)
    ap.add_argument("--cover", type=float, default=2.0)
    ap.add_argument("--trail", type=float, default=3.0)
    ap.add_argument("--min-plus", type=float, default=1.0)
    ap.add_argument("--reopen", choices=["trend", "last", "none"], default="trend")
    ap.add_argument("--sizing", choices=["sequence", "cover"], default="sequence")
    ap.add_argument("--cover-mode", choices=["close_all", "keep_winners"], default="close_all")
    ap.add_argument("--margin-mode", choices=["max", "sum"], default="max")
    ap.add_argument("--max-legs", type=int, default=7)
    ap.add_argument("--max-total-lot", type=float, default=1.0)
    ap.add_argument("--json", default=str(HERE / "var" / "lock_grid_results.json"))
    args = ap.parse_args()

    cfg = Config(balance=args.balance, max_loss=args.max_loss,
                 lots=tuple(float(x) for x in args.lots.split(",")),
                 cover_target=args.cover, trail_giveback=args.trail,
                 min_plus=args.min_plus, reopen=args.reopen, sizing=args.sizing,
                 cover_mode=args.cover_mode, margin_mode=args.margin_mode,
                 max_legs=args.max_legs, max_total_lot=args.max_total_lot)
    rates = load_rates()
    results = []
    for sym in [s.strip() for s in args.symbols.split(",") if s.strip()]:
        try:
            r = run_symbol(sym, cfg, rates)
            results.append(r)
            print(f"{sym}: {r['cycles']} cycles, win {r['win_rate']}%, "
                  f"PnL {r['total_pnl']:+.2f}, DD {r['max_dd_pct']}%, "
                  f"margin calls {r['margin_calls']}, reasons {r['reasons']}")
        except Exception as exc:
            print(f"{sym}: ERROR {exc}")
    print()
    print_table(results)
    Path(args.json).write_text(json.dumps(
        {"config": asdict(cfg), "generated": datetime.now(timezone.utc).isoformat(),
         "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nsaved {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
