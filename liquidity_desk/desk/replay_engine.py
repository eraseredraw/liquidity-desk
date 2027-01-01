"""replay_engine.py — чистый движок тренажёра (bar replay) без сети и I/O.

Железные правила anti-leak: все производные (уровни/зоны/бот) считаются
только по видимым барам bars[:cursor+1]; ответы step/order/modify не содержат
баров правее cursor; вход market — open следующего бара, SL/TP stop-first.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import uuid
from datetime import datetime, timezone
from typing import Any

from liquidity_desk.desk import context as context_mod
from liquidity_desk.desk.grader import validate_bars
from liquidity_desk.desk.models import (
    iso_utc, parse_iso, symbol_meta, tf_seconds, utc_now,
)

SUPPORTED_TFS = ("15m", "1h", "4h", "1d")
MIN_WARMUP = 50
DEFAULT_WARMUP = 200
MIN_FUTURE_BARS = 20
DEFAULT_COST_R = 0.05
M15_RULES = ("orb_m15", "liquidity_sweep_m15", "bos_fvg_retest_m15",
             "ema_pullback_m15", "session_extreme_raid",
             "equal_highs_lows_sweep", "vwap_reclaim")
BOT_RULES = M15_RULES + ("d1_breakout",)
RULE_TFS = {r: ("15m",) for r in M15_RULES}
RULE_TFS["d1_breakout"] = ("1d",)
WINDOW_BY_RULE = {"orb_m15": 32, "liquidity_sweep_m15": 32,
                  "bos_fvg_retest_m15": 32, "ema_pullback_m15": 32,
                  "session_extreme_raid": 20, "equal_highs_lows_sweep": 24,
                  "vwap_reclaim": 24, "d1_breakout": 20}
BOT_RULE_NAMES = {
    "orb_m15": "ORB M15",
    "liquidity_sweep_m15": "Liquidity Sweep M15",
    "bos_fvg_retest_m15": "BOS + FVG Retest M15",
    "ema_pullback_m15": "EMA Pullback M15",
    "session_extreme_raid": "Рейд азиатского экстремума M15",
    "equal_highs_lows_sweep": "Свип равных хаёв/лоёв M15",
    "vwap_reclaim": "Возврат к VWAP M15",
    "d1_breakout": "D1 Donchian-20",
}


class ReplayError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def bars_hash(bars: list[dict]) -> str:
    payload = [[int(b["time"]), round(float(b["open"]), 8), round(float(b["high"]), 8),
                round(float(b["low"]), 8), round(float(b["close"]), 8)]
               for b in bars]
    return "sha256:" + hashlib.sha256(
        json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def fmt_bar(bar: dict) -> dict:
    return {
        "time": iso_utc(int(bar["time"])),
        "open": bar["open"], "high": bar["high"], "low": bar["low"],
        "close": bar["close"], "volume": bar.get("volume", 0.0),
    }


def _cost_for(symbol: str, entry: float, stop: float, days: float = 0.0) -> dict:
    try:
        from liquidity_desk.core.costs import cost_r
        c = cost_r(symbol, entry, stop, days=max(0.0, days))
        return {"cost_r": round(float(c.get("cost_r") or 0.0), 4),
                "measured": bool(c.get("measured")),
                "source": str(c.get("source") or "assumption")}
    except Exception:
        return {"cost_r": DEFAULT_COST_R, "measured": False,
                "source": "assumption-fallback"}


def _contract(symbol: str) -> float:
    try:
        from liquidity_desk.core.symbols import SYMBOLS
        return float((SYMBOLS.get(str(symbol).upper()) or {}).get("contract") or 1.0)
    except Exception:
        return 1.0


def _risk_unit(trade: dict, entry_fill: float) -> float:
    """Риск в цене по исходному стопу (не меняется при переносе в БУ)."""
    init_stop = trade.get("initial_stop")
    if init_stop is None:
        init_stop = trade.get("stop")
    planned = abs(float(trade.get("entry") or entry_fill) - float(init_stop))
    if planned > 0:
        return planned
    return max(abs(float(entry_fill) - float(trade.get("stop") or entry_fill)), 1e-9)


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _floor_lot(raw: float, step: float = 0.01) -> float:
    if not _num(raw) or raw <= 0:
        return 0.0
    return round(math.floor(float(raw) / step + 1e-9) * step, 2)


def levels_zones(visible: list[dict]) -> dict:
    """Уровни/зоны строго по видимым барам (никаких будущих баров)."""
    if len(visible) < 5:
        return {"levels": {"up": [], "down": []}, "zones": []}
    price = float(visible[-1]["close"])
    atr_vals = context_mod._atr_series(visible, 14)
    atr_val = atr_vals[-1] if atr_vals else None
    levels = context_mod._build_levels(visible, price, atr_val, [])
    zones = context_mod._build_zones(visible, price, atr_val)
    return {"levels": levels, "zones": zones}


def bot_signal(rule_id: str, visible: list[dict], symbol: str, tf: str) -> dict | None:
    """Решение бота на закрытии последнего видимого бара (без будущего).

    M15-детекторы вызываются с allow_last=True: паттерн на последнем закрытом
    баре допустим, вход — по open следующего бара (его считает forward/replay,
    здесь только сигнальный close и уровни по уже закрытым барам).
    """
    if not rule_id or rule_id not in BOT_RULES:
        return None
    if tf not in RULE_TFS.get(rule_id, ()):
        return None
    if len(visible) < MIN_WARMUP:
        return None
    if rule_id in M15_RULES:
        from liquidity_desk.research import m15_strategies as m15
        rows = [{"time": b["time"], "open": b["open"], "high": b["high"],
                 "low": b["low"], "close": b["close"],
                 "volume": float(b.get("volume") or 0.0)} for b in visible]
        detectors = {
            "orb_m15": m15.orb_m15,
            "liquidity_sweep_m15": m15.liquidity_sweep_m15,
            "bos_fvg_retest_m15": m15.bos_fvg_retest_m15,
            "ema_pullback_m15": m15.ema_pullback_m15,
            "session_extreme_raid": m15.session_extreme_raid,
            "equal_highs_lows_sweep": m15.equal_highs_lows_sweep,
            "vwap_reclaim": m15.vwap_reclaim,
        }
        fn = detectors.get(rule_id)
        if fn is None:
            return None
        try:
            events = fn(rows, allow_last=True)
        except Exception:
            return None
        ev = next((e for e in reversed(events)
                   if int(e.get("signal_bar", -1)) == len(visible) - 1), None)
        if not ev:
            return None
        side = int(ev.get("side") or 0)
        if side not in (1, -1):
            return None
        close = float(visible[-1]["close"])
        stop = float(ev["stop"])
        tp_r = float(ev.get("tp_r") or 2.0)
        risk = (close - stop) * side
        if risk <= 0 or tp_r <= 0:
            return None
        target = close + side * tp_r * risk
        return {"side": "long" if side == 1 else "short", "stop": stop,
                "target": target, "tp_r": tp_r, "entry": close,
                "window_bars": WINDOW_BY_RULE.get(rule_id, 32),
                "rule_id": rule_id, "rule_version": "1",
                "level": ev.get("level")}
    if rule_id == "d1_breakout":
        if tf != "1d":
            return None
        import pandas as pd
        from liquidity_desk.trading import d1_breakout
        rows = [{"ts": pd.to_datetime(int(b["time"]), unit="s", utc=True),
                 "open": float(b["open"]), "high": float(b["high"]),
                 "low": float(b["low"]), "close": float(b["close"]),
                 "volume": float(b.get("volume") or 0.0)} for b in visible]
        df = pd.DataFrame(rows).set_index("ts").sort_index()
        last_ts = int(visible[-1]["time"])
        now = datetime.fromtimestamp(last_ts + 86400 + 1, timezone.utc)
        try:
            sig = d1_breakout.compute_signal(df, symbol, now=now)
        except Exception:
            return None
        if not sig or int(sig.get("bar_time") or 0) != last_ts:
            return None
        side = 1 if sig.get("dir") == "buy" else -1
        close = float(visible[-1]["close"])
        stop = float(sig["sl"])
        tp_r = float(sig.get("rr") or d1_breakout.DEFAULTS["target_r"])
        risk = (close - stop) * side
        if risk <= 0 or tp_r <= 0:
            return None
        target = close + side * tp_r * risk
        return {"side": "long" if side == 1 else "short", "stop": stop,
                "target": target, "tp_r": tp_r, "entry": close,
                "window_bars": WINDOW_BY_RULE.get(rule_id, 20),
                "rule_id": rule_id, "rule_version": "1"}
    return None


def compute_stats(trades: list[dict], settings: dict) -> dict:
    def _bucket(items: list[dict]) -> dict:
        closed = [t for t in items if t.get("status") == "closed" and _num(t.get("r"))]
        ordered = sorted(closed, key=lambda t: str(t.get("closed_at_utc") or ""))
        rs = [float(t["r"]) for t in ordered]
        wins = sum(1 for r in rs if r > 0)
        equity = peak = 0.0
        dd = 0.0
        streak = best = 0
        for r in rs:
            equity += r
            peak = max(peak, equity)
            dd = min(dd, equity - peak)
            if r > 0:
                streak = 0
            else:
                streak += 1
                best = max(best, streak)
        risk_pct = float(settings.get("risk_pct") or 0.5)
        pnl_pct = sum(float(t["r"]) * risk_pct / 100.0 * float(t.get("size_r") or 1.0)
                      for t in ordered)
        mfe = [float(t["mfe_r"]) for t in ordered if _num(t.get("mfe_r"))]
        mae = [float(t["mae_r"]) for t in ordered if _num(t.get("mae_r"))]
        return {
            "trades": len(items),
            "closed": len(closed),
            "open": sum(1 for t in items if t.get("status") in ("open", "pending")),
            "wins": wins,
            "win_rate": round(wins / len(closed), 4) if closed else None,
            "avg_r": round(sum(rs) / len(rs), 4) if rs else None,
            "sum_r": round(sum(rs), 4) if rs else 0.0,
            "pnl_pct": round(pnl_pct, 4) if closed else None,
            "max_dd_r": round(dd, 4),
            "max_losing_streak": best,
            "mfe_avg_r": round(sum(mfe) / len(mfe), 4) if mfe else None,
            "mae_avg_r": round(sum(mae) / len(mae), 4) if mae else None,
            "preliminary": len(closed) < 30,
        }

    user_trades = [t for t in trades if t.get("source") != "bot"]
    bot_trades = [t for t in trades if t.get("source") == "bot"]
    user = _bucket(user_trades)
    bot = _bucket(bot_trades)
    peeked = any(bool(t.get("peeked")) for t in trades)
    return {"user": user, "bot": bot, "clean": not peeked, "peeked": peeked,
            "preliminary": bool(user["preliminary"] and bot["preliminary"])}


def _event(session: dict, kind: str, cursor: int, data: dict | None = None,
           now: Any = None) -> None:
    events = session.setdefault("events", [])
    events.append({"at_utc": iso_utc(now or utc_now()), "kind": kind,
                   "cursor": int(cursor), "data": data or {}})
    if len(events) > 500:
        session["events"] = events[-500:]


def create_session(symbol: str, tf: str, bars: list[dict], *,
                   start_at_utc: str | None = None, random_start: bool = False,
                   warmup_bars: int = DEFAULT_WARMUP, start_equity: float = 1000.0,
                   risk_pct: float = 0.5, bot_rule_id: str | None = None,
                   seed: int | None = None, provider: str | None = None,
                   source: str = "cache", now: Any = None) -> dict:
    sym = str(symbol or "").upper()
    tf = str(tf or "").lower()
    if tf not in SUPPORTED_TFS:
        raise ReplayError(400, "bad_request", f"неподдерживаемый ТФ: {tf}")
    try:
        warmup = max(MIN_WARMUP, int(warmup_bars if warmup_bars is not None else DEFAULT_WARMUP))
    except (TypeError, ValueError):
        raise ReplayError(400, "bad_request", "warmup_bars должен быть числом")
    if not _num(risk_pct) or not (0 < float(risk_pct) <= 10):
        raise ReplayError(400, "bad_request", "risk_pct должен быть в (0, 10]")
    if not _num(start_equity) or float(start_equity) <= 0:
        raise ReplayError(400, "bad_request", "start_equity должна быть > 0")
    if bot_rule_id is not None:
        bot_rule_id = str(bot_rule_id)
        if bot_rule_id not in BOT_RULES:
            raise ReplayError(400, "bad_request", f"неизвестное правило бота: {bot_rule_id}")
        if tf not in RULE_TFS.get(bot_rule_id, ()):
            raise ReplayError(400, "bad_request",
                              f"правило {bot_rule_id} недоступно на ТФ {tf}")
    clean = validate_bars(bars)
    need = warmup + MIN_FUTURE_BARS
    if len(clean) < need:
        raise ReplayError(
            422, "insufficient_history",
            f"Доступно {len(clean)} баров, нужно минимум {need} — "
            "выберите другой ТФ или инструмент")
    total = len(clean)
    seed_used = None
    if start_at_utc:
        dt = parse_iso(start_at_utc)
        if dt is None:
            raise ReplayError(400, "bad_request", "start_at_utc не разбирается")
        ts = dt.timestamp()
        idx = next((i for i, b in enumerate(clean) if int(b["time"]) >= ts), None)
        if idx is None:
            raise ReplayError(400, "bad_request", "start_at_utc позже последнего бара")
        cursor = max(warmup, min(idx, total - MIN_FUTURE_BARS - 1))
    elif random_start:
        seed_used = int(seed) if _num(seed) else random.randint(0, 2 ** 31 - 1)
        rng = random.Random(seed_used)
        cursor = rng.randint(warmup, total - MIN_FUTURE_BARS - 1)
    else:
        cursor = warmup
    now_dt = utc_now(now)
    meta = symbol_meta(sym)
    cost_meta = _cost_for(sym, 100.0, 99.0)
    session = {
        "id": f"rps_{now_dt.strftime('%Y%m%dT%H%M%SZ')}_{sym}_{tf}_{uuid.uuid4().hex[:4]}",
        "created_at_utc": iso_utc(now_dt),
        "updated_at_utc": iso_utc(now_dt),
        "status": "active",
        "symbol": sym, "tf": tf, "precision": meta["precision"],
        "data": {
            "provider": provider, "source": source,
            "bars_total": total, "start_index": cursor, "cursor": cursor,
            "warmup_bars": warmup,
            "first_bar_utc": iso_utc(int(clean[0]["time"])),
            "last_bar_utc": iso_utc(int(clean[-1]["time"])),
            "cursor_bar_utc": iso_utc(int(clean[cursor]["time"])),
            "data_hash": bars_hash(clean),
        },
        "settings": {
            "start_equity": float(start_equity), "risk_pct": float(risk_pct),
            "currency": "USD", "cost_r": cost_meta["cost_r"],
            "costs_measured": cost_meta["measured"],
            "costs_source": cost_meta["source"],
            "bot_enabled": bool(bot_rule_id), "bot_rule_id": bot_rule_id,
            "bot_seed": seed_used, "auto_be": False,
        },
        "trades": [],
        "bot": {"rule_id": bot_rule_id, "rule_version": "1", "status": "probation",
                "trades": [], "last_eval_bar_utc": None},
        "stats": compute_stats([], {"risk_pct": float(risk_pct)}),
        "revealed": False, "revealed_at_utc": None,
        "events": [],
    }
    _event(session, "start", cursor, {"warmup_bars": warmup,
                                      "seed": seed_used}, now=now_dt)
    return session


def _new_trade(session: dict, *, source: str, side: str, type_: str,
               entry: float, stop: float, target: float, size_r: float,
               expires_bars: int, now: Any = None, rule_id: str | None = None,
               window_bars: int | None = None, note: str = "") -> dict:
    cursor = int(session["data"]["cursor"])
    entry = float(entry)
    stop = float(stop)
    target = float(target)
    dir_sign = 1 if side == "long" else -1
    risk_unit = abs(entry - stop)
    rr = round(abs(target - entry) / risk_unit, 4) if risk_unit > 0 else None
    risk_pct = float(session["settings"].get("risk_pct") or 0.5)
    equity = float(session["settings"].get("start_equity") or 1000.0)
    risk_money = round(equity * risk_pct / 100.0 * float(size_r), 4)
    lots = _floor_lot(risk_money / (risk_unit * _contract(session["symbol"]))) \
        if risk_unit > 0 else 0.0
    trades = session.setdefault("trades", [])
    num = 1
    for t in trades:
        try:
            num = max(num, int(str(t.get("id") or "trd_0").split("_")[-1]) + 1)
        except ValueError:
            pass
    bars = session.get("_visible") if isinstance(session.get("_visible"), list) else []
    created_bar = iso_utc(int(bars[-1]["time"])) if bars else session["data"].get("cursor_bar_utc")
    trade = {
        "id": f"trd_{num}", "source": source, "rule_id": rule_id,
        "created_at_utc": iso_utc(now or utc_now()),
        "created_bar_utc": created_bar,
        "side": side, "type": type_, "entry": entry, "entry_fill": None,
        "fill_bar_utc": None, "stop": stop, "initial_stop": stop,
        "target": target, "target2": None,
        "size_r": float(size_r), "risk_money": risk_money, "lots": lots,
        "rr": rr, "expires_bars": int(expires_bars),
        "expires_at_bar": cursor + int(expires_bars),
        "be_moved": False, "be_at_bar_utc": None,
        "status": "pending", "mfe_r": 0.0, "mae_r": 0.0, "mfe_mae_bars": 0,
        "bars_held": 0, "window_bars": window_bars,
        "exit": None, "r": None, "r_gross": None, "cost_r": None,
        "closed_at_utc": None, "close_reason": None,
        "note": note, "peeked": False,
    }
    trades.append(trade)
    return trade


def place_order(session: dict, req: dict, visible: list[dict], *,
                now: Any = None) -> dict:
    if session.get("revealed"):
        raise ReplayError(409, "session_revealed", "Сессия с подсмотром: торговля запрещена")
    if session.get("status") != "active":
        raise ReplayError(409, "session_finished", "Сессия завершена")
    if not visible:
        raise ReplayError(409, "no_bars", "Нет видимых баров")
    if not isinstance(req, dict):
        raise ReplayError(400, "bad_request", "тело заявки должно быть объектом")
    side = str(req.get("side") or "").lower()
    type_ = str(req.get("type") or "").lower()
    if side not in ("long", "short"):
        raise ReplayError(400, "bad_request", "side должен быть long|short")
    if type_ not in ("market", "limit", "stop"):
        raise ReplayError(400, "bad_request", "type должен быть market|limit|stop")
    close = float(visible[-1]["close"])
    entry = close if type_ == "market" else req.get("entry")
    if not _num(entry) or float(entry) <= 0:
        raise ReplayError(400, "bad_request", "entry обязателен для limit/stop")
    entry = float(entry)
    stop = req.get("stop")
    target = req.get("target")
    if not _num(stop) or not _num(target) or float(stop) <= 0 or float(target) <= 0:
        raise ReplayError(400, "bad_request", "stop и target обязательны и > 0")
    stop, target = float(stop), float(target)
    if side == "long" and not (stop < entry < target):
        raise ReplayError(400, "bad_request", "для long нужно stop < entry < target")
    if side == "short" and not (target < entry < stop):
        raise ReplayError(400, "bad_request", "для short нужно target < entry < stop")
    size_r = req.get("size_r", 1.0)
    if not _num(size_r) or not (0.25 <= float(size_r) <= 10):
        raise ReplayError(400, "bad_request", "size_r должен быть в [0.25, 10]")
    expires_bars = req.get("expires_bars", 8)
    if not isinstance(expires_bars, int) or isinstance(expires_bars, bool) \
            or not (1 <= expires_bars <= 100):
        raise ReplayError(400, "bad_request", "expires_bars должен быть 1..100")
    session["_visible"] = visible
    trade = _new_trade(session, source="user", side=side, type_=type_,
                       entry=entry, stop=stop, target=target, size_r=float(size_r),
                       expires_bars=expires_bars, now=now,
                       note=str(req.get("note") or "")[:200])
    session.pop("_visible", None)
    _event(session, "order_open", session["data"]["cursor"],
           {"trade_id": trade["id"], "side": side, "type": type_}, now=now)
    session["stats"] = compute_stats(session["trades"], session["settings"])
    session["updated_at_utc"] = iso_utc(now or utc_now())
    return {"trade": trade, "stats": session["stats"],
            "positions": positions(session), "warnings": []}


def positions(session: dict) -> list[dict]:
    return [t for t in session.get("trades", [])
            if t.get("status") in ("open", "pending")]


def _close_trade(session: dict, trade: dict, price: float, reason: str,
                 bar: dict, cursor: int, now: Any = None) -> None:
    entry_fill = float(trade.get("entry_fill") or trade.get("entry") or price)
    risk_unit = _risk_unit(trade, entry_fill)
    dir_sign = 1 if trade.get("side") == "long" else -1
    r_gross = dir_sign * (float(price) - entry_fill) / risk_unit
    tf_s = tf_seconds(session.get("tf"))
    days = max(0.0, (int(trade.get("bars_held") or 0) * tf_s) / 86400.0)
    cost = _cost_for(session.get("symbol") or "", entry_fill, float(trade["stop"]), days)
    r_net = round(r_gross - cost["cost_r"], 4)
    now_iso = iso_utc(now or utc_now())
    trade.update({
        "status": "closed",
        "r": r_net, "r_gross": round(r_gross, 4),
        "cost_r": cost["cost_r"], "costs_measured": cost["measured"],
        "costs_source": cost["source"],
        "closed_at_utc": now_iso, "close_reason": reason,
        "exit": {
            "price": round(float(price), 8),
            "bar_utc": iso_utc(int(bar["time"])),
            "at_utc": now_iso, "reason": reason,
            "r_gross": round(r_gross, 4), "r": r_net,
            "cost_r": cost["cost_r"],
            "mfe_r": trade.get("mfe_r"), "mae_r": trade.get("mae_r"),
            "bars_held": int(trade.get("bars_held") or 0),
        },
    })
    if trade.get("source") == "bot":
        session.setdefault("bot", {}).setdefault("trades", []).append(trade)
    _event(session, "close", cursor,
           {"trade_id": trade.get("id"), "reason": reason, "r": r_net}, now=now)


def _process_bar(session: dict, bars: list[dict], cursor: int, *,
                 now: Any = None) -> dict:
    bar = bars[cursor]
    high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
    fills, closed, cancelled, warnings = [], [], [], []
    settings = session.get("settings") or {}
    # 1) pending -> fill/expire
    for t in session.get("trades", []):
        if t.get("status") != "pending":
            continue
        if cursor > int(t.get("expires_at_bar") or 0):
            t["status"] = "expired"
            t["close_reason"] = "expired"
            cancelled.append(t)
            _event(session, "cancel", cursor, {"trade_id": t["id"], "reason": "expired"}, now=now)
            continue
        side = t.get("side")
        type_ = t.get("type")
        entry = float(t["entry"])
        fill = None
        if type_ == "market":
            fill = float(bar["open"])
        elif type_ == "limit":
            if side == "long" and low <= entry:
                fill = min(entry, float(bar["open"]))
            elif side == "short" and high >= entry:
                fill = max(entry, float(bar["open"]))
        elif type_ == "stop":
            if side == "long" and high >= entry:
                fill = max(float(bar["open"]), entry)
            elif side == "short" and low <= entry:
                fill = min(float(bar["open"]), entry)
        if fill is not None:
            t["entry_fill"] = round(fill, 8)
            t["fill_bar_utc"] = iso_utc(int(bar["time"]))
            t["status"] = "open"
            fills.append({"trade_id": t["id"], "price": t["entry_fill"],
                          "bar_utc": t["fill_bar_utc"], "source": t.get("source")})
            _event(session, "order_fill", cursor,
                   {"trade_id": t["id"], "price": t["entry_fill"]}, now=now)
    # 2) open positions: MFE/MAE, BE, stop-first, target, timeout
    for t in session.get("trades", []):
        if t.get("status") != "open":
            continue
        entry_fill = float(t["entry_fill"])
        risk_unit = _risk_unit(t, entry_fill)
        side = t.get("side")
        dir_sign = 1 if side == "long" else -1
        if side == "long":
            fav = (high - entry_fill) / risk_unit
            adv = (low - entry_fill) / risk_unit
        else:
            fav = (entry_fill - low) / risk_unit
            adv = (entry_fill - high) / risk_unit
        t["mfe_r"] = round(max(float(t.get("mfe_r") or 0.0), fav), 4)
        t["mae_r"] = round(min(float(t.get("mae_r") or 0.0), adv), 4)
        t["mfe_mae_bars"] = int(t.get("mfe_mae_bars") or 0) + 1
        t["bars_held"] = int(t.get("bars_held") or 0) + 1
        auto_be = bool(settings.get("auto_be")) or (
            t.get("source") == "bot" and bool(settings.get("bot_auto_be", True)))
        if auto_be and not t.get("be_moved") and t["mfe_r"] >= 1.0:
            t["stop"] = entry_fill
            t["be_moved"] = True
            t["be_at_bar_utc"] = iso_utc(int(bar["time"]))
            _event(session, "be", cursor, {"trade_id": t["id"], "stop": entry_fill}, now=now)
        stop = float(t["stop"])
        target = float(t["target"])
        exit_price = None
        reason = None
        if side == "long":
            if low <= stop:
                exit_price, reason = stop, ("be" if t.get("be_moved") and stop >= entry_fill else "sl")
            elif high >= target:
                exit_price, reason = target, "tp"
        else:
            if high >= stop:
                exit_price, reason = stop, ("be" if t.get("be_moved") and stop <= entry_fill else "sl")
            elif low <= target:
                exit_price, reason = target, "tp"
        if exit_price is None and t.get("window_bars") and \
                int(t.get("bars_held") or 0) >= int(t["window_bars"]):
            exit_price, reason = close, "timeout"
        if exit_price is not None:
            _close_trade(session, t, exit_price, reason, bar, cursor, now=now)
            closed.append(t)
    # 3) bot decision on close of visible bar
    new_action = None
    bot = session.get("bot") or {}
    rule_id = settings.get("bot_rule_id")
    if settings.get("bot_enabled") and rule_id:
        visible = bars[:cursor + 1]
        bot["last_eval_bar_utc"] = iso_utc(int(bar["time"]))
        has_bot_open = any(t.get("source") == "bot" and t.get("status") in ("open", "pending")
                           for t in session.get("trades", []))
        if not has_bot_open and cursor < len(bars) - 1:
            sig = bot_signal(str(rule_id), visible, session["symbol"], session["tf"])
            if sig:
                session["_visible"] = visible
                trade = _new_trade(
                    session, source="bot", side=sig["side"], type_="market",
                    entry=sig["entry"], stop=sig["stop"], target=sig["target"],
                    size_r=1.0, expires_bars=1, now=now, rule_id=sig["rule_id"],
                    window_bars=sig.get("window_bars"),
                    note=f"бот {BOT_RULE_NAMES.get(sig['rule_id'], sig['rule_id'])}")
                session.pop("_visible", None)
                trade["rule_version"] = sig.get("rule_version") or "1"
                new_action = {"type": "order_created", "trade_id": trade["id"],
                              "rule_id": sig["rule_id"], "side": sig["side"],
                              "stop": sig["stop"], "target": sig["target"]}
                _event(session, "order_open", cursor,
                       {"trade_id": trade["id"], "source": "bot",
                        "rule_id": sig["rule_id"]}, now=now)
    return {"fills": fills, "closed": closed, "cancelled": cancelled,
            "warnings": warnings, "new_action": new_action}


def step_session(session: dict, bars: list[dict], count: int = 1, *,
                 now: Any = None, expected_cursor: int | None = None) -> dict:
    if session.get("revealed"):
        raise ReplayError(409, "session_revealed", "Сессия с подсмотром: торговля запрещена")
    if session.get("status") != "active":
        raise ReplayError(409, "session_finished", "Сессия завершена")
    cursor = int(session["data"]["cursor"])
    if expected_cursor is not None and int(expected_cursor) != cursor:
        raise ReplayError(409, "cursor_conflict",
                          f"cursor изменился: ожидался {expected_cursor}, текущий {cursor}")
    if count is None:
        count = 1
    try:
        count = int(count)
    except (TypeError, ValueError):
        raise ReplayError(400, "bad_request", "count должен быть числом")
    if count < 1 or count > 10:
        raise ReplayError(400, "bad_request", "count должен быть 1..10")
    total = len(bars)
    new_bars, fills, closed, cancelled, warnings = [], [], [], [], []
    new_action = None
    steps = max(0, min(count, total - 1 - cursor))
    for _ in range(steps):
        cursor += 1
        session["data"]["cursor"] = cursor
        session["data"]["cursor_bar_utc"] = iso_utc(int(bars[cursor]["time"]))
        new_bars.append(fmt_bar(bars[cursor]))
        res = _process_bar(session, bars, cursor, now=now)
        fills.extend(res["fills"])
        closed.extend(res["closed"])
        cancelled.extend(res["cancelled"])
        warnings.extend(res["warnings"])
        if res["new_action"]:
            new_action = res["new_action"]
        _event(session, "step", cursor, {}, now=now)
    finished = False
    if cursor >= total - 1 and session.get("status") == "active":
        last = bars[-1]
        for t in session.get("trades", []):
            if t.get("status") == "open":
                _close_trade(session, t, float(last["close"]), "data_end", last, cursor, now=now)
                closed.append(t)
            elif t.get("status") == "pending":
                t["status"] = "cancelled"
                t["close_reason"] = "data_end"
                cancelled.append(t)
        session["status"] = "finished"
        _event(session, "finish", cursor, {"reason": "data_end"}, now=now)
        finished = True
    session["stats"] = compute_stats(session.get("trades", []), session.get("settings", {}))
    session["updated_at_utc"] = iso_utc(now or utc_now())
    visible = bars[:cursor + 1]
    lz = levels_zones(visible)
    return {
        "bars": new_bars, "fills": fills, "closed": closed, "cancelled": cancelled,
        "positions": positions(session), "stats": session["stats"],
        "bot": {"trades": [t for t in session.get("trades", [])
                           if t.get("source") == "bot"],
                "new_action": new_action,
                "rule_id": (session.get("bot") or {}).get("rule_id"),
                "status": (session.get("bot") or {}).get("status")},
        "levels": lz["levels"], "zones": lz["zones"],
        "cursor": cursor, "cursor_bar_utc": session["data"]["cursor_bar_utc"],
        "can_step": session.get("status") == "active" and cursor < total - 1,
        "finished": finished, "warnings": warnings,
    }


def modify_trade(session: dict, trade_id: str, action: str, visible: list[dict],
                 *, stop: float | None = None, target: float | None = None,
                 now: Any = None) -> dict:
    if session.get("revealed"):
        raise ReplayError(409, "session_revealed", "Сессия с подсмотром: торговля запрещена")
    if session.get("status") != "active":
        raise ReplayError(409, "session_finished", "Сессия завершена")
    trade = next((t for t in session.get("trades", [])
                  if t.get("id") == trade_id), None)
    if trade is None:
        raise ReplayError(404, "not_found", f"сделка не найдена: {trade_id}")
    if not visible:
        raise ReplayError(409, "no_bars", "Нет видимых баров")
    close = float(visible[-1]["close"])
    cursor = int(session["data"]["cursor"])
    action = str(action or "").lower()
    if action == "be":
        if trade.get("status") != "open" or not (float(trade.get("mfe_r") or 0) >= 1.0):
            raise ReplayError(409, "be_not_available", "БУ доступен после +1R")
        entry_fill = float(trade.get("entry_fill") or trade.get("entry"))
        trade["stop"] = entry_fill
        trade["be_moved"] = True
        trade["be_at_bar_utc"] = iso_utc(int(visible[-1]["time"]))
        _event(session, "be", cursor, {"trade_id": trade_id, "stop": entry_fill}, now=now)
    elif action == "close":
        if trade.get("status") != "open":
            raise ReplayError(409, "bad_request", "закрыть можно только открытую сделку")
        _close_trade(session, trade, close, "manual", visible[-1], cursor, now=now)
    elif action == "cancel":
        if trade.get("status") != "pending":
            raise ReplayError(409, "bad_request", "отменить можно только pending-заявку")
        trade["status"] = "cancelled"
        trade["close_reason"] = "cancelled"
        _event(session, "cancel", cursor, {"trade_id": trade_id, "reason": "cancelled"}, now=now)
    elif action in ("move_stop", "move_target"):
        if trade.get("status") not in ("open", "pending"):
            raise ReplayError(409, "bad_request", "сделка не активна")
        side = trade.get("side")
        if action == "move_stop":
            if not _num(stop) or float(stop) <= 0:
                raise ReplayError(400, "bad_request", "stop обязателен")
            new_stop = float(stop)
            old_stop = float(trade["stop"])
            entry = float(trade.get("entry_fill") or trade.get("entry"))
            if side == "long":
                if not (new_stop < close and new_stop >= entry and new_stop >= old_stop):
                    raise ReplayError(400, "bad_request",
                                      "long stop: entry <= new stop < close и только в прибыль")
            else:
                if not (new_stop > close and new_stop <= entry and new_stop <= old_stop):
                    raise ReplayError(400, "bad_request",
                                      "short stop: close < new stop <= entry и только в прибыль")
            trade["stop"] = new_stop
            _event(session, "stop_moved", cursor, {"trade_id": trade_id, "stop": new_stop}, now=now)
        else:
            if not _num(target) or float(target) <= 0:
                raise ReplayError(400, "bad_request", "target обязателен")
            new_target = float(target)
            stop_p = float(trade["stop"])
            if side == "long":
                if not (new_target > close and new_target > stop_p):
                    raise ReplayError(400, "bad_request", "long target должен быть > close")
            else:
                if not (new_target < close and new_target < stop_p):
                    raise ReplayError(400, "bad_request", "short target должен быть < close")
            trade["target"] = new_target
            risk_unit = _risk_unit(trade, float(trade.get("entry_fill") or trade.get("entry")))
            trade["rr"] = round(abs(new_target - float(trade.get("entry_fill") or trade.get("entry")))
                                / risk_unit, 4) if risk_unit > 0 else None
            _event(session, "target_moved", cursor,
                   {"trade_id": trade_id, "target": new_target}, now=now)
    else:
        raise ReplayError(400, "bad_request", f"неизвестное действие: {action}")
    session["stats"] = compute_stats(session.get("trades", []), session.get("settings", {}))
    session["updated_at_utc"] = iso_utc(now or utc_now())
    return {"trade": trade, "stats": session["stats"],
            "positions": positions(session), "warnings": []}


def reveal_session(session: dict, bars: list[dict], *, count: Any = "all",
                   confirm: bool = False, now: Any = None) -> dict:
    if not confirm:
        raise ReplayError(400, "bad_request", "нужно подтверждение confirm=true")
    if session.get("status") == "finished" and session.get("revealed"):
        raise ReplayError(409, "session_revealed", "Будущее уже раскрыто")
    if positions(session):
        raise ReplayError(409, "position_open",
                          "Закройте позицию и отмените заявки, прежде чем раскрывать будущее")
    cursor = int(session["data"]["cursor"])
    future = bars[cursor + 1:]
    if count != "all":
        try:
            n = int(count)
            if n > 0:
                future = future[:n]
        except (TypeError, ValueError):
            raise ReplayError(400, "bad_request", "bars должен быть 'all' или числом")
    session["revealed"] = True
    session["revealed_at_utc"] = iso_utc(now or utc_now())
    session["peeked"] = True
    session["status"] = "finished"
    for t in session.get("trades", []):
        t["peeked"] = True
    _event(session, "reveal", cursor, {"bars": len(future)}, now=now)
    session["stats"] = compute_stats(session.get("trades", []), session.get("settings", {}))
    session["updated_at_utc"] = iso_utc(now or utc_now())
    return {
        "future_bars": [fmt_bar(b) for b in future],
        "banner": "Будущее раскрыто — сессия помечена «с подсмотром» и не входит в чистую статистику",
        "stats": session["stats"], "revealed": True, "peeked": True,
    }


def finish_session(session: dict, bars: list[dict], *, now: Any = None) -> dict:
    cursor = int(session["data"]["cursor"])
    last = bars[cursor] if bars else None
    if last is not None:
        for t in session.get("trades", []):
            if t.get("status") == "open":
                _close_trade(session, t, float(last["close"]), "manual", last, cursor, now=now)
            elif t.get("status") == "pending":
                t["status"] = "cancelled"
                t["close_reason"] = "cancelled"
    session["status"] = "finished"
    _event(session, "finish", cursor, {}, now=now)
    session["stats"] = compute_stats(session.get("trades", []), session.get("settings", {}))
    session["updated_at_utc"] = iso_utc(now or utc_now())
    user = session["stats"]["user"]
    if user["closed"]:
        wr = f"{round((user['win_rate'] or 0) * 100)}%"
        summary = (f"Сессия завершена: {user['closed']} сделок · {wr} · "
                   f"{user['sum_r']:+.2f}R · max DD {user['max_dd_r']:.2f}R")
    else:
        summary = "Сессия завершена: сделок нет"
    if session.get("peeked"):
        summary += " · с подсмотром (не входит в чистую статистику)"
    return {"stats": session["stats"], "summary_text": summary,
            "session_status": session["status"]}


def _public_data(session: dict) -> dict:
    data = dict(session.get("data") or {})
    data.pop("last_bar_utc", None)
    return data


def session_header(session: dict) -> dict:
    data = _public_data(session)
    stats = session.get("stats") or compute_stats(session.get("trades", []),
                                                 session.get("settings", {}))
    return {
        "id": session.get("id"), "created_at_utc": session.get("created_at_utc"),
        "updated_at_utc": session.get("updated_at_utc"),
        "status": session.get("status"), "symbol": session.get("symbol"),
        "tf": session.get("tf"), "precision": session.get("precision"),
        "cursor": data.get("cursor"), "bars_total": data.get("bars_total"),
        "cursor_bar_utc": data.get("cursor_bar_utc"),
        "stats": stats, "revealed": bool(session.get("revealed")),
        "peeked": bool(session.get("peeked")),
        "preliminary": bool(stats.get("preliminary")),
        "settings": session.get("settings"),
        "data": data,
    }


def public_session(session: dict) -> dict:
    out = {k: v for k, v in session.items() if not k.startswith("_")}
    if isinstance(out.get("data"), dict):
        out["data"] = _public_data(session)
    return out


def aggregate_journal(entries: list[dict], *, include_peeked: bool = False,
                      symbol: str | None = None, tf: str | None = None,
                      rule_id: str | None = None, period_days: int | None = None,
                      now: Any = None) -> dict:
    now_dt = utc_now(now)
    cutoff = now_dt.timestamp() - period_days * 86400 if period_days else None
    rows = []
    for e in entries:
        if not include_peeked and e.get("peeked"):
            continue
        if symbol and str(e.get("symbol") or "").upper() != symbol.upper():
            continue
        if tf and str(e.get("tf") or "").lower() != tf.lower():
            continue
        if rule_id and str(e.get("rule_id") or "") != rule_id:
            continue
        if cutoff is not None:
            dt = parse_iso(e.get("closed_at_utc"))
            if dt is None or dt.timestamp() < cutoff:
                continue
        rows.append(e)

    def _bucket(items: list[dict]) -> dict:
        rs = [float(x["r"]) for x in items if _num(x.get("r"))]
        wins = sum(1 for r in rs if r > 0)
        ordered = sorted(items, key=lambda x: str(x.get("closed_at_utc") or ""))
        equity = peak = 0.0
        dd = 0.0
        streak = best = 0
        for x in ordered:
            if not _num(x.get("r")):
                continue
            r = float(x["r"])
            equity += r
            peak = max(peak, equity)
            dd = min(dd, equity - peak)
            if r > 0:
                streak = 0
            else:
                streak += 1
                best = max(best, streak)
        mfe = [float(x["mfe_r"]) for x in items if _num(x.get("mfe_r"))]
        mae = [float(x["mae_r"]) for x in items if _num(x.get("mae_r"))]
        return {
            "trades": len(items),
            "win_rate": round(wins / len(rs), 4) if rs else None,
            "avg_r": round(sum(rs) / len(rs), 4) if rs else None,
            "sum_r": round(sum(rs), 4) if rs else 0.0,
            "max_dd_r": round(dd, 4),
            "max_losing_streak": best,
            "mfe_avg_r": round(sum(mfe) / len(mfe), 4) if mfe else None,
            "mae_avg_r": round(sum(mae) / len(mae), 4) if mae else None,
            "preliminary": len(rs) < 30,
        }

    user = _bucket([e for e in rows if e.get("source") != "bot"])
    bot = _bucket([e for e in rows if e.get("source") == "bot"])
    by_rule_map: dict[str, list[dict]] = {}
    for e in rows:
        if e.get("source") == "bot" and e.get("rule_id"):
            by_rule_map.setdefault(str(e["rule_id"]), []).append(e)
    try:
        from liquidity_desk.desk import rulebook as rulebook_mod
        book = {r["id"]: r for r in rulebook_mod.get_rulebook([])["rules"]}
    except Exception:
        book = {}
    by_rule = []
    for rid, items in sorted(by_rule_map.items()):
        b = _bucket(items)
        by_rule.append({"rule_id": rid, "n": b["trades"],
                        "win_rate": b["win_rate"], "avg_r": b["avg_r"],
                        "status": (book.get(rid) or {}).get("status", "probation")})
    caveats = ["Тренировка на истории — не доказательство края"]
    if user["preliminary"] or bot["preliminary"]:
        caveats.append(f"n={user['trades']} < 30 — предварительно")
    return {"user": user, "bot": bot, "by_rule": by_rule,
            "caveats": caveats, "generated_at_utc": iso_utc(now_dt)}
