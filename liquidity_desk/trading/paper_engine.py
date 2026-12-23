"""paper_engine.py — детерминированный терминал виртуальной торговли.

Счёт виртуальный, брокера нет. Ордер открывается ТОЛЬКО по явному решению
владельца (POST /api/paper/orders); ИИ-агенты не имеют права открывать ордера
и могут только приложить гипотезу к заявке как аннотацию.

Авторитетность:
  - Risk Engine (`core.risk_guard.pre_trade_check`, `core.sizing.size_trade`,
    `core.trading_gates.is_enabled`) — единственный источник вето и размера;
  - геометрия стопа/цели — из явной заявки, никогда не выдумывается;
  - цена исполнения и проверка SL/TP — только по ЗАКРЫТЫМ H1-барам провайдера
    (`/api/chart?interval=1h`), без тиков и без симуляции внутри бара;
  - издержки — `core.costs.cost_r` с честным `measured=false` и без подмены
    gross-результата net-результатом.

Состояние изолировано в `var/paper_state.json` (не трогает архивный
`var/journal.json` и UI-журнал `var/ui_journal.json`).
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
STATE = Path(os.environ.get("LD_PAPER_STATE", str(HERE / "var" / "paper_state.json")))
EQUITY_DEFAULT = 100_000.0
RISK_PCT_DEFAULT = 0.5
MAX_EVENTS = 500
LOCK = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _empty() -> dict:
    return {
        "version": 1,
        "equity": EQUITY_DEFAULT,
        "cash": EQUITY_DEFAULT,
        "realized_pnl": 0.0,
        "realized_r": 0.0,
        "orders": [],
        "events": [],
        "created_at": _now(),
        "updated_at": None,
    }


def load_state() -> dict:
    if not STATE.is_file():
        return _empty()
    try:
        raw = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty()
    if not isinstance(raw, dict):
        return _empty()
    base = _empty()
    base.update({k: v for k, v in raw.items() if k in base})
    for key in ("orders", "events"):
        if not isinstance(base[key], list):
            base[key] = []
    for key in ("equity", "cash", "realized_pnl", "realized_r"):
        if not _num(base[key]):
            base[key] = base["equity"] if key in ("equity", "cash") else 0.0
    return base


def save_state(state: dict) -> dict:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = _now()
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATE)
    return state


def _event(state: dict, kind: str, **kw) -> None:
    state["events"].append({"ts": _now(), "kind": kind, **kw})
    state["events"] = state["events"][-MAX_EVENTS:]


def _flat_prices(prices: dict | None) -> dict:
    """Привести котировки к плоскому виду {SYM: float}; без выдуманных курсов."""
    out = {}
    for sym, val in (prices or {}).items():
        if isinstance(val, dict):
            val = val.get("price")
        if _num(val) and val > 0:
            out[str(sym).upper()] = float(val)
    return out


def quote_to_usd(sym: str, prices: dict) -> float:
    """Курс котировки в USD для пересчёта PnL. Без выдуманных курсов."""
    from liquidity_desk.core.symbols import SYMBOL_SPECS
    prices = _flat_prices(prices)
    quote = SYMBOL_SPECS.get(sym, {}).get("quote", "USD")
    if quote == "USD":
        return 1.0
    if quote == "JPY":
        p = prices.get("USDJPY")
        return 1.0 / p if _num(p) and p > 0 else 0.0
    if quote == "CHF":
        p = prices.get("USDCHF")
        return 1.0 / p if _num(p) and p > 0 else 0.0
    if quote == "EUR":
        p = prices.get("EURUSD")
        return p if _num(p) and p > 0 else 0.0
    return 0.0


def _pnl_usd(sym: str, side: str, entry: float, exit: float, lots: float,
             prices: dict) -> float | None:
    from liquidity_desk.core.symbols import SYMBOL_SPECS
    spec = SYMBOL_SPECS.get(sym)
    rate = quote_to_usd(sym, prices)
    if not spec or rate <= 0 or not _num(exit):
        return None
    direction = 1.0 if side == "buy" else -1.0
    return (exit - entry) * direction * spec["contract"] * rate * lots


def _week_r(state: dict) -> float | None:
    """Накопленный R по закрытым сделкам за последние 7 суток."""
    cutoff = datetime.now(timezone.utc).timestamp() - 7 * 86400
    total = 0.0
    found = False
    for o in state["orders"]:
        if o.get("status") != "closed" or not _num(o.get("closed_r")):
            continue
        try:
            ts = datetime.fromisoformat(o["closed_at"]).timestamp()
        except (TypeError, ValueError):
            continue
        if ts >= cutoff:
            total += float(o["closed_r"])
            found = True
    return total if found else None


def validate_order(state: dict, req: dict, prices: dict | None = None) -> dict:
    """Проверка заявки. Никаких сделок не создаёт; возвращает veto или план."""
    import liquidity_desk.core.risk_guard as risk_guard
    import liquidity_desk.core.costs as costs
    import liquidity_desk.core.trading_gates as trading_gates
    from liquidity_desk.core.symbols import SYMBOLS

    prices = _flat_prices(prices)
    sym = str(req.get("symbol") or "").upper()
    side = str(req.get("side") or "").lower()
    entry, stop, tp = req.get("entry"), req.get("stop"), req.get("tp")

    def veto(reason: str, **extra) -> dict:
        return {"veto": True, "reason": reason, "symbol": sym, "side": side, **extra}

    if sym not in SYMBOLS:
        return veto("неизвестный символ")
    if side not in ("buy", "sell"):
        return veto("side должен быть buy или sell")
    for name, val in (("entry", entry), ("stop", stop), ("tp", tp)):
        if not _num(val) or val <= 0:
            return veto(f"{name} обязан быть положительным числом")
    entry, stop, tp = float(entry), float(stop), float(tp)
    risk = abs(entry - stop)
    reward = abs(tp - entry)
    if risk <= 0 or reward <= 0:
        return veto("нулевой риск или цель")
    if side == "buy" and not (stop < entry < tp):
        return veto("buy требует stop < entry < tp")
    if side == "sell" and not (tp < entry < stop):
        return veto("sell требует tp < entry < stop")
    rr = round(reward / risk, 3)
    gates = trading_gates.status()
    g = gates.get(sym)
    if g and not g["enabled"]:
        return veto(g.get("reason") or "holdout не пройден")

    open_orders = [o for o in state["orders"] if o.get("status") == "open"]
    if any(o.get("symbol") == sym for o in open_orders):
        return veto("уже есть открытая вирт-позиция по символу")

    # Risk Engine — авторитетный источник вето и размера.
    guard = risk_guard.pre_trade_check(
        sym, side, rr,
        week_r=_week_r(state),
        open_positions=open_orders,
        entry=entry, stop=stop,
        equity=float(state["cash"]),
        risk_pct=float(req.get("risk_pct") or RISK_PCT_DEFAULT),
        check_holdout=False,  # gate уже проверен выше через trading_gates
    )
    if guard.get("veto"):
        return veto(guard["reason"], guard=guard)
    lots = guard.get("lots")
    if not _num(lots) or lots < 0.01:
        return veto("размер не проходит через минимальный лот", guard=guard)

    cost = costs.cost_r(sym, entry, stop)
    pnl = _pnl_usd(sym, side, entry, stop, lots, prices)
    cost_money = None if pnl is None else abs(pnl) * float(cost["cost_r"])

    return {
        "veto": False, "reason": "",
        "symbol": sym, "side": side,
        "entry": entry, "stop": stop, "tp": tp, "rr": rr, "lots": lots,
        "risk_pct": guard["risk_pct"], "risk_money": guard.get("risk_money"),
        "cost_r": cost["cost_r"], "cost_money": cost_money,
        "costs_measured": cost["measured"], "costs_source": cost["source"],
        "hypothesis": str(req.get("hypothesis") or "")[:600],
        "hypothesis_source": str(req.get("hypothesis_source") or "owner"),
        "plan_source": str(req.get("plan_source") or "manual"),
        "guard": guard,
    }


def place_order(req: dict, prices: dict | None = None) -> dict:
    """Открыть вирт-ордер. Только явная заявка + авторитет Risk Engine."""
    with LOCK:
        state = load_state()
        plan = validate_order(state, req, prices)
        if plan["veto"]:
            _event(state, "order_vetoed", symbol=plan["symbol"], side=plan["side"],
                   reason=plan["reason"])
            save_state(state)
            return {"ok": False, "veto": True, "reason": plan["reason"], "guard": plan.get("guard")}
        order = {
            "id": str(uuid.uuid4()),
            "opened_at": _now(),
            "status": "open",
            "symbol": plan["symbol"], "side": plan["side"],
            "entry": plan["entry"], "stop": plan["stop"], "tp": plan["tp"],
            "lots": plan["lots"], "rr": plan["rr"],
            "risk_pct": plan["risk_pct"], "risk_money": plan["risk_money"],
            "cost_r": plan["cost_r"], "cost_money": plan["cost_money"],
            "costs_measured": plan["costs_measured"], "costs_source": plan["costs_source"],
            "hypothesis": plan["hypothesis"], "hypothesis_source": plan["hypothesis_source"],
            "plan_source": plan["plan_source"],
            "marked_bars": [],
            "closed_at": None, "exit": None, "close_reason": None,
            "gross_r": None, "closed_r": None, "pnl_usd": None,
        }
        state["orders"].append(order)
        _event(state, "order_opened", id=order["id"], symbol=order["symbol"],
               side=order["side"], entry=order["entry"], stop=order["stop"],
               tp=order["tp"], lots=order["lots"])
        save_state(state)
        return {"ok": True, "order": order}


def close_order(order_id: str, prices: dict | None = None) -> dict:
    """Ручное закрытие по последней известной цене закрытого H1-бара."""
    with LOCK:
        state = load_state()
        order = next((o for o in state["orders"] if o.get("id") == order_id), None)
        if not order:
            return {"ok": False, "reason": "ордер не найден"}
        if order.get("status") != "open":
            return {"ok": False, "reason": "ордер уже закрыт"}
        prices = _flat_prices(prices)
        price = prices.get(order["symbol"])
        if not _num(price) or price <= 0:
            return {"ok": False, "reason": "нет цены закрытого H1-бара для закрытия"}
        return {"ok": True, "order": _settle(state, order, float(price), "manual", prices)}


def _settle(state: dict, order: dict, exit: float, reason: str, prices: dict) -> dict:
    import liquidity_desk.core.costs as costs
    sym, side = order["symbol"], order["side"]
    entry, stop, tp = order["entry"], order["stop"], order["tp"]
    risk = abs(entry - stop)
    direction = 1.0 if side == "buy" else -1.0
    gross_r = (exit - entry) * direction / risk
    gross_usd = _pnl_usd(sym, side, entry, exit, order["lots"], prices)
    c = costs.cost_r(sym, entry, stop)
    pnl = None if gross_usd is None else gross_usd - abs(gross_usd) * float(c["cost_r"])
    order.update({
        "status": "closed", "closed_at": _now(), "exit": round(exit, 8),
        "close_reason": reason, "gross_r": round(gross_r, 4),
        "closed_r": round(gross_r - float(c["cost_r"]), 4),
        "pnl_usd": None if pnl is None else round(pnl, 2),
        "costs_measured": c["measured"], "costs_source": c["source"],
    })
    if pnl is not None:
        state["cash"] = round(float(state["cash"]) + pnl, 2)
        state["realized_pnl"] = round(float(state["realized_pnl"]) + pnl, 2)
    state["realized_r"] = round(float(state["realized_r"]) + order["closed_r"], 4)
    _event(state, "order_closed", id=order["id"], symbol=sym, side=side,
           exit=order["exit"], reason=reason, gross_r=order["gross_r"],
           closed_r=order["closed_r"], pnl_usd=order["pnl_usd"])
    save_state(state)
    return order


def mark_to_bars(candles_by_symbol: dict, prices: dict | None = None) -> dict:
    """Проверить открытые ордера по ЗАКРЫТЫМ H1-барам.

    Консервативный порядок внутри бара: если затронуты и SL, и TP —
    считаем стоп (пессимистично, без внутрибаровой реконструкции).
    """
    with LOCK:
        state = load_state()
        prices = _flat_prices(prices)
        touched = 0
        for order in state["orders"]:
            if order.get("status") != "open":
                continue
            candles = candles_by_symbol.get(order["symbol"]) or []
            seen = set(order.get("marked_bars") or [])
            for bar in candles:
                t = bar.get("time")
                if not t or t in seen:
                    continue
                hi, lo = bar.get("high"), bar.get("low")
                if not (_num(hi) and _num(lo)):
                    continue
                seen.add(t)
                if order["side"] == "buy":
                    hit_sl = lo <= order["stop"]
                    hit_tp = hi >= order["tp"]
                else:
                    hit_sl = hi >= order["stop"]
                    hit_tp = lo <= order["tp"]
                if hit_sl:
                    _settle(state, order, float(order["stop"]), "sl", prices)
                    touched += 1
                    break
                if hit_tp:
                    _settle(state, order, float(order["tp"]), "tp", prices)
                    touched += 1
                    break
            order["marked_bars"] = sorted(seen)[-200:]
        state["equity"] = round(float(state["cash"]) + sum(
            _pnl_usd(o["symbol"], o["side"], o["entry"], prices.get(o["symbol"]),
                     o["lots"], prices) or 0.0
            for o in state["orders"] if o.get("status") == "open"
            and _num(prices.get(o["symbol"]))
        ), 2)
        save_state(state)
        return {"ok": True, "touched": touched, "equity": state["equity"],
                "open": sum(1 for o in state["orders"] if o["status"] == "open")}


def snapshot() -> dict:
    with LOCK:
        state = load_state()
        orders = state["orders"]
        closed = [o for o in orders if o.get("status") == "closed"]
        wins = sum(1 for o in closed if (o.get("closed_r") or 0) > 0)
        return {
            "status": "ok",
            "equity": state["equity"], "cash": state["cash"],
            "initial_equity": EQUITY_DEFAULT,
            "realized_pnl": state["realized_pnl"], "realized_r": state["realized_r"],
            "stats": {
                "closed": len(closed), "open": len(orders) - len(closed),
                "winrate": round(100.0 * wins / len(closed), 1) if closed else None,
                "avg_r": round(sum(o.get("closed_r") or 0 for o in closed) / len(closed), 3) if closed else None,
                "costs_measured": any(o.get("costs_measured") for o in closed) if closed else False,
            },
            "orders": list(reversed(orders)),
            "events": list(reversed(state["events"][-60:])),
            "note": ("Виртуальный счёт, брокера нет. Исполнение и SL/TP — только по закрытым "
                     "H1-барам; издержки оценочные (measured=false), доходность не заявляется. "
                     "ИИ не открывает ордера: заявку утверждает детерминированный Risk Engine."),
        }
