"""sizing.py — position sizing, fractional Kelly and trade management (E5).

Rules enforced here:
  - risk per trade is fractional Kelly (1/4), hard-capped by risk_guard.json
    ``max_risk_pct`` (2.0%);
  - anti-martingale: after a loss the next risk may never exceed the previous
    one (no doubling down);
  - holdout gate is re-checked before any lot is calculated;
  - trailing stop moves to breakeven at +1R and then follows structure/ATR,
    never loosening the current stop.

Pure functions: no network, no file writes. ``load_limits`` only reads the
local risk_guard.json (missing/corrupt file falls back to conservative
defaults).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
RISK_FILE = HERE / "config" / "risk_guard.json"

DEFAULTS = {
    "max_risk_pct": 2.0,
    "min_risk_pct": 0.5,
    "kelly_fraction": 0.25,
    # Paper margin model (S3): global configured assumption, NOT venue specs.
    # Required margin = notional_usd / leverage; cap = margin_pct * equity.
    "margin_leverage": 30.0,
    "max_margin_pct": 50.0,
}


def load_limits() -> dict:
    limits = dict(DEFAULTS)
    try:
        if RISK_FILE.exists():
            raw = json.loads(RISK_FILE.read_text(encoding="utf-8"))
            for key in ("max_risk_pct", "min_risk_pct", "kelly_fraction",
                        "margin_leverage", "max_margin_pct"):
                value = raw.get(key)
                if (isinstance(value, (int, float)) and not isinstance(value, bool)
                        and math.isfinite(float(value)) and value > 0):
                    limits[key] = float(value)
    except (OSError, ValueError, TypeError):
        pass
    if limits["min_risk_pct"] > limits["max_risk_pct"]:
        limits["min_risk_pct"] = limits["max_risk_pct"]
    if limits["max_margin_pct"] > 100.0:
        limits["max_margin_pct"] = 100.0
    return limits


def clamp_risk(risk_pct: float, limits: dict | None = None) -> float:
    lim = limits or load_limits()
    try:
        value = float(risk_pct)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(value):
        return 0.0
    return round(max(0.0, min(lim["max_risk_pct"], value)), 2)


def kelly_fraction(winrate, rr) -> float:
    """Full Kelly f* for win probability and reward/risk ratio (in R).

    ``winrate`` accepts a fraction (0..1) or percent (0..100). Returns 0.0
    when inputs are missing/invalid or the edge is non-positive.
    """
    if winrate is None or rr is None:
        return 0.0
    try:
        p = float(winrate)
        b = float(rr)
    except (TypeError, ValueError):
        return 0.0
    if p > 1.0:
        p /= 100.0
    if not (0.0 < p < 1.0) or b <= 0.0:
        return 0.0
    f = (p * b - (1.0 - p)) / b
    return max(0.0, f)


def kelly_risk_pct(winrate, rr, fraction: float | None = None,
                   limits: dict | None = None) -> float:
    """Fractional Kelly as risk percent of equity, hard-capped by limits."""
    lim = limits or load_limits()
    frac = float(lim["kelly_fraction"] if fraction is None else fraction)
    if frac <= 0:
        return 0.0
    f = kelly_fraction(winrate, rr)
    if f <= 0:
        return 0.0
    return round(min(f * frac * 100.0, lim["max_risk_pct"]), 2)


def edge_from_r(results_r: list[float]) -> dict:
    """Winrate / RR / quarter-Kelly risk from a list of closed R results."""
    vals = [float(v) for v in results_r if isinstance(v, (int, float))]
    n = len(vals)
    if not n:
        return {"n": 0, "winrate": None, "rr": None, "kelly_risk_pct": 0.0}
    wins = [v for v in vals if v > 0]
    losses = [abs(v) for v in vals if v < 0]
    winrate = len(wins) / n
    if wins and losses:
        rr = (sum(wins) / len(wins)) / (sum(losses) / len(losses))
    else:
        rr = None
    return {
        "n": n,
        "winrate": round(winrate * 100, 1),
        "rr": round(rr, 3) if rr else None,
        "kelly_risk_pct": kelly_risk_pct(winrate, rr) if rr else 0.0,
    }


def check_martingale(previous_risk_pct: float, new_risk_pct: float,
                     consecutive_losses: int = 0) -> dict:
    """Anti-martingale gate: no risk increase after a loss."""
    allowed = True
    reason = ""
    if consecutive_losses > 0 and float(new_risk_pct) > float(previous_risk_pct) + 1e-9:
        allowed = False
        reason = (f"anti-martingale: риск {new_risk_pct}% > предыдущего "
                  f"{previous_risk_pct}% после {consecutive_losses} убытк(ов)")
    return {"allowed": allowed, "reason": reason}


def can_grow_lot(previous_lot: float, next_lot: float,
                 growth_cap: float = 1.25) -> dict:
    """E5c p.3 lot growth bounds: previous <= next <= previous * growth_cap.

    Pure helper used by chain.py; does not change existing sizing logic.
    """
    try:
        prev = float(previous_lot)
        nxt = float(next_lot)
        cap = float(growth_cap)
    except (TypeError, ValueError):
        return {"allowed": False, "reason": "lot growth invalid"}
    if prev <= 0 or nxt <= 0 or cap < 1.0:
        return {"allowed": False, "reason": "lot growth invalid"}
    min_lot = prev
    max_lot = prev * cap
    if nxt < min_lot - 1e-9:
        return {"allowed": False, "reason": "lot below previous",
                "min_lot": min_lot, "max_lot": max_lot}
    if nxt > max_lot + 1e-9:
        return {"allowed": False, "reason": "lot growth cap exceeded",
                "min_lot": min_lot, "max_lot": max_lot}
    return {"allowed": True, "reason": "ok",
            "min_lot": min_lot, "max_lot": max_lot}


def next_risk_pct(proposed_risk_pct: float, previous_risk_pct: float | None = None,
                  consecutive_losses: int = 0, limits: dict | None = None) -> dict:
    """Apply risk limits and the anti-martingale ceiling."""
    lim = limits or load_limits()
    proposed = clamp_risk(proposed_risk_pct, lim)
    if consecutive_losses > 0 and previous_risk_pct is not None:
        ceiling = clamp_risk(previous_risk_pct, lim)
        check = check_martingale(ceiling, proposed, consecutive_losses)
        if not check["allowed"]:
            return {"risk_pct": ceiling, "blocked": True, "reason": check["reason"]}
    return {"risk_pct": proposed, "blocked": False, "reason": ""}


def trail_stop(side: str, entry: float, current_sl: float, price: float,
               structure: float | None = None, atr: float | None = None,
               trigger_r: float = 1.0, atr_buffer: float = 0.25) -> dict:
    """Trailing stop: breakeven at +trigger_r, then trail behind structure/ATR.

    Never loosens the existing stop and never places the stop beyond price.
    """
    s = str(side).lower()
    if s in ("buy", "long"):
        long = True
    elif s in ("sell", "short"):
        long = False
    else:
        raise ValueError("side must be long/short or buy/sell")
    if not all(isinstance(v, (int, float)) for v in (entry, current_sl, price)):
        raise ValueError("entry/current_sl/price must be numbers")
    entry, current_sl, price = float(entry), float(current_sl), float(price)
    if entry <= 0 or current_sl <= 0 or price <= 0:
        raise ValueError("prices must be positive")
    risk = abs(entry - current_sl)
    if risk <= 0:
        raise ValueError("stop must differ from entry")
    r_mult = (price - entry) / risk if long else (entry - price) / risk
    stop = current_sl
    moved_to_be = False
    if r_mult >= trigger_r:
        if long:
            stop = max(stop, entry)
            if structure is not None and entry < float(structure) < price:
                cand = float(structure)
                if atr is not None and atr > 0:
                    cand -= atr_buffer * float(atr)
                if entry < cand < price:
                    stop = max(stop, cand)
        else:
            stop = min(stop, entry)
            if structure is not None and price < float(structure) < entry:
                cand = float(structure)
                if atr is not None and atr > 0:
                    cand += atr_buffer * float(atr)
                if price < cand < entry:
                    stop = min(stop, cand)
        moved_to_be = True
    locked_r = ((stop - entry) / risk) if long else ((entry - stop) / risk)
    return {
        "stop": round(stop, 8),
        "moved_to_be": moved_to_be,
        "r_multiple": round(r_mult, 3),
        "locked_r": round(locked_r, 3),
    }


def size_trade(symbol: str, entry: float, stop: float, equity: float,
               risk_pct: float, prices: dict | None = None,
               check_holdout: bool = True, limits: dict | None = None,
               venue_spec: dict | None = None) -> dict:
    """Calculate lot size with limits and holdout gate enforced.

    ``venue_spec`` is optional and additive. When supplied, an incomplete
    spec fails closed and a complete spec aligns lots down to its lot step
    without weakening the risk cap. Without it, legacy behaviour is unchanged.
    """
    lim = limits or load_limits()
    sym = str(symbol).upper()
    if check_holdout:
        try:
            import liquidity_desk.core.trading_gates as trading_gates
            if not trading_gates.is_enabled(sym):
                return {
                    "symbol": sym, "veto": True, "lots": None, "risk_pct": 0.0,
                    "reason": trading_gates.gate_reason(sym) or "holdout не пройден",
                }
        except Exception:
            pass  # gates unavailable: keep legacy permissive behaviour
    risk = clamp_risk(risk_pct, lim)
    try:
        entry_f, stop_f, eq = float(entry), float(stop), float(equity)
    except (TypeError, ValueError):
        return {"symbol": sym, "veto": True, "lots": None, "risk_pct": risk,
                "reason": "invalid geometry"}
    if (not all(map(math.isfinite, (entry_f, stop_f, eq)))
            or entry_f <= 0 or stop_f <= 0 or eq <= 0 or abs(entry_f - stop_f) <= 0):
        return {"symbol": sym, "veto": True, "lots": None, "risk_pct": risk,
                "reason": "invalid geometry"}
    if risk <= 0:
        return {"symbol": sym, "veto": True, "lots": None, "risk_pct": 0.0,
                "reason": "risk_pct=0 (нет положительного эджа)"}
    from liquidity_desk.core.symbols import SYMBOL_SPECS
    spec = SYMBOL_SPECS.get(sym)
    contract = spec.get("contract") if isinstance(spec, dict) else None
    if (not isinstance(contract, (int, float)) or isinstance(contract, bool)
            or not math.isfinite(float(contract)) or float(contract) <= 0):
        return {"symbol": sym, "veto": True, "lots": None, "risk_pct": risk,
                "reason": f"unknown symbol: {sym}"}
    quote = spec.get("quote", "USD")
    normalized_prices = {str(k).upper(): (v.get("price") if isinstance(v, dict) else v)
                         for k, v in (prices or {}).items()}
    needs_conversion = {
        "JPY": ("USDJPY", lambda value: 1.0 / value),
        "CHF": ("USDCHF", lambda value: 1.0 / value),
        "EUR": ("EURUSD", lambda value: value),
    }.get(quote)
    if needs_conversion:
        conversion_symbol, convert = needs_conversion
        conversion_rate = normalized_prices.get(conversion_symbol)
        if (isinstance(conversion_rate, bool)
                or not isinstance(conversion_rate, (int, float))
                or not math.isfinite(float(conversion_rate))
                or conversion_rate <= 0):
            return {"symbol": sym, "veto": True, "lots": None, "risk_pct": risk,
                    "reason": f"missing {conversion_symbol} conversion rate"}
        quote_to_usd = convert(float(conversion_rate))
        if not math.isfinite(quote_to_usd) or quote_to_usd <= 0:
            return {"symbol": sym, "veto": True, "lots": None, "risk_pct": risk,
                    "reason": "invalid risk conversion"}
    else:
        quote_to_usd = 1.0 if quote == "USD" else 0.0
    if quote_to_usd <= 0:
        return {"symbol": sym, "veto": True, "lots": None, "risk_pct": risk,
                "reason": "unsupported quote currency"}
    distance = abs(entry_f - stop_f)
    risk_money_per_lot = distance * float(contract) * quote_to_usd
    if risk_money_per_lot <= 0:
        return {"symbol": sym, "veto": True, "lots": None, "risk_pct": risk,
                "reason": "invalid risk conversion"}
    lots = int((eq * risk / 100.0) / risk_money_per_lot * 100) / 100.0
    lot = lots if lots >= 0.01 else None
    if lot is None:
        return {"symbol": sym, "veto": True, "lots": None, "risk_pct": risk,
                "reason": "минимальный лот 0.01 превышает допустимый риск"}
    result = {
        "symbol": sym, "veto": False, "lots": lot, "risk_pct": risk,
        "risk_money": round(eq * risk / 100.0, 2),
        "reason": "",
    }
    if venue_spec is not None:
        from liquidity_desk.core import venue_specs
        if not isinstance(venue_spec, dict) or not venue_spec.get("complete"):
            return {**result, "veto": True, "lots": None,
                    "reason": "incomplete_venue_spec"}
        aligned, err = venue_specs.align_lots(lot, venue_spec)
        if err or aligned is None:
            return {**result, "veto": True, "lots": None,
                    "reason": err or "incomplete_venue_spec"}
        result["lots"] = aligned
        result["venue"] = venue_spec.get("venue")
        result["venue_spec_complete"] = True
        result["lot_step"] = venue_spec.get("lot_step")
    return result


def min_lot_required_deposit(symbol: str, entry: float, stop: float, *,
                             risk_pct: float = 0.5,
                             prices: dict | None = None) -> dict:
    """Approximate deposit needed to open the minimum 0.01 lot safely.

    Checks both the per-trade risk budget (risk_pct of equity) and the
    configured margin cap (leverage/max_margin_pct assumption). Uses the
    authoritative sizing/margin helpers; never opens an order.
    """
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
    if not spec or not isinstance(spec.get("contract"), (int, float)) \
            or isinstance(spec.get("contract"), bool) or float(spec["contract"]) <= 0:
        raise ValueError(f"unknown symbol: {sym}")
    quote = spec.get("quote", "USD")
    normalized = {str(k).upper(): (v.get("price") if isinstance(v, dict) else v)
                  for k, v in (prices or {}).items()}
    conversion = {
        "USD": (None, lambda: 1.0),
        "JPY": ("USDJPY", lambda p: 1.0 / p),
        "CHF": ("USDCHF", lambda p: 1.0 / p),
        "EUR": ("EURUSD", lambda p: p),
    }.get(quote)
    if conversion is None:
        raise ValueError(f"unsupported quote currency: {quote}")
    conversion_symbol, convert = conversion
    if conversion_symbol is None:
        rate = 1.0
    else:
        raw_rate = normalized.get(conversion_symbol)
        if (isinstance(raw_rate, bool)
                or not isinstance(raw_rate, (int, float))
                or not math.isfinite(float(raw_rate)) or float(raw_rate) <= 0):
            raise ValueError(f"missing {conversion_symbol} conversion rate")
        rate = float(convert(float(raw_rate)))
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError(f"invalid {conversion_symbol} conversion rate")
    risk_per_lot = risk * float(spec["contract"]) * rate
    risk_money_001 = 0.01 * risk_per_lot
    deposit_risk = risk_money_001 / (rp / 100.0)
    lim = load_limits()
    lev = float(lim["margin_leverage"])
    cap_pct = float(lim["max_margin_pct"])
    margin = margin_required(sym, 0.01, entry_f, prices=prices,
                             leverage=lev, limits=lim)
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


def margin_required(symbol: str, lots: float, price: float,
                    prices: dict | None = None,
                    leverage: float | None = None,
                    limits: dict | None = None) -> dict:
    """Required paper margin for a position (S3), in USD.

    This is an explicit *configured assumption*, never a venue fact:
        notional_usd = lots * contract * price * quote_to_usd
        required_usd = notional_usd / leverage

    Missing FX conversion or invalid geometry fails closed (`ok=False`);
    no fallback rates are invented. `measured` is always False.
    """
    if limits is not None:
        lim = limits
    elif leverage is None:
        lim = load_limits()
    else:
        lim = DEFAULTS
    sym = str(symbol).upper()
    lev_raw = lim.get("margin_leverage", DEFAULTS["margin_leverage"]) \
        if leverage is None else leverage
    base = {
        "ok": False, "symbol": sym, "lots": None, "price": None,
        "notional_usd": None, "quote_to_usd": None,
        "required_usd": None, "leverage": lev_raw,
        "measured": False, "source": "assumption", "reason": "",
    }
    try:
        lever = float(lev_raw)
        lots_f = float(lots)
        price_f = float(price)
    except (TypeError, ValueError):
        return {**base, "reason": "invalid margin inputs"}
    if (not math.isfinite(lever) or lever <= 0
            or not math.isfinite(lots_f) or lots_f <= 0
            or not math.isfinite(price_f) or price_f <= 0):
        return {**base, "reason": "invalid margin inputs"}
    from liquidity_desk.core.symbols import SYMBOL_SPECS

    spec = SYMBOL_SPECS.get(sym)
    if not spec or not isinstance(spec.get("contract"), (int, float)) \
            or isinstance(spec.get("contract"), bool) or spec["contract"] <= 0:
        return {**base, "leverage": lever, "reason": f"unknown symbol: {sym}"}
    quote = spec.get("quote", "USD")
    normalized = {str(k).upper(): (v.get("price") if isinstance(v, dict) else v)
                  for k, v in (prices or {}).items()}
    conversion = {
        "USD": (None, lambda: 1.0),
        "JPY": ("USDJPY", lambda p: 1.0 / p),
        "CHF": ("USDCHF", lambda p: 1.0 / p),
        "EUR": ("EURUSD", lambda p: p),
    }.get(quote)
    if conversion is None:
        return {**base, "leverage": lever,
                "reason": f"unsupported quote currency: {quote}"}
    conversion_symbol, convert = conversion
    if conversion_symbol is None:
        rate_f = 1.0
    else:
        raw_rate = normalized.get(conversion_symbol)
        if (isinstance(raw_rate, bool)
                or not isinstance(raw_rate, (int, float))
                or not math.isfinite(float(raw_rate)) or float(raw_rate) <= 0):
            return {**base, "leverage": lever,
                    "reason": f"missing {conversion_symbol} conversion rate"}
        rate_f = float(convert(float(raw_rate)))
        if not math.isfinite(rate_f) or rate_f <= 0:
            return {**base, "leverage": lever,
                    "reason": f"invalid {conversion_symbol} conversion rate"}
    notional = lots_f * float(spec["contract"]) * price_f * rate_f
    if not math.isfinite(notional) or notional <= 0:
        return {**base, "leverage": lever, "reason": "invalid notional"}
    return {
        "ok": True, "symbol": sym, "lots": round(lots_f, 2),
        "price": round(price_f, 8),
        "notional_usd": round(notional, 2),
        "quote_to_usd": round(rate_f, 8),
        "required_usd": round(notional / lever, 2),
        "leverage": lever,
        "measured": False, "source": "assumption", "reason": "",
    }


# ── долларовый пересчёт движения цены для лотов 0.01 / 0.03 ──────────────────

LOT_SIZES = (0.01, 0.03)

_QUOTE_CONVERSION = {
    "JPY": ("USDJPY", lambda p: 1.0 / p),
    "CHF": ("USDCHF", lambda p: 1.0 / p),
    "EUR": ("EURUSD", lambda p: p),
}


def _finite(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _lot_key(lot: float) -> str:
    return f"{float(lot):g}"


def quote_conversion(symbol: str, prices: dict | None = None) -> dict:
    """Курс quote-валюты инструмента к USD и его источник.

    USD — фиксированный 1.0 (source="fixed"); JPY/CHF/EUR — по текущей
    котировке USDJPY/USDCHF/EURUSD (source="estimated", не курс брокера).
    Без курса — ok=False, ничего не выдумываем.
    """
    from liquidity_desk.core.symbols import SYMBOL_SPECS
    sym = str(symbol or "").upper()
    base = {"ok": False, "symbol": sym, "quote": None, "pair": None,
            "pair_price": None, "rate": None, "source": "unavailable",
            "reason": ""}
    spec = SYMBOL_SPECS.get(sym)
    if not spec:
        return {**base, "reason": f"unknown symbol: {sym}"}
    quote = str(spec.get("quote") or "USD")
    if quote == "USD":
        return {**base, "ok": True, "quote": "USD", "rate": 1.0, "source": "fixed"}
    conv = _QUOTE_CONVERSION.get(quote)
    if conv is None:
        return {**base, "quote": quote,
                "reason": f"unsupported quote currency: {quote}"}
    pair, convert = conv
    normalized = {str(k).upper(): (v.get("price") if isinstance(v, dict) else v)
                  for k, v in (prices or {}).items()}
    raw = normalized.get(pair)
    if (isinstance(raw, bool) or not isinstance(raw, (int, float))
            or not math.isfinite(float(raw)) or float(raw) <= 0):
        return {**base, "quote": quote, "pair": pair,
                "reason": f"missing {pair} conversion rate"}
    rate = float(convert(float(raw)))
    if not math.isfinite(rate) or rate <= 0:
        return {**base, "quote": quote, "pair": pair,
                "reason": f"invalid {pair} conversion rate"}
    return {**base, "ok": True, "quote": quote, "pair": pair,
            "pair_price": round(float(raw), 6), "rate": round(rate, 8),
            "source": "estimated"}


def _conversion_public(conv: dict) -> dict:
    out = {k: conv.get(k) for k in ("quote", "pair", "pair_price", "rate",
                                    "source", "reason")}
    if conv.get("source") == "estimated":
        out["note"] = (f"курс {conv['pair']} {conv['pair_price']:g} оценочный "
                       "(текущая котировка, не курс брокера)")
    elif conv.get("source") == "fixed":
        out["note"] = None
    else:
        out["note"] = conv.get("reason") or "курс конвертации недоступен"
    return out


def lots_money(symbol: str, *, entry=None, stop=None, target=None,
               prices: dict | None = None, cost_r=None,
               lots: tuple[float, ...] = LOT_SIZES) -> dict:
    """Долларовый риск/профит движения цены для стандартных лотов.

    risk_usd — |entry − stop|, profit_usd — |target − entry| (брутто),
    profit_net_usd — профит у цели минус cost_r (доля риска в R).
    Суммы положительные; знак — у realized (lots_move_usd).
    """
    from liquidity_desk.core.symbols import SYMBOL_SPECS
    sym = str(symbol or "").upper()
    conv = quote_conversion(sym, prices)
    spec = SYMBOL_SPECS.get(sym) or {}
    lot_list = [round(float(x), 2) for x in lots]
    out = {"symbol": sym, "lots": lot_list, "risk_usd": None,
           "profit_usd": None, "profit_net_usd": None,
           "conversion": _conversion_public(conv)}
    contract = spec.get("contract")
    if (not conv.get("ok") or not isinstance(contract, (int, float))
            or isinstance(contract, bool) or float(contract) <= 0):
        return out
    unit = float(contract) * float(conv["rate"])

    def _per_lots(diff: float) -> dict:
        return {_lot_key(l): round(abs(diff) * unit * l, 2) for l in lot_list}

    if _finite(entry) and _finite(stop) and float(entry) != float(stop):
        out["risk_usd"] = _per_lots(float(entry) - float(stop))
    if (_finite(entry) and _finite(target)
            and float(target) != float(entry)):
        out["profit_usd"] = _per_lots(float(target) - float(entry))
        if _finite(cost_r) and out["risk_usd"] is not None:
            out["profit_net_usd"] = {
                k: round(v - float(cost_r) * out["risk_usd"][k], 2)
                for k, v in out["profit_usd"].items()
            }
    return out


def lots_move_usd(symbol: str, price_from, price_to, direction: str,
                  prices: dict | None = None,
                  lots: tuple[float, ...] = LOT_SIZES) -> dict:
    """Знаковый результат движения цены в $ для лотов (long: рост = плюс)."""
    from liquidity_desk.core.symbols import SYMBOL_SPECS
    sym = str(symbol or "").upper()
    conv = quote_conversion(sym, prices)
    spec = SYMBOL_SPECS.get(sym) or {}
    lot_list = [round(float(x), 2) for x in lots]
    out = {"symbol": sym, "lots": lot_list, "usd": None,
           "conversion": _conversion_public(conv), "reason": ""}
    side = {"long": 1.0, "buy": 1.0, "short": -1.0, "sell": -1.0}.get(
        str(direction or "").lower())
    contract = spec.get("contract")
    if not conv.get("ok"):
        return {**out, "reason": conv.get("reason") or "conversion unavailable"}
    if side is None:
        return {**out, "reason": "invalid direction"}
    if (not _finite(price_from) or not _finite(price_to)
            or float(price_from) <= 0 or float(price_to) <= 0):
        return {**out, "reason": "invalid prices"}
    if (not isinstance(contract, (int, float)) or isinstance(contract, bool)
            or float(contract) <= 0):
        return {**out, "reason": f"unknown symbol: {sym}"}
    unit = float(contract) * float(conv["rate"])
    diff = (float(price_to) - float(price_from)) * side
    out["usd"] = {_lot_key(l): round(diff * unit * l, 2) for l in lot_list}
    return out
