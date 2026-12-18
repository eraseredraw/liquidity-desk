"""Structured post-mortem for a preregistered forecast.

The archive already stores what was expected (direction, zones, conditions) and
what happened (graded outcomes). This module only joins the two and adds the
counterfactuals a trader actually asks about: "if the call was wrong, where was
the money instead?" Everything is computed from closed H1 bars; no future data
is used, and no criterion is rewritten after the fact.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone


BIAS_CLASS = {"long": "up", "buy": "up", "short": "down", "sell": "down"}


def _parse_ts(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def _pct(start: float, end: float) -> float | None:
    if not start:
        return None
    return round((end - start) / start * 100.0, 3)


def _window(candles: list[dict], start: datetime, end: datetime) -> list[dict]:
    lo, hi = start.timestamp(), end.timestamp()
    return [c for c in candles if lo <= float(c.get("time") or 0) <= hi]


def _classify(delta_pct: float | None, sigma_pct: float | None) -> str:
    if delta_pct is None:
        return "unknown"
    band = abs(sigma_pct) / 2 if sigma_pct else 0.15
    if abs(delta_pct) <= band:
        return "sideways"
    return "up" if delta_pct > 0 else "down"


def _zone_rows(item: dict) -> list[dict]:
    rows = []
    for zone in item.get("reversal_zones") or []:
        outcome = zone.get("outcome") or {}
        rows.append({
            "basis": zone.get("basis"),
            "level": zone.get("level"),
            "direction": zone.get("direction_after_touch"),
            "probability_pct": zone.get("reaction_probability_pct"),
            "condition": zone.get("condition"),
            "status": outcome.get("status"),
            "reaction_hit": outcome.get("reaction_hit"),
            "touch_at": outcome.get("touch_at"),
        })
    return rows


def _zone_counterfactuals(zones: list[dict], end_close: float | None) -> list[dict]:
    """Every touched zone traded in its preregistered direction, to the horizon."""
    out = []
    if end_close is None:
        return out
    for zone in zones:
        if zone.get("status") not in ("touched_reacted", "touched_failed"):
            continue
        level = zone.get("level")
        if not isinstance(level, (int, float)) or not level:
            continue
        sign = 1 if zone.get("direction") == "up" else -1
        move = _pct(level, end_close)
        if move is None:
            continue
        out.append({
            "name": f"зона {zone.get('basis') or ''} {level} {zone.get('direction') or ''}".strip(),
            "return_pct": round(move * sign, 3),
            "note": f"{zone.get('status')} · вход по касанию, выход по концу горизонта",
        })
    out.sort(key=lambda row: row["return_pct"], reverse=True)
    return out


def _rule_follow(item: dict, window: list[dict], direction: str) -> dict | None:
    """Follow the forecast's own entry rule: first close beyond entry, to horizon."""
    level = item.get("entry")
    if direction not in ("up", "down") or not isinstance(level, (int, float)) or not level:
        return None
    if len(window) < 2:
        return None
    end_close = float(window[-1].get("close") or 0) or None
    if not end_close:
        return None
    for bar in window:
        close = float(bar.get("close") or 0)
        fired = close >= level if direction == "up" else close <= level
        if not fired:
            continue
        move = _pct(close, end_close)
        if move is None:
            return None
        return {
            "name": "следовать правилу входа из прогноза",
            "return_pct": round(move * (1 if direction == "up" else -1), 3),
            "note": f"вход по закрытию H1 {'выше' if direction == 'up' else 'ниже'} {level}, выход по концу горизонта",
        }
    return {"name": "следовать правилу входа из прогноза", "return_pct": None,
            "note": "вход не наступал: цена не закрыла H1 за уровнем"}


def _ema(values: list[float], period: int) -> float | None:
    if len(values) < period:
        return None
    k = 2.0 / (period + 1)
    value = sum(values[:period]) / period
    for price in values[period:]:
        value = price * k + value * (1 - k)
    return value


def _context(before: list[dict], price: float | None) -> dict:
    """Market backdrop at the snapshot, computed only from earlier bars."""
    if not before or not price:
        return {}
    closes = [float(c.get("close") or 0) for c in before if float(c.get("close") or 0) > 0]
    highs = [float(c.get("high") or 0) for c in before if float(c.get("high") or 0) > 0]
    lows = [float(c.get("low") or 0) for c in before if float(c.get("low") or 0) > 0]
    if len(closes) < 10:
        return {}
    ema20, ema50 = _ema(closes, 20), _ema(closes, 50)
    trend = "flat"
    if ema20 and ema50:
        gap = (ema20 - ema50) / price
        trend = "up" if gap > 0.0005 else "down" if gap < -0.0005 else "flat"
    hi = max(highs[-48:]) if highs else None
    lo = min(lows[-48:]) if lows else None
    range_pos = round((price - lo) / (hi - lo) * 100, 1) if hi and lo and hi > lo else None
    ranges = [h - l for h, l in zip(highs[-200:], lows[-200:])]
    atr = sum(ranges[-14:]) / len(ranges[-14:]) if len(ranges) >= 14 else None
    atr_med = sorted(ranges)[len(ranges) // 2] if ranges else None
    vol_ratio = round(atr / atr_med, 2) if atr and atr_med else None
    return {
        "trend_h1": trend,
        "ema20": round(ema20, 6) if ema20 else None,
        "ema50": round(ema50, 6) if ema50 else None,
        "range_position_pct": range_pos,
        "atr_h1": round(atr, 6) if atr else None,
        "volatility_ratio": vol_ratio,
        "bars_used": len(closes),
    }


def build_review(record: dict, symbol: str, candles: list[dict]) -> dict | None:
    item = (record.get("symbols") or {}).get(symbol)
    if not item:
        return None
    start = _parse_ts(record.get("forecast_at") or record.get("snapshot_at") or record.get("created_at"))
    if start is None:
        return None
    horizon = int(record.get("forecast_horizon_hours") or 36)
    end = start + timedelta(hours=horizon)
    window = _window(candles, start, end)
    before = [c for c in candles if float(c.get("time") or 0) < start.timestamp()][-300:]

    scenario = item.get("scenario_outcome") or {}
    hourly = item.get("hourly_outcome") or {}
    zones = _zone_rows(item)

    start_price = None
    end_close = None
    if window:
        start_price = float(window[0].get("close") or item.get("price") or 0) or None
        end_close = float(window[-1].get("close") or 0) or None
    delta_pct = _pct(start_price, end_close) if start_price and end_close else None
    context = _context(before, start_price)
    atr = context.get("atr_h1")
    for zone in zones:
        level = zone.get("level")
        if atr and start_price and isinstance(level, (int, float)):
            zone["distance_atr"] = round(abs(level - start_price) / atr, 2)
    sigma_pct = None
    sigma_price = scenario.get("sigma_estimate_price")
    if isinstance(sigma_price, (int, float)) and start_price:
        sigma_pct = round(sigma_price / start_price * 100.0, 3)

    realized = scenario.get("realized_class") or _classify(delta_pct, sigma_pct)
    expected = BIAS_CLASS.get(str(item.get("bias") or "").lower(), "wait")
    graded = scenario.get("status") == "graded"
    if graded:
        if expected == "wait":
            verdict = "abstained"
        elif expected == realized:
            verdict = "hit"
        else:
            verdict = "miss"
    else:
        verdict = "pending"

    high = max((float(c.get("high") or 0) for c in window), default=None)
    low = min((float(c.get("low") or 0) for c in window if float(c.get("low") or 0) > 0), default=None)
    mfe = _pct(start_price, high) if start_price and high else None
    mae = _pct(start_price, low) if start_price and low else None

    touched = [z for z in zones if z.get("status") in ("touched_reacted", "touched_failed")]
    reacted = [z for z in touched if z.get("status") == "touched_reacted"]
    failed = [z for z in touched if z.get("status") == "touched_failed"]
    untouched = [z for z in zones if z.get("status") == "not_touched"]

    rule_alt = _rule_follow(item, window, expected)

    causes: list[str] = []
    if verdict == "pending":
        causes.append("горизонт ещё не закрыт: исход не фиксировался, разбор предварительный")
    if expected == "wait":
        causes.append("направленного прогноза не было (bias none): система ждала подтверждения, "
                      "а рынок за горизонт прошёл " + (f"{delta_pct:+.2f}%" if delta_pct is not None else "—"))
    if verdict == "hit":
        causes.append("направление совпало с фактом")
        if reacted:
            causes.append(f"зоны подтвердили сценарий: {len(reacted)} из {len(touched)} касаний дали реакцию")
    if verdict == "miss":
        causes.append(f"направление не совпало: ожидали {expected}, факт {realized}")
        if untouched and not touched:
            causes.append(f"ни одна из {len(untouched)} зон не была достигнута — вход по правилу не наступал")
        elif failed:
            causes.append(f"{len(failed)} касаний из {len(touched)} провалили реакцию: уровень пробило")
        if sigma_pct and delta_pct is not None and abs(delta_pct) > 1.5 * sigma_pct:
            causes.append(f"движение {delta_pct:+.2f}% оказалось больше ожидаемой сигмы {sigma_pct:.2f}% — "
                          "сработал импульс, а не отбой от уровня")
        if item.get("veto") is True:
            causes.append("на входе стояло новостное вето — сценарий не должен был исполняться")
        if rule_alt and rule_alt.get("return_pct") is None:
            causes.append("правило входа не сработало: сделки не было, промах направления не равен убытку")
        zone_dirs = {z.get("direction") for z in zones if z.get("direction")}
        if expected in ("up", "down") and zone_dirs and expected not in zone_dirs:
            causes.append("зоны в самой записи указывали против bias — противоречие, "
                          "которое должно было остановить вход")
    if verdict == "abstained" and expected == "wait" and graded:
        causes.append("воздержание засчитано отдельно: это не хит и не промах по направлению")

    alternatives = []
    if start_price and end_close:
        long_pct = _pct(start_price, end_close)
        alternatives.append({"name": "купить и держать до конца горизонта", "return_pct": long_pct,
                             "note": "close→close, без костов"})
        alternatives.append({"name": "продать и держать до конца горизонта",
                             "return_pct": None if long_pct is None else round(-long_pct, 3),
                             "note": "close→close, без костов"})
        if rule_alt:
            alternatives.append(rule_alt)
        alternatives.extend(_zone_counterfactuals(zones, end_close)[:5])
        alternatives.append({"name": "не торговать", "return_pct": 0.0, "note": "нулевой риск"})
    profitable = [a for a in alternatives if isinstance(a.get("return_pct"), (int, float))]
    best = max(profitable, key=lambda a: a["return_pct"]) if profitable else None

    return {
        "record_id": record.get("id"),
        "created_at": record.get("created_at"),
        "snapshot_at": record.get("snapshot_at"),
        "symbol": symbol,
        "horizon_hours": horizon,
        "horizon_end": end.isoformat(),
        "bars_in_window": len(window),
        "thesis": {
            "bias": item.get("bias"),
            "conviction": item.get("ai_conviction"),
            "probabilities": item.get("scenario_probabilities") or {},
            "signal": item.get("engine_signal") or item.get("ai_verdict"),
            "entry": item.get("entry"),
            "sl": item.get("sl"),
            "tp": item.get("tp"),
            "reason": item.get("ai_reason"),
            "plan": item.get("ai_plan"),
            "invalidates": item.get("ai_invalidates"),
            "veto": item.get("veto"),
            "holdout_ok": item.get("holdout_ok"),
            "trends": item.get("trends") or {},
            "patterns": item.get("patterns") or [],
        },
        "actual": {
            "status": scenario.get("status") or hourly.get("status") or "pending",
            "realized_class": realized,
            "delta_pct": delta_pct,
            "sigma_pct": sigma_pct,
            "brier": scenario.get("brier_score"),
            "start_price": start_price,
            "end_close": end_close,
            "mfe_pct": mfe,
            "mae_pct": mae,
            "direction_hit": hourly.get("direction_hit"),
        },
        "verdict": verdict,
        "context": context,
        "zones": zones,
        "zone_stats": {
            "total": len(zones),
            "touched": len(touched),
            "reacted": len(reacted),
            "failed": len(failed),
            "untouched": len(untouched),
        },
        "causes": causes,
        "alternatives": alternatives,
        "best_alternative": best,
        "costs_note": "расчёты close→close по закрытым H1; спред и проскальзывание не вычтены",
    }


def build_reviews(records: list[dict], symbol: str, candles: list[dict], limit: int = 50) -> list[dict]:
    out = []
    for record in records:
        if record.get("record_type") != "assistant_forecast":
            continue
        review = build_review(record, symbol, candles)
        if review:
            out.append(review)
    out.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return out[:max(1, limit)]


def summary_line(review: dict) -> str:
    """One-line verdict for tables and list views."""
    v = review.get("verdict")
    delta = (review.get("actual") or {}).get("delta_pct")
    delta_s = f"{delta:+.2f}%" if isinstance(delta, (int, float)) else "—"
    expected = (review.get("thesis") or {}).get("bias") or "none"
    best = review.get("best_alternative") or {}
    tail = ""
    if v == "miss" and isinstance(best.get("return_pct"), (int, float)):
        tail = f" · лучше было: {best['name']} {best['return_pct']:+.2f}%"
    return f"{v}: ожидали {expected}, факт {delta_s}{tail}"
