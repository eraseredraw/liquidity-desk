"""paper_replay.py — replay M15 research events through the isolated paper engine.

Research-only harness: it calls the real `paper_engine` (Risk Engine, sizing,
margin cap, cost model, order ledger, stop/target marking) in a temporary
state file with a historical clock injected. It never reads or writes the
user's `var/paper_state.json`, never calls a broker, and never creates live
orders. The production paper tick still marks H1 bars; this replay marks the
closed M15 bars of the research sample and is labelled as a replay, not a
forward paper result.

Why this exists: tight M15 stops can require more margin than the paper cap
allows and the paper cost model can be several times larger than a flat
0.05R assumption. Replaying through the virtual system exposes both facts
before any strategy is promoted.
"""

from __future__ import annotations

import math
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from liquidity_desk.research.m15_strategies import (
    _clean_rows,
    evaluate_events,
    summarize,
)

NOTE = (
    "Paper-engine replay only: isolated temporary paper state, historical "
    "clock injected, M15 closed bars used for SL/TP marking; no live/broker "
    "orders, no mutation of the user's paper_state.json, costs measured=False. "
    "Not a forward paper sample and not profitability proof."
)


def _valid_events(bars, events, max_hold_bars):
    valid = []
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        side = ev.get("side")
        if side not in (1, -1):
            continue
        try:
            eb = int(ev["entry_bar"])
            stop = float(ev["stop"])
            tp_r = float(ev.get("tp_r", 2.0))
        except (KeyError, TypeError, ValueError):
            continue
        if eb < 0 or eb >= len(bars) or tp_r <= 0:
            continue
        entry = bars[eb]["open"]
        risk = (entry - stop) * side
        if risk <= 0:
            continue
        valid.append((ev, eb, side, entry, stop, tp_r, risk))
    return valid


def min_lot_required_deposit(symbol: str, entry: float, stop: float, *,
                             risk_pct: float = 0.5, prices: dict | None = None) -> dict:
    """Approximate deposit needed to open the minimum 0.01 lot safely.

    Checks both the per-trade risk budget (risk_pct of equity) and the
    configured margin cap (leverage/max_margin_pct assumption). Uses the
    authoritative sizing/risk helpers; never opens an order.
    """
    import liquidity_desk.core.risk_guard as risk_guard
    import liquidity_desk.core.sizing as sizing
    import liquidity_desk.trading.paper_engine as pe

    sym = str(symbol or "").upper()
    try:
        entry_f, stop_f = float(entry), float(stop)
        rp = float(risk_pct)
    except (TypeError, ValueError) as exc:
        raise ValueError("entry, stop and risk_pct must be numeric") from exc
    risk = abs(entry_f - stop_f)
    if not (sym and math.isfinite(entry_f) and math.isfinite(stop_f)
            and math.isfinite(risk) and risk > 0 and entry_f > 0 and stop_f > 0):
        raise ValueError("symbol and positive finite entry/stop with non-zero risk required")
    if not (math.isfinite(rp) and 0 < rp <= 100):
        raise ValueError("risk_pct must be in (0, 100]")
    from liquidity_desk.core.symbols import SYMBOL_SPECS
    spec = SYMBOL_SPECS.get(sym)
    if not spec:
        raise ValueError(f"unknown symbol: {sym}")
    prices = prices or {}
    rate = pe.quote_to_usd(sym, prices)
    if rate <= 0:
        raise ValueError("missing FX conversion rate for quote currency")
    risk_per_lot = risk * float(spec["contract"]) * rate
    risk_money_001 = 0.01 * risk_per_lot
    deposit_risk = risk_money_001 / (rp / 100.0)
    rules = risk_guard.load_rules()
    settings = risk_guard.margin_settings(rules)
    if not settings.get("valid"):
        raise ValueError("margin config invalid (leverage/max_margin_pct)")
    lev = float(settings["leverage"])
    cap_pct = float(settings["max_margin_pct"])
    margin = sizing.margin_required(sym, 0.01, entry_f, prices=prices, leverage=lev)
    if not margin.get("ok"):
        raise ValueError(f"margin calculation failed: {margin.get('reason')}")
    deposit_margin = float(margin["required_usd"]) / (cap_pct / 100.0)
    return {
        "symbol": sym, "min_lot": 0.01, "risk_pct": rp,
        "risk_per_lot_usd": round(risk_per_lot, 4),
        "risk_money_0_01_usd": round(risk_money_001, 4),
        "required_deposit_risk_usd": round(deposit_risk, 2),
        "required_deposit_margin_usd": round(deposit_margin, 2),
        "required_deposit_usd": round(max(deposit_risk, deposit_margin), 2),
        "leverage": lev, "max_margin_pct": cap_pct,
        "measured": False, "source": "assumption",
        "note": "Approximate deposit for 0.01 lot; Risk Engine remains authoritative.",
    }


def replay_events(symbol: str, bars, events, *, strategy_name: str = "research",
                  risk_pct: float = 0.5, max_trades: int = 40,
                  max_hold_bars: int = 32, prices: dict | None = None,
                  state_path: Path | str | None = None,
                  equity: float | None = None) -> dict:
    """Replay events through paper_engine in an isolated state; return stats.

    `equity` optionally seeds a fresh isolated account with that cash/equity
    (to test small deposits and the 0.01 min-lot floor); it never touches
    the user's paper state.
    """
    import liquidity_desk.trading.paper_engine as pe

    clean = _clean_rows(bars)
    if not clean:
        raise ValueError("bars required")
    sym = str(symbol or "").upper()
    if not sym:
        raise ValueError("symbol required")
    if int(max_trades) < 1 or int(max_hold_bars) < 1:
        raise ValueError("max_trades and max_hold_bars must be >= 1")
    if equity is not None:
        try:
            eq = float(equity)
        except (TypeError, ValueError) as exc:
            raise ValueError("equity must be a positive finite number") from exc
        if not (eq > 0 and eq == eq and eq != float("inf")):
            raise ValueError("equity must be a positive finite number")
    else:
        eq = None
    valid = _valid_events(clean, events, int(max_hold_bars))
    if len(valid) > int(max_trades):
        last = len(valid) - 1
        idxs = sorted(set(round(i * last / (int(max_trades) - 1)) for i in range(int(max_trades))))
        sample = [valid[i] for i in idxs]
    else:
        sample = valid

    base_prices = {}
    if isinstance(prices, dict):
        for key, val in prices.items():
            if isinstance(val, dict):
                val = val.get("price")
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                base_prices[str(key).upper()] = float(val)
    if sym not in base_prices:
        base_prices[sym] = clean[-1]["close"]

    orig_state = pe.STATE
    orig_now = pe._now
    clock = [float(clean[0]["time"])]

    def fake_now():
        return datetime.fromtimestamp(clock[0], timezone.utc).isoformat()

    rec = {
        "symbol": sym, "strategy": strategy_name, "read_only": True,
        "production_change_allowed": False, "paper_state_isolated": True,
        "attempted": len(sample), "available_events": len(events or []),
        "equity": eq,
        "valid_events": len(valid), "opened": 0, "vetoed": 0,
        "veto_reasons": {}, "closed": 0, "close_reasons": {},
        "closed_r": [], "gross_r": [], "pnl_usd": [], "cost_r": [],
        "lots": [], "holding_days": [], "ambiguous": 0,
        "costs_measured": [], "errors": [],
        "note": NOTE,
    }
    tmp = None
    try:
        with pe.LOCK:
            if state_path is not None:
                pe.STATE = Path(state_path)
            else:
                tmp = tempfile.TemporaryDirectory(prefix="ld-paper-replay-")
                pe.STATE = Path(tmp.name) / "paper_state.json"
            pe._now = fake_now
            if eq is not None:
                fresh = pe._empty()
                acct = pe._account(fresh)
                acct["equity"] = eq
                acct["cash"] = eq
                pe.save_state(fresh)
            for ev, eb, side, entry, stop, tp_r, risk in sample:
                tp = entry + side * tp_r * risk
                if side == 1 and not (stop < entry < tp):
                    continue
                if side == -1 and not (tp < entry < stop):
                    continue
                clock[0] = float(clean[eb]["time"])
                trade_prices = dict(base_prices)
                trade_prices[sym] = entry
                req = {
                    "symbol": sym, "side": "buy" if side == 1 else "sell",
                    "entry": entry, "stop": stop, "tp": tp,
                    "risk_pct": float(risk_pct),
                    "hypothesis": f"{strategy_name} research paper replay",
                    "plan_source": "research:paper_replay",
                    "signal": {
                        "strategy": strategy_name,
                        "signal_bar": ev.get("signal_bar"),
                        "entry_bar": eb,
                        "entry_time": clean[eb]["time"],
                        "tp_r": tp_r,
                    },
                }
                res = pe.place_order(req, trade_prices)
                if not res.get("ok"):
                    rec["vetoed"] += 1
                    reason = str(res.get("reason") or "veto")
                    rec["veto_reasons"][reason] = rec["veto_reasons"].get(reason, 0) + 1
                    continue
                rec["opened"] += 1
                order = res["order"]
                seg = clean[eb:min(len(clean), eb + int(max_hold_bars) + 1)]
                clock[0] = float(seg[-1]["time"])
                mark_prices = dict(base_prices)
                mark_prices[sym] = seg[-1]["close"]
                try:
                    pe.mark_to_bars({sym: seg}, mark_prices)
                except Exception as exc:  # noqa: BLE001 — report, never hide
                    rec["errors"].append(f"mark {type(exc).__name__}: {exc}")
                _, cur = pe.locate_order(order["id"])
                if cur and cur.get("status") == "open":
                    try:
                        pe.close_order(order["id"], mark_prices,
                                       exit_epoch=float(seg[-1]["time"]))
                    except Exception as exc:  # noqa: BLE001
                        rec["errors"].append(f"close {type(exc).__name__}: {exc}")
                    _, cur = pe.locate_order(order["id"])
                if cur and cur.get("status") == "closed":
                    rec["closed"] += 1
                    reason = str(cur.get("close_reason") or "unknown")
                    rec["close_reasons"][reason] = rec["close_reasons"].get(reason, 0) + 1
                    if cur.get("closed_r") is not None:
                        rec["closed_r"].append(cur["closed_r"])
                    if cur.get("gross_r") is not None:
                        rec["gross_r"].append(cur["gross_r"])
                    if cur.get("pnl_usd") is not None:
                        rec["pnl_usd"].append(cur["pnl_usd"])
                    if cur.get("cost_r") is not None:
                        rec["cost_r"].append(cur["cost_r"])
                    if cur.get("lots") is not None:
                        rec["lots"].append(cur["lots"])
                    if cur.get("holding_days") is not None:
                        rec["holding_days"].append(cur["holding_days"])
                    if cur.get("ambiguous_exit"):
                        rec["ambiguous"] += 1
                    rec["costs_measured"].append(cur.get("costs_measured"))
                else:
                    rec["errors"].append("order not closed")
    finally:
        pe.STATE = orig_state
        pe._now = orig_now
        if tmp is not None:
            tmp.cleanup()

    cr = rec["closed_r"]
    rec["avg_closed_r"] = round(sum(cr) / len(cr), 4) if cr else None
    rec["win_rate_pct"] = (round(100.0 * sum(1 for x in cr if x > 0) / len(cr), 2)
                           if cr else None)
    rec["total_closed_r"] = round(sum(cr), 4) if cr else 0.0
    rec["total_pnl_usd"] = round(sum(rec["pnl_usd"]), 2) if rec["pnl_usd"] else 0.0
    rec["avg_cost_r"] = round(sum(rec["cost_r"]) / len(rec["cost_r"]), 4) if rec["cost_r"] else None
    rec["costs_measured_any"] = any(rec["costs_measured"])
    return rec


def replay_strategy(symbol: str, bars, strategy: str, params: dict | None = None, *,
                    registry: dict | None = None, cost_r: float = 0.05,
                    risk_pct: float = 0.5, max_trades: int = 40,
                    max_hold_bars: int = 32, prices: dict | None = None) -> dict:
    """Generate events for one strategy and replay them through paper_engine."""
    from liquidity_desk.research import m15_strategies as m15

    reg = registry if registry is not None else m15.STRATEGIES
    if strategy not in reg:
        raise ValueError(f"unknown strategy: {strategy}")
    spec = reg[strategy]
    clean = _clean_rows(bars)
    merged = {**spec["defaults"], **(params or {})}
    events = spec["fn"](clean, **merged)
    out = replay_events(symbol, clean, events, strategy_name=strategy,
                        risk_pct=risk_pct, max_trades=max_trades,
                        max_hold_bars=max_hold_bars, prices=prices)
    out["params"] = merged
    out["research_evaluator"] = summarize(
        evaluate_events(clean, events, cost_r=cost_r, max_hold_bars=max_hold_bars))
    return out
