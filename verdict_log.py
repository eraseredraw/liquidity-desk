"""Append-only archive of AI verdicts, market inputs and verified outcomes.

This archive is separate from the execution ledger. Every successful fresh AI
response is stored with the exact packed market snapshot used in its prompt;
directional forecasts and wait/skip calls are later measured against completed
daily bars. Only verified numeric feedback is summarized into future prompts.
"""

from __future__ import annotations

import json
import hashlib
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path

HERE = Path(__file__).parent
LOG_FILE = HERE / "verdict_journal.json"
HORIZONS = (1, 3, 5)
_FETCH_OVERRIDE = None  # tests only
_LOCK = threading.RLock()


def _load() -> dict:
    try:
        data = json.loads(LOG_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("records"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"schema": 1, "records": []}


def _save(data: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=LOG_FILE.parent, prefix=".verdict-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(tmp, LOG_FILE)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _json_safe(value):
    """Keep snapshots strict-JSON serializable (NaN/Infinity become null)."""
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, float) and not isfinite(value):
        return None
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def list_records(limit: int = 100) -> dict:
    records = _load()["records"]
    records = sorted(records, key=lambda r: r.get("created_at", ""), reverse=True)
    valid_ai_records = [r for r in records if r.get("record_type") == "ai_verdict"
                        and r.get("timestamp_order_valid") is True]
    summary = {}
    ai_summary = {}
    abstention_summary = {}
    for horizon in HORIZONS:
        graded = [((x.get("horizons") or {}).get(str(horizon)) or {})
                  for r in records for x in (r.get("symbols") or {}).values()]
        graded = [g for g in graded if g.get("status") == "graded"
                  and g.get("direction_correct") is not None]
        summary[str(horizon)] = {
            "n": len(graded),
            "correct": sum(bool(g.get("direction_correct")) for g in graded),
            "accuracy_pct": round(sum(bool(g.get("direction_correct")) for g in graded)
                                   / len(graded) * 100, 1) if graded else None,
            "mean_bias_return_pct": round(sum(float(g.get("bias_return_pct", 0)) for g in graded)
                                           / len(graded), 3) if graded else None,
        }
        ai_graded = [((x.get("horizons") or {}).get(str(horizon)) or {})
                     for r in valid_ai_records
                     for x in (r.get("symbols") or {}).values()]
        ai_graded = [g for g in ai_graded if g.get("status") == "graded"
                     and g.get("direction_correct") is not None]
        ai_summary[str(horizon)] = {
            "n": len(ai_graded),
            "correct": sum(bool(g.get("direction_correct")) for g in ai_graded),
            "accuracy_pct": round(sum(bool(g.get("direction_correct")) for g in ai_graded)
                                   / len(ai_graded) * 100, 1) if ai_graded else None,
            "mean_bias_return_pct": round(sum(float(g.get("bias_return_pct", 0)) for g in ai_graded)
                                           / len(ai_graded), 3) if ai_graded else None,
        }
        abstention_moves = [float((((x.get("horizons") or {}).get(str(horizon)) or {})
                                   .get("absolute_return_pct") or 0))
                             for r in valid_ai_records
                            for x in (r.get("symbols") or {}).values()
                            if x.get("ai_verdict") in ("wait", "skip")
                            and ((x.get("horizons") or {}).get(str(horizon)) or {}).get("status") == "graded"]
        abstention_summary[str(horizon)] = {
            "n": len(abstention_moves),
            "mean_absolute_move_pct": round(sum(abstention_moves) / len(abstention_moves), 3)
                                      if abstention_moves else None,
        }
    compact = []
    for record in records[:max(0, min(limit, 500))]:
        row = dict(record)
        row["has_snapshot"] = bool(row.pop("market_snapshot", None))
        feedback = row.pop("feedback_used", {}) or {}
        row["feedback_forecasts_used"] = feedback.get("verified_ai_forecasts", 0)
        row["feedback_abstentions_used"] = feedback.get("graded_abstentions", 0)
        row.pop("prompt_text", None)
        row.pop("model_response", None)
        row.pop("raw_model_text", None)
        compact.append(row)
    return {"count": len(records), "assistant_count": sum(r.get("record_type") == "assistant_forecast" for r in records),
            "records": compact,
            "horizons": list(HORIZONS), "summary": summary,
            "ai_summary": ai_summary, "abstention_summary": abstention_summary}


def get_record(record_id: str) -> dict | None:
    """Return a full auditable archive entry, including exact model inputs."""
    for record in _load()["records"]:
        if record.get("id") == record_id:
            return record
    return None


def _record_snapshot_time(record: dict) -> datetime:
    """Use market-data timestamp, not model completion time, for grading."""
    raw = record.get("thesis_generated") or record.get("created_at")
    return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(timezone.utc)


def _timestamp_order(snapshot_at, request_at, response_at) -> bool:
    try:
        times = [datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                 for value in (snapshot_at, request_at, response_at)]
        if any(value.tzinfo is None for value in times):
            return False
        snapshot, request, response = [value.astimezone(timezone.utc) for value in times]
        return snapshot <= request <= response
    except (TypeError, ValueError):
        return False


def capture(thesis: dict, note: str = "") -> dict:
    """Legacy manual system snapshot. New AI responses use :func:`record_ai`."""
    from signals_log import classify

    created = datetime.now(timezone.utc)
    symbols = {}
    for sym, th in (thesis.get("symbols") or {}).items():
        if not th or not th.get("ok"):
            continue
        lv = th.get("levels") or {}
        direction = th.get("direction") or {}
        timing = th.get("timing") or {}
        validation = th.get("validation") or {}
        cls = classify(sym, th)
        signal = lv.get("engine_signal")
        # Prediction bias is informational. Trade action is stricter and never
        # inferred from direction alone or from stale/missing market data.
        bias = direction.get("direction") if direction.get("direction") in ("long", "short") else "none"
        fresh = not th.get("stale") and not thesis.get("degraded")
        action = "wait"
        if (fresh and cls["tier"] == "A" and signal in ("buy", "sell")
                and validation.get("holdout_ok") is True and not timing.get("veto")
                and timing.get("kill_zone") is True):
            action = "buy" if signal == "buy" else "sell"
        symbols[sym] = {
            "price": lv.get("price"), "bias": bias, "action": action,
            "engine_signal": signal, "tier": cls["tier"],
            "holdout_ok": validation.get("holdout_ok"),
            "veto": bool(timing.get("veto")), "fresh": fresh,
            "entry": lv.get("entry"), "sl": lv.get("sl"), "tp": lv.get("tp"),
            "dist_atr": cls.get("dist_atr"),
            "trends": (direction.get("trends") or {}),
            "zones": {"below": lv.get("zone_below"), "above": lv.get("zone_above")},
            "event": ((th.get("event") or {}).get("event") or {}).get("title")
                     or ((th.get("event") or {}).get("past") or {}).get("title"),
            "blocking": cls.get("blocking", []),
            "reasons": (direction.get("reasons") or []) + (direction.get("risks") or []),
            "horizons": {str(h): {"status": "pending"} for h in HORIZONS},
        }

    record = {
        "id": uuid.uuid4().hex,
        "record_type": "manual_system_snapshot",
        "created_at": created.isoformat(),
        "thesis_generated": thesis.get("generated"),
        "source": thesis.get("source"),
        "note": str(note or "").strip()[:1000],
        "symbols": symbols,
    }
    record = _json_safe(record)
    with _LOCK:
        data = _load()
        data["records"].append(record)
        _save(data)
    return record


def record_ai(thesis: dict, verdict: dict, market_snapshot: dict,
              feedback_used: dict | None = None, prompt_text: str | None = None,
              prompt_exact: bool | None = None, request_at: str | None = None,
              prompt_version: str | None = None, rules_version: str | None = None) -> dict | None:
    """Persist one successful model verdict, idempotently, with exact inputs."""
    if not verdict.get("ok") or verdict.get("stale"):
        return None
    generated = verdict.get("generated")
    thesis_generated = thesis.get("generated")
    identity = "|".join(str(x or "") for x in
                        (thesis_generated, generated, verdict.get("provider"), verdict.get("model")))
    if not generated or not thesis_generated:
        # A successful response without provenance cannot be reliably deduped.
        return None

    ai_symbols = verdict.get("symbols") or {}
    market_symbols = (market_snapshot.get("symbols") or {})
    symbols = {}
    for sym, ai in ai_symbols.items():
        market = market_symbols.get(sym) or {}
        backtest = market.get("backtest") or {}
        decision = ai.get("verdict") if ai.get("verdict") in ("long", "short", "wait", "skip") else "invalid"
        direction = decision if decision in ("long", "short") else "none"
        price = market.get("price")
        if not isinstance(price, (int, float)) or not isfinite(float(price)):
            price = None
        symbols[sym] = {
            "price": price,
            "bias": direction,
            "action": decision,
            "tier": market.get("tier"),
            "engine_signal": market.get("engine_signal"),
            "system_bias": market.get("direction"),
            "holdout_ok": backtest.get("holdout_ok"),
            "veto": market.get("news_veto"),
            "entry": market.get("entry"), "sl": market.get("sl"), "tp": market.get("tp"),
            "zones": {"below": market.get("zone_below"), "above": market.get("zone_above")},
            "ai_verdict": decision,
            "ai_conviction": ai.get("conviction"),
            "scenario_horizon_sessions": 3,
            "scenario_probabilities": _json_safe(ai.get("scenario_probabilities")),
            "reversal_zones": [{**_json_safe(zone),
                                "outcome": {"status": "pending", "horizon_bars": 3}}
                               for zone in (ai.get("reversal_zones") or [])],
            "scenario_evaluation": {"status": "awaiting_preregistered_outcome_rule"},
            "ai_reason": str(ai.get("reason") or "")[:3000],
            "ai_plan": str(ai.get("plan") or "")[:2000],
            "ai_invalidates": str(ai.get("invalidates") or "")[:1500],
            "ai_data_trust": str(ai.get("data_trust") or "")[:1500],
            "horizons": {str(h): {"status": "pending"} for h in HORIZONS}
                        if decision != "invalid" else
                        {str(h): {"status": "not_applicable"} for h in HORIZONS},
        }

    snapshot_at = thesis.get("snapshot_at") or thesis_generated
    request_time = request_at or verdict.get("request_at")
    response_time = verdict.get("response_at") or generated
    record = {
        "id": uuid.uuid4().hex,
        "record_key": identity,
        "record_type": "ai_verdict",
        "created_at": generated,
        "snapshot_at": snapshot_at,
        "request_at": request_time,
        "response_at": response_time,
        "timestamp_order_valid": _timestamp_order(snapshot_at, request_time, response_time),
        "timestamp_semantics": "snapshot_at is thesis assembly completion, not per-source quote/bar close time",
        "bar_finality": "unknown_from_source",
        "market_snapshot_truncated_in_prompt": verdict.get("market_snapshot_truncated_in_prompt"),
        "thesis_generated": thesis_generated,
        "source": thesis.get("source"),
        "provider": verdict.get("provider"), "model": verdict.get("model"),
        "market_read": str(verdict.get("market_read") or "")[:3000],
        "total_risk_note": str(verdict.get("total_risk_note") or "")[:2000],
        "feedback_used": feedback_used or {},
        "market_snapshot": _json_safe(market_snapshot),
        "market_snapshot_sha256": hashlib.sha256(json.dumps(
            _json_safe(market_snapshot), ensure_ascii=False,
            sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest(),
        "prompt_version": prompt_version or verdict.get("prompt_version"),
        "rules_version": rules_version or verdict.get("rules_version"),
        "prompt_sha256": hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()
                         if prompt_text is not None else None,
        "prompt_exact": (prompt_text is not None) if prompt_exact is None else bool(prompt_exact),
        "prompt_text": prompt_text,
        "model_response": _json_safe(verdict.get("raw_model_response") or {
            "market_read": verdict.get("market_read"),
            "total_risk_note": verdict.get("total_risk_note"),
            "symbols": verdict.get("symbols") or {},
        }),
        "raw_model_text": str(verdict.get("raw_model_text") or ""),
        "raw_model_text_sha256": hashlib.sha256(
            str(verdict.get("raw_model_text") or "").encode("utf-8")).hexdigest(),
        "symbols": symbols,
    }
    record = _json_safe(record)
    with _LOCK:
        data = _load()
        for old in data["records"]:
            if old.get("record_key") == identity:
                return old
        data["records"].append(record)
        _save(data)
    return record


def record_assistant(thesis: dict, forecast: dict, model: str,
                     horizon_hours: int = 36) -> dict:
    """Persist assistant-authored forecast separately from external LLM output."""
    from datetime import timedelta

    snapshot = forecast.get("market_snapshot") or {}
    snapshot_symbols = snapshot.get("symbols") or {}
    if not snapshot_symbols:
        raise ValueError("assistant forecast requires packed market_snapshot with symbols")
    snapshot_at = thesis.get("generated")
    created = datetime.now(timezone.utc)
    symbols = {}
    for sym, item in (forecast.get("symbols") or {}).items():
        market = snapshot_symbols.get(sym) or {}
        if not market:
            raise ValueError(f"{sym}: missing symbol in market_snapshot")
        probabilities = item.get("scenario_probabilities")
        zones = [{**_json_safe(z), "outcome": {"status": "pending", "horizon_hours": horizon_hours}}
                 for z in (item.get("reversal_zones") or [])]
        if probabilities is not None:
            keys = ("up_pct", "down_pct", "sideways_pct")
            values = [probabilities.get(k) for k in keys]
            if (not isinstance(probabilities, dict)
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in values)
                    or sum(values) != 100):
                raise ValueError(f"{sym}: scenario probabilities must be integers summing to 100")
        candidates = market.get("candidate_reversal_levels") or []
        for zone in zones:
            basis, level = zone.get("basis"), zone.get("level")
            if not any(c.get("basis") == basis and float(c.get("level")) == float(level)
                       for c in candidates if c.get("level") is not None):
                raise ValueError(f"{sym}: reversal zone must quote an exact market candidate level")
            if zone.get("direction_after_touch") not in ("up", "down"):
                raise ValueError(f"{sym}: reversal zone direction must be up or down")
            if not isinstance(zone.get("condition"), str) or not zone["condition"].strip():
                raise ValueError(f"{sym}: reversal zone condition is required")
        level_titles = {
            "price": ("Цена снимка", "Текущая цена в момент формирования прогноза."),
            "zone_below": ("Пул ликвидности снизу", "Нижняя зона ликвидности из рыночного снимка."),
            "zone_above": ("Пул ликвидности сверху", "Верхняя зона ликвидности из рыночного снимка."),
            "support": ("Поддержка", "Ближайшая расчётная поддержка из снимка."),
            "resistance": ("Сопротивление", "Ближайшее расчётное сопротивление из снимка."),
            "equilibrium": ("Равновесие", "Расчётный уровень равновесия из снимка."),
            "entry": ("Уровень входа движка", "Условный уровень сигнала; не является исполненным ордером."),
            "sl": ("Уровень отмены / SL движка", "Расчётный стоп-уровень движка; не размещённый ордер."),
            "tp": ("Цель движка", "Расчётная цель движка; не гарантированный прогноз цены."),
        }
        chart_levels = []
        for candidate in market.get("candidate_reversal_levels") or []:
            basis, level = candidate.get("basis"), candidate.get("level")
            title, description = level_titles.get(
                basis, (f"Уровень {basis}", "Расчётный уровень из рыночного снимка."))
            if basis and basis.startswith("range."):
                title = f"Граница диапазона · {basis.split('.', 1)[1]}"
                description = "Расчётная граница диапазона из снимка; не цель с гарантией достижения."
            elif basis and basis.startswith("fib."):
                title = f"Уровень Фибоначчи · {basis.split('.', 1)[1]}"
                description = "Расчётный уровень Фибоначчи из снимка; реакция не подтверждена статистикой."
            matching_zone = next((z for z in zones
                                  if z.get("basis") == basis and z.get("level") == level), None)
            chart_levels.append({
                "basis": basis, "level": level, "title": title,
                "annotation": description,
                "forecast_zone": _json_safe(matching_zone) if matching_zone else None,
            })
        bias = item.get("bias") if item.get("bias") in ("long", "short") else "none"
        symbols[sym] = {
            "price": market.get("price"), "bias": bias,
            "candidate_levels": _json_safe(market.get("candidate_reversal_levels") or []),
            "chart_levels": _json_safe(chart_levels),
            "trends": _json_safe(market.get("trends") or {}),
            "action": item.get("verdict", "wait"),
            "ai_verdict": item.get("verdict", "wait"),
            "ai_conviction": item.get("conviction"),
            "scenario_horizon_hours": horizon_hours,
            "scenario_probabilities": _json_safe(probabilities),
            "reversal_zones": zones,
            "scenario_evaluation": {"status": "awaiting_horizon_close",
                                    "horizon_hours": horizon_hours},
            "ai_reason": str(item.get("reason") or "")[:3000],
            "ai_plan": str(item.get("plan") or "")[:2000],
            "ai_invalidates": str(item.get("invalidates") or "")[:1500],
            "ai_data_trust": str(item.get("data_trust") or "")[:1500],
            "engine_signal": market.get("engine_signal"),
            "system_bias": market.get("direction"),
            "holdout_ok": (market.get("backtest") or {}).get("holdout_ok"),
            "veto": market.get("news_veto"),
            "entry": market.get("entry"), "sl": market.get("sl"), "tp": market.get("tp"),
            "zones": {"below": market.get("zone_below"), "above": market.get("zone_above")},
            "horizons": {str(h): {"status": "not_applicable"} for h in HORIZONS},
            "hourly_outcome": {"status": "pending", "horizon_hours": horizon_hours},
        }
    request_at = created.isoformat()
    response_at = created.isoformat()
    response = {"market_read": forecast.get("market_read"),
                "total_risk_note": forecast.get("total_risk_note"),
                "symbols": forecast.get("symbols") or {}}
    record = {
        "id": uuid.uuid4().hex,
        "record_type": "assistant_forecast",
        "created_at": response_at,
        "snapshot_at": snapshot_at,
        "request_at": request_at,
        "response_at": response_at,
        "timestamp_order_valid": _timestamp_order(snapshot_at, request_at, response_at),
        "timestamp_semantics": "snapshot_at is thesis assembly completion, forecast_at is assistant response time; neither certifies per-source quote/bar close time",
        "forecast_at": response_at,
        "bar_finality": "unknown_from_source",
        "forecast_horizon_hours": horizon_hours,
        "source": thesis.get("source"),
        "provider": "OpenCode assistant (not verdict cascade)",
        "model": model,
        "market_read": str(forecast.get("market_read") or "")[:3000],
        "total_risk_note": str(forecast.get("total_risk_note") or "")[:2000],
        "analysis_basis": "assistant-authored synthesis of current deterministic market snapshot; no verdict LLM call",
        "market_snapshot": _json_safe(snapshot),
        "market_snapshot_sha256": hashlib.sha256(json.dumps(
            _json_safe(snapshot), ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest(),
        "prompt_exact": False,
        "model_response": _json_safe(response),
        "symbols": symbols,
    }
    record = _json_safe(record)
    with _LOCK:
        data = _load()
        data["records"].append(record)
        _save(data)
    return record


def latest_assistant_forecast() -> dict | None:
    """Return newest assistant forecast in chart-friendly, non-secret form."""
    records = [r for r in _load()["records"]
               if r.get("record_type") == "assistant_forecast"]
    if not records:
        return None
    record = max(records, key=lambda r: str(r.get("created_at") or ""))
    return {
        "id": record.get("id"),
        "created_at": record.get("created_at"),
        "snapshot_at": record.get("snapshot_at"),
        "horizon_hours": record.get("forecast_horizon_hours", 36),
        "source": record.get("source"),
        "market_read": record.get("market_read"),
        "total_risk_note": record.get("total_risk_note"),
        "symbols": _json_safe(record.get("symbols") or {}),
    }


def feedback_context() -> dict:
    """Compact, verified numeric feedback for the next model prompt."""
    records = [r for r in _load()["records"] if r.get("record_type") == "ai_verdict"]
    records = [r for r in records if r.get("timestamp_order_valid") is True]
    records.sort(key=lambda r: r.get("created_at", ""))
    by_horizon = {}
    by_symbol = {}
    by_direction = {}
    by_confidence = {}
    abstention_by_horizon = {}
    for horizon in HORIZONS:
        outcomes = []
        symbol_rows = {}
        direction_rows = {"long": [], "short": []}
        confidence_rows = {str(n): [] for n in range(1, 6)}
        abstentions = []
        for rec in records:
            for sym, item in (rec.get("symbols") or {}).items():
                outcome = (item.get("horizons") or {}).get(str(horizon)) or {}
                if (rec.get("record_type") == "ai_verdict"
                        and item.get("ai_verdict") in ("wait", "skip")
                        and outcome.get("status") == "graded"):
                    abstentions.append(float(outcome.get("absolute_return_pct") or 0))
                if outcome.get("status") != "graded" or outcome.get("direction_correct") is None:
                    continue
                row = {"correct": bool(outcome["direction_correct"]),
                       "bias_return_pct": float(outcome.get("bias_return_pct", 0)),
                       "verdict": item.get("ai_verdict"),
                       "conviction": item.get("ai_conviction")}
                outcomes.append(row)
                symbol_rows.setdefault(sym, []).append(row)
                direction_rows.setdefault(str(item.get("ai_verdict")), []).append(row)
                conviction = item.get("ai_conviction")
                if isinstance(conviction, (int, float)) and float(conviction).is_integer():
                    confidence = str(int(conviction))
                    if confidence in confidence_rows:
                        confidence_rows[confidence].append(row)

        def summarize(rows):
            n = len(rows)
            return {"n": n,
                    "accuracy_pct": round(sum(x["correct"] for x in rows) / n * 100, 1) if n else None,
                    "mean_bias_return_pct": round(sum(x["bias_return_pct"] for x in rows) / n, 3) if n else None}

        by_horizon[str(horizon)] = summarize(outcomes)
        by_symbol[str(horizon)] = {sym: summarize(rows) for sym, rows in sorted(symbol_rows.items())}
        by_direction[str(horizon)] = {direction: summarize(rows)
                                      for direction, rows in direction_rows.items()}
        by_confidence[str(horizon)] = {confidence: summarize(rows)
                                       for confidence, rows in confidence_rows.items()}
        abstention_by_horizon[str(horizon)] = {
            "n": len(abstentions),
            "mean_absolute_move_pct": round(sum(abstentions) / len(abstentions), 3) if abstentions else None,
            "moves_at_least_1pct": sum(move >= 1 for move in abstentions),
        }

    # Last few matured calls: numeric facts only, no model prose is replayed.
    recent = []
    for rec in reversed(records):
        for sym, item in (rec.get("symbols") or {}).items():
            if item.get("ai_verdict") not in ("long", "short", "wait", "skip"):
                continue
            outcomes = {str(h): (item.get("horizons") or {}).get(str(h), {}) for h in HORIZONS}
            directional = item.get("ai_verdict") in ("long", "short")
            graded = {h: ({"correct": o.get("direction_correct"),
                           "bias_return_pct": o.get("bias_return_pct")}
                          if directional else
                          {"observed_move_pct": o.get("return_pct"),
                           "absolute_move_pct": o.get("absolute_return_pct")})
                      for h, o in outcomes.items() if o.get("status") == "graded"}
            if graded:
                recent.append({"date": str(rec.get("created_at", ""))[:10],
                               "symbol": sym, "verdict": item["ai_verdict"],
                               "conviction": item.get("ai_conviction"), "outcomes": graded})
        if len(recent) >= 8:
            break
    return {"verified_ai_forecasts": sum(1 for r in records for x in (r.get("symbols") or {}).values()
                                          if x.get("ai_verdict") in ("long", "short") and
                                          any(((x.get("horizons") or {}).get(str(h)) or {}).get("status") == "graded"
                                              for h in HORIZONS)),
            "graded_abstentions": sum(1 for r in records for x in (r.get("symbols") or {}).values()
                                      if x.get("ai_verdict") in ("wait", "skip") and
                                      any(((x.get("horizons") or {}).get(str(h)) or {}).get("status") == "graded"
                                          for h in HORIZONS)),
            "by_horizon": by_horizon, "by_symbol": by_symbol,
            "by_direction": by_direction, "by_confidence": by_confidence,
            "abstention_by_horizon": abstention_by_horizon,
            "recent_verified": recent[:8],
            "outcome_semantics": "provider daily bars selected by UTC date; exchange session and source finality are unverified"}


def grade(today: datetime | None = None, ai_only: bool = False,
          force: bool = False) -> dict:
    """Grade AI calls (or legacy manual calls) on next 1/3/5 completed closes."""
    data = _load()
    now = today or datetime.now(timezone.utc)
    now = now.astimezone(timezone.utc)
    if ai_only and not force:
        try:
            last_check = datetime.fromisoformat(data.get("last_ai_grade_check", "").replace("Z", "+00:00"))
            if last_check.astimezone(timezone.utc).date() == now.date():
                return {"graded": 0, "pending_symbols": 0, "errors": [],
                        "skipped": "checked_today_utc", "log": list_records()}
        except (TypeError, ValueError):
            pass
    today_utc = now.date()
    pending = {}
    for rec in data["records"]:
        if ai_only and rec.get("record_type") != "ai_verdict":
            continue
        if rec.get("record_type") == "assistant_forecast":
            continue  # assistant forecasts use elapsed-hour grading, not daily bars
        if ai_only and rec.get("timestamp_order_valid") is not True:
            continue
        try:
            asof_date = _record_snapshot_time(rec).date()
        except (KeyError, ValueError):
            continue
        if asof_date >= today_utc:
            continue  # same-day snapshot cannot have a completed future daily close
        for sym, item in (rec.get("symbols") or {}).items():
            if not isinstance(item.get("price"), (int, float)) or not isfinite(float(item["price"])):
                continue
            if (rec.get("record_type") != "ai_verdict"
                    and item.get("bias") not in ("long", "short")):
                continue
            horizons_pending = any((item.get("horizons") or {}).get(str(h), {}).get("status") == "pending"
                                   for h in HORIZONS)
            zones_pending = any((z.get("outcome") or {}).get("status") in
                                ("pending", "pending_post_touch")
                                for z in item.get("reversal_zones", []))
            if horizons_pending or zones_pending:
                pending.setdefault(sym, asof_date)

    if not pending:
        if ai_only:
            with _LOCK:
                latest = _load()
                latest["last_ai_grade_check"] = now.isoformat()
                latest["last_ai_grade_errors"] = []
                _save(latest)
        return {"graded": 0, "pending_symbols": 0, "errors": [], "log": list_records()}

    if _FETCH_OVERRIDE is not None:
        fetcher = _FETCH_OVERRIDE
    else:
        import thesis
        fetcher, _label, _workers, _fidelity = thesis.pick_source()

    frames, errors = {}, []
    for sym in pending:
        try:
            from strategy import YAHOO_SYMBOLS
            ticker = YAHOO_SYMBOLS.get(sym)
            if not ticker:
                continue
            frames[sym] = fetcher(ticker, "1d", "1y")
        except Exception as exc:
            errors.append(f"{sym}: {str(exc)[:120]}")

    graded_updates = []
    zone_updates = []
    for rec in data["records"]:
        if ai_only and rec.get("record_type") != "ai_verdict":
            continue
        if rec.get("record_type") == "assistant_forecast":
            continue
        if ai_only and rec.get("timestamp_order_valid") is not True:
            continue
        try:
            asof_date = _record_snapshot_time(rec).date()
        except (KeyError, ValueError):
            continue
        for sym, item in (rec.get("symbols") or {}).items():
            if (rec.get("record_type") != "ai_verdict"
                    and item.get("bias") not in ("long", "short")):
                continue
            frame = frames.get(sym)
            if frame is None or frame.empty:
                continue
            # Не засчитываем текущую дневную свечу: она ещё формируется и её
            # close меняется. Нужны provider daily-бары на UTC-даты после снимка;
            # точные exchange-session границы источник не сообщает.
            future = frame[frame.index.map(lambda x: asof_date < x.date() < today_utc)]
            closes = future["close"].dropna().tolist()
            if rec.get("record_type") == "ai_verdict":
                zone_window = future.iloc[:3]
                for zone_index, zone in enumerate(item.get("reversal_zones", [])):
                    old_outcome = zone.get("outcome") or {}
                    if old_outcome.get("status") not in ("pending", "pending_post_touch"):
                        continue
                    level = zone.get("level")
                    if not isinstance(level, (int, float)) or not isfinite(float(level)):
                        continue
                    touches = [i for i, (_, bar) in enumerate(zone_window.iterrows())
                               if float(bar["low"]) <= float(level) <= float(bar["high"])]
                    if not touches:
                        if len(zone_window) >= 3:
                            zone_updates.append((rec.get("id"), sym, zone_index, {
                                "status": "not_touched", "bars_observed": 3,
                                "reaction_class": None,
                                "note": "no price touch within 3 provider daily bars",
                            }))
                        continue
                    touch_i = touches[0]
                    if touch_i == len(zone_window) - 1 and len(zone_window) >= 3:
                        zone_updates.append((rec.get("id"), sym, zone_index, {
                            "status": "touched_no_followup", "bars_observed": 3,
                            "bars_to_touch": touch_i + 1,
                            "touch_at": zone_window.index[touch_i].isoformat(),
                            "post_touch_bars": 0, "reaction_class": None,
                            "note": "zone touched on final horizon bar; no post-touch bar available",
                        }))
                        continue
                    if len(zone_window) < 3:
                        zone_updates.append((rec.get("id"), sym, zone_index, {
                            "status": "pending_post_touch", "bars_observed": len(zone_window),
                            "bars_to_touch": touch_i + 1,
                            "touch_at": zone_window.index[touch_i].isoformat(),
                            "reaction_class": None,
                        }))
                        continue
                    after_touch = zone_window.iloc[touch_i + 1:]
                    expected = zone.get("direction_after_touch")
                    if not after_touch.empty:
                        if expected == "up":
                            mfe = (float(after_touch["high"].max()) / float(level) - 1) * 100
                            mae = (1 - float(after_touch["low"].min()) / float(level)) * 100
                        else:
                            mfe = (1 - float(after_touch["low"].min()) / float(level)) * 100
                            mae = (float(after_touch["high"].max()) / float(level) - 1) * 100
                        close_return = (float(after_touch["close"].iloc[-1]) / float(level) - 1) * 100
                    else:
                        mfe = mae = close_return = None
                    zone_updates.append((rec.get("id"), sym, zone_index, {
                        "status": "touched_observed", "bars_observed": 3,
                        "bars_to_touch": touch_i + 1,
                        "touch_at": zone_window.index[touch_i].isoformat(),
                        "post_touch_bars": len(after_touch),
                        "post_touch_mfe_pct_in_expected_direction": round(mfe, 4) if mfe is not None else None,
                        "post_touch_mae_pct_against_expected_direction": round(mae, 4) if mae is not None else None,
                        "post_touch_close_return_pct_raw": round(close_return, 4) if close_return is not None else None,
                        "reaction_class": None,
                        "note": "observed OHLC only; reaction success threshold not preregistered",
                    }))
            for horizon in HORIZONS:
                slot = (item.setdefault("horizons", {}).get(str(horizon)) or {"status": "pending"})
                if slot.get("status") != "pending" or len(closes) < horizon:
                    continue
                close = float(closes[horizon - 1])
                ret = (close / float(item["price"]) - 1) * 100
                outcome = {
                    "status": "graded", "sessions": horizon,
                    "close": round(close, 8), "return_pct": round(ret, 4),
                    "absolute_return_pct": round(abs(ret), 4),
                }
                if item.get("bias") in ("long", "short"):
                    signed = ret if item["bias"] == "long" else -ret
                    outcome["bias_return_pct"] = round(signed, 4)
                    outcome["direction_correct"] = signed > 0
                    outcome["direction_hit"] = 1 if signed > 0 else -1 if signed < 0 else 0
                    outcome["net_return_after_costs_pct"] = None
                    outcome["net_return_status"] = "unavailable_no_execution_or_cost_model"
                else:
                    # Abstention is not labelled right/wrong without an entry
                    # level. Record subsequent movement, so missed moves are
                    # visible without pretending a hypothetical trade existed.
                    outcome["direction_correct"] = None
                    outcome["direction_hit"] = None
                    outcome["net_return_after_costs_pct"] = None
                    outcome["net_return_status"] = "not_a_trade"
                item["horizons"][str(horizon)] = outcome
                graded_updates.append((rec.get("id"), sym, str(horizon), outcome))

    graded = 0
    if graded_updates or zone_updates or ai_only:
        # Merge into current archive under lock; do not overwrite a concurrent
        # verdict appended while candle requests were in flight.
        with _LOCK:
            latest = _load()
            by_id = {r.get("id"): r for r in latest["records"]}
            for record_id, sym, horizon, outcome in graded_updates:
                target = by_id.get(record_id)
                if not target:
                    continue
                slot = (target.get("symbols", {}).get(sym, {}).get("horizons", {})
                        .get(horizon) or {"status": "pending"})
                if slot.get("status") != "pending":
                    continue
                target["symbols"][sym].setdefault("horizons", {})[horizon] = outcome
                graded += 1
            for record_id, sym, zone_index, outcome in zone_updates:
                target = by_id.get(record_id)
                if not target:
                    continue
                zones = target.get("symbols", {}).get(sym, {}).get("reversal_zones", [])
                if zone_index >= len(zones):
                    continue
                current = zones[zone_index].get("outcome") or {}
                if current.get("status") not in ("pending", "pending_post_touch"):
                    continue
                zones[zone_index]["outcome"] = outcome
                graded += 1
            if ai_only:
                latest["last_ai_grade_check"] = now.isoformat()
                latest["last_ai_grade_errors"] = errors[:20]
            if graded or ai_only:
                _save(latest)
    return {"graded": graded, "pending_symbols": len(pending), "errors": errors,
            "log": list_records()}


def grade_assistant(now: datetime | None = None, force: bool = False) -> dict:
    """Grade assistant forecasts at elapsed-hour horizon using completed 1h bars.

    Source timestamps/session boundaries are not certified. Outcome stores target
    and actual bar-end timestamps so any overshoot remains visible to the user.
    """
    from datetime import timedelta

    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    data = _load()
    pending = []
    symbols = set()
    for rec in data["records"]:
        if rec.get("record_type") != "assistant_forecast" or rec.get("timestamp_order_valid") is not True:
            continue
        try:
            forecast_at = rec.get("forecast_at") or rec.get("response_at") or rec["snapshot_at"]
            snapshot_at = datetime.fromisoformat(forecast_at.replace("Z", "+00:00")).astimezone(timezone.utc)
        except (KeyError, ValueError):
            continue
        hours = int(rec.get("forecast_horizon_hours") or 36)
        target_at = snapshot_at + timedelta(hours=hours)
        if now < target_at:
            continue
        for sym, item in (rec.get("symbols") or {}).items():
            if (item.get("hourly_outcome") or {}).get("status") == "pending":
                pending.append((rec, sym, snapshot_at, target_at, hours))
                symbols.add(sym)
    if not pending:
        return {"graded": 0, "pending_until_horizon": sum(
            1 for r in data["records"] if r.get("record_type") == "assistant_forecast"
            for x in (r.get("symbols") or {}).values()
            if (x.get("hourly_outcome") or {}).get("status") == "pending"),
            "errors": [], "log": list_records()}

    if _FETCH_OVERRIDE is not None:
        fetcher = _FETCH_OVERRIDE
    else:
        import thesis
        fetcher, _label, _workers, _fidelity = thesis.pick_source()
    from strategy import YAHOO_SYMBOLS
    frames, errors = {}, []
    for sym in symbols:
        ticker = YAHOO_SYMBOLS.get(sym)
        if not ticker:
            errors.append(f"{sym}: no ticker mapping")
            continue
        try:
            frames[sym] = fetcher(ticker, "1h", "1mo")
        except Exception as exc:
            errors.append(f"{sym}: {str(exc)[:120]}")

    updates = []
    for rec, sym, snapshot_at, target_at, hours in pending:
        frame = frames.get(sym)
        if frame is None or frame.empty or not {"high", "low", "close"}.issubset(frame.columns):
            continue
        starts = frame.index
        ends = starts + timedelta(hours=1)
        # Do not use a still-forming hourly bar. Select first completed bar-end
        # at/after target, but refuse large overshoot (closed-market gap).
        mask = (ends >= target_at) & (ends <= now) & (ends <= target_at + timedelta(hours=3))
        candidates = frame.loc[mask]
        if candidates.empty:
            continue
        bar = candidates.iloc[0]
        bar_start = candidates.index[0]
        bar_end = bar_start + timedelta(hours=1)
        item = (rec.get("symbols") or {}).get(sym) or {}
        price = item.get("price")
        if not isinstance(price, (int, float)) or not isfinite(float(price)) or float(price) == 0:
            continue
        ret = (float(bar["close"]) / float(price) - 1) * 100
        bias = item.get("bias")
        outcome = {
            "status": "graded", "horizon_hours": hours,
            "target_at": target_at.isoformat(), "actual_bar_start": bar_start.isoformat(),
            "actual_bar_end": bar_end.isoformat(),
            "bar_end_overshoot_minutes": round((bar_end - target_at).total_seconds() / 60, 1),
            "close": round(float(bar["close"]), 8), "return_pct": round(ret, 4),
            "direction_hit": (1 if ret > 0 else -1 if ret < 0 else 0) if bias == "long"
                             else (-1 if ret > 0 else 1 if ret < 0 else 0) if bias == "short" else None,
            "bias_return_pct": round(ret if bias == "long" else -ret, 4) if bias in ("long", "short") else None,
            "net_return_after_costs_pct": None,
            "net_return_status": "unavailable_no_execution_or_cost_model" if bias in ("long", "short") else "not_a_trade",
            "bar_finality": "assumed_completed_by_bar_end_timestamp; provider does not certify finality",
        }
        updates.append((rec.get("id"), sym, outcome))

    graded = 0
    if updates:
        with _LOCK:
            latest = _load()
            by_id = {r.get("id"): r for r in latest["records"]}
            for record_id, sym, outcome in updates:
                target = by_id.get(record_id)
                slot = ((target or {}).get("symbols", {}).get(sym, {}).get("hourly_outcome") or {})
                if slot.get("status") != "pending":
                    continue
                target["symbols"][sym]["hourly_outcome"] = outcome
                graded += 1
            if graded:
                _save(latest)
    return {"graded": graded, "pending_until_horizon": len(pending) - graded,
            "errors": errors, "log": list_records()}
