"""conditional_plan.py — server-side conditional plan for forecast cards.

Single source of truth for the "what if price reaches the level" plan shown on
the DECISION page. Buffers and contract specs come from ``core.symbols``
(``SYMBOL_PARAMS`` / ``SYMBOL_SPECS``), the same table used by
``strategy_signal.py``. The browser keeps its C2 ``SPECS``/``planFor`` fallback
for old payloads and offline rendering, but the API now ships a ready
``conditional_plan`` + ``spec`` for every symbol.

This is NOT an executed signal and NOT a recommendation: ``conditional`` stays
true for wait cards, and ``actionable`` mirrors the holdout/veto gate.
"""
from __future__ import annotations

from liquidity_desk.core.symbols import SYMBOL_PARAMS, SYMBOL_SPECS

_BUY = ("buy", "long", "bull", "bullish", "up")
_SELL = ("sell", "short", "bear", "bearish", "down")


def _num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _actionable(item: dict) -> bool:
    signal = item.get("engine_signal")
    return (signal in ("buy", "sell")
            and item.get("holdout_ok") is True
            and item.get("veto") is not True
            and not item.get("kill_zone")
            and _num(item.get("entry")))


def _trend(item: dict) -> int:
    raw = item.get("bias") or item.get("engine_signal") or item.get("ai_verdict") or "none"
    value = str(raw).lower()
    if value in _BUY:
        return 1
    if value in _SELL:
        return -1
    return 0


def _zone_level(item: dict, direction: str):
    for zone in item.get("reversal_zones") or []:
        if not isinstance(zone, dict):
            continue
        if direction == "short":
            hit = zone.get("direction_after_touch") == "down" or zone.get("basis") == "zone_above"
        else:
            hit = zone.get("direction_after_touch") == "up" or zone.get("basis") == "zone_below"
        if hit and _num(zone.get("level")):
            return float(zone["level"])
    return None


def plan_for_symbol(symbol: str, item: dict,
                    specs_map: dict | None = None,
                    params_map: dict | None = None) -> dict | None:
    """Build the conditional plan for one symbol; mirrors desk_v2 planFor."""
    if not isinstance(item, dict):
        return None
    specs = (specs_map if specs_map is not None else SYMBOL_SPECS).get(symbol) or {}
    params = (params_map if params_map is not None else SYMBOL_PARAMS).get(symbol) or {}
    can = _actionable(item)
    signal = item.get("engine_signal")
    sig_dir = "short" if signal == "sell" else "long" if signal == "buy" else None

    if _num(item.get("entry")) and _num(item.get("sl")) and _num(item.get("tp")):
        direction = sig_dir or ("long" if _trend(item) > 0 else "short")
        return {
            "entry": float(item["entry"]),
            "stop": float(item["sl"]),
            "tp": float(item["tp"]),
            "dir": direction,
            "conditional": not can,
            "actionable": can,
            "source": "engine",
        }

    trend = _trend(item)
    direction = sig_dir or ("long" if trend > 0 else "short" if trend < 0 else None)
    if not direction:
        return None
    zones = item.get("zones") or {}
    rule = item.get("entry_rule") or {}
    # Buffers follow SYMBOL_PARAMS (strategy_signal), falling back to specs.
    sl_buf = params.get("sl_buf", specs.get("sl_buf", 1.005))
    tp_buf = params.get("tp_buf", specs.get("tp_buf", 1.008))

    if direction == "short":
        entry = zones.get("above") if _num(zones.get("above")) else _zone_level(item, "short")
        if entry is None and _num(rule.get("level")):
            entry = float(rule["level"])
        if entry is None:
            return None
        entry = float(entry)
        stop = entry / sl_buf
        tp = (float(zones["below"]) / tp_buf if _num(zones.get("below"))
              else entry - 2 * abs(stop - entry))
    else:
        entry = zones.get("below") if _num(zones.get("below")) else _zone_level(item, "long")
        if entry is None and _num(rule.get("level")):
            entry = float(rule["level"])
        if entry is None:
            return None
        entry = float(entry)
        stop = entry * sl_buf
        tp = (float(zones["above"]) * tp_buf if _num(zones.get("above"))
              else entry + 2 * abs(entry - stop))

    return {
        "entry": entry,
        "stop": stop,
        "tp": tp,
        "dir": direction,
        "conditional": True,
        "actionable": False,
        "source": "zone",
    }


def _addons_allowed(plan: dict | None, item: dict) -> int | None:
    """How many pyramid blocks the geometry allowed at entry (None = not computed).

    Uses the same ``advice.addon_plan`` constants as signals_log; imported lazily
    so the forecast endpoint does not pull the whole advice stack at import time.
    """
    if not isinstance(plan, dict):
        return None
    try:
        from liquidity_desk.trading.advice import addon_plan
        out = addon_plan(plan.get("entry"), plan.get("stop"), plan.get("tp"),
                         plan.get("dir"), risk_pct=1.0,
                         event_lock=bool(item.get("veto")))
        return out.get("n_addons") if out else None
    except Exception:  # noqa: BLE001 — "not computed" is not "not allowed"
        return None


def attach_plans(record: dict | None,
                 specs_map: dict | None = None,
                 params_map: dict | None = None) -> dict | None:
    """Return a copy of the forecast payload with per-symbol spec + plan."""
    if not record:
        return record
    specs_table = specs_map if specs_map is not None else SYMBOL_SPECS
    params_table = params_map if params_map is not None else SYMBOL_PARAMS
    symbols = {}
    for sym, item in (record.get("symbols") or {}).items():
        if not isinstance(item, dict):
            symbols[sym] = item
            continue
        enriched = dict(item)
        enriched["spec"] = dict(specs_table.get(sym) or {})
        plan = plan_for_symbol(sym, item, specs_table, params_table)
        enriched["conditional_plan"] = plan
        enriched["addons_allowed"] = _addons_allowed(plan, item)
        symbols[sym] = enriched
    out = dict(record)
    out["symbols"] = symbols
    return out
