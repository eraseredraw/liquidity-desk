"""ramp.py — «Разгон» (pyramid-v1 / E5b chain): чистые функции + replay + API.

Решения Капитана по HOME-9 §4.9:
1) размер аддонов — убывающая лестница 0.5/0.25 от базового лота с потолком
   по риск-бюджету 1R;
2) BE/аддоны при measured=false — fail-closed (только расчёт/показ);
3) счёт lot_acceleration переиспользуется как «Разгон»;
4) объём — чистые функции + детерминированный replay-симулятор + честный API.

Исполнение: только по закрытым барам, next-open fill, stop-first, known_at.
"""
from __future__ import annotations

import copy
import json
import math
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from liquidity_desk.desk.models import (
    finite, iso_utc, parse_iso, tf_seconds, utc_now,
)

HERE = Path(__file__).resolve().parents[2]

PYR_MAX_LEGS = 3
PYR_ADD_FRACTIONS = (0.5, 0.25)
PYR_TRIGGER_R = 1.0
PYR_HEADROOM_R = 0.5
PYR_BE_TRIGGER_R = 1.0
PYR_LOCK_R = 0.25
PYR_TRAIL_ACTIVATION_R = 2.0
PYR_R_BUDGET_R = 1.0
PYR_COOLDOWN_BARS = 1
LOT_STEP = 0.01
MIN_LOT = 0.01
DEFAULT_SPREAD_BUFFER_R = 0.0
FALLBACK_TOTAL_PCT = 0.00015

RAMP_RULES = {
    "mechanism": (
        "Позиционный менеджмент поверх сигнала: BE после +1R, ratchet-стоп и "
        "убывающие аддоны 0.5/0.25 лота на +1R/+2R; риск на плановых стопах <= 1R; "
        "исполнение только по закрытым барам на следующем открытии, stop-first."
    ),
    "be_rules": (
        "BE при mfe_r >= 1R: стоп на entry ± (cost_r + spread_buffer)·R; "
        "locked_r > 0 только после издержек; ratchet только в сторону прибыли; "
        "при measured=false BE/аддоны/трейл fail-closed (расчёт/показ без исполнения)."
    ),
}


def _side_sign(side: Any) -> float:
    return 1.0 if str(side or "").lower() in ("long", "buy") else -1.0


def _norm_side(side: Any) -> str:
    return "long" if _side_sign(side) > 0 else "short"


def _total_pct(symbol: str) -> tuple[float, bool, str]:
    try:
        from liquidity_desk.core.costs import symbol_costs
        c = symbol_costs(symbol)
        total = (float(c.get("spread_pct", 0.0) or 0.0)
                 + float(c.get("commission_pct", 0.0) or 0.0)
                 + float(c.get("slippage_pct", 0.0) or 0.0))
        return total, bool(c.get("measured")), str(c.get("source") or "assumption")
    except Exception:
        return FALLBACK_TOTAL_PCT, False, "assumption-fallback"


def cost_price(entry: float, symbol: str) -> float:
    total, _measured, _src = _total_pct(symbol)
    return abs(float(entry)) * total


def costs_measured(symbol: str) -> bool:
    return _total_pct(symbol)[1]


def contract_size(symbol: str) -> float:
    try:
        from liquidity_desk.core.symbols import SYMBOLS
        return float((SYMBOLS.get(str(symbol or "").upper()) or {}).get("contract") or 1.0)
    except Exception:
        return 1.0


def _leg(leg: Any) -> dict:
    if isinstance(leg, dict):
        return leg
    return {
        "leg": getattr(leg, "leg", 1), "entry": getattr(leg, "entry", 0.0),
        "stop": getattr(leg, "stop", None), "size": getattr(leg, "size", 0.0),
        "side": getattr(leg, "side", None), "status": getattr(leg, "status", "open"),
        "initial_stop": getattr(leg, "initial_stop", None),
    }


def _open_legs(legs: list) -> list[dict]:
    out = []
    for raw in legs or []:
        leg = _leg(raw)
        if str(leg.get("status") or "open").lower() == "open":
            out.append(leg)
    return out


def combined_be(legs: list) -> float | None:
    """Средневзвешенная цена входа открытых ног (combined breakeven до издержек)."""
    total_size = 0.0
    weighted = 0.0
    for raw in _open_legs(legs):
        entry, size = raw.get("entry"), raw.get("size")
        if not finite(entry) or not finite(size) or float(size) <= 0:
            continue
        total_size += float(size)
        weighted += float(entry) * float(size)
    return weighted / total_size if total_size > 0 else None


def basket_r_at_price(legs: list, price: float, r0_price: float, base_size: float,
                      symbol: str = "EURUSD", side: str = "long") -> float | None:
    """R корзины при выходе всех открытых ног по price (net издержек)."""
    if not finite(r0_price) or float(r0_price) <= 0 or not finite(base_size) \
            or float(base_size) <= 0 or not finite(price):
        return None
    denom = float(r0_price) * float(base_size)
    total = 0.0
    used = False
    for raw in _open_legs(legs):
        entry, size = raw.get("entry"), raw.get("size")
        if not finite(entry) or not finite(size) or float(size) <= 0:
            continue
        leg_side = _side_sign(raw.get("side") or side)
        pnl = leg_side * (float(price) - float(entry)) * float(size)
        cost = cost_price(float(entry), symbol) * float(size)
        total += pnl - cost
        used = True
    return round(total / denom, 4) if used else None


def locked_r(legs: list, r0_price: float, base_size: float,
             symbol: str = "EURUSD", side: str = "long") -> float:
    """Зафиксированный R, если все открытые ноги закроются по текущим стопам."""
    denom = float(r0_price) * float(base_size)
    if denom <= 0:
        return 0.0
    total = 0.0
    for raw in _open_legs(legs):
        stop, entry, size = raw.get("stop"), raw.get("entry"), raw.get("size")
        if not all(finite(v) for v in (stop, entry, size)) or float(size) <= 0:
            continue
        leg_side = _side_sign(raw.get("side") or side)
        pnl = leg_side * (float(stop) - float(entry)) * float(size)
        cost = cost_price(float(entry), symbol) * float(size)
        total += pnl - cost
    return round(total / denom, 4)


def open_risk_r(legs: list, r0_price: float, base_size: float,
                symbol: str = "EURUSD", side: str = "long") -> float:
    """Открытый риск до текущих стопов (net): max(0, -locked_r)."""
    return round(max(0.0, -locked_r(legs, r0_price, base_size, symbol, side)), 4)


def planned_risk_money(legs: list, symbol: str = "EURUSD", side: str = "long") -> float:
    """Плановый риск на стопах (gross, деньги): сумма max(0, entry-stop)*size*contract."""
    contract = contract_size(symbol)
    total = 0.0
    for raw in _open_legs(legs):
        entry, stop, size = raw.get("entry"), raw.get("stop"), raw.get("size")
        if not all(finite(v) for v in (entry, stop, size)) or float(size) <= 0:
            continue
        leg_side = _side_sign(raw.get("side") or side)
        risk_price = leg_side * (float(entry) - float(stop))
        if risk_price > 0:
            total += risk_price * float(size) * contract
    return total


def r0_money(r0_price: float, base_size: float, symbol: str = "EURUSD") -> float:
    return abs(float(r0_price)) * float(base_size) * contract_size(symbol)


def gap_stress_r(legs: list, r0_price: float, base_size: float,
                 symbol: str = "EURUSD", side: str = "long",
                 gap_price: float | None = None) -> float | None:
    """R корзины при гэпе до исходного стопа первой ноги (или gap_price)."""
    if gap_price is None:
        first = _open_legs(legs)[0] if _open_legs(legs) else None
        if first is None:
            return None
        gap_price = first.get("initial_stop")
        if not finite(gap_price):
            gap_price = first.get("stop")
    if not finite(gap_price):
        return None
    return basket_r_at_price(legs, float(gap_price), r0_price, base_size, symbol, side)


def q_add(base_size: float, add_index: int, r0_money_value: float,
          current_open_risk_money: float, price: float, stop_new: float,
          symbol: str = "EURUSD", *, lot_step: float = LOT_STEP,
          min_lot: float = MIN_LOT, r_budget_r: float = PYR_R_BUDGET_R) -> float:
    """Размер аддона: min(frac*q1, остаток риск-бюджета / риск на лот), вниз до шага.

    add_index: 1 -> 0.5*q1, 2 -> 0.25*q1. Если < min_lot — аддона нет (0.0).
    """
    if add_index < 1 or add_index > len(PYR_ADD_FRACTIONS):
        return 0.0
    if not all(finite(v) for v in (base_size, r0_money_value,
                                   current_open_risk_money, price, stop_new)):
        return 0.0
    if float(base_size) <= 0 or float(r0_money_value) <= 0:
        return 0.0
    frac = PYR_ADD_FRACTIONS[add_index - 1]
    desired = frac * float(base_size)
    budget = float(r_budget_r) * float(r0_money_value)
    remaining = budget - float(current_open_risk_money)
    if remaining <= 0:
        return 0.0
    risk_per_lot = abs(float(price) - float(stop_new)) * contract_size(symbol)
    if risk_per_lot <= 0:
        return 0.0
    by_budget = remaining / risk_per_lot
    raw = min(desired, by_budget)
    step = float(lot_step)
    lots = math.floor(raw / step + 1e-9) * step
    if lots < float(min_lot) - 1e-12:
        return 0.0
    decimals = max(0, int(round(-math.log10(step)))) if step < 1 else 0
    return round(lots, decimals)


def ratchet_stop(current_stop: float | None, candidate_stop: float | None,
                 side: str, current_price: float) -> float | None:
    """Стоп двигается только в сторону прибыли и никогда не за текущей ценой."""
    if not finite(candidate_stop):
        return current_stop
    cand = float(candidate_stop)
    if not finite(current_price):
        return current_stop
    price = float(current_price)
    sign = _side_sign(side)
    if sign > 0:
        if cand >= price:
            return current_stop
        if not finite(current_stop):
            return cand
        return max(float(current_stop), cand)
    if cand <= price:
        return current_stop
    if not finite(current_stop):
        return cand
    return min(float(current_stop), cand)


def cost_buffer_r(symbol: str, entry: float, stop: float,
                  spread_buffer_r: float = DEFAULT_SPREAD_BUFFER_R) -> dict:
    """cost_r из core.costs (или assumption-фолбэк) + spread buffer."""
    try:
        from liquidity_desk.core.costs import cost_r as core_cost_r
        c = core_cost_r(symbol, entry, stop, days=0.0)
        base = float(c.get("cost_r") or 0.0)
        measured = bool(c.get("measured"))
        source = str(c.get("source") or "assumption")
    except Exception:
        base = 0.05
        measured = False
        source = "assumption-fallback"
    return {"cost_r": round(base + float(spread_buffer_r or 0.0), 4),
            "measured": measured, "source": source}


def be_stop_price(entry: float, r0_price: float, side: str,
                  cost_buf_r: float) -> float:
    return float(entry) + _side_sign(side) * float(cost_buf_r) * float(r0_price)


def _new_position(*, symbol: str, side: str, entry: float, stop: float,
                  target: float, base_size: float, window_bars: int,
                  measured: bool) -> dict:
    side = _norm_side(side)
    r0 = abs(float(entry) - float(stop))
    return {
        "symbol": symbol, "side": side,
        "entry_price": float(entry), "initial_stop": float(stop),
        "stop": float(stop), "target_price": float(target),
        "r0_price": r0, "base_size": float(base_size),
        "window_bars": int(window_bars), "measured": bool(measured),
        "state": "initial", "positive_risk": False, "be_moved": False,
        "trail_active": False, "closed": False, "exit_reason": None,
        "exit_price": None, "basket_r": None,
        "mfe_r": 0.0, "mae_r": 0.0, "locked_r": 0.0, "max_locked_r": 0.0,
        "bars_held": 0, "last_add_bar": None, "last_add_bar_index": None,
        "events": [],
        "legs": [{
            "leg": 1, "entry": float(entry), "stop": float(stop),
            "initial_stop": float(stop), "size": float(base_size),
            "side": side, "status": "open", "locked_r": 0.0,
        }],
    }


def _close_all(pos: dict, price: float, reason: str, state: str) -> dict:
    side = pos["side"]
    r_val = basket_r_at_price(pos["legs"], price, pos["r0_price"],
                              pos["base_size"], pos["symbol"], side)
    for leg in pos["legs"]:
        if str(leg.get("status") or "open") == "open":
            leg["status"] = state if state in ("closed_tp", "closed_sl", "closed_be") \
                else "closed_sl"
            leg["exit"] = float(price)
            leg["exit_reason"] = reason
    pos["closed"] = True
    pos["state"] = state
    pos["exit_reason"] = reason
    pos["exit_price"] = float(price)
    pos["basket_r"] = r_val if r_val is not None else 0.0
    pos["locked_r"] = pos["basket_r"]
    pos["events"].append({
        "kind": "closed", "reason": reason, "price": float(price),
        "basket_r": pos["basket_r"], "state": state,
    })
    return pos


def advance_position(position: dict, bar: dict, *, next_open: float | None = None,
                     execute_managed: bool | None = None,
                     cfg: dict | None = None) -> dict:
    """Один закрытый бар: stop-first, BE/аддоны/ratchet/trail, timeout."""
    pos = copy.deepcopy(position)
    if pos.get("closed"):
        return pos
    cfg = cfg or {}
    if not finite(bar.get("high")) or not finite(bar.get("low")) or not finite(bar.get("close")):
        return pos
    high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
    side = pos["side"]
    sign = _side_sign(side)
    entry0 = float(pos["entry_price"])
    r0 = float(pos["r0_price"])
    if r0 <= 0:
        return pos
    pos["bars_held"] = int(pos.get("bars_held") or 0) + 1
    bar_no = pos["bars_held"]
    managed = bool(pos.get("measured")) if execute_managed is None else bool(execute_managed)
    # 1) MFE/MAE по high/low
    if sign > 0:
        pos["mfe_r"] = round(max(pos["mfe_r"], (high - entry0) / r0), 4)
        pos["mae_r"] = round(min(pos["mae_r"], (low - entry0) / r0), 4)
    else:
        pos["mfe_r"] = round(max(pos["mfe_r"], (entry0 - low) / r0), 4)
        pos["mae_r"] = round(min(pos["mae_r"], (entry0 - high) / r0), 4)
    # 2) стоп (stop-first)
    stop = float(pos["stop"])
    hit_stop = low <= stop if sign > 0 else high >= stop
    if hit_stop:
        locked_now = locked_r(pos["legs"], r0, pos["base_size"], pos["symbol"], side)
        if sign * (stop - entry0) > 0:
            state = "closed_trail" if pos.get("trail_active") else "closed_be"
            reason = "trail" if pos.get("trail_active") else "be"
        else:
            state, reason = "closed_sl", "sl"
        pos = _close_all(pos, stop, reason, state)
        pos["positive_risk"] = locked_now > 0
        return pos
    # 3) цель
    target = float(pos["target_price"])
    hit_tp = high >= target if sign > 0 else low <= target
    if hit_tp:
        pos = _close_all(pos, target, "tp", "closed_tp")
        pos["positive_risk"] = True
        return pos
    # 4) BE при mfe >= 1R (fail-closed при measured=false)
    if managed and not pos.get("be_moved") and pos["mfe_r"] >= PYR_BE_TRIGGER_R:
        buf = cost_buffer_r(pos["symbol"], entry0, pos["initial_stop"],
                            cfg.get("spread_buffer_r", 0.0))
        be_price = be_stop_price(combined_be(pos["legs"]) or entry0, r0, side, buf["cost_r"])
        new_stop = ratchet_stop(stop, be_price, side, close)
        if new_stop is not None and new_stop != stop:
            pos["stop"] = new_stop
            for leg in pos["legs"]:
                if str(leg.get("status") or "open") == "open":
                    leg["stop"] = new_stop
            pos["be_moved"] = True
            pos["events"].append({"kind": "be_reached", "stop": new_stop, "bar": bar_no})
            pos["events"].append({"kind": "stop_moved", "stop": new_stop,
                                  "reason": "be", "bar": bar_no})
            if pos["state"] in ("initial", "breakeven"):
                pos["state"] = "breakeven"
    # 5) аддоны (убывающая лестница 0.5/0.25, бюджет 1R, fail-closed)
    max_legs = int(cfg.get("max_legs") or PYR_MAX_LEGS)
    gates_ok = all(bool(cfg.get(k, True)) for k in
                   ("event_lock_ok", "regime_ok", "risk_ok", "anti_martingale_ok"))
    if (managed and gates_ok and len(pos["legs"]) < max_legs and next_open is not None
            and finite(next_open)):
        add_index = len(pos["legs"])
        trigger = entry0 + sign * add_index * PYR_TRIGGER_R * r0
        triggered = close >= trigger if sign > 0 else close <= trigger
        headroom = sign * (float(pos["target_price"]) - close) / r0
        cooldown_ok = (pos.get("last_add_bar_index") is None
                       or bar_no - int(pos["last_add_bar_index"]) >= PYR_COOLDOWN_BARS)
        if triggered and cooldown_ok and headroom >= PYR_HEADROOM_R:
            stop_new = float(pos["stop"])
            fill = float(next_open)
            if sign * (fill - stop_new) > 0:
                risk_money = planned_risk_money(pos["legs"], pos["symbol"], side)
                q = q_add(pos["base_size"], add_index,
                          r0_money(r0, pos["base_size"], pos["symbol"]),
                          risk_money, fill, stop_new, pos["symbol"],
                          lot_step=float(cfg.get("lot_step", LOT_STEP)),
                          min_lot=float(cfg.get("min_lot", MIN_LOT)))
                if q > 0:
                    pos["events"].append({"kind": "addon_triggered",
                                          "add": add_index, "trigger": trigger, "bar": bar_no})
                    pos["legs"].append({
                        "leg": len(pos["legs"]) + 1, "entry": fill, "stop": stop_new,
                        "initial_stop": stop_new, "size": q, "side": side,
                        "status": "open", "added_at_bar": bar_no, "locked_r": 0.0,
                    })
                    pos["last_add_bar_index"] = bar_no
                    pos["state"] = "ramped"
                    pos["events"].append({"kind": "addon_filled", "leg": len(pos["legs"]),
                                          "entry": fill, "size": q, "stop": stop_new,
                                          "bar": bar_no})
    # 6) ratchet лока после первого аддона / +1.5R
    if managed and (len(pos["legs"]) > 1 or pos["mfe_r"] >= 1.5):
        be = combined_be(pos["legs"])
        if be is not None:
            cand = be + sign * PYR_LOCK_R * r0
            new_stop = ratchet_stop(pos["stop"], cand, side, close)
            if new_stop is not None and new_stop != pos["stop"]:
                pos["stop"] = new_stop
                for leg in pos["legs"]:
                    if str(leg.get("status") or "open") == "open":
                        leg["stop"] = new_stop
                pos["events"].append({"kind": "stop_moved", "stop": new_stop,
                                      "reason": "lock", "bar": bar_no})
    # 7) трейл после +2R (ratchet-only)
    if managed and pos["mfe_r"] >= PYR_TRAIL_ACTIVATION_R:
        atr = bar.get("atr")
        atr = float(atr) if finite(atr) else max(high - low, r0 * 0.25)
        cand = close - sign * 0.25 * atr
        new_stop = ratchet_stop(pos["stop"], cand, side, close)
        if new_stop is not None and new_stop != pos["stop"]:
            pos["stop"] = new_stop
            for leg in pos["legs"]:
                if str(leg.get("status") or "open") == "open":
                    leg["stop"] = new_stop
            pos["trail_active"] = True
            pos["events"].append({"kind": "stop_moved", "stop": new_stop,
                                  "reason": "trail", "bar": bar_no})
    # 8) пересчёт locked/positive_risk
    locked = locked_r(pos["legs"], r0, pos["base_size"], pos["symbol"], side)
    pos["locked_r"] = locked
    pos["max_locked_r"] = max(float(pos.get("max_locked_r") or 0.0), locked)
    if locked > 0:
        if not pos.get("positive_risk"):
            pos["events"].append({"kind": "positive_risk_reached",
                                  "locked_r": locked, "bar": bar_no})
        pos["positive_risk"] = True
        if len(pos["legs"]) > 1:
            pos["state"] = "ramped"
        elif pos["state"] in ("initial", "breakeven", "positive_risk"):
            pos["state"] = "positive_risk"
    elif pos.get("be_moved") and pos["state"] == "initial":
        pos["state"] = "breakeven"
    # 9) timeout по окну
    window = int(pos.get("window_bars") or 0)
    if window and bar_no >= window:
        pos = _close_all(pos, close, "timeout", "closed_timeout")
    return pos


def replay_signal(signal: dict, bars: Any, *, measured: bool | None = None,
                  execute_managed: bool | None = None, cfg: dict | None = None,
                  latency_s: int = 5) -> dict | None:
    """Детерминированный replay одного сигнала: next-open fill, stop-first."""
    if not isinstance(signal, dict):
        return None
    direction = str(signal.get("direction") or "").lower()
    if direction not in ("long", "short"):
        return None
    entry_raw = signal.get("entry")
    entry_ref = entry_raw.get("price") if isinstance(entry_raw, dict) else entry_raw
    inv_raw = signal.get("invalidation")
    stop = inv_raw.get("price") if isinstance(inv_raw, dict) else inv_raw
    targets = [t for t in (signal.get("targets") or [])
               if isinstance(t, dict) and finite(t.get("price"))]
    if not finite(entry_ref) or not finite(stop) or not targets:
        return None
    if direction == "long":
        targets.sort(key=lambda t: float(t["price"]))
    else:
        targets.sort(key=lambda t: -float(t["price"]))
    target = float(targets[0]["price"])
    if direction == "long" and not (float(stop) < target):
        return None
    if direction == "short" and not (target < float(stop)):
        return None
    tf = str(signal.get("tf") or "15m").lower()
    tfs = tf_seconds(tf)
    window = int(signal.get("window_bars") or 32)
    bar_time = signal.get("bar_time")
    if not finite(bar_time):
        known = parse_iso(signal.get("known_at_utc"))
        if known is None:
            return None
        bar_time = int(known.timestamp()) - tfs - latency_s
    from liquidity_desk.desk.grader import validate_bars
    clean = validate_bars(bars)
    future = [b for b in clean if b["time"] > int(bar_time)][:window]
    if not future:
        return None
    symbol = str(signal.get("symbol") or "").upper()
    fill = float(future[0]["open"])
    base_size = float(signal.get("size") or 1.0)
    measured_flag = costs_measured(symbol) if measured is None else bool(measured)
    pos = _new_position(symbol=symbol, side=direction, entry=fill, stop=float(stop),
                        target=target, base_size=base_size, window_bars=window,
                        measured=measured_flag)
    if direction == "long" and fill <= float(stop):
        pos = _close_all(pos, fill, "sl", "closed_sl")
    elif direction == "short" and fill >= float(stop):
        pos = _close_all(pos, fill, "sl", "closed_sl")
    for idx, bar in enumerate(future):
        if pos.get("closed"):
            break
        nxt = float(future[idx + 1]["open"]) if idx + 1 < len(future) else None
        pos = advance_position(pos, bar, next_open=nxt,
                               execute_managed=execute_managed, cfg=cfg)
    result = copy.deepcopy(pos)
    result.update({
        "signal_id": signal.get("id"), "symbol": symbol,
        "side": direction, "entry_fill": fill,
        "known_at_utc": iso_utc(int(bar_time) + tfs + latency_s),
        "managed_executed": bool(measured_flag if execute_managed is None
                                 else execute_managed),
        "note": (None if (measured_flag if execute_managed is None else execute_managed)
                 else "measured=false: BE/аддоны/трейл только расчёт, исполнение off"),
    })
    return result


def _aggregate_replays(results: list[dict]) -> dict:
    closed = [r for r in results if r.get("closed")]
    rs = [float(r["basket_r"]) for r in closed if finite(r.get("basket_r"))]
    legs = [len(r.get("legs") or []) for r in results]
    ramped = sum(1 for r in results if len(r.get("legs") or []) > 1)
    positive = sum(1 for r in results if r.get("positive_risk"))
    hits = sum(1 for r in closed if r.get("exit_reason") == "tp")
    ordered = sorted(closed, key=lambda r: str(r.get("signal_id") or ""))
    streak = best = 0
    for r in ordered:
        if r.get("exit_reason") == "tp":
            streak = 0
        else:
            streak += 1
            best = max(best, streak)
    rs_sorted = sorted(rs)

    def _pct(values, q):
        if not values:
            return None
        idx = min(len(values) - 1, max(0, int(round(q * (len(values) - 1)))))
        return round(values[idx], 4)

    return {
        "n": len(results),
        "closed": len(closed),
        "open": len(results) - len(closed),
        "ramp_rate": round(ramped / len(results), 4) if results else None,
        "add_fill_rate": round(ramped / len(results), 4) if results else None,
        "avg_legs": round(sum(legs) / len(legs), 2) if legs else None,
        "max_legs": max(legs) if legs else 0,
        "hit_rate": round(hits / len(closed), 4) if closed else None,
        "avg_r": round(sum(rs) / len(rs), 4) if rs else None,
        "median_r": _pct(rs_sorted, 0.5),
        "worst_r": round(min(rs), 4) if rs else None,
        "p5_r": _pct(rs_sorted, 0.05),
        "positive_risk_share": round(positive / len(results), 4) if results else None,
        "max_losing_streak": best,
    }


def replay_signals(signals: list[dict], bars_by_key: dict, *,
                   measured: bool | None = None,
                   execute_managed: bool | None = None,
                   cfg: dict | None = None) -> dict:
    results = []
    for sig in signals or []:
        sym = str(sig.get("symbol") or "").upper()
        tf = str(sig.get("tf") or "15m").lower()
        bars = None
        if isinstance(bars_by_key, dict):
            bars = bars_by_key.get((sym, tf)) or bars_by_key.get(sym) \
                or bars_by_key.get(f"{sym}:{tf}")
        res = replay_signal(sig, bars, measured=measured,
                            execute_managed=execute_managed, cfg=cfg)
        if res is not None:
            results.append(res)
    return {"metrics": _aggregate_replays(results), "results": results,
            "generated_at_utc": iso_utc(datetime.now(timezone.utc))}


# ── текущие цепочки: agent_events.jsonl + paper lot_acceleration ───────────

def _events_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get("LD_AGENT_EVENTS", "").strip()
    return Path(env) if env else HERE / "var" / "agent_events.jsonl"


def _paper_state_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get("LD_PAPER_STATE", "").strip()
    return Path(env) if env else HERE / "var" / "paper_state.json"


def _chain_limits() -> dict:
    try:
        from liquidity_desk.trading.chain import load_chain_config
        cfg = load_chain_config()
        return {
            "max_depth": int(cfg.get("chain_max_depth", 10)),
            "growth_cap": float(cfg.get("growth_cap", 1.25)),
            "margin_reserve": float(cfg.get("chain_margin_reserve", 0.25)),
        }
    except Exception:
        return {"max_depth": 10, "growth_cap": 1.25, "margin_reserve": 0.25}


def _chain_metrics(legs: list[dict], default_side: str) -> dict:
    if not legs:
        return {"locked_r": 0.0, "worst_case_r": 0.0, "positive_risk": False}
    first = legs[0]
    side = first.get("side") or default_side
    entry0, stop0 = first.get("entry"), first.get("initial_stop", first.get("stop"))
    size0 = first.get("size") or first.get("lot") or 0.0
    symbol = first.get("symbol") or "EURUSD"
    if not all(finite(v) for v in (entry0, stop0, size0)) or float(size0) <= 0:
        return {"locked_r": 0.0, "worst_case_r": 0.0, "positive_risk": False}
    r0 = abs(float(entry0) - float(stop0))
    if r0 <= 0:
        return {"locked_r": 0.0, "worst_case_r": 0.0, "positive_risk": False}
    lr = locked_r(legs, r0, float(size0), symbol, side)
    worst = gap_stress_r(legs, r0, float(size0), symbol, side, gap_price=float(stop0))
    if worst is None:
        worst = lr
    for leg in legs:
        leg["locked_r"] = round(
            _side_sign(leg.get("side") or side)
            * ((float(leg.get("stop") or 0) - float(leg.get("entry") or 0))
               * float(leg.get("size") or 0))
            / (r0 * float(size0)), 4) if finite(leg.get("stop")) else 0.0
    return {"locked_r": lr, "worst_case_r": round(float(worst), 4),
            "positive_risk": lr > 0}


def chains_from_events(path: str | Path | None = None) -> list[dict]:
    p = _events_path(path)
    if not p.is_file():
        return []
    grouped: dict[str, list[dict]] = {}
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            kind = str(ev.get("kind") or "")
            if not kind.startswith("chain_candidate"):
                continue
            cid = str(ev.get("chain_id") or "")
            if not cid:
                continue
            grouped.setdefault(cid, []).append(ev)
    except OSError:
        return []
    limits = _chain_limits()
    chains = []
    for cid, events in grouped.items():
        events.sort(key=lambda e: str(e.get("ts") or ""))
        expired = any(e.get("kind") == "chain_candidate_expired" for e in events)
        blocked = [e for e in events if e.get("kind") == "chain_candidate_blocked"]
        cands = [e for e in events if e.get("kind") == "chain_candidate"]
        by_leg: dict[int, dict] = {}
        for ev in cands or blocked:
            try:
                leg_no = int(ev.get("leg") or len(by_leg) + 1)
            except (TypeError, ValueError):
                leg_no = len(by_leg) + 1
            by_leg[leg_no] = ev
        legs = []
        for leg_no in sorted(by_leg):
            ev = by_leg[leg_no]
            legs.append({
                "leg": leg_no,
                "entry": ev.get("entry_ref"),
                "stop": ev.get("sl"),
                "initial_stop": ev.get("sl"),
                "size": ev.get("lot"),
                "side": ev.get("side"),
                "symbol": ev.get("symbol") or "EURUSD",
                "status": "open",
                "locked_r": 0.0,
                "costs_measured": bool(ev.get("costs_measured")),
            })
            if leg_no > 1 and finite(ev.get("be_stop_on_leg_k")):
                prev = next((x for x in legs if x["leg"] == leg_no - 1), None)
                if prev is not None:
                    prev["stop"] = ev.get("be_stop_on_leg_k")
        default_side = str((legs[0].get("side") if legs else "buy") or "buy")
        if not legs:
            state = "terminated"
            metrics = {"locked_r": 0.0, "worst_case_r": 0.0, "positive_risk": False}
            note = "кандидат заблокирован Brier-гейтом; ног нет"
        elif expired:
            state = "terminated"
            metrics = _chain_metrics(legs, default_side)
            note = "кандидат истёк (expires_ts passed); ноги не исполнялись"
        elif blocked and not cands:
            state = "terminated"
            metrics = _chain_metrics(legs, default_side)
            note = "кандидат заблокирован Brier-гейтом"
        else:
            metrics = _chain_metrics(legs, default_side)
            state = "positive_risk" if metrics["positive_risk"] else "candidate"
            note = ("Кандидат цепочки из agent_events; paper-исполнение не подключено "
                    f"(costs_measured={bool(events[-1].get('costs_measured'))})")
        chains.append({
            "id": cid,
            "symbol": next((e.get("symbol") for e in events if e.get("symbol")), None),
            "state": state,
            "positive_risk": bool(metrics["positive_risk"]),
            "locked_r": round(float(metrics["locked_r"]), 4),
            "worst_case_r": round(float(metrics["worst_case_r"]), 4),
            "legs": legs,
            "limits": limits,
            "note": note,
            "source": "agent_events",
            "updated_at_utc": iso_utc(events[-1].get("ts")) if events else None,
        })
    return chains


_LEG_STATUS = {
    "open": "open", "closed": "closed_tp", "tp": "closed_tp",
    "be": "closed_be", "sl": "closed_sl",
}


def chains_from_paper(path: str | Path | None = None) -> list[dict]:
    p = _paper_state_path(path)
    if not p.is_file():
        return []
    try:
        blob = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(blob, dict):
        return []
    accounts = blob.get("accounts") if isinstance(blob.get("accounts"), dict) else {}
    acct = accounts.get("lot_acceleration")
    if not isinstance(acct, dict):
        return []
    orders = acct.get("orders") if isinstance(acct.get("orders"), list) else []
    limits = _chain_limits()
    chains = []
    for order in orders:
        if not isinstance(order, dict):
            continue
        sym = str(order.get("symbol") or "").upper()
        side = _norm_side(order.get("side"))
        entry, stop = order.get("entry"), order.get("stop")
        lots = order.get("lots") or order.get("size")
        if not sym or not finite(entry) or not finite(stop) or not finite(lots):
            continue
        sig_obj = order.get("signal") if isinstance(order.get("signal"), dict) else {}
        init_stop = sig_obj.get("stop")
        if not finite(init_stop):
            init_stop = stop
        r0 = abs(float(entry) - float(init_stop))
        status_raw = str(order.get("status") or "open").lower()
        close_reason = str(order.get("close_reason") or "").lower()
        if status_raw == "closed":
            state = "closed"
            leg_status = _LEG_STATUS.get(close_reason, "closed_tp")
        elif status_raw in ("cancelled", "expired"):
            state = "terminated"
            leg_status = "closed_sl"
        else:
            state = "active"
            leg_status = "open"
        leg = {
            "leg": 1, "entry": float(entry), "stop": float(stop),
            "initial_stop": float(init_stop), "size": float(lots),
            "side": side, "symbol": sym, "status": leg_status, "locked_r": 0.0,
        }
        metrics = _chain_metrics([leg], side) if r0 > 0 else {
            "locked_r": 0.0, "worst_case_r": 0.0, "positive_risk": False}
        if status_raw == "closed" and finite(order.get("closed_r")):
            metrics["locked_r"] = round(float(order["closed_r"]), 4)
            metrics["positive_risk"] = metrics["locked_r"] > 0
        if state == "active" and metrics["positive_risk"]:
            state = "positive_risk"
        chains.append({
            "id": f"paper_lot_acceleration_{order.get('id') or order.get('signal_id')}",
            "symbol": sym,
            "state": state,
            "positive_risk": bool(metrics["positive_risk"]),
            "locked_r": round(float(metrics["locked_r"]), 4),
            "worst_case_r": round(float(metrics["worst_case_r"]), 4),
            "legs": [leg],
            "limits": limits,
            "note": ("Paper-ордер счёта lot_acceleration («Разгон»); "
                     f"costs_measured={bool(order.get('costs_measured'))}"),
            "source": "paper_lot_acceleration",
            "updated_at_utc": iso_utc(order.get("closed_at") or order.get("opened_at")),
        })
    return chains


def max_drawdown_r(rs: list[float]) -> float:
    equity = peak = dd = 0.0
    for r in rs:
        equity += float(r)
        peak = max(peak, equity)
        dd = max(dd, peak - equity)
    return round(dd, 4)


def ramp_stats_from_signals(signals: list[dict], bars_by_key: dict | None = None, *,
                            allow_network: bool = False,
                            execute_managed: bool = True,
                            cfg: dict | None = None, now: Any = None) -> dict:
    """Replay pyramid-v1 по историческим (source=backtest) сигналам журнала.

    BE/аддоны в paper fail-closed при measured=false; это расчётный replay:
    execute_managed=True считает сценарий с менеджментом позиции и помечен
    mode='research_replay', measured=false.
    """
    from liquidity_desk.desk import accuracy as accuracy_mod
    base = []
    for sig in signals or []:
        if not isinstance(sig, dict):
            continue
        if str(sig.get("source") or "") != "backtest" or sig.get("rule_id") == "pyramid_v1":
            continue
        entry = sig.get("entry")
        inv = sig.get("invalidation")
        entry_p = entry.get("price") if isinstance(entry, dict) else entry
        stop_p = inv.get("price") if isinstance(inv, dict) else inv
        if not finite(entry_p) or not finite(stop_p) or not sig.get("targets"):
            continue
        if not finite(sig.get("bar_time")):
            continue
        base.append(sig)
    base.sort(key=lambda s: (str(s.get("known_at_utc") or ""), str(s.get("id") or "")))
    bars_by_key = bars_by_key or {}
    import bisect
    resolved: dict[tuple[str, str], tuple[list, list]] = {}

    def _bars_for(sym: str, tf: str):
        key = (sym, tf)
        if key in resolved:
            return resolved[key]
        bars = (bars_by_key.get(key) or bars_by_key.get(sym)
                or bars_by_key.get(f"{sym}:{tf}"))
        if bars is None:
            try:
                from liquidity_desk.desk import context as ctx
                bars = ctx.get_bars_for_grading(sym, tf, allow_network=allow_network, now=now)
            except Exception:
                bars = None
        bars = bars or []
        times = [int(b["time"]) for b in bars
                 if isinstance(b, dict) and finite(b.get("time"))]
        resolved[key] = (bars, times)
        return resolved[key]

    results = []
    for sig in base:
        sym = str(sig.get("symbol") or "").upper()
        tf = str(sig.get("tf") or "15m").lower()
        bars, times = _bars_for(sym, tf)
        if not bars:
            continue
        bt = int(sig["bar_time"])
        start = bisect.bisect_right(times, bt)
        window = int(sig.get("window_bars") or 32)
        sliced = bars[max(0, start - 1):start + window + 2]
        res = replay_signal(sig, sliced, measured=False,
                            execute_managed=execute_managed, cfg=cfg)
        if res is not None:
            results.append((sig, res))
    metrics = _aggregate_replays([r for _, r in results])
    closed = [(s, r) for s, r in results if r.get("closed")]
    rs = [float(r["basket_r"]) for _, r in closed if finite(r.get("basket_r"))]
    n = len(closed)
    split_idx = max(1, int(n * 0.7)) if n >= 2 else n
    oos = closed[split_idx:]
    oos_n = len(oos)
    oos_hits = sum(1 for _, r in oos if r.get("exit_reason") == "tp")
    oos_hit_rate = round(oos_hits / oos_n, 4) if oos_n else None
    oos_rs = [float(r["basket_r"]) for _, r in oos if finite(r.get("basket_r"))]
    oos_avg_r = round(sum(oos_rs) / len(oos_rs), 4) if oos_rs else None
    hit_rate = metrics.get("hit_rate")
    avg_r = metrics.get("avg_r")
    ci_low = accuracy_mod.bootstrap_ci(rs)[0] if rs else None
    verdict = accuracy_mod.verdict_for(n, oos_n, avg_r, hit_rate, oos_hit_rate,
                                       oos_avg_r=oos_avg_r,
                                       avg_r_ci_low=ci_low)
    caveats = []
    if n < 30:
        caveats.append(f"выборка n={n} < 30 — недостаточно для решения")
    elif oos_n < 10:
        caveats.append(f"OOS n={oos_n} < 10 — предварительно")
    caveats.append(f"выборка {n}, OOS {oos_n}")
    caveats.append("издержки: assumption (measured=false); BE/аддоны в paper fail-closed, это расчётный replay")
    return {
        **metrics,
        "closed": n,
        "max_dd_r": max_drawdown_r(rs),
        "worst_tail_r": metrics.get("p5_r"),
        "oos_n": oos_n,
        "oos_hit_rate": oos_hit_rate,
        "oos_avg_r": oos_avg_r,
        "verdict": verdict,
        "caveat": "; ".join(caveats),
        "mode": "research_replay",
        "measured": False,
        "executed_managed": bool(execute_managed),
        "note": ("BE/аддоны в paper fail-closed при measured=false; "
                 "это расчётный replay pyramid-v1 по историческим сигналам"),
    }


_RAMP_MEM: dict[tuple[str, str], tuple[list, float, dict]] = {}
_RAMP_REFRESHING: set[tuple[str, str]] = set()
_RAMP_LOCK = threading.Lock()
RAMP_TTL_SEC = 300.0
RAMP_BACKGROUND_MIN_BYTES = 1_000_000


def _ramp_cache_path():
    from liquidity_desk.desk import context as ctx
    return ctx.cache_dir() / "ramp_stats.json"


def _ramp_disk_write(cache_path: Path, key: list, now_ts: float, stats: dict) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
        tmp.write_text(json.dumps({
            "key": key, "generated_at": now_ts, "stats": stats,
        }, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, cache_path)
    except OSError:
        pass


def _ramp_disk_read(cache_path: Path) -> tuple[list | None, float, dict | None]:
    if not cache_path.is_file():
        return None, 0.0, None
    try:
        blob = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, 0.0, None
    if not isinstance(blob, dict):
        return None, 0.0, None
    stats = blob.get("stats")
    if not isinstance(stats, dict):
        return None, 0.0, None
    return blob.get("key"), float(blob.get("generated_at") or 0.0), stats


def _ramp_warming_stats() -> dict:
    return {
        "n": 0, "closed": 0, "hit_rate": None, "oos_n": 0,
        "oos_hit_rate": None, "avg_r": None, "oos_avg_r": None,
        "max_dd_r": 0.0, "worst_tail_r": None, "ramp_rate": None,
        "positive_risk_share": None, "verdict": "insufficient",
        "caveat": "replay разгона считается в фоне — повторите запрос",
        "mode": "research_replay", "measured": False,
        "warming": True,
    }


def _ramp_start_refresh(jpath: Path, cache_path: Path, key: list,
                        allow_network: bool) -> None:
    from liquidity_desk.desk import journal as journal_mod
    mem_key = (str(cache_path), str(jpath))
    with _RAMP_LOCK:
        if mem_key in _RAMP_REFRESHING:
            return
        _RAMP_REFRESHING.add(mem_key)

    def worker():
        try:
            stats = ramp_stats_from_signals(
                journal_mod.load_signals(jpath),
                allow_network=allow_network, now=None)
            now_ts = time.time()
            with _RAMP_LOCK:
                _RAMP_MEM[mem_key] = (key, now_ts, stats)
            _ramp_disk_write(cache_path, key, now_ts, stats)
        except Exception:
            pass
        finally:
            with _RAMP_LOCK:
                _RAMP_REFRESHING.discard(mem_key)

    threading.Thread(target=worker, daemon=True, name="desk-ramp-stats").start()


def warm_ramp_stats(*, journal_path: str | Path | None = None,
                    allow_network: bool = False, ttl: float = RAMP_TTL_SEC) -> bool:
    """Запустить фоновый прогрев ramp replay при старте/по TTL."""
    from liquidity_desk.desk import journal as journal_mod
    jpath = journal_mod.journal_path(journal_path)
    key = journal_mod.journal_version(jpath)
    cache_path = _ramp_cache_path()
    mem_key = (str(cache_path), str(jpath))
    now_ts = time.time()
    with _RAMP_LOCK:
        mem = _RAMP_MEM.get(mem_key)
    if mem is not None and now_ts - mem[1] <= ttl:
        if mem[0] != key:
            _ramp_start_refresh(jpath, cache_path, key, allow_network)
            return True
        return False
    _dkey, dgen, _dst = _ramp_disk_read(cache_path)
    if _dst is not None and now_ts - dgen <= ttl:
        with _RAMP_LOCK:
            _RAMP_MEM[mem_key] = (_dkey or key, dgen, _dst)
        if _dkey != key:
            _ramp_start_refresh(jpath, cache_path, key, allow_network)
            return True
        return False
    if _dst is not None:
        with _RAMP_LOCK:
            _RAMP_MEM[mem_key] = (_dkey or key, dgen, _dst)
    _ramp_start_refresh(jpath, cache_path, key, allow_network)
    return True


def ramp_stats_cached(*, journal_path: str | Path | None = None,
                      allow_network: bool = False, now: Any = None,
                      ttl: float = RAMP_TTL_SEC,
                      allow_stale: bool = True,
                      background: bool = True) -> dict:
    """ramp_stats_from_signals с общим кэшем (память + var/desk_cache/ramp_stats.json).

    Большой журнал: кэш отдаётся сразу (stale-while-revalidate), replay
    пересчитывается в фоне по TTL/при старте; маленький журнал (тесты) —
    синхронно, чтобы ответ был актуален сразу.
    """
    from liquidity_desk.desk import journal as journal_mod
    jpath = journal_mod.journal_path(journal_path)
    key = journal_mod.journal_version(jpath)
    try:
        size = int(jpath.stat().st_size)
    except OSError:
        size = 0
    large = size > RAMP_BACKGROUND_MIN_BYTES
    now_ts = utc_now(now).timestamp()
    cache_path = _ramp_cache_path()
    mem_key = (str(cache_path), str(jpath))
    with _RAMP_LOCK:
        mem = _RAMP_MEM.get(mem_key)
    if mem is not None:
        age = now_ts - mem[1]
        if age <= ttl and (mem[0] == key or large or not allow_stale):
            if background and large and mem[0] != key:
                _ramp_start_refresh(jpath, cache_path, key, allow_network)
            return mem[2]
    dkey, dgen, dstats = _ramp_disk_read(cache_path)
    if dstats is not None:
        age = now_ts - dgen
        if dkey == key and age <= ttl:
            with _RAMP_LOCK:
                _RAMP_MEM[mem_key] = (dkey or key, dgen, dstats)
            return dstats
        if allow_stale and (large or dkey != key or age > ttl):
            with _RAMP_LOCK:
                _RAMP_MEM[mem_key] = (dkey or key, dgen, dstats)
            if background and (age > ttl or large):
                _ramp_start_refresh(jpath, cache_path, key, allow_network)
            return dstats
    if background and large and allow_stale:
        _ramp_start_refresh(jpath, cache_path, key, allow_network)
        return _ramp_warming_stats()
    stats = ramp_stats_from_signals(journal_mod.load_signals(jpath),
                                    allow_network=allow_network, now=now)
    ts = time.time()
    with _RAMP_LOCK:
        _RAMP_MEM[mem_key] = (key, ts, stats)
    _ramp_disk_write(cache_path, key, ts, stats)
    return stats


def build_ramp_payload(*, events_path: str | Path | None = None,
                       paper_state_path: str | Path | None = None,
                       now: Any = None, signals: list[dict] | None = None,
                       bars_by_key: dict | None = None,
                       allow_network: bool = False,
                       include_stats: bool = True) -> dict:
    chains = chains_from_events(events_path) + chains_from_paper(paper_state_path)
    active = [c for c in chains if c["state"] in ("active", "positive_risk")]
    summary = {
        "chains_active": len(active),
        "positive_risk_chains": sum(1 for c in chains if c.get("positive_risk")),
        "locked_r_total": round(sum(float(c.get("locked_r") or 0.0) for c in active), 4),
        "worst_case_r": round(sum(float(c.get("worst_case_r") or 0.0) for c in active), 4),
        "chains_total": len(chains),
    }
    stats = None
    if include_stats:
        try:
            if signals is None and bars_by_key is None:
                stats = ramp_stats_cached(allow_network=allow_network, now=now)
            else:
                if signals is None:
                    try:
                        from liquidity_desk.desk import journal as journal_mod
                        signals = journal_mod.load_signals()
                    except Exception:
                        signals = []
                stats = ramp_stats_from_signals(signals, bars_by_key,
                                                allow_network=allow_network, now=now)
        except Exception as exc:
            stats = {"n": 0, "closed": 0, "verdict": "insufficient",
                     "caveat": f"replay недоступен: {type(exc).__name__}: {exc}"}
    note = None
    if not chains:
        note = ("Активных цепочек разгона нет: в var/agent_events.jsonl нет chain_candidate*, "
                "а счёт lot_acceleration пуст. BE/аддоны при measured=false — только расчёт.")
    payload = {
        "server_time_utc": iso_utc(now or datetime.now(timezone.utc)),
        "summary": summary,
        "chains": chains,
        "rules": dict(RAMP_RULES),
        "note": note,
    }
    if stats is not None:
        payload["stats"] = stats
    return payload
