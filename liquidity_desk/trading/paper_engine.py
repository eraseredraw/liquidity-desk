"""paper_engine.py — детерминированный терминал виртуальной торговли.

Счёт виртуальный, брокера нет. Ручной ордер открывается ТОЛЬКО по явному решению
владельца (POST /api/paper/orders); ИИ-агенты не имеют права открывать ордера
и могут только приложить гипотезу к заявке как аннотацию.

Автоматический paper-only lifecycle (`process_signal`) выключен по умолчанию
(`LD_PAPER_AUTO=1` — явное включение). Он не имеет доступа к брокеру/реальным
деньгам, принимает только сигналы с подтверждённым качеством закрытой H1-свечи
и проходит тот же Risk Engine.

Авторитетность:
  - Risk Engine (`core.risk_guard.pre_trade_check`, `core.sizing.size_trade`,
    `core.trading_gates.is_enabled`) — единственный источник вето и размера;
  - геометрия стопа/цели — из явной заявки, никогда не выдумывается;
  - цена исполнения и проверка SL/TP — только по ЗАКРЫТЫМ H1-барам провайдера
    (`/api/chart?interval=1h`), без тиков; market исполняется по entry при
    размещении, limit/stop — оценочная fill-симуляция (S2) с penetration
    buffer и slippage (assumption, не измерение), без знания пути внутри бара;
  - издержки — `core.costs.cost_r` с честным `measured=false` и без подмены
    gross-результата net-результатом.

Счета `single_entry` (ручной/базовый, совместим с прежним форматом файла),
`lot_acceleration`, `d1_breakout` (авто-ордера D1-сканера) и `intraday`
(H4/H1/M15 MTF-сканер) независимы: свои
cash/equity, ордера, события, сигналы и статистика. Состояние изолировано в
`var/paper_state.json` (не трогает архивный `var/journal.json` и UI-журнал
`var/ui_journal.json`).
"""

from __future__ import annotations

import copy
import json
import math
import os
import statistics
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
STATE = Path(os.environ.get("LD_PAPER_STATE", str(HERE / "var" / "paper_state.json")))
EQUITY_DEFAULT = 100_000.0
RISK_PCT_DEFAULT = 0.5
MAX_EVENTS = 500
LOCK = threading.RLock()

STATE_VERSION = 2
DEFAULT_ACCOUNT = "single_entry"
ACCOUNTS = ("single_entry", "lot_acceleration", "d1_breakout", "intraday")
STRATEGY_BY_ACCOUNT = {
    "single_entry": "single_entry",
    "lot_acceleration": "lot_acceleration",
    "d1_breakout": "d1_breakout",
    "intraday": "intraday",
}
STRATEGY_VERSIONS = {
    "single_entry": "single-entry-v1",
    "lot_acceleration": "lot-acceleration-v1",
    "d1_breakout": "d1-breakout-v1",
    "intraday": "intraday-mtf-v1",
}
MAX_HOLD_BARS = {"d1_breakout": 20, "intraday": 32}
MAX_HOLD_TIMEFRAMES = {"d1_breakout": "1d", "intraday": "15m"}
PAPER_AUTO_ENV = "LD_PAPER_AUTO"
SIGNAL_TTL_S = 3600
TERMINAL_SIGNAL_STATUSES = ("opened", "expired", "missed", "rejected")
# Order model (autonomous execution S1). Market keeps legacy semantics:
# opened immediately at entry and status "open". Limit/stop orders are
# created "pending" and only become "open" when the fill gate (S2)
# accepts a closed bar; they expire/cancel without ever touching equity.
ORDER_TYPES = ("market", "limit", "stop")
PENDING_STATUS = "pending"
ACTIVE_ORDER_STATUSES = ("open", PENDING_STATUS)  # statuses that occupy risk
ORDER_TERMINAL_STATUSES = ("closed", "cancelled", "expired")

# Fill simulation (S2) is an explicit closed-H1-bar assumption, never a
# measured execution fact. The configured spread fraction (assumption itself
# until F1) sets both the penetration buffer and stop-order slippage:
#   - a trigger must be penetrated by at least buffer, a bare touch is not a
#     guaranteed fill;
#   - limit fills never slip beyond the limit price; a gap through the limit
#     gets the bar open (price improvement);
#   - stop fills use the bar open on a gap (worse) plus adverse slippage,
#     clamped to the observed bar range; intrabar path is unknowable on OHLC.
FILL_PENETRATION_BUFFER_SPREAD_MULT = 1.0
FILL_STOP_SLIPPAGE_SPREAD_MULT = 1.0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _empty_account() -> dict:
    return {
        "equity": EQUITY_DEFAULT,
        "cash": EQUITY_DEFAULT,
        "realized_pnl": 0.0,
        "realized_r": 0.0,
        "orders": [],
        "events": [],
        "signals": [],
        "created_at": _now(),
        "updated_at": None,
    }


def _empty() -> dict:
    state = _empty_account()
    state["version"] = STATE_VERSION
    state["accounts"] = {
        name: _empty_account() for name in ACCOUNTS if name != DEFAULT_ACCOUNT
    }
    return state


def _account_name(account: str | None = None) -> str:
    name = str(account or DEFAULT_ACCOUNT).strip().lower()
    if name not in ACCOUNTS:
        raise ValueError(f"unknown paper account: {account}")
    return name


def _normalize_account(raw: dict | None) -> dict:
    """Normalize an account dict in place, keeping unknown/legacy fields."""
    if not isinstance(raw, dict):
        return _empty_account()
    defaults = _empty_account()
    for key, default in defaults.items():
        raw.setdefault(key, default)
    for key in ("orders", "events", "signals"):
        if not isinstance(raw.get(key), list):
            raw[key] = []
    for key in ("equity", "cash", "realized_pnl", "realized_r"):
        if not _num(raw.get(key)):
            raw[key] = EQUITY_DEFAULT if key in ("equity", "cash") else 0.0
    return raw


def _account(state: dict, account: str | None = None) -> dict:
    """Return the mutable account view inside the state envelope."""
    name = _account_name(account)
    if name == DEFAULT_ACCOUNT:
        return _normalize_account(state)
    accounts = state.get("accounts")
    if not isinstance(accounts, dict):
        accounts = {}
        state["accounts"] = accounts
    acct = accounts.get(name)
    if not isinstance(acct, dict):
        acct = _empty_account()
    accounts[name] = _normalize_account(acct)
    return accounts[name]


def load_state() -> dict:
    if not STATE.is_file():
        return _empty()
    try:
        raw = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty()
    if not isinstance(raw, dict):
        return _empty()
    # v1 (legacy) хранил один счёт прямо в корне файла. Миграция только в
    # памяти: файл не перезаписывается до реальной операции сохранения, поэтому
    # существующая открытая позиция и исходный файл сохраняются как есть.
    state = _normalize_account(raw)
    state["version"] = STATE_VERSION
    accounts = raw.get("accounts") if isinstance(raw.get("accounts"), dict) else {}
    state["accounts"] = {
        name: _normalize_account(
            accounts.get(name) if isinstance(accounts.get(name), dict) else None
        )
        for name in ACCOUNTS if name != DEFAULT_ACCOUNT
    }
    return state


def save_state(state: dict) -> dict:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    _account(state, DEFAULT_ACCOUNT)
    state["version"] = STATE_VERSION
    accounts = state.get("accounts")
    if not isinstance(accounts, dict):
        accounts = {}
        state["accounts"] = accounts
    for name in ACCOUNTS:
        if name != DEFAULT_ACCOUNT:
            accounts[name] = _normalize_account(accounts.get(name))
    state["updated_at"] = _now()
    _account(state, DEFAULT_ACCOUNT)["updated_at"] = state["updated_at"]
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATE)
    return state


def _event(acct: dict, kind: str, **kw) -> None:
    acct["events"].append({"ts": _now(), "kind": kind, **kw})
    acct["events"] = acct["events"][-MAX_EVENTS:]


def _flat_prices(prices: dict | None) -> dict:
    """Привести котировки к плоскому виду {SYM: float}; без выдуманных курсов."""
    out = {}
    for sym, val in (prices or {}).items():
        if isinstance(val, dict):
            val = val.get("price")
        if _num(val) and val > 0:
            out[str(sym).upper()] = float(val)
    return out


def _epoch(value) -> float | None:
    """Normalize provider/test timestamps to Unix seconds; reject unknown forms."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, str):
        try:
            parsed = float(value)
            return parsed if math.isfinite(parsed) else None
        except ValueError:
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError, OverflowError):
                return None
    return None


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


def _week_r(acct: dict) -> float | None:
    """Накопленный R по закрытым сделкам за последние 7 суток."""
    cutoff = datetime.now(timezone.utc).timestamp() - 7 * 86400
    total = 0.0
    found = False
    for o in acct["orders"]:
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


def _freeze_snapshot(raw) -> dict | None:
    """Return a JSON-serializable independent copy of a snapshot dict."""
    if not isinstance(raw, dict):
        return None
    try:
        return json.loads(json.dumps(raw, ensure_ascii=False, sort_keys=True))
    except (TypeError, ValueError):
        return None


def _active_margin(acct: dict, prices: dict, leverage: float) -> dict:
    """Sum margin reserved by active (pending + open) orders (S3).

    Stored `order["margin"]["required_usd"]` is authoritative for the life of
    the order. Legacy orders without it are recomputed from symbol/lots/entry
    when a conversion rate is available; otherwise they are reported as
    unknown (fail-closed at order validation, visible as incomplete snapshot).
    """
    import liquidity_desk.core.sizing as sizing

    reserved = 0.0
    pending = 0.0
    open_margin = 0.0
    active = 0
    priced = 0
    unknown = 0
    unknown_ids = []
    for order in acct.get("orders") or []:
        if not isinstance(order, dict):
            continue
        status = order.get("status")
        if status not in ACTIVE_ORDER_STATUSES:
            continue
        active += 1
        margin = order.get("margin")
        value = margin.get("required_usd") if isinstance(margin, dict) else None
        if not (_num(value) and math.isfinite(float(value)) and float(value) >= 0):
            calc = sizing.margin_required(
                order.get("symbol"), order.get("lots"), order.get("entry"),
                prices=prices, leverage=leverage)
            if calc.get("ok"):
                value = calc["required_usd"]
            else:
                unknown += 1
                unknown_ids.append(order.get("id"))
                continue
        value_f = float(value)
        reserved += value_f
        priced += 1
        if status == PENDING_STATUS:
            pending += value_f
        else:
            open_margin += value_f
    return {
        "reserved_usd": round(reserved, 2),
        "pending_reserved_usd": round(pending, 2),
        "open_reserved_usd": round(open_margin, 2),
        "active_orders": active,
        "priced_orders": priced,
        "unknown_orders": unknown,
        "unknown_order_ids": unknown_ids,
        "complete": unknown == 0,
    }


def _margin_snapshot(acct: dict) -> dict:
    """Margin reservation view for snapshot/API (S3, assumption not venue)."""
    import liquidity_desk.core.risk_guard as risk_guard

    settings = risk_guard.margin_settings()
    cash = acct.get("cash")
    equity = float(cash) if _num(cash) and float(cash) > 0 else None
    if not settings.get("valid"):
        return {
            "status": "invalid_config",
            "reserved_usd": None, "pending_reserved_usd": None,
            "open_reserved_usd": None,
            "active_orders": None, "priced_orders": None,
            "unknown_orders": None, "unknown_order_ids": [],
            "complete": False,
            "leverage": None, "max_margin_pct": None,
            "cap_usd": None, "margin_equity_usd": equity,
            "measured": False, "source": "assumption",
            "note": "Конфиг маржи некорректен: резервирование не считается.",
        }
    active = _active_margin(acct, {}, float(settings["leverage"]))
    cap = (round(equity * float(settings["max_margin_pct"]) / 100.0, 2)
           if equity is not None else None)
    return {
        "status": "ok" if active["complete"] else "incomplete",
        **active,
        "leverage": settings["leverage"],
        "max_margin_pct": settings["max_margin_pct"],
        "cap_usd": cap,
        "margin_equity_usd": round(equity, 2) if equity is not None else None,
        "measured": False,
        "source": "assumption",
        "note": ("Резерв маржи pending/open ордеров — настроенное допущение "
                 "(assumption, measured=false), не спецификация брокера/биржи."),
    }


def validate_order(state: dict, req: dict, prices: dict | None = None, *,
                   account: str | None = None) -> dict:
    """Проверка заявки. Никаких сделок не создаёт; возвращает veto или план."""
    import liquidity_desk.core.risk_guard as risk_guard
    import liquidity_desk.core.costs as costs
    import liquidity_desk.core.trading_gates as trading_gates
    from liquidity_desk.core.symbols import SYMBOLS

    name = _account_name(account)
    acct = _account(state, name)
    prices = _flat_prices(prices)
    sym = str(req.get("symbol") or "").upper()
    side = str(req.get("side") or "").lower()
    entry, stop, tp = req.get("entry"), req.get("stop"), req.get("tp")

    def veto(reason: str, **extra) -> dict:
        return {"veto": True, "reason": reason, "symbol": sym, "side": side, **extra}

    # Order type (S1). Geometry constraints are identical for all types:
    # stop < entry < tp for buys, mirrored for sells. What differs is the
    # trigger semantics (S2 fill gate), not the risk geometry.
    order_type = str(req.get("type") or req.get("order_type") or "market").lower()
    if order_type not in ORDER_TYPES:
        return veto(f"unknown order type: {order_type!r} "
                    f"(supported: {', '.join(ORDER_TYPES)})")
    expires_raw = req.get("expires_at")
    expires_ts = None
    if order_type == "market":
        if expires_raw is not None:
            return veto("expires_at is only valid for limit/stop orders")
    else:
        # Every pending order must own a finite lifecycle: GTC is not a valid
        # research-simulation state, unfilled setups must become statistics.
        if expires_raw is None:
            return veto(f"{order_type} order requires expires_at")
        expires_ts = _epoch(expires_raw)
        if expires_ts is None or not math.isfinite(expires_ts):
            return veto("expires_at must be a unix timestamp or ISO datetime")

    strategy = str(req.get("strategy") or STRATEGY_BY_ACCOUNT[name]).strip().lower()
    if strategy != STRATEGY_BY_ACCOUNT[name]:
        return veto(f"стратегия {strategy} не соответствует счёту {name}")
    strategy_version = str(req.get("strategy_version")
                           or STRATEGY_VERSIONS[strategy]).strip()

    raw_signal = req.get("signal")
    if raw_signal is not None and not isinstance(raw_signal, dict):
        return veto("снимок сигнала должен быть объектом")
    signal_snapshot = _freeze_snapshot(raw_signal) if raw_signal is not None else {}
    if signal_snapshot is None:
        return veto("снимок сигнала не сериализуется")
    signal_id = str(req.get("signal_id") or signal_snapshot.get("signal_id")
                    or signal_snapshot.get("id") or "").strip()
    if not signal_id:
        signal_id = str(uuid.uuid4())
    signal_snapshot.setdefault("signal_id", signal_id)
    signal_snapshot.setdefault("source", str(req.get("plan_source") or "manual"))

    raw_quality = req.get("data_quality")
    data_quality = _freeze_snapshot(raw_quality) if isinstance(raw_quality, dict) else None

    if sym not in SYMBOLS:
        return veto("неизвестный символ")
    if side not in ("buy", "sell"):
        return veto("side должен быть buy или sell")
    for key, val in (("entry", entry), ("stop", stop), ("tp", tp)):
        if not _num(val) or val <= 0:
            return veto(f"{key} обязан быть положительным числом")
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

    # Pending (not yet filled) and open paper orders both occupy risk exactly
    # like positions: one order per symbol, max_concurrent, and formal margin
    # reservation (S3, approved by owner 25.12.2026). Margin is a configured
    # assumption (`measured=false`), never broker/venue specs; missing FX
    # conversion or margin config fails closed.
    open_orders = [o for o in acct["orders"]
                   if o.get("status") in ACTIVE_ORDER_STATUSES]
    if any(o.get("symbol") == sym for o in open_orders):
        return veto("уже есть открытая вирт-позиция по символу")

    margin_rules = risk_guard.load_rules()
    settings = risk_guard.margin_settings(margin_rules)
    if not settings.get("valid"):
        return veto("margin config invalid (leverage/max_margin_pct)")
    active_margin = _active_margin(acct, prices, settings["leverage"])
    if not active_margin["complete"]:
        return veto(
            "расчёт резерва маржи неполон: активные ордера без маржи "
            f"({', '.join(str(i) for i in active_margin['unknown_order_ids'][:3])})",
            margin=active_margin)

    # Risk Engine — авторитетный источник вето и размера.
    guard = risk_guard.pre_trade_check(
        sym, side, rr,
        week_r=_week_r(acct),
        open_positions=open_orders,
        entry=entry, stop=stop,
        equity=float(acct["cash"]),
        risk_pct=float(req.get("risk_pct") or RISK_PCT_DEFAULT),
        check_holdout=False,  # gate уже проверен выше через trading_gates
        prices=prices,
        rules=margin_rules,
        reserved_margin_usd=active_margin["reserved_usd"],
    )
    if guard.get("veto"):
        return veto(guard["reason"], guard=guard)
    lots = guard.get("lots")
    if not _num(lots) or lots < 0.01:
        return veto("размер не проходит через минимальный лот", guard=guard)
    margin_detail = guard.get("margin")
    if not isinstance(margin_detail, dict) or not margin_detail.get("ok"):
        return veto("margin reservation missing from risk guard", guard=guard)

    cost = costs.cost_r(sym, entry, stop)
    pnl = _pnl_usd(sym, side, entry, stop, lots, prices)
    cost_money = None if pnl is None else abs(pnl) * float(cost["cost_r"])

    setup_id = str(req.get("setup_id") or "").strip() or None

    max_hold_raw = req.get("max_hold_bars")
    max_hold_bars = MAX_HOLD_BARS.get(strategy)
    if max_hold_raw is not None:
        if (isinstance(max_hold_raw, bool)
                or not isinstance(max_hold_raw, (int, float))
                or not math.isfinite(float(max_hold_raw))
                or int(max_hold_raw) != max_hold_raw
                or int(max_hold_raw) < 1):
            return veto("max_hold_bars должен быть целым >= 1")
        max_hold_bars = int(max_hold_raw)
    max_hold_timeframe = (MAX_HOLD_TIMEFRAMES.get(strategy)
                          if max_hold_bars is not None else None)

    return {
        "veto": False, "reason": "",
        "account": name, "strategy": strategy, "strategy_version": strategy_version,
        "symbol": sym, "side": side, "type": order_type,
        "expires_at": expires_ts,
        "setup_id": setup_id,
        "max_hold_bars": max_hold_bars,
        "max_hold_timeframe": max_hold_timeframe,
        "entry": entry, "stop": stop, "tp": tp, "rr": rr, "lots": lots,
        "risk_pct": guard["risk_pct"], "risk_money": guard.get("risk_money"),
        "margin": margin_detail,
        "cost_r": cost["cost_r"], "cost_money": cost_money,
        "costs_measured": cost["measured"], "costs_source": cost["source"],
        "hypothesis": str(req.get("hypothesis") or "")[:600],
        "hypothesis_source": str(req.get("hypothesis_source") or "owner"),
        "plan_source": str(req.get("plan_source") or "manual"),
        "signal_id": signal_id, "signal": signal_snapshot,
        "data_quality": data_quality,
        "guard": guard,
    }


def _open_in_state(state: dict, req: dict, prices: dict | None,
                   account: str | None) -> tuple[dict, dict | None]:
    name = _account_name(account)
    acct = _account(state, name)
    plan = validate_order(state, req, prices, account=name)
    if plan["veto"]:
        _event(acct, "order_vetoed", symbol=plan["symbol"], side=plan["side"],
               reason=plan["reason"], strategy=plan.get("strategy"))
        return {"ok": False, "veto": True, "reason": plan["reason"],
                "guard": plan.get("guard"), "account": name}, None
    order = {
        "id": str(uuid.uuid4()),
        "opened_at": _now(),
        "status": "open" if plan["type"] == "market" else PENDING_STATUS,
        "type": plan["type"],
        "account": name,
        "strategy": plan["strategy"], "strategy_version": plan["strategy_version"],
        "signal_id": plan["signal_id"], "signal": plan["signal"],
        "data_quality": plan["data_quality"],
        "setup_id": plan.get("setup_id"),
        "execution_seq": None,
        "expires_at": plan.get("expires_at"),
        "max_hold_bars": plan.get("max_hold_bars"),
        "max_hold_timeframe": plan.get("max_hold_timeframe"),
        "max_hold_from": _epoch((plan.get("signal") or {}).get("bar_time")),
        "symbol": plan["symbol"], "side": plan["side"],
        "entry": plan["entry"], "requested_entry": plan["entry"],
        "stop": plan["stop"], "tp": plan["tp"],
        "lots": plan["lots"], "rr": plan["rr"],
        "risk_pct": plan["risk_pct"], "risk_money": plan["risk_money"],
        "margin": plan.get("margin"),
        "cost_r": plan["cost_r"], "cost_money": plan["cost_money"],
        "costs_measured": plan["costs_measured"], "costs_source": plan["costs_source"],
        "hypothesis": plan["hypothesis"], "hypothesis_source": plan["hypothesis_source"],
        "plan_source": plan["plan_source"],
        "marked_bars": [],
        "fill": None,
        "ambiguous_exit": None,
        "cancelled_at": None, "cancel_reason": None,
        "closed_at": None, "exit": None, "close_reason": None,
        "gross_r": None, "closed_r": None, "pnl_usd": None,
        "mfe_r": None, "mae_r": None, "mfe_pct": None, "mae_pct": None,
        "mfe_mae_bars": 0, "mfe_mae_source": None,
    }
    # execution_seq: number of this order within its setup (setup-level vs
    # execution-level statistics, S5). None for setup-less manual orders.
    if plan.get("setup_id"):
        order["execution_seq"] = 1 + sum(
            1 for o in acct["orders"]
            if o.get("setup_id") == plan["setup_id"])
    acct["orders"].append(order)
    _event(acct, "order_opened" if plan["type"] == "market" else "order_pending",
           id=order["id"], symbol=order["symbol"],
           side=order["side"], type=order["type"],
           entry=order["entry"], stop=order["stop"],
           tp=order["tp"], lots=order["lots"], strategy=order["strategy"],
           strategy_version=order["strategy_version"],
           setup_id=order["setup_id"], expires_at=order["expires_at"])
    return {"ok": True, "order": order, "account": name}, order


def place_order(req: dict, prices: dict | None = None, *,
                account: str | None = None) -> dict:
    """Открыть вирт-ордер. Только явная заявка + авторитет Risk Engine."""
    with LOCK:
        name = _account_name(account)
        state = load_state()
        result, _ = _open_in_state(state, req, prices, name)
        save_state(state)
        return result


def record_signal_decision(signal: dict, result: dict, *,
                           account: str | None = None) -> dict:
    """Записать автоматический сигнал в журнал счёта — включая вето.

    Нужен для анализа поведения: каждый сигнал (открыт или отклонён Risk
    Engine) остаётся в ``signals`` с причиной и связанным ордером. Ордера и
    риск не создаёт; авторитет Risk Engine не меняется.
    """
    name = _account_name(account)
    snapshot = _freeze_snapshot(signal)
    if snapshot is None:
        raise ValueError("signal snapshot is not serializable")
    sid = str(snapshot.get("signal_id") or snapshot.get("id") or "").strip()
    if not sid:
        raise ValueError("signal_id is required")
    with LOCK:
        state = load_state()
        acct = _account(state, name)
        existing = _find_signal(acct, sid)
        ok = bool(result.get("ok") and isinstance(result.get("order"), dict))
        order = result.get("order") if ok else None
        if existing is None:
            record = {
                "signal_id": sid,
                "setup_id": str(snapshot.get("setup_id") or "").strip()
                or f"setup:{sid}",
                "received_at": _now(),
                "snapshot": snapshot,
                "status": "opened" if ok else "rejected",
                "reason": "" if ok else str(result.get("reason") or "вето Risk Engine"),
                "order_id": order.get("id") if order else None,
                "updated_at": _now(),
            }
            acct["signals"].append(record)
        else:
            record = existing
            if ok:
                _set_signal_status(record, "opened", "", order_id=order.get("id"))
            elif record.get("status") != "opened":
                _set_signal_status(
                    record, "rejected",
                    str(result.get("reason") or "вето Risk Engine"),
                )
        save_state(state)
        return copy.deepcopy(record)


def locate_order(order_id: str) -> tuple[str | None, dict | None]:
    """Find an order by id across independent accounts (read-only)."""
    with LOCK:
        state = load_state()
        for name in ACCOUNTS:
            acct = _account(state, name)
            for order in acct["orders"]:
                if order.get("id") == order_id:
                    return name, copy.deepcopy(order)
    return None, None


def close_order(order_id: str, prices: dict | None = None, *,
                account: str | None = None,
                exit_epoch: float | None = None) -> dict:
    """Ручное закрытие по последней известной цене закрытого H1-бара.

    `exit_epoch` is optional and only for deterministic replay/backtest
    harnesses; normal manual closes keep using wall-clock holding time.
    """
    with LOCK:
        state = load_state()
        if account is None:
            name, order = locate_order(order_id)
            if name is None:
                return {"ok": False, "reason": "ордер не найден"}
            acct = _account(state, name)
            order = next((o for o in acct["orders"] if o.get("id") == order_id), None)
        else:
            name = _account_name(account)
            acct = _account(state, name)
            order = next((o for o in acct["orders"] if o.get("id") == order_id), None)
        if not order:
            return {"ok": False, "reason": "ордер не найден"}
        if order.get("status") != "open":
            return {"ok": False, "reason": "ордер уже закрыт"}
        prices = _flat_prices(prices)
        price = prices.get(order["symbol"])
        if not _num(price) or price <= 0:
            return {"ok": False, "reason": "нет цены закрытого H1-бара для закрытия"}
        if (_pnl_usd(order["symbol"], order["side"], order["entry"],
                     float(price), order["lots"], prices) is None
                or _pnl_usd(order["symbol"], order["side"], order["entry"],
                            order["stop"], order["lots"], prices) is None):
            return {"ok": False, "reason": "нет точного FX-курса для USD settlement"}
        order = _settle(state, acct, order, float(price), "manual", prices,
                        exit_epoch=exit_epoch)
        save_state(state)
        return {"ok": True, "order": order, "account": name}


def _holding_days(order: dict, exit_epoch: float) -> float:
    """Calendar days held, for swap accrual in settlement.

    Conservative simplification: continuous calendar days including weekends
    (no Wednesday-triple-charge modeling, no weekend exemption). FX weekend
    gaps therefore slightly OVERSTATE swap — the error is on the pessimistic
    side, which is the honest direction for expectancy research.
    """
    entry_epoch = _epoch(order.get("opened_at"))
    if entry_epoch is None:
        return 0.0
    return round(max(0.0, (float(exit_epoch) - entry_epoch) / 86400.0), 2)


def cancel_order(order_id: str, reason: str = "cancelled by owner", *,
                 account: str | None = None) -> dict:
    """Отменить pending-ордер до исполнения. Открытую позицию закрывает
    close_order, терминальные статусы неизменяемы."""
    with LOCK:
        state = load_state()
        name, order = locate_order(order_id)
        if name is None:
            return {"ok": False, "reason": "ордер не найден"}
        if account is not None and name != _account_name(account):
            return {"ok": False, "reason": "ордер на другом счёте"}
        acct = _account(state, name)
        order = next((o for o in acct["orders"] if o.get("id") == order_id), None)
        if not order:
            return {"ok": False, "reason": "ордер не найден"}
        if order.get("status") != PENDING_STATUS:
            return {"ok": False,
                    "reason": f"отменить можно только pending-ордер (текущий: {order.get('status')})"}
        order["status"] = "cancelled"
        order["cancelled_at"] = _now()
        order["cancel_reason"] = str(reason)[:300]
        _event(acct, "order_cancelled", id=order_id, symbol=order["symbol"],
               side=order["side"], reason=order["cancel_reason"],
               setup_id=order.get("setup_id"))
        save_state(state)
        return {"ok": True, "order": order, "account": name}


def _settle(state: dict, acct: dict, order: dict, exit: float, reason: str,
            prices: dict, exit_epoch: float | None = None,
            ambiguous_exit: bool = False) -> dict:
    import liquidity_desk.core.costs as costs
    sym, side = order["symbol"], order["side"]
    entry, stop = order["entry"], order["stop"]
    risk = abs(entry - stop)
    direction = 1.0 if side == "buy" else -1.0
    gross_r = (exit - entry) * direction / risk
    gross_usd = _pnl_usd(sym, side, entry, exit, order["lots"], prices)
    risk_usd = _pnl_usd(sym, side, entry, stop, order["lots"], prices)
    # Swap accrues over the ACTUAL holding period (fix: the paper path used to
    # pass days=0, making multi-day positions swap-free). Manual closes settle
    # at wall-clock time; bar-driven closes settle at the closing bar's time.
    days = _holding_days(order, exit_epoch if exit_epoch is not None else time.time())
    c = costs.cost_r(sym, entry, stop, days=days)
    cost_money = (None if risk_usd is None
                  else abs(risk_usd) * float(c["cost_r"]))
    pnl = None if gross_usd is None or cost_money is None else gross_usd - cost_money
    mfe_r, mae_r, mfe_bars, mfe_src = _observed_excursion_r(order)
    order.update({
        "status": "closed", "closed_at": _now(), "exit": round(exit, 8),
        "close_reason": reason, "gross_r": round(gross_r, 4),
        "closed_r": round(gross_r - float(c["cost_r"]), 4),
        "holding_days": days,
        "mfe_r": mfe_r, "mae_r": mae_r,
        "mfe_pct": None if mfe_r is None else round(mfe_r * risk / entry * 100.0, 4),
        "mae_pct": None if mae_r is None else round(mae_r * risk / entry * 100.0, 4),
        "mfe_mae_bars": mfe_bars, "mfe_mae_source": mfe_src,
        "swap_pct": c.get("swap_pct"),
        "gross_pnl_usd": None if gross_usd is None else round(gross_usd, 2),
        "cost_money": None if cost_money is None else round(cost_money, 2),
        "pnl_usd": None if pnl is None else round(pnl, 2),
        "costs_measured": c["measured"], "costs_source": c["source"],
        "ambiguous_exit": bool(ambiguous_exit),
    })
    if pnl is not None:
        acct["cash"] = round(float(acct["cash"]) + pnl, 2)
        acct["realized_pnl"] = round(float(acct["realized_pnl"]) + pnl, 2)
    acct["realized_r"] = round(float(acct["realized_r"]) + order["closed_r"], 4)
    _event(acct, "order_closed", id=order["id"], symbol=sym, side=side,
           exit=order["exit"], reason=reason, gross_r=order["gross_r"],
           closed_r=order["closed_r"], pnl_usd=order["pnl_usd"],
           ambiguous_exit=order["ambiguous_exit"])
    return order


def _symbol_spread_pct(sym: str) -> float:
    """Configured spread fraction for fill assumptions (not a measurement)."""
    try:
        import liquidity_desk.core.costs as costs
        raw = costs.symbol_costs(sym).get("spread_pct")
    except (OSError, ValueError, TypeError, KeyError):
        return 0.0
    return float(raw) if _num(raw) and float(raw) > 0 else 0.0


def _bar_ohlc(bar: dict) -> tuple[float, float, float] | None:
    """Validated (open, high, low) for a closed bar; fail closed otherwise."""
    if not isinstance(bar, dict):
        return None
    values = (bar.get("open"), bar.get("high"), bar.get("low"))
    if not all(_num(v) and float(v) > 0 for v in values):
        return None
    open_, high, low = (float(v) for v in values)
    if high < low or not (low <= open_ <= high):
        return None
    return open_, high, low


def _stamp_epoch(item) -> int | None:
    """Epoch of a marked-bar entry (legacy integer timestamp or OHLC dict)."""
    if isinstance(item, dict):
        return _epoch(item.get("time"))
    return _epoch(item)


def _bar_stamp(bar: dict, bar_epoch: int):
    """Persist observed OHLC for a closed bar; fall back to legacy epoch int."""
    ohlc = _bar_ohlc(bar)
    if ohlc is None:
        return bar_epoch
    return {"time": bar_epoch, "high": ohlc[1], "low": ohlc[2]}


def _marked_map(order: dict) -> dict[int, object]:
    """Backwards-compatible map of marked bars keyed by epoch."""
    out = {}
    for item in order.get("marked_bars") or []:
        epoch = _stamp_epoch(item)
        if epoch is not None:
            out[epoch] = item
    return out


def _save_marked(order: dict, seen: dict[int, object]) -> None:
    order["marked_bars"] = [seen[k] for k in sorted(seen)][-200:]


def _observed_excursion_r(order: dict) -> tuple[float | None, float | None, int, str | None]:
    """MFE/MAE in R from observed post-entry closed-bar OHLC only; never fabricated.

    Both values are positive magnitudes (favorable / adverse excursion in R),
    matching the shadow-mode convention. Pre-entry and entry bars are stored
    as epoch ints in ``marked_bars`` so intra-bar path before/around the fill
    never contributes to excursion stats.
    """
    entry, stop, side = order.get("entry"), order.get("stop"), order.get("side")
    if not (_num(entry) and _num(stop) and side in ("buy", "sell")):
        return None, None, 0, None
    risk = abs(float(entry) - float(stop))
    if risk <= 0:
        return None, None, 0, None
    mfe = mae = None
    observed = 0
    for item in order.get("marked_bars") or []:
        if not isinstance(item, dict):
            continue
        high, low = item.get("high"), item.get("low")
        if not (_num(high) and _num(low)) or float(high) < float(low):
            continue
        observed += 1
        if side == "buy":
            fav = (float(high) - float(entry)) / risk
            adv = (float(entry) - float(low)) / risk
        else:
            fav = (float(entry) - float(low)) / risk
            adv = (float(high) - float(entry)) / risk
        mfe = fav if mfe is None else max(mfe, fav)
        mae = adv if mae is None else max(mae, adv)
    if observed == 0 or mfe is None or mae is None:
        return None, None, 0, "unavailable"
    return round(mfe, 4), round(mae, 4), observed, "closed_h1_ohlc_observed"


def _pending_fill_plan(order: dict, bar_epoch: float,
                       ohlc: tuple[float, float, float]) -> dict | None:
    """Fill one pending limit/stop order on a closed H1 bar (S2 assumption).

    Trigger depth must exceed a spread-sized penetration buffer; stop fills
    pay adverse slippage (clamped to the observed bar range), limit fills never
    slip beyond the limit and get price improvement on a gap through it.
    Returns None when the bar does not fill the order.
    """
    open_, high, low = ohlc
    side = order.get("side")
    order_type = order.get("type")
    requested = order.get("requested_entry")
    if not _num(requested):
        requested = order.get("entry")
    if not _num(requested) or float(requested) <= 0:
        return None
    trigger_price = float(requested)
    spread_pct = _symbol_spread_pct(order["symbol"])
    buffer = abs(trigger_price) * spread_pct * FILL_PENETRATION_BUFFER_SPREAD_MULT
    slip_budget = abs(trigger_price) * spread_pct * FILL_STOP_SLIPPAGE_SPREAD_MULT

    trigger = "level"
    slippage = 0.0
    if order_type == "limit":
        if side == "buy":
            if low > trigger_price - buffer:
                return None
            depth = trigger_price - low
            if open_ < trigger_price:
                trigger = "gap_open"
                fill_price = open_
            else:
                fill_price = trigger_price
        elif side == "sell":
            if high < trigger_price + buffer:
                return None
            depth = high - trigger_price
            if open_ > trigger_price:
                trigger = "gap_open"
                fill_price = open_
            else:
                fill_price = trigger_price
        else:
            return None
    elif order_type == "stop":
        if side == "buy":
            if high < trigger_price + buffer:
                return None
            depth = high - trigger_price
            if open_ > trigger_price:
                trigger = "gap_open"
                base = open_
            else:
                base = trigger_price
            fill_price = min(high, base + slip_budget)
            slippage = max(0.0, fill_price - base)
        elif side == "sell":
            if low > trigger_price - buffer:
                return None
            depth = trigger_price - low
            if open_ < trigger_price:
                trigger = "gap_open"
                base = open_
            else:
                base = trigger_price
            fill_price = max(low, base - slip_budget)
            slippage = max(0.0, base - fill_price)
        else:
            return None
    else:
        return None
    if not math.isfinite(fill_price) or fill_price <= 0:
        return None
    return {
        "price": round(fill_price, 8),
        "bar_time": bar_epoch,
        "trigger": trigger,
        "requested_entry": trigger_price,
        "penetration": round(max(0.0, depth), 8),
        "penetration_excess": round(max(0.0, depth - buffer), 8),
        "buffer": round(buffer, 8),
        "slippage": round(slippage, 8),
        "spread_pct": spread_pct,
        "measured": False,
        "model": "closed_h1_ohlc_assumption",
    }


def _process_pending(acct: dict, candles_by_symbol: dict) -> tuple[int, int]:
    """Expire and/or fill pending limit/stop orders deterministically.

    Bars are processed chronologically. A bar opening at/after expires_at
    expires an unfilled order before any fill test (S1 boundary kept). Bars at
    or before the order's placement timestamp are ignored for fills so a new
    pending order can never fill from historical candles; then the S2 fill
    gate runs on subsequent bars. Returns (filled, expired).
    """
    filled = 0
    expired = 0
    for order in acct["orders"]:
        if order.get("status") != PENDING_STATUS:
            continue
        exp = _epoch(order.get("expires_at"))
        opened_at = _epoch(order.get("opened_at"))
        seen = _marked_map(order)
        rows = []
        for bar in candles_by_symbol.get(order["symbol"]) or []:
            if not isinstance(bar, dict):
                continue
            bar_epoch = _epoch(bar.get("time"))
            if bar_epoch is None or bar_epoch in seen:
                continue
            rows.append((bar_epoch, bar))
        rows.sort(key=lambda item: item[0])
        for bar_epoch, bar in rows:
            if exp is not None and bar_epoch >= exp:
                order["status"] = "expired"
                order["closed_at"] = _now()
                order["close_reason"] = "expired unfilled"
                _event(acct, "order_expired", id=order["id"],
                       symbol=order["symbol"], side=order["side"],
                       expires_at=int(exp), setup_id=order.get("setup_id"))
                expired += 1
                break
            if opened_at is not None and bar_epoch <= opened_at:
                continue
            ohlc = _bar_ohlc(bar)
            if ohlc is None:
                continue
            plan = _pending_fill_plan(order, bar_epoch, ohlc)
            if plan is None:
                seen[bar_epoch] = bar_epoch  # pre-entry bar: no excursion credit
                continue
            requested = float(plan["requested_entry"])
            order["requested_entry"] = requested
            order["entry"] = plan["price"]
            order["fill"] = plan
            order["status"] = "open"
            order["filled_at"] = _now()
            seen[bar_epoch] = bar_epoch  # entry bar: intra-bar path unknown
            _event(acct, "order_filled", id=order["id"],
                   symbol=order["symbol"], side=order["side"],
                   type=order.get("type"), requested_entry=requested,
                   fill_price=plan["price"], bar_time=plan["bar_time"],
                   trigger=plan["trigger"], penetration=plan["penetration"],
                   slippage=plan["slippage"],
                   setup_id=order.get("setup_id"))
            filled += 1
            break
        _save_marked(order, seen)
    return filled, expired


def _mark_account(state: dict, name: str, candles_by_symbol: dict,
                  prices: dict, *, timeframe: str | None = None) -> dict:
    acct = _account(state, name)
    filled, expired = _process_pending(acct, candles_by_symbol)
    touched = 0
    for order in acct["orders"]:
        if order.get("status") != "open":
            continue
        candles = candles_by_symbol.get(order["symbol"]) or []
        seen = _marked_map(order)
        opened_at = _epoch(order.get("opened_at"))
        fill = order.get("fill") if isinstance(order.get("fill"), dict) else {}
        fill_bar = _epoch(fill.get("bar_time"))
        cutoff = opened_at
        if fill_bar is not None and (cutoff is None or fill_bar > cutoff):
            cutoff = fill_bar
        max_hold_bars = order.get("max_hold_bars")
        if max_hold_bars is None:
            max_hold_bars = MAX_HOLD_BARS.get(str(order.get("strategy") or ""))
        try:
            max_hold_bars = int(max_hold_bars) if max_hold_bars is not None else None
        except (TypeError, ValueError):
            max_hold_bars = None
        if max_hold_bars is not None and max_hold_bars < 1:
            max_hold_bars = None
        order_tf = (order.get("max_hold_timeframe")
                    or MAX_HOLD_TIMEFRAMES.get(str(order.get("strategy") or "")))
        if max_hold_bars is not None and order_tf is not None and timeframe != order_tf:
            max_hold_bars = None
        hold_from = fill_bar if fill_bar is not None else _epoch(order.get("max_hold_from"))
        if hold_from is None and fill_bar is None:
            hold_from = _epoch((order.get("signal") or {}).get("bar_time"))
        if hold_from is None:
            hold_from = cutoff
        for bar in candles:
            t = bar.get("time")
            bar_epoch = _epoch(t)
            if bar_epoch is None or bar_epoch in seen:
                continue
            hi, lo = bar.get("high"), bar.get("low")
            if not (_num(hi) and _num(lo)):
                continue
            # Bars stamped at their open can overlap order creation/fill.
            # Ignore the entry bar and all earlier history: paper exits cannot
            # be settled by price action that happened before the fill.
            if cutoff is None or bar_epoch <= cutoff:
                seen[bar_epoch] = bar_epoch  # pre-entry bar: no excursion credit
                continue
            seen[bar_epoch] = _bar_stamp(bar, bar_epoch)
            if order["side"] == "buy":
                hit_sl = lo <= order["stop"]
                hit_tp = hi >= order["tp"]
            else:
                hit_sl = hi >= order["stop"]
                hit_tp = lo <= order["tp"]
            if hit_sl or hit_tp:
                exit_price = float(order["stop"] if hit_sl else order["tp"])
                if (_pnl_usd(order["symbol"], order["side"], order["entry"],
                             exit_price, order["lots"], prices) is None
                        or _pnl_usd(order["symbol"], order["side"], order["entry"],
                                    order["stop"], order["lots"], prices) is None):
                    # Keep the touched bar eligible for retry after its exact
                    # USD conversion rate becomes available.
                    seen.pop(bar_epoch, None)
                    break
                reason = "sl" if hit_sl else "tp"
                _save_marked(order, seen)
                _settle(state, acct, order, exit_price, reason, prices,
                        exit_epoch=bar_epoch,
                        ambiguous_exit=bool(hit_sl and hit_tp))
                touched += 1
                break
            if max_hold_bars is not None:
                held = 0
                for b in candles:
                    bt = _epoch(b.get("time"))
                    if (bt is not None and hold_from is not None
                            and bt > hold_from and bt <= bar_epoch):
                        held += 1
                if held >= max_hold_bars:
                    close_price = bar.get("close")
                    if not (_num(close_price) and float(close_price) > 0):
                        break
                    close_price = float(close_price)
                    if (_pnl_usd(order["symbol"], order["side"], order["entry"],
                                 close_price, order["lots"], prices) is None
                            or _pnl_usd(order["symbol"], order["side"], order["entry"],
                                        order["stop"], order["lots"], prices) is None):
                        seen.pop(bar_epoch, None)
                        break
                    _save_marked(order, seen)
                    _settle(state, acct, order, close_price, "time", prices,
                            exit_epoch=bar_epoch)
                    touched += 1
                    break
        _save_marked(order, seen)
    open_orders = [o for o in acct["orders"] if o.get("status") == "open"]
    unrealized = [
        _pnl_usd(o["symbol"], o["side"], o["entry"], prices.get(o["symbol"]),
                 o["lots"], prices)
        for o in open_orders
    ]
    equity_updated = all(value is not None for value in unrealized)
    if equity_updated:
        acct["equity"] = round(float(acct["cash"]) + sum(unrealized), 2)
        acct["updated_at"] = _now()
    return {"ok": True, "touched": touched, "expired": expired,
            "filled": filled, "equity": acct["equity"],
            "open": len(open_orders), "equity_updated": equity_updated}


def mark_to_bars(candles_by_symbol: dict, prices: dict | None = None, *,
                 account: str | None = None,
                 account_candles: dict | None = None,
                 account_timeframes: dict | None = None) -> dict:
    """Проверить открытые ордера и pending-заявки по ЗАКРЫТЫМ H1-барам.

    Pending limit/stop (S2) fill по закрытому бару с penetration buffer и
    оценочным slippage; после заполнения SL/TP проверяются со следующего
    бара. Если в одном баре затронуты и SL, и TP — консервативно считается
    стоп и выставляется `ambiguous_exit=true` (OHLC не знает порядок).
    Pending-ордера истекают по expires_at: на баре открытия момента истечения
    или позже заявка не исполняется. `account="all"` обрабатывает все счета.
    """
    prices = _flat_prices(prices)
    if str(account or "").strip().lower() == "all":
        with LOCK:
            state = load_state()
            results = {}
            for name in ACCOUNTS:
                sym_candles = candles_by_symbol
                if isinstance(account_candles, dict) and name in account_candles:
                    sym_candles = account_candles.get(name) or {}
                tf = (account_timeframes or {}).get(name)
                results[name] = _mark_account(state, name, sym_candles, prices,
                                              timeframe=tf)
            save_state(state)
            default = results[DEFAULT_ACCOUNT]
            return {"ok": True,
                    "touched": sum(r["touched"] for r in results.values()),
                    "filled": sum(r["filled"] for r in results.values()),
                    "expired": sum(r["expired"] for r in results.values()),
                    "equity": default["equity"],
                    "open": sum(r["open"] for r in results.values()),
                    "equity_updated": all(r["equity_updated"] for r in results.values()),
                    "accounts": results}
    name = _account_name(account)
    with LOCK:
        state = load_state()
        result = _mark_account(state, name, candles_by_symbol, prices,
                               timeframe=(account_timeframes or {}).get(name))
        save_state(state)
        return result


def _signal_counts(acct: dict) -> dict:
    signals = acct.get("signals") or []
    counts = {"total": len(signals)}
    for status in ("pending",) + TERMINAL_SIGNAL_STATUSES:
        counts[status] = sum(1 for s in signals if s.get("status") == status)
    return counts


def _rate_pct(numerator: int, denominator: int) -> float | None:
    """Percent rate with an explicit None for an empty sample."""
    if not denominator:
        return None
    return round(100.0 * numerator / denominator, 1)


def _setup_level(acct: dict) -> dict:
    """Setup-level report (S5 Phase C): independent sample unit = setup.

    Groups every setup-tagged signal and order by setup_id. A setup is
    resolved when at least one of its executions has closed; win = aggregate
    closed_r of that setup > 0. Execution count never inflates n_setups.
    Legacy/untagged records are counted separately, never silently mixed in.
    """
    orders = [o for o in acct.get("orders") or [] if isinstance(o, dict)]
    signals = [s for s in acct.get("signals") or [] if isinstance(s, dict)]
    groups: dict[str, dict] = {}
    unassigned_signals = 0
    unassigned_orders = 0
    for record in signals:
        setup_id = str(record.get("setup_id") or "").strip()
        if not setup_id:
            snapshot = record.get("snapshot")
            if isinstance(snapshot, dict):
                setup_id = str(snapshot.get("setup_id") or "").strip()
        if not setup_id:
            unassigned_signals += 1
            continue
        groups.setdefault(setup_id, {"signals": [], "orders": []})["signals"].append(record)
    for order in orders:
        setup_id = str(order.get("setup_id") or "").strip()
        if not setup_id:
            unassigned_orders += 1
            continue
        groups.setdefault(setup_id, {"signals": [], "orders": []})["orders"].append(order)

    resolved = 0
    wins = 0
    closed_totals = []
    with_signal = 0
    with_order = 0
    active_setups = 0
    pending_setups = 0
    for group in groups.values():
        group_orders = group["orders"]
        if group["signals"]:
            with_signal += 1
        if group_orders:
            with_order += 1
        if any(o.get("status") == "open" for o in group_orders):
            active_setups += 1
        if any(o.get("status") == PENDING_STATUS for o in group_orders):
            pending_setups += 1
        closed_r = [float(o["closed_r"]) for o in group_orders
                    if o.get("status") == "closed" and _num(o.get("closed_r"))]
        if closed_r:
            resolved += 1
            total_r = sum(closed_r)
            closed_totals.append(total_r)
            if total_r > 0:
                wins += 1
    n_setups = len(groups)
    return {
        "unit": "setup",
        "independence_unit": "setup",
        "n_setups": n_setups,
        "n_with_signal": with_signal,
        "n_with_order": with_order,
        "n_resolved": resolved,
        "n_open": active_setups,
        "n_pending": pending_setups,
        "wins": wins,
        "winrate": _rate_pct(wins, resolved),
        "setup_winrate": _rate_pct(wins, resolved),
        "avg_closed_r": (round(sum(closed_totals) / resolved, 3)
                         if resolved else None),
        "unassigned_signals": unassigned_signals,
        "unassigned_orders": unassigned_orders,
        "rate_unit": "percent_0_100",
        "note": ("Независимая единица выборки — setup; исполнения одного setup "
                 "не считаются отдельными наблюдениями."),
    }


def _execution_level(acct: dict) -> dict:
    """Execution-level report (S5 Phase C), kept separate from setup-level.

    Orders and signals have different denominators; each rate carries its
    basis. Rates are simulated/accounting metrics, not measured market facts.
    """
    orders = [o for o in acct.get("orders") or [] if isinstance(o, dict)]
    signals = _signal_counts(acct)
    counts = {"open": 0, "pending": 0, "closed": 0, "expired": 0, "cancelled": 0}
    n_fills = 0
    for order in orders:
        status = str(order.get("status") or "")
        if status in counts:
            counts[status] += 1
        # A fill exists for open/closed executions and for any order carrying
        # an explicit fill record (market orders fill at placement).
        if status in ("open", "closed") or isinstance(order.get("fill"), dict):
            n_fills += 1
    n_orders = len(orders)
    n_signals = signals.get("total", 0)
    opened_signals = signals.get("opened", 0)
    return {
        "unit": "execution",
        "independence_unit": "setup",
        "n_orders": n_orders,
        "n_fills": n_fills,
        "n_open": counts["open"],
        "n_pending": counts["pending"],
        "n_closed": counts["closed"],
        "n_expired": counts["expired"],
        "n_cancelled": counts["cancelled"],
        "n_signals": n_signals,
        "signal_pending": signals.get("pending", 0),
        "signal_opened": opened_signals,
        "signal_expired": signals.get("expired", 0),
        "signal_missed": signals.get("missed", 0),
        "signal_rejected": signals.get("rejected", 0),
        "fill_rate": _rate_pct(n_fills, n_orders),
        "expiration_rate": _rate_pct(counts["expired"], n_orders),
        "cancel_rate": _rate_pct(counts["cancelled"], n_orders),
        "signal_fill_rate": _rate_pct(opened_signals, n_signals),
        "signal_expiration_rate": _rate_pct(signals.get("expired", 0), n_signals),
        "rejection_rate": _rate_pct(signals.get("rejected", 0), n_signals),
        "missed_rate": _rate_pct(signals.get("missed", 0), n_signals),
        "rate_unit": "percent_0_100",
        "rate_bases": {
            "fill_rate": "orders (all statuses, including pending)",
            "expiration_rate": "orders (all statuses, including pending)",
            "cancel_rate": "orders (all statuses, including pending)",
            "signal_fill_rate": "signals",
            "signal_expiration_rate": "signals",
            "rejection_rate": "signals",
            "missed_rate": "signals",
        },
        "note": ("Исполнения не независимы внутри setup; rates — учёт/sim, "
                 "не измеренный рыночный факт; не суммировать с setup-level."),
    }


def _stats(acct: dict) -> dict:
    orders = acct["orders"]
    closed = [o for o in orders if o.get("status") == "closed"]
    open_count = sum(1 for o in orders if o.get("status") == "open")
    pending_count = sum(1 for o in orders if o.get("status") == PENDING_STATUS)
    wins = sum(1 for o in closed if _num(o.get("closed_r")) and o["closed_r"] > 0)
    closed_r = [float(o.get("closed_r") or 0.0) for o in closed]
    gross_usd = sum(float(o["gross_pnl_usd"]) for o in closed
                    if _num(o.get("gross_pnl_usd")))
    cost_usd = sum(float(o["cost_money"]) for o in closed
                   if _num(o.get("cost_money")))
    net_usd = sum(float(o["pnl_usd"]) for o in closed if _num(o.get("pnl_usd")))
    mfe_vals = [float(o["mfe_r"]) for o in closed if _num(o.get("mfe_r"))]
    mae_vals = [float(o["mae_r"]) for o in closed if _num(o.get("mae_r"))]
    days_vals = [float(o["holding_days"]) for o in closed if _num(o.get("holding_days"))]
    return {
        "closed": len(closed), "open": open_count,
        "pending": pending_count,
        "expired": sum(1 for o in orders if o.get("status") == "expired"),
        "cancelled": sum(1 for o in orders if o.get("status") == "cancelled"),
        "ambiguous_exits": sum(1 for o in closed
                               if o.get("ambiguous_exit") is True),
        "wins": wins,
        "winrate": round(100.0 * wins / len(closed), 1) if closed else None,
        "avg_r": round(sum(closed_r) / len(closed), 3) if closed else None,
        "mfe_r_mean": round(statistics.fmean(mfe_vals), 4) if mfe_vals else None,
        "mae_r_mean": round(statistics.fmean(mae_vals), 4) if mae_vals else None,
        "mfe_mae_observations": min(len(mfe_vals), len(mae_vals)),
        "mfe_mae_source": "closed_h1_ohlc_observed" if mfe_vals else None,
        "holding_days_mean": round(statistics.fmean(days_vals), 4) if days_vals else None,
        "costs_measured": any(o.get("costs_measured") for o in closed) if closed else False,
        "gross_pnl_usd": round(gross_usd, 2), "cost_money": round(cost_usd, 2),
        "net_pnl_usd": round(net_usd, 2),
        "signals": _signal_counts(acct),
        "setup_level": _setup_level(acct),
        "execution_level": _execution_level(acct),
    }


def snapshot(account: str | None = None) -> dict:
    with LOCK:
        state = load_state()
        name = _account_name(account)
        acct = _account(state, name)
        summary = {}
        for acc_name in ACCOUNTS:
            acc = _account(state, acc_name)
            stats = _stats(acc)
            summary[acc_name] = {
                "strategy": STRATEGY_BY_ACCOUNT[acc_name],
                "strategy_version": STRATEGY_VERSIONS[acc_name],
                "equity": acc["equity"], "cash": acc["cash"],
                "realized_pnl": acc["realized_pnl"], "realized_r": acc["realized_r"],
                "open": stats["open"], "closed": stats["closed"],
                "signals": stats["signals"],
            }
        import liquidity_desk.core.costs as costs
        closed_orders = [o for o in acct["orders"] if o.get("status") == "closed"]
        return {
            "status": "ok",
            "account": name,
            "strategy": STRATEGY_BY_ACCOUNT[name],
            "strategy_version": STRATEGY_VERSIONS[name],
            "equity": acct["equity"], "cash": acct["cash"],
            "initial_equity": EQUITY_DEFAULT,
            "realized_pnl": acct["realized_pnl"], "realized_r": acct["realized_r"],
            "stats": _stats(acct),
            "margin": _margin_snapshot(acct),
            "cost_scenarios": costs.expectancy_under_scenarios(closed_orders),
            "orders": list(reversed(acct["orders"])),
            "signals": list(reversed(acct.get("signals") or []))[:60],
            "events": list(reversed(acct["events"][-60:])),
            "accounts": summary,
            "note": ("Виртуальный счёт, брокера нет. Исполнение limit/stop и SL/TP — оценочная "
                     "симуляция по закрытым H1-барам (penetration buffer/slippage — assumption, "
                     "не измерено); издержки оценочные (measured=false), доходность не заявляется. "
                     "ИИ не открывает ордера: заявку утверждает детерминированный Risk Engine."),
        }


# ── Paper-only сигнальный lifecycle (по умолчанию выключен) ──────────────────

def auto_paper_enabled(enabled: bool | None = None) -> bool:
    """Explicit opt-in only; never enabled implicitly."""
    if enabled is not None:
        return bool(enabled)
    return os.environ.get(PAPER_AUTO_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def _find_signal(acct: dict, signal_id: str) -> dict | None:
    for record in acct.get("signals") or []:
        if record.get("signal_id") == signal_id:
            return record
    return None


def _set_signal_status(record: dict, status: str, reason: str = "",
                       order_id: str | None = None) -> None:
    record["status"] = status
    record["reason"] = reason
    if order_id is not None:
        record["order_id"] = order_id
    record["updated_at"] = _now()


def _reject_signal(acct: dict, record: dict | None, signal_id: str, reason: str,
                   *, event: str = "signal_rejected") -> dict:
    if record is not None:
        _set_signal_status(record, "rejected", reason)
    _event(acct, event, signal_id=signal_id, reason=reason)
    return {"ok": False, "status": "rejected", "opened": False,
            "reason": reason, "signal_id": signal_id,
            "signal": record if record is not None else None}


def _process_signal_in_state(state: dict, acct: dict, name: str, signal: dict,
                             prices: dict | None, data_quality: dict | None,
                             now) -> dict:
    if not isinstance(signal, dict):
        return {"ok": False, "status": "rejected", "opened": False,
                "reason": "сигнал должен быть объектом"}
    snapshot = _freeze_snapshot(signal)
    if snapshot is None:
        return {"ok": False, "status": "rejected", "opened": False,
                "reason": "сигнал не сериализуется в неизменяемый снимок"}
    signal_id = str(snapshot.get("signal_id") or snapshot.get("id") or "").strip()
    if not signal_id:
        return {"ok": False, "status": "rejected", "opened": False,
                "reason": "signal_id обязателен"}
    # S5: every automatic signal belongs to a setup. Explicit snapshot
    # setup_id wins (multiple executions of one setup); otherwise derive a
    # stable id from signal_id so replayed signals stay identical.
    setup_id = (str(snapshot.get("setup_id") or "").strip()
                or f"setup:{signal_id}")
    existing = _find_signal(acct, signal_id)
    if existing is not None:
        stored = _freeze_snapshot(existing.get("snapshot"))
        if stored != snapshot:
            return {"ok": False, "status": "conflict", "opened": False,
                    "reason": "signal_id уже записан с другим неизменяемым снимком",
                    "signal_id": signal_id}
        if existing.get("status") == "opened":
            return {"ok": True, "status": "duplicate", "duplicate": True,
                    "opened": False, "signal_id": signal_id,
                    "order_id": existing.get("order_id"), "signal": existing}
        if existing.get("status") in TERMINAL_SIGNAL_STATUSES:
            return {"ok": False, "status": existing.get("status"),
                    "duplicate": True, "opened": False,
                    "reason": existing.get("reason") or "",
                    "signal_id": signal_id, "signal": existing}
        record = existing
        if not str(record.get("setup_id") or "").strip():
            record["setup_id"] = setup_id
    else:
        record = {
            "signal_id": signal_id, "setup_id": setup_id,
            "received_at": _now(),
            "snapshot": snapshot, "status": "pending", "reason": "",
            "order_id": None, "updated_at": _now(),
        }
        acct["signals"].append(record)

    now_ts = time.time() if now is None else _epoch(now)
    if now_ts is None or not math.isfinite(now_ts):
        return _reject_signal(acct, record, signal_id, "некорректное время обработки")

    sym = str(snapshot.get("symbol") or "").upper()
    side = str(snapshot.get("side") or "").lower()
    strategy = str(snapshot.get("strategy") or STRATEGY_BY_ACCOUNT[name]).strip().lower()
    if strategy != STRATEGY_BY_ACCOUNT[name]:
        return _reject_signal(
            acct, record, signal_id,
            f"стратегия {strategy} не соответствует счёту {name}")
    strategy_version = str(snapshot.get("strategy_version")
                           or STRATEGY_VERSIONS[strategy])

    bar_time = snapshot.get("bar_time")
    if not _num(bar_time) or bar_time <= 0:
        return _reject_signal(acct, record, signal_id,
                              "bar_time обязателен (время H1-свечи)")
    bar_time = float(bar_time)
    expires_raw = snapshot.get("expires_at")
    if expires_raw is None:
        expires_ts = bar_time + 3600.0 + SIGNAL_TTL_S
    else:
        expires_ts = _epoch(expires_raw)
    if expires_ts is None or not math.isfinite(expires_ts):
        return _reject_signal(acct, record, signal_id,
                              "expires_at некорректен")
    if now_ts >= expires_ts:
        _set_signal_status(record, "expired", "сигнал истёк до обработки")
        _event(acct, "signal_expired", signal_id=signal_id, symbol=sym, side=side)
        return {"ok": False, "status": "expired", "opened": False,
                "reason": record["reason"], "signal_id": signal_id, "signal": record}

    if not isinstance(data_quality, dict) or data_quality.get("ok") is not True:
        reason = "качество данных: " + str(
            (data_quality or {}).get("reason") if isinstance(data_quality, dict)
            else "нет подтверждения качества данных")
        return _reject_signal(acct, record, signal_id, reason)

    if str(data_quality.get("symbol") or "").upper() != sym:
        return _reject_signal(acct, record, signal_id,
                              "качество данных относится к другому символу")
    q_bar = data_quality.get("bar_time")
    q_price = data_quality.get("price")
    if not _num(q_bar) or not math.isfinite(float(q_bar)):
        return _reject_signal(acct, record, signal_id,
                              "в качестве данных нет времени завершённой H1-свечи")
    if not _num(q_price) or not math.isfinite(float(q_price)) or float(q_price) <= 0:
        return _reject_signal(acct, record, signal_id,
                              "в качестве данных нет валидной цены закрытой H1-свечи")
    q_bar, q_price = float(q_bar), float(q_price)
    if q_bar > bar_time:
        _set_signal_status(record, "missed",
                           "сигнал устарел: доступна более новая завершённая H1-свеча")
        _event(acct, "signal_missed", signal_id=signal_id, symbol=sym, side=side)
        return {"ok": False, "status": "missed", "opened": False,
                "reason": record["reason"], "signal_id": signal_id, "signal": record}
    if q_bar < bar_time:
        return _reject_signal(acct, record, signal_id,
                              "нет подтверждённой H1-свечи времени сигнала")

    entry, stop, tp = snapshot.get("entry"), snapshot.get("stop"), snapshot.get("tp")
    if not all(_num(v) for v in (entry, stop, tp)):
        return _reject_signal(acct, record, signal_id,
                              "entry/stop/tp обязательны и должны быть числами")
    entry, stop, tp = float(entry), float(stop), float(tp)
    if not math.isclose(entry, q_price, rel_tol=1e-9, abs_tol=1e-9):
        return _reject_signal(
            acct, record, signal_id,
            "entry сигнала не совпадает с ценой подтверждённой закрытой H1-свечи")

    effective_prices = _flat_prices(prices)
    if sym in effective_prices and not math.isclose(
            effective_prices[sym], q_price, rel_tol=1e-9, abs_tol=1e-9):
        return _reject_signal(
            acct, record, signal_id,
            "цены не совпадают с подтверждённой закрытой H1-свечой")
    effective_prices[sym] = q_price

    frozen_quality = _freeze_snapshot(data_quality)
    if frozen_quality is None:
        return _reject_signal(acct, record, signal_id,
                              "снимок качества данных не сериализуется")
    req = {
        "symbol": sym, "side": side, "entry": entry, "stop": stop, "tp": tp,
        "risk_pct": snapshot.get("risk_pct"),
        "hypothesis": str(snapshot.get("hypothesis") or ""),
        "hypothesis_source": "strategy",
        "plan_source": f"auto:{strategy}",
        "strategy": strategy, "strategy_version": strategy_version,
        "signal_id": signal_id, "signal": snapshot, "setup_id": setup_id,
        "data_quality": frozen_quality,
    }
    result, order = _open_in_state(state, req, effective_prices, name)
    if not result.get("ok") or order is None:
        reason = str(result.get("reason") or "вето Risk Engine")
        _set_signal_status(record, "rejected", reason)
        _event(acct, "signal_rejected", signal_id=signal_id, symbol=sym, side=side,
               reason=reason)
        return {"ok": False, "status": "rejected", "opened": False,
                "reason": reason, "signal_id": signal_id,
                "signal": record, "guard": result.get("guard")}
    _set_signal_status(record, "opened", "", order_id=order["id"])
    _event(acct, "signal_opened", signal_id=signal_id, order_id=order["id"],
           symbol=sym, side=side)
    return {"ok": True, "status": "opened", "opened": True,
            "signal_id": signal_id, "order": order, "signal": record}


def process_signal(signal: dict, prices: dict | None = None, *,
                   account: str | None = None,
                   data_quality: dict | None = None,
                   now: float | str | None = None,
                   enabled: bool | None = None) -> dict:
    """Paper-only автоматический вход по сигналу закрытой H1-свечи.

    Выключен по умолчанию. Не трогает брокеров/реальные деньги; проходит Risk
    Engine и требует подтверждённое качество данных. Дубликаты, истёкшие и
    пропущенные сигналы фиксируются без повторного открытия.
    """
    if not auto_paper_enabled(enabled):
        return {"ok": True, "status": "disabled", "enabled": False, "opened": False,
                "reason": f"автоматический paper lifecycle выключен ({PAPER_AUTO_ENV}=1)"}
    with LOCK:
        name = _account_name(account)
        state = load_state()
        acct = _account(state, name)
        result = _process_signal_in_state(state, acct, name, signal, prices,
                                          data_quality, now)
        save_state(state)
        # Additive opt-in telemetry: mirror the paper decision into the
        # append-only universal signal lifecycle registry. Never creates an
        # order, reserves capital, or changes any risk state.
        try:
            import liquidity_desk.core.signal_registry as reg
            if reg.enabled():
                rec = reg.record_paper_signal(signal, result,
                                              data_quality=data_quality)
                if rec is not None:
                    result["signal_registry_status"] = rec["status"]
        except ValueError as exc:
            result["signal_registry_error"] = str(exc)
        return result
