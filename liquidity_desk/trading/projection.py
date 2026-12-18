"""projection.py — forward scenario map: куда может уйти цена и где открываться.

Это НЕ исторический сигнал и НЕ исполненный ордер. Слой намеренно смотрит
вперёд от последнего прогноза: берёт условные зоны разворота (reversal_zones)
и считает для каждой сценарий входа — уровень касания, сторону, SL/TP по
буферам SYMBOL_PARAMS и RR. Заполняется только по уже зафиксированному
прогнозу; в бэктест/факт-стрелки не попадает и маркируется ``kind: "projection"``.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone


def _params_for(symbol: str, params_map: dict | None = None) -> dict:
    if params_map and symbol in params_map:
        return params_map[symbol]
    try:
        from liquidity_desk.trading.strategy import SYMBOL_PARAMS
        return SYMBOL_PARAMS.get(symbol) or {}
    except Exception:
        return {}


def _horizon_at(record: dict) -> str | None:
    start = (record.get("forecast_at") or record.get("snapshot_at")
             or record.get("created_at"))
    if not start:
        return None
    try:
        ts = datetime.fromisoformat(str(start).replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    hours = float(record.get("forecast_horizon_hours")
                  or record.get("horizon_hours") or 36)
    return (ts + timedelta(hours=hours)).isoformat()


def conditional_entry(symbol: str, zone: dict, opposite_level: float | None,
                      price: float | None, params: dict | None = None) -> dict | None:
    level = zone.get("level")
    direction = zone.get("direction_after_touch")
    if not isinstance(level, (int, float)) or direction not in ("up", "down"):
        return None
    level = float(level)
    p = params if params is not None else _params_for(symbol)
    sl_buf = float(p.get("sl_buf", 0.995))
    tp_buf = float(p.get("tp_buf", 1.005))
    side = "long" if direction == "up" else "short"
    if side == "long":
        sl = level * sl_buf
        tp = (float(opposite_level) * tp_buf
              if isinstance(opposite_level, (int, float)) and opposite_level > level
              else 2 * level - sl)
    else:
        sl = level / sl_buf
        tp = (float(opposite_level) / tp_buf
              if isinstance(opposite_level, (int, float)) and opposite_level < level
              else 2 * level - sl)
    risk = abs(level - sl)
    reward = abs(tp - level)
    return {
        "kind": "projection",
        "symbol": symbol,
        "side": side,
        "trigger_level": round(level, 5),
        "sl": round(sl, 5),
        "tp": round(tp, 5),
        "rr": round(reward / risk, 2) if risk > 0 else None,
        "basis": zone.get("basis"),
        "condition": zone.get("condition"),
        "probability_pct": zone.get("reaction_probability_pct"),
        "conditional": True,
        "executed": False,
        "note": "условный сценарий, не ордер; маркер УСЛ",
        "distance_pct": (round((level - price) / price * 100, 3)
                         if isinstance(price, (int, float)) and price else None),
    }


def build_projection(forecast: dict | None,
                     params_map: dict | None = None) -> dict:
    if not forecast:
        return {"kind": "projection", "status": "no_forecast",
                "horizon_at": None, "symbols": {}}
    horizon_at = _horizon_at(forecast)
    symbols: dict[str, dict] = {}
    for sym, item in (forecast.get("symbols") or {}).items():
        if not isinstance(item, dict):
            continue
        price = item.get("price")
        zones = item.get("reversal_zones") or []
        zones_below = [z for z in zones if isinstance(z.get("level"), (int, float))
                       and isinstance(price, (int, float)) and z["level"] < price]
        zones_above = [z for z in zones if isinstance(z.get("level"), (int, float))
                       and isinstance(price, (int, float)) and z["level"] > price]
        down_target = max((z["level"] for z in zones_below), default=None)
        up_target = min((z["level"] for z in zones_above), default=None)
        entries = []
        for z in zones:
            lvl = z.get("level")
            opp = up_target if isinstance(lvl, (int, float)) and lvl < (price or lvl) else down_target
            entry = conditional_entry(sym, z, opp, price, _params_for(sym, params_map))
            if entry:
                entries.append(entry)
        rule = item.get("entry_rule") or {}
        if isinstance(rule.get("level"), (int, float)):
            entries.append({
                "kind": "projection", "symbol": sym,
                "side": rule.get("direction"),
                "trigger_level": round(float(rule["level"]), 5),
                "sl": item.get("sl"), "tp": item.get("tp"),
                "rr": None, "basis": "entry_rule",
                "condition": rule.get("trigger"),
                "probability_pct": None,
                "conditional": True, "executed": False,
                "note": "условный сценарий, не ордер; маркер УСЛ",
                "distance_pct": (round((float(rule["level"]) - price) / price * 100, 3)
                                 if isinstance(price, (int, float)) and price else None),
            })
        symbols[sym] = {
            "price": price,
            "bias": item.get("bias"),
            "holdout_ok": item.get("holdout_ok"),
            "horizon_at": horizon_at,
            "up_target": up_target,
            "down_target": down_target,
            "up_distance_pct": (round((up_target - price) / price * 100, 3)
                                if up_target is not None and price else None),
            "down_distance_pct": (round((down_target - price) / price * 100, 3)
                                  if down_target is not None and price else None),
            "conditional_entries": entries,
        }
    return {
        "kind": "projection",
        "status": "ok",
        "forecast_id": forecast.get("id"),
        "created_at": forecast.get("created_at"),
        "horizon_at": horizon_at,
        "note": "forward scenario, not an executed signal",
        "symbols": symbols,
    }
