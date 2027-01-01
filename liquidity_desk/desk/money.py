"""money.py — долларовый пересчёт (лот 0.01 и 0.03) для сигналов, сценариев и исходов.

Курсы quote→USD: USD фиксированно 1.0; JPY/CHF/EUR — по текущей котировке
USDJPY/USDCHF/EURUSD (оценочно, не курс брокера). Нет курса — нет суммы.
"""
from __future__ import annotations

import time
from typing import Any

from liquidity_desk.core import sizing
from liquidity_desk.desk import context as context_mod
from liquidity_desk.desk.models import finite

LOT_SIZES = sizing.LOT_SIZES
CONVERSION_PAIRS = ("USDJPY", "USDCHF", "EURUSD")
RATES_TTL_SEC = 60.0
_RATES_CACHE: dict[str, tuple[float, dict[str, float]]] = {}


def clear_cache() -> None:
    _RATES_CACHE.clear()


def conversion_prices(price_map: dict | None = None, *, now: Any = None,
                      cache_base: Any = None) -> dict[str, float]:
    """Котировки пар конвертации: из price_map (снимок), иначе из кэша 15m."""
    prices: dict[str, float] = {}
    if isinstance(price_map, dict):
        for key, value in price_map.items():
            if finite(value) and float(value) > 0:
                prices[str(key).upper()] = float(value)
    missing = [p for p in CONVERSION_PAIRS if p not in prices]
    if missing:
        key = str(context_mod.cache_dir(cache_base))
        now_ts = time.time()
        cached = _RATES_CACHE.get(key)
        if cached is not None and now_ts - cached[0] <= RATES_TTL_SEC:
            rates = cached[1]
        else:
            rates = {}
            for pair in CONVERSION_PAIRS:
                try:
                    blob = context_mod.load_bars(pair, "15m", allow_network=False,
                                                 now=now, cache_base=cache_base)
                    bars = blob.get("bars") or []
                except Exception:
                    bars = []
                if (bars and finite(bars[-1].get("close"))
                        and float(bars[-1]["close"]) > 0):
                    rates[pair] = float(bars[-1]["close"])
            _RATES_CACHE[key] = (now_ts, rates)
        for pair in missing:
            if pair in rates:
                prices[pair] = rates[pair]
    return prices


def _price(raw: Any) -> float | None:
    if isinstance(raw, dict):
        raw = raw.get("price")
    return float(raw) if finite(raw) and float(raw) > 0 else None


def _target_price(sig: dict) -> float | None:
    targets = sig.get("targets")
    if not isinstance(targets, list) or not targets:
        return None
    first = targets[0] if isinstance(targets[0], dict) else {}
    return _price(first.get("price"))


def _realized(symbol: str, direction: str, outcome: Any, entry: float | None,
              prices: dict | None, money: dict) -> tuple[dict | None, str | None]:
    if not isinstance(outcome, dict):
        return None, None
    r = outcome.get("r")
    risk = money.get("risk_usd") if isinstance(money, dict) else None
    if finite(r) and isinstance(risk, dict) and risk:
        return ({k: round(float(r) * float(v), 2) for k, v in risk.items()},
                "r_net")
    exit_price = _price(outcome.get("exit_price"))
    if entry is not None and exit_price is not None:
        mv = sizing.lots_move_usd(symbol, entry, exit_price, direction,
                                  prices=prices, lots=LOT_SIZES)
        if mv.get("usd"):
            return mv["usd"], "exit_gross"
    return None, None


def signal_money(sig: dict, prices: dict | None = None) -> dict | None:
    """Долларовый риск/профит у цели/реализованный результат по сигналу."""
    if not isinstance(sig, dict):
        return None
    symbol = str(sig.get("symbol") or "").upper()
    if not symbol:
        return None
    entry = _price(sig.get("entry"))
    stop = _price(sig.get("invalidation"))
    target = _target_price(sig)
    direction = str(sig.get("direction") or "").lower()
    outcome = sig.get("outcome") if isinstance(sig.get("outcome"), dict) else None
    cost_r = (outcome.get("cost_r")
              if outcome and finite(outcome.get("cost_r")) else None)
    m = sizing.lots_money(symbol, entry=entry, stop=stop, target=target,
                          prices=prices, cost_r=cost_r, lots=LOT_SIZES)
    realized, basis = _realized(symbol, direction, outcome, entry, prices, m)
    m["realized_usd"] = realized
    m["realized_basis"] = basis
    if (m.get("risk_usd") is None and m.get("profit_usd") is None
            and realized is None):
        return None
    return m


def scenario_money(sc: dict, prices: dict | None = None) -> dict | None:
    """Долларовый риск/профит сценария A/B (лимит → SL / TP); C — без входа."""
    if not isinstance(sc, dict) or sc.get("kind") == "C":
        return None
    symbol = str(sc.get("symbol") or "").upper()
    entry = _price(sc.get("limit_entry"))
    stop = _price(sc.get("sl"))
    target = _price(sc.get("tp"))
    m = sizing.lots_money(symbol, entry=entry, stop=stop, target=target,
                          prices=prices, lots=LOT_SIZES)
    if m.get("risk_usd") is None and m.get("profit_usd") is None:
        return None
    return m


def history_money(item: dict, prices: dict | None = None) -> dict | None:
    """Долларовый результат записи журнала сценариев (ожидание/подтверждение/исход)."""
    if not isinstance(item, dict):
        return None
    symbol = str(item.get("symbol") or "").upper()
    entry = _price(item.get("limit"))
    stop = _price(item.get("sl"))
    target = _price(item.get("tp"))
    direction = str(item.get("direction") or "").lower()
    outcome = item.get("outcome") if isinstance(item.get("outcome"), dict) else None
    m = sizing.lots_money(symbol, entry=entry, stop=stop, target=target,
                          prices=prices, lots=LOT_SIZES)
    realized, basis = _realized(symbol, direction, outcome, entry, prices, m)
    m["realized_usd"] = realized
    m["realized_basis"] = basis
    if (m.get("risk_usd") is None and m.get("profit_usd") is None
            and realized is None):
        return None
    return m
