"""Обязательный содержательный прогноз после каждого анализа.

Никакого LLM-вызова: сценарий, bias и зоны выводятся детерминированно из
упакованного снимка AnalysisContext. Направление НЕ захардкожено — берётся из
поля `direction` снимка; для инструмента без покрытия пишется технический skip.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import liquidity_desk.core.verdict_log as verdict_log

# Фактическая идентичность ассистента, формирующего текст/оценки.
# Источник — config/assistant_identity.json (обновляется при смене модели),
# LD_ASSISTANT_MODEL переопределяет для конкретной сессии/процесса.
# Исторический дефолт оставлен как fallback для отсутствующего конфига;
# archives не переписываются.
_HISTORICAL_MODEL = "qwen3.8-omni-flash (OpenCode assistant)"
_IDENTITY_FILE = Path(__file__).resolve().parents[2] / "config" / "assistant_identity.json"


def _configured_model() -> str:
    try:
        data = json.loads(_IDENTITY_FILE.read_text(encoding="utf-8"))
        model = data.get("model")
        if isinstance(model, str) and model.strip():
            return model.strip()
    except (OSError, ValueError, AttributeError):
        pass
    return _HISTORICAL_MODEL


ASSISTANT_MODEL = os.environ.get("LD_ASSISTANT_MODEL") or _configured_model()
PROVIDER = "OpenCode assistant (not verdict cascade)"
HORIZON_HOURS = 36

_TREND_KEYS = ("trend_w1", "trend_d1", "trend_h4", "trend_h1")
_ZONE_BELOW = ("zone_below", "support", "range.low")
_ZONE_ABOVE = ("zone_above", "resistance", "range.high")


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _measurable(market: dict, ctx: dict) -> bool:
    """Инструмент без покрытия не получает выдуманного прогноза."""
    price = market.get("price")
    if not market.get("ok") or not _num(price) or float(price) <= 0:
        return False
    cal = ctx.get("calendar") or {}
    if cal.get("status") in ("error", "stale") or market.get("symbol") in (cal.get("uncovered") or []):
        return False
    if market.get("backtest") is None:
        return False
    reason = str(market.get("news_veto_reason") or "")
    if "покрытия календарём" in reason or "coverage unknown" in reason.lower():
        return False
    return True


def _probabilities(market: dict) -> dict:
    """Детерминированная оценка из трендов, RSI и direction снимка."""
    trends = market.get("trends") or {}
    bulls = sum(1 for k in _TREND_KEYS if trends.get(k) == "bullish")
    bears = sum(1 for k in _TREND_KEYS if trends.get(k) == "bearish")
    bias = market.get("direction")
    rsi = market.get("rsi_h1")
    up = 10 + 6 * bulls + (6 if bias == "long" else 0)
    down = 10 + 6 * bears + (6 if bias == "short" else 0)
    if _num(rsi):
        if float(rsi) > 70:
            down += 6
            up -= 4
        elif float(rsi) < 30:
            up += 6
            down -= 4
    up = max(5, min(60, int(up)))
    down = max(5, min(60, int(down)))
    sideways = 100 - up - down
    if sideways < 10:
        # неistaем направление, чтобы сохранить сумму и не уйти в 0
        shrink = (10 - sideways + 1) // 2
        up = max(5, up - shrink)
        down = max(5, down - shrink)
        sideways = 100 - up - down
    return {"up_pct": up, "down_pct": down, "sideways_pct": sideways}


def _pick(candidates: list, names: tuple, side: str, price: float,
          exclude: set | None = None) -> dict | None:
    pool = [c for c in candidates if c.get("basis") in names and _num(c.get("level"))]
    if exclude:
        pool = [c for c in pool if (c.get("basis"), c["level"]) not in exclude]
    if side == "below":
        pool = [c for c in pool if float(c["level"]) < price]
        pool.sort(key=lambda c: float(c["level"]), reverse=True)
    else:
        pool = [c for c in pool if float(c["level"]) > price]
        pool.sort(key=lambda c: float(c["level"]))
    return pool[0] if pool else None


def _zones(market: dict) -> list:
    price = float(market["price"])
    candidates = market.get("candidate_reversal_levels") or []
    trends = market.get("trends") or {}
    bias = market.get("direction")
    trust = 42 + 4 * sum(1 for k in _TREND_KEYS if trends.get(k) == "bearish")
    out = []
    seen = set()

    def add(c, direction: str):
        if not c:
            return
        key = (c.get("basis"), c["level"])
        if key in seen:
            return
        seen.add(key)
        boost = 4 if (direction == "up" and bias == "long") or (
            direction == "down" and bias == "short") else 0
        out.append({
            "basis": c["basis"], "level": c["level"],
            "direction_after_touch": direction,
            "reaction_probability_pct": min(75, trust + boost),
            "condition": (f"касание {c['level']} и закрытие H1 "
                          f"{'выше' if direction == 'up' else 'ниже'} уровня"),
        })

    # Structural level (validated by backtest) + ALL engine M15 levels.
    # M15 levels live in candidate_reversal_levels (the user watches M15
    # reversals); the original selector ignored them entirely, and the first
    # fix took only the nearest M15 per side, which let a second M15 level
    # hide behind a fresher one (GBPJPY 205.89 was skipped when 206.638 sat
    # closer to price). A level below price reacts as support (up), above
    # price as resistance (down). Nearest-first keeps zone order stable.
    for side, direction, names in (
        ("below", "up", _ZONE_BELOW),
        ("above", "down", _ZONE_ABOVE),
    ):
        structural = _pick(candidates, names, side, price)
        add(structural, direction)
    for c in sorted(candidates, key=lambda x: abs(float(x["level"]) - price)):
        if c.get("basis") != "mtf.m15" or not _num(c.get("level")):
            continue
        level = float(c["level"])
        if abs(level - price) <= 1e-9:
            continue
        add(c, "up" if level < price else "down")
    return out


def build_forecast(ctx) -> dict:
    """Прогноз из снимка: содержательный для измеримых, технический skip иначе."""
    symbols = {}
    for sym, market in (ctx.symbols or {}).items():
        if not _measurable(market, ctx.thesis):
            symbols[sym] = {
                "verdict": "skip", "bias": "none", "conviction": 1,
                "scenario_probabilities": None, "reversal_zones": [],
                "reason": "нет покрытия (календарь/бэктест/цена) — направление не выдумывается",
                "plan": "наблюдать, не торговать",
                "invalidates": "появление покрытия и валидного бэктеста",
                "data_trust": "инструмент не измерим в этом снимке",
            }
            continue
        bias = market.get("direction") if market.get("direction") in ("long", "short") else "none"
        sig = market.get("engine_signal")
        verdict = sig if sig in ("buy", "sell") else "wait"
        conviction = market.get("conviction") or 0
        if not isinstance(conviction, int) or isinstance(conviction, bool):
            conviction = 0
        trends = market.get("trends") or {}
        agree = sum(1 for k in _TREND_KEYS if trends.get(k) == ("bullish" if bias == "long" else "bearish"))
        reasons = [f"{k}={trends[k]}" for k in _TREND_KEYS if k in trends]
        symbols[sym] = {
            "verdict": verdict, "bias": bias, "conviction": max(1, min(5, conviction or 1)),
            "scenario_probabilities": _probabilities(market),
            "reversal_zones": _zones(market),
            "reason": f"снимок: direction={bias}, согласие ТФ {agree}/4 ({', '.join(reasons) or 'нет'})",
            "plan": "ждать касания зоны и подтверждения закрытием H1",
            "invalidates": "закрытие H1 по другую сторону ближайшей зоны",
            "data_trust": (f"календарь={((ctx.thesis.get('calendar') or {}).get('status'))}; "
                           f"бэктест={'есть' if market.get('backtest') else 'нет'}"),
        }
    meta = ctx.thesis.get("breadth") or {}
    return {
        "market_snapshot": ctx.snapshot,
        "market_read": (f"снимок {ctx.generated}: широта "
                        f"лонг={len(meta.get('long') or [])}, шорт={len(meta.get('short') or [])}, "
                        f"без направления={len(meta.get('none') or [])}; "
                        "прогноз выведен из этого снимка, без вызова внешней модели"),
        "total_risk_note": "оценки субъективны и не калиброваны; зоны только из candidate_reversal_levels; финальность баров источником не подтверждена",
        "symbols": symbols,
    }


def record_for_context(ctx, *, entrypoint: str) -> dict | None:
    """Записать (или подтвердить) предикт для каждого анализа.

    Stale-снимок (деградация до банка прошлых данных) не имеет права
    порождать прогноз: это была бы симуляция на устаревших ценах.
    """
    if ctx.thesis.get("stale") or ctx.thesis.get("degraded"):
        import liquidity_desk.core.decision_debug as decision_debug
        decision_debug.log_abstention(
            "ALL", "skip", "снимок stale/degraded — прогноз не записан",
            source=f"assistant-forecast:{entrypoint}",
            detail={"generated": ctx.generated})
        return None
    forecast = build_forecast(ctx)
    record = verdict_log.record_assistant(
        ctx.thesis, forecast, model=ASSISTANT_MODEL,
        horizon_hours=HORIZON_HOURS, entrypoint=entrypoint,
        snapshot_sha256=ctx.snapshot_sha256)
    # Развёрнутая причина воздержания — только в технический DEBUG-журнал.
    import liquidity_desk.core.decision_debug as decision_debug
    for sym, item in forecast["symbols"].items():
        if item.get("verdict") not in ("wait", "skip"):
            continue
        thesis_sym = (ctx.thesis.get("symbols") or {}).get(sym) or {}
        timing = thesis_sym.get("timing") or {}
        decision_debug.log_abstention(
            sym, item["verdict"],
            item.get("reason") or "причина не указана",
            source=f"assistant-forecast:{entrypoint}",
            detail={"kill_zone": bool(timing.get("kill_zone")),
                    "veto": bool(timing.get("veto")),
                    "veto_reason": timing.get("veto_reason"),
                    "engine_signal": (ctx.symbols.get(sym) or {}).get("engine_signal")})
    return record
