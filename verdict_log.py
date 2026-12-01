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
                     for r in records if r.get("record_type") == "ai_verdict"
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
                            for r in records if r.get("record_type") == "ai_verdict"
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
        compact.append(row)
    return {"count": len(records), "records": compact,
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
    raw = record.get("thesis_generated") if record.get("record_type") == "ai_verdict" else None
    raw = raw or record.get("created_at")
    return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone(timezone.utc)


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
              prompt_exact: bool | None = None) -> dict | None:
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
            "ai_reason": str(ai.get("reason") or "")[:3000],
            "ai_plan": str(ai.get("plan") or "")[:2000],
            "ai_invalidates": str(ai.get("invalidates") or "")[:1500],
            "ai_data_trust": str(ai.get("data_trust") or "")[:1500],
            "horizons": {str(h): {"status": "pending"} for h in HORIZONS}
                        if decision != "invalid" else
                        {str(h): {"status": "not_applicable"} for h in HORIZONS},
        }

    record = {
        "id": uuid.uuid4().hex,
        "record_key": identity,
        "record_type": "ai_verdict",
        "created_at": generated,
        "thesis_generated": thesis_generated,
        "source": thesis.get("source"),
        "provider": verdict.get("provider"), "model": verdict.get("model"),
        "market_read": str(verdict.get("market_read") or "")[:3000],
        "total_risk_note": str(verdict.get("total_risk_note") or "")[:2000],
        "feedback_used": feedback_used or {},
        "market_snapshot": _json_safe(market_snapshot),
        "prompt_sha256": hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()
                         if prompt_text is not None else None,
        "prompt_exact": (prompt_text is not None) if prompt_exact is None else bool(prompt_exact),
        "prompt_text": prompt_text,
        "model_response": _json_safe(verdict.get("raw_model_response") or {
            "market_read": verdict.get("market_read"),
            "total_risk_note": verdict.get("total_risk_note"),
            "symbols": verdict.get("symbols") or {},
        }),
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


def feedback_context() -> dict:
    """Compact, verified numeric feedback for the next model prompt."""
    records = [r for r in _load()["records"] if r.get("record_type") == "ai_verdict"]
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
            "recent_verified": recent[:8]}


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
            if any((item.get("horizons") or {}).get(str(h), {}).get("status") == "pending"
                   for h in HORIZONS):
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
    for rec in data["records"]:
        if ai_only and rec.get("record_type") != "ai_verdict":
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
            # close меняется. Нужны завершённые UTC-даты строго после снимка.
            future = frame[frame.index.map(lambda x: asof_date < x.date() < today_utc)]
            closes = future["close"].dropna().tolist()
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
                else:
                    # Abstention is not labelled right/wrong without an entry
                    # level. Record subsequent movement, so missed moves are
                    # visible without pretending a hypothetical trade existed.
                    outcome["direction_correct"] = None
                item["horizons"][str(horizon)] = outcome
                graded_updates.append((rec.get("id"), sym, str(horizon), outcome))

    graded = 0
    if graded_updates or ai_only:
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
            if ai_only:
                latest["last_ai_grade_check"] = now.isoformat()
                latest["last_ai_grade_errors"] = errors[:20]
            if graded or ai_only:
                _save(latest)
    return {"graded": graded, "pending_symbols": len(pending), "errors": errors,
            "log": list_records()}
