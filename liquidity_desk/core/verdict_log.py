"""Append-only archive of AI verdicts, market inputs and verified outcomes.

This archive is separate from the execution ledger. Every successful fresh AI
response is stored with the exact packed market snapshot used in its prompt;
directional forecasts and wait/skip calls are later measured against completed
daily bars. Only verified numeric feedback is summarized into future prompts.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timedelta, timezone
from math import isfinite
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl

HERE = Path(__file__).resolve().parents[2]
# LD_VERDICT_LOG: изолированный журнал для реплея (replay.py) и тестов.
# Живая статистика не должна смешиваться с механическими прогонами на истории.
LOG_FILE = (Path(os.environ["LD_VERDICT_LOG"]) if os.environ.get("LD_VERDICT_LOG")
            else HERE / "var" / "verdict_journal.json")
HORIZONS = (1, 3, 5)
_FETCH_OVERRIDE = None  # tests only
_LOCK = threading.RLock()


_LOCK_LOCAL = threading.local()


@contextlib.contextmanager
def _file_lock(exclusive: bool):
    """Блокировка на уровне файла: webui и sentinel — разные процессы.

    Реентерабельна внутри потока: внешний блок уже держит flock, вложенный
    вызов не открывает второй дескриптор (flock на разных fd одного процесса
    конфликтует сам с собой и дал бы самоблокировку) и ничего не снимает.
    """
    if getattr(_LOCK_LOCAL, "depth", 0):
        _LOCK_LOCAL.depth += 1
        try:
            yield
        finally:
            _LOCK_LOCAL.depth -= 1
        return
    path = Path(LOG_FILE).with_suffix(".lock")
    with open(path, "a+", encoding="utf-8") as handle:
        if os.name == "nt":
            # msvcrt locks a byte range and requires the range to exist. The
            # lock file is private runtime state, so one sentinel byte is safe.
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write("\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        _LOCK_LOCAL.depth = 1
        try:
            yield
        finally:
            _LOCK_LOCAL.depth = 0
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def _locked():
    """Читать-изменить-записать под двумя локами: поток и процесс.

    Любой _load() -> изменение -> _save() обязан идти под этим блоком, иначе
    два процесса (webui, sentinel) теряют записи друг друга (lost update).
    """
    with _LOCK:
        with _file_lock(True):
            yield


def _load() -> dict:
    with _file_lock(False):
        try:
            data = json.loads(Path(LOG_FILE).read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("records"), list):
                return data
        except (OSError, ValueError):
            pass
    return {"schema": 1, "schema_version": 1, "records": []}


def _log_archive_cleanup(path: Path, deleted: Path, st: os.stat_result,
                         reason: str) -> None:
    """Записать след об удалённом архиве в backups/journal_cleanup.jsonl."""
    try:
        backup_dir = path.parent / "backups"
        backup_dir.mkdir(exist_ok=True)
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "event": "archive_deleted",
            "journal": path.name,
            "path": deleted.name,
            "size_bytes": st.st_size,
            "mtime": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
            "reason": reason,
        }
        with open(backup_dir / "journal_cleanup.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _prune_archives(path: Path) -> None:
    """Удалять старые архивы журнала, оставляя запись в журнале чистки.

    Лимиты: LD_JOURNAL_KEEP_ARCHIVES (по умолчанию 3 последних) и
    LD_JOURNAL_ARCHIVE_MAX_AGE_DAYS (по умолчанию 30 дней). Зависшие
    временные файлы записи старше 6 ч тоже убираются. Каждый удалённый файл
    фиксируется в backups/journal_cleanup.jsonl (имя, размер, mtime, причина),
    чтобы история не исчезала бесследно.
    """
    import re
    try:
        pattern = re.compile(rf"^{re.escape(path.stem)}\.\d{{8}}(?:\.\d+)?\.json$")
        archives, stale_tmp = [], []
        now = datetime.now(timezone.utc).timestamp()
        for p in path.parent.iterdir():
            name = p.name
            if name.startswith(".verdict-") and name.endswith(".tmp"):
                try:
                    st = p.stat()
                except OSError:
                    continue
                if now - st.st_mtime > 6 * 3600:
                    stale_tmp.append((p, st))
                continue
            if not pattern.match(name):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            archives.append((st.st_mtime, p, st))
        try:
            keep = max(0, int(os.environ.get("LD_JOURNAL_KEEP_ARCHIVES", "3")))
        except ValueError:
            keep = 3
        try:
            max_age_days = float(os.environ.get("LD_JOURNAL_ARCHIVE_MAX_AGE_DAYS", "30"))
        except ValueError:
            max_age_days = 30.0
        archives.sort(key=lambda item: item[0], reverse=True)
        for idx, (mtime, p, st) in enumerate(archives):
            if idx >= keep:
                reason = "keep_limit"
            elif max_age_days > 0 and (now - mtime) / 86400 > max_age_days:
                reason = "max_age"
            else:
                continue
            try:
                p.unlink()
            except OSError:
                continue
            _log_archive_cleanup(path, p, st, reason)
        for p, st in stale_tmp:
            try:
                p.unlink()
            except OSError:
                continue
            _log_archive_cleanup(path, p, st, "stale_tmp")
    except OSError:
        pass


def _rotate_if_needed() -> None:
    """Архивировать журнал, когда он вырос лимита. Вызывается перед записью.

    Архив называется по имени активного журнала (replay_journal.* отдельно от
    verdict_journal.*), иначе реплей и живой архив сваливаются в одну кучу —
    так случилось 16.12: 2 МБ лимита при 7-12 МБ журналах рождали полную копию
    на каждый сейв и забили диск телефона сотнями файлов.
    """
    try:
        path = Path(LOG_FILE)
        _prune_archives(path)
        limit = int(os.environ.get("LD_JOURNAL_MAX_BYTES", str(64 * 1024 * 1024)))
        if not path.exists() or path.stat().st_size <= limit:
            return
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
        archive = path.with_name(f"{path.stem}.{stamp}.json")
        n = 1
        while archive.exists():
            archive = path.with_name(f"{path.stem}.{stamp}.{n}.json")
            n += 1
        # архивная копия перед заменой основного файла
        import shutil
        backup_dir = path.parent / "backups"
        try:
            backup_dir.mkdir(exist_ok=True)
            shutil.copy2(path, backup_dir / f"{path.stem}.latest.json")
        except OSError:
            pass
        os.replace(path, archive)
    except OSError:
        pass


def _save(data: dict) -> None:
    data = _json_safe(data)
    path = Path(LOG_FILE)
    # Ротация и запись — под тем же EX-локом: иначе другой процесс успевает
    # заменить журнал и наш os.replace ложится поверх только что созданного
    # архива (потеря записей).
    with _file_lock(True):
        _rotate_if_needed()
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".verdict-", suffix=".tmp")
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
    now = datetime.now(timezone.utc)
    maturity = {"graded": 0, "pending_within_horizon": 0, "stale_pending": 0}
    for r in records:
        if r.get("record_type") != "assistant_forecast":
            continue
        try:
            t0 = datetime.fromisoformat(str(r.get("forecast_at") or r.get("created_at")).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            continue
        due = t0 + timedelta(hours=int(r.get("forecast_horizon_hours") or 36) + 6)
        for x in (r.get("symbols") or {}).values():
            status = (x.get("hourly_outcome") or {}).get("status")
            if status in ("graded", "not_measurable"):
                maturity["graded"] += 1
            elif now >= due:
                maturity["stale_pending"] += 1
            else:
                maturity["pending_within_horizon"] += 1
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
        # chart_levels (~8 KB per symbol) and candidate_levels are only needed by
        # the forecast tab and by the detail endpoint. Shipping them in the list
        # made every tab open download ~1.8 MB.
        if row.get("symbols"):
            row["symbols"] = {
                name: {k: v for k, v in sym.items()
                       if k not in ("chart_levels", "candidate_levels")}
                for name, sym in row["symbols"].items()
            }
        compact.append(row)
    return {"count": len(records), "assistant_count": sum(r.get("record_type") == "assistant_forecast" for r in records),
            "records": compact, "forecast_maturity": maturity,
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
    from liquidity_desk.core.signals_log import classify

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
    with _locked():
        data = _load()
        data["records"].append(record)
        _save(data)
    return record


_AI_VERDICTS = ("long", "short", "wait", "skip")
_COMBINED_VERDICTS = ("EXECUTE", "SKIP", "WAIT", "MANUAL_REVIEW")
_CONFIRMATION_WEIGHTS = {"market": 1, "system": 2, "filter": 1}


def _ai_schema_version(verdict: dict, ai_symbols: dict) -> int:
    raw = verdict.get("raw_model_response")
    if isinstance(raw, dict) and raw.get("schema_version") in (1, 2):
        return int(raw["schema_version"])
    if verdict.get("schema_version") in (1, 2):
        return int(verdict["schema_version"])
    for row in (ai_symbols or {}).values():
        if isinstance(row, dict) and ("step_d_verdict" in row or "step_a_independent" in row):
            return 2
    return 1


def _ai_symbol_fields(ai: dict, schema_version: int) -> dict:
    """Canonical archive fields for both legacy v1 and structured v2 answers."""
    if not isinstance(ai, dict):
        ai = {}
    if schema_version != 2:
        decision = ai.get("verdict") if ai.get("verdict") in _AI_VERDICTS else "invalid"
        return {
            "schema_version": 1,
            "decision": decision,
            "conviction": ai.get("conviction"),
            "scenario_probabilities": ai.get("scenario_probabilities"),
            "reversal_zones": ai.get("reversal_zones") or [],
            "reason": ai.get("reason"),
            "plan": ai.get("plan"),
            "invalidates": ai.get("invalidates"),
            "data_trust": ai.get("data_trust"),
            "combined_verdict": None,
            "confidence": ai.get("conviction"),
            "confidence_anchors": None,
            "confirmations": None,
            "confirmation_count": None,
            "confirmation_weight": None,
            "confirmation_sources": None,
            "system_check_status": None,
            "system_checks": None,
            "system_signal": None,
            "filters": None,
            "divergence": None,
            "independent_analysis": None,
        }
    a = ai.get("step_a_independent") if isinstance(ai.get("step_a_independent"), dict) else {}
    b = ai.get("step_b_system_check") if isinstance(ai.get("step_b_system_check"), dict) else {}
    c = ai.get("step_c_filters") if isinstance(ai.get("step_c_filters"), dict) else {}
    d = ai.get("step_d_verdict") if isinstance(ai.get("step_d_verdict"), dict) else {}
    combined = d.get("verdict") if d.get("verdict") in _COMBINED_VERDICTS else "invalid"
    if combined == "EXECUTE":
        decision = d.get("direction") if d.get("direction") in ("long", "short") else "wait"
    elif combined in ("WAIT", "MANUAL_REVIEW"):
        decision = "wait"
    elif combined == "SKIP":
        decision = "skip"
    else:
        decision = "invalid"
    confirmations = d.get("confirmations") if isinstance(d.get("confirmations"), list) else []
    sources = sorted({str(x.get("source")) for x in confirmations
                      if isinstance(x, dict) and x.get("source") in _CONFIRMATION_WEIGHTS})
    weight = sum(_CONFIRMATION_WEIGHTS.get(str(x.get("source")), 0)
                 for x in confirmations if isinstance(x, dict))
    return {
        "schema_version": 2,
        "decision": decision,
        "conviction": d.get("confidence"),
        "scenario_probabilities": a.get("scenario_probabilities"),
        "reversal_zones": a.get("reversal_zones") or [],
        "reason": d.get("reason"),
        "plan": d.get("plan"),
        "invalidates": a.get("invalidates"),
        "data_trust": a.get("data_trust"),
        "combined_verdict": combined,
        "confidence": d.get("confidence"),
        "confidence_anchors": d.get("confidence_anchors"),
        "confirmations": confirmations,
        "confirmation_count": len(confirmations),
        "confirmation_weight": weight,
        "confirmation_sources": sources,
        "system_check_status": b.get("status"),
        "system_checks": b.get("checks"),
        "system_signal": b.get("system_signal"),
        "filters": c,
        "divergence": d.get("divergence"),
        "independent_analysis": a,
    }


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
    schema_version = _ai_schema_version(verdict, ai_symbols)
    market_symbols = (market_snapshot.get("symbols") or {})
    symbols = {}
    for sym, ai in ai_symbols.items():
        market = market_symbols.get(sym) or {}
        backtest = market.get("backtest") or {}
        fields = _ai_symbol_fields(ai, schema_version)
        decision = fields["decision"]
        direction = decision if decision in ("long", "short") else "none"
        price = market.get("price")
        if not isinstance(price, (int, float)) or not isfinite(float(price)):
            price = None
        scenario_evaluation = {"status": "awaiting_preregistered_outcome_rule"}
        if schema_version == 2:
            scenario_evaluation.update({
                "horizon_bars": AI_SCENARIO_HORIZON_BARS,
                "horizon_hours": AI_SCENARIO_HORIZON_HOURS,
                "criterion": SCENARIO_DEFINITION,
            })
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
            "ai_conviction": fields["conviction"],
            "schema_version": schema_version,
            "combined_verdict": fields["combined_verdict"],
            "confidence": fields["confidence"],
            "confidence_anchors": _json_safe(fields["confidence_anchors"]),
            "confirmations": _json_safe(fields["confirmations"]),
            "confirmation_count": fields["confirmation_count"],
            "confirmation_weight": fields["confirmation_weight"],
            "confirmation_sources": fields["confirmation_sources"],
            "system_check_status": fields["system_check_status"],
            "system_checks": _json_safe(fields["system_checks"]),
            "system_signal": fields["system_signal"],
            "filters": _json_safe(fields["filters"]),
            "divergence": _json_safe(fields["divergence"]),
            "independent_analysis": _json_safe(fields["independent_analysis"]),
            "scenario_horizon_sessions": 3,
            "scenario_probabilities": _json_safe(fields["scenario_probabilities"]),
            "reversal_zones": [{**_json_safe(zone),
                                "outcome": {"status": "pending", "horizon_bars": 3}}
                               for zone in (fields["reversal_zones"] or [])],
            "scenario_evaluation": scenario_evaluation,
            "ai_reason": str(fields["reason"] or "")[:3000],
            "ai_plan": str(fields["plan"] or "")[:2000],
            "ai_invalidates": str(fields["invalidates"] or "")[:1500],
            "ai_data_trust": str(fields["data_trust"] or "")[:1500],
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
        "schema_version": schema_version,
        "system_check_status": (verdict.get("system_check_status")
                                or (verdict.get("raw_model_response") or {}).get("system_check_status")),
        "system_rules_version": (verdict.get("system_rules_version")
                                 or (verdict.get("raw_model_response") or {}).get("system_rules_version")),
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
    with _locked():
        data = _load()
        for old in data["records"]:
            if old.get("record_key") == identity:
                return old
        data["records"].append(record)
        _save(data)
    return record


def _fingerprint(snapshot: dict) -> str:
    """Отпечаток торгового снимка: цены, bias, зоны, сценарий.

    Отличается от sha тем, что игнорирует служебные поля (generated, ts,
    метаданные провайдера). Нужен, чтобы не плодить копии прогноза каждые
    15 минут, когда рынок по сути не изменился.
    """
    parts = []
    for sym, x in sorted((snapshot.get("symbols") or {}).items()):
        p = x.get("scenario_probabilities") or {}
        parts.append("|".join([
            sym, str(x.get("price")), str(x.get("direction")),
            str(x.get("engine_signal")), str(p.get("up_pct")),
            str(p.get("down_pct")), str(p.get("sideways_pct")),
            ",".join(f"{z.get('basis')}:{z.get('level')}"
                     for z in x.get("candidate_reversal_levels") or []),
        ]))
    return hashlib.sha256(";".join(parts).encode("utf-8")).hexdigest()


def record_assistant(thesis: dict, forecast: dict, model: str,
                     horizon_hours: int = 36, entrypoint: str = "manual",
                     snapshot_sha256: str | None = None) -> dict:
    """Persist assistant-authored forecast separately from external LLM output.

    Дедуп: ключ (trade_fingerprint, symbol, horizon_hours). Повторный
    прогон на том же торговом снимке обновляет last_confirmed_at и НЕ создаёт
    новую graded-строку; изменились цены/уровни — новая запись.
    """
    from datetime import timedelta

    snapshot = forecast.get("market_snapshot") or {}
    snapshot_symbols = snapshot.get("symbols") or {}
    if not snapshot_symbols:
        raise ValueError("assistant forecast requires packed market_snapshot with symbols")
    snapshot_at = thesis.get("generated")
    created = datetime.now(timezone.utc)
    sha = snapshot_sha256 or hashlib.sha256(json.dumps(
        _json_safe(snapshot), ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
    fingerprint = _fingerprint(snapshot)

    # Дедуп по (sha, symbol, horizon). Find existing record with the same snapshot
    # and horizon; merge only symbols not yet there; refresh last_confirmed_at.
    with _locked():
        data = _load()
        existing = next((r for r in data["records"]
                         if r.get("record_type") == "assistant_forecast"
                         and (r.get("trade_fingerprint") or r.get("market_snapshot_sha256")) == fingerprint
                         and r.get("forecast_horizon_hours") == horizon_hours), None)
        if existing is not None:
            existing["last_confirmed_at"] = created.isoformat()
            existing.setdefault("confirmed_entrypoints", [])
            if entrypoint not in existing["confirmed_entrypoints"]:
                existing["confirmed_entrypoints"].append(entrypoint)
            missing = [s for s in (forecast.get("symbols") or {})
                       if s not in (existing.get("symbols") or {})]
            if not missing:
                _save(data)
                return existing
        else:
            existing = None
            missing = []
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
        # Явный сигнал движка buy/sell задаёт направление правила даже там, где
        # сценарный bias снимка ещё нейтрален (например, ожидание отката перед sell).
        rule_direction = bias if bias in ("long", "short") else {
            "buy": "long", "sell": "short"}.get(item.get("verdict"))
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
            # Rule fixed before the fact: first H1 close through entry after forecast_at.
            # It is not an executed order.
            "entry_rule": {
                "level": market.get("entry"),
                "direction": rule_direction,
                "trigger": ("first closed H1 bar after forecast_at with close >= level (long) "
                            "or close <= level (short), inside forecast_horizon_hours"),
                "horizon_hours": horizon_hours,
                "conviction": item.get("conviction"),
                "size_pct": {1: 25, 2: 40, 3: 60, 4: 80, 5: 100}.get(item.get("conviction"), 50),
                "note": "conditional rule fixed before outcome; not an executed order",
            },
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
        "analysis_basis": "deterministic snapshot annotation derived from the packed market snapshot; no verdict LLM call; NOT a calibrated prediction",
        "market_snapshot": _json_safe(snapshot),
        "market_snapshot_sha256": sha,
        "trade_fingerprint": fingerprint,
        "entrypoint": entrypoint,
        "last_confirmed_at": response_at,
        "confirmed_entrypoints": [entrypoint] if entrypoint else [],
        "prompt_exact": False,
        "model_response": _json_safe(response),
        "symbols": symbols,
    }
    record = _json_safe(record)
    with _locked():
        data = _load()
        if existing is not None:
            # тот же снимок, но новый символ: дополняем ту же запись
            latest = next((r for r in data["records"] if r.get("id") == existing.get("id")), None)
            if latest is not None:
                latest.setdefault("symbols", {}).update(
                    {s: v for s, v in symbols.items() if s in missing})
                latest["model_response"] = _json_safe(response)
                latest["last_confirmed_at"] = created.isoformat()
                _save(data)
                return latest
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


def _assistant_feedback(records: list[dict]) -> dict:
    """Measured outcomes of our own preregistered forecasts.

    Only facts already graded against closed H1 bars. No prose from old
    forecasts is replayed into a prompt: a past opinion is not evidence.
    """
    rows = []
    for rec in records:
        if rec.get("record_type") != "assistant_forecast" or rec.get("timestamp_order_valid") is not True:
            continue
        for sym, item in (rec.get("symbols") or {}).items():
            hourly = item.get("hourly_outcome") or {}
            if hourly.get("status") != "graded":
                continue
            bias = item.get("bias")
            if bias not in ("long", "short"):
                continue
            hit = hourly.get("direction_hit")
            capture = hourly.get("move_capture_pct")
            favorable = hourly.get("favorable_excursion_pct")
            adverse = hourly.get("adverse_excursion_pct")
            bars_to = hourly.get("bars_to_favorable")
            scenario = item.get("scenario_outcome") or {}
            zones = [z.get("outcome") or {} for z in item.get("reversal_zones") or []]
            rows.append({
                "symbol": sym, "bias": bias, "conviction": item.get("conviction"),
                "hit": (1 if hit == 1 else 0 if hit in (0, -1) else None),
                "bias_return_pct": hourly.get("bias_return_pct"),
                "capture_pct": capture if isinstance(capture, (int, float)) else None,
                "favorable_pct": favorable if isinstance(favorable, (int, float)) else None,
                "adverse_pct": adverse if isinstance(adverse, (int, float)) else None,
                "bars_to_favorable": bars_to if isinstance(bars_to, int) else None,
                "zone_reacted": sum(1 for z in zones if z.get("reaction_hit") is True),
                "zone_failed": sum(1 for z in zones if z.get("reaction_hit") is False),
                "brier": scenario.get("brier_score") if isinstance(
                    scenario.get("brier_score"), (int, float)) else None,
                "date": str(rec.get("created_at", ""))[:10],
            })

    def agg(subset):
        n = len(subset)
        if not n:
            return {"n": 0}
        hits = [r["hit"] for r in subset if r["hit"] is not None]
        captures = [r["capture_pct"] for r in subset if r["capture_pct"] is not None]
        favs = [r["favorable_pct"] for r in subset if r["favorable_pct"] is not None]
        advs = [r["adverse_pct"] for r in subset if r["adverse_pct"] is not None]
        bars = [r["bars_to_favorable"] for r in subset if r["bars_to_favorable"] is not None]
        briers = [r["brier"] for r in subset if r["brier"] is not None]
        mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None
        return {
            "n": n,
            "direction_hit_pct": round(sum(hits) / len(hits) * 100, 1) if hits else None,
            "mean_bias_return_pct": mean([r["bias_return_pct"] for r in subset
                                          if isinstance(r["bias_return_pct"], (int, float))]),
            "mean_move_capture_pct": mean(captures),
            "captured_at_least_half_pct": round(
                sum(1 for c in captures if c >= 50) / len(captures) * 100, 1) if captures else None,
            "mean_favorable_excursion_pct": mean(favs),
            "mean_adverse_excursion_pct": mean(advs),
            "median_bars_to_favorable": sorted(bars)[len(bars) // 2] if bars else None,
            "mean_brier": mean(briers),
            "zones_reacted": sum(r["zone_reacted"] for r in subset),
            "zones_failed": sum(r["zone_failed"] for r in subset),
        }

    long_rows = [r for r in rows if r["bias"] == "long"]
    short_rows = [r for r in rows if r["bias"] == "short"]
    by_symbol = {}
    for r in rows:
        by_symbol.setdefault(r["symbol"], []).append(r)
    by_conviction = {}
    for r in rows:
        by_conviction.setdefault(str(r["conviction"]), []).append(r)
    lessons = []
    for label, subset in (("long", long_rows), ("short", short_rows)):
        a = agg(subset)
        if a["n"]:
            lessons.append(
                f"{label}: n={a['n']} hit={a['direction_hit_pct']}% "
                f"capture={a['mean_move_capture_pct']}% "
                f"≥50% capture={a['captured_at_least_half_pct']}% "
                f"ADV={a['mean_adverse_excursion_pct']}% "
                f"bars_to_favorable={a['median_bars_to_favorable']}")
    return {
        "assistant_graded": len(rows),
        "all": agg(rows),
        "long": agg(long_rows),
        "short": agg(short_rows),
        "by_symbol": {sym: agg(rs) for sym, rs in sorted(by_symbol.items())},
        "by_conviction": {c: agg(rs) for c, rs in sorted(by_conviction.items())},
        "lessons": lessons,
        "recent": rows[-6:],
        "capture_semantics": ("favorable excursion from snapshot price as a share of the full "
                              "closed H1 window range; not a fill, not PnL, not guaranteed"),
    }


def entry_markers(symbol: str | None = None, candle_lookup=None, limit: int = 120,
                  records: list[dict] | None = None) -> list[dict]:
    """Archive-derived entry arrows: when a preregistered rule actually fired.

    ``candle_lookup`` supplies the same H1 candles the chart uses, so an arrow
    sits on the real bar where the rule was first met. Older forecasts have no
    ``entry_rule`` field but do have reversal zones with a preregistered
    ``condition`` (касание + закрытие H1 на ожидаемой стороне) and, once graded,
    a recorded ``touch_at``/``reaction_hit``. Those are used as-is — no criteria
    are changed after the fact. Unfired rules are omitted: an arrow is an event,
    not a wish.

    ``records`` optionally overrides the live journal (used to read the
    walk-forward replay journal without mixing it into live records).
    """
    from bisect import bisect_left, bisect_right
    from datetime import timedelta

    source_records = _load()["records"] if records is None else records
    out, lookups, candle_times, candle_sorted = [], {}, {}, {}
    for rec in source_records:
        if rec.get("record_type") != "assistant_forecast" or rec.get("timestamp_order_valid") is not True:
            continue
        try:
            start = datetime.fromisoformat(str(rec.get("forecast_at") or rec.get("snapshot_at") or "").replace("Z", "+00:00"))
        except ValueError:
            continue
        start = start.astimezone(timezone.utc)
        start_ts = start.timestamp()
        end = start + timedelta(hours=int(rec.get("forecast_horizon_hours") or 36))
        end_ts = end.timestamp()
        for sym, item in (rec.get("symbols") or {}).items():
            if symbol and sym != symbol:
                continue
            if sym not in lookups:
                try:
                    raw = (candle_lookup(sym) or []) if candle_lookup else []
                except Exception:
                    raw = []
                pairs, times, ordered, prev_ts = [], [], True, None
                for candle in raw:
                    if not isinstance(candle, dict):
                        continue
                    cts, cclose = candle.get("time"), candle.get("close")
                    if not isinstance(cts, (int, float)) or not isinstance(cclose, (int, float)):
                        continue
                    fts = float(cts)
                    if prev_ts is not None and fts < prev_ts:
                        ordered = False
                    prev_ts = fts
                    times.append(fts)
                    pairs.append((fts, float(cclose)))
                lookups[sym] = pairs
                candle_times[sym] = times
                candle_sorted[sym] = ordered
            pairs, times = lookups[sym], candle_times[sym]
            if candle_sorted[sym]:
                window_pairs = pairs[bisect_left(times, start_ts):bisect_right(times, end_ts)]
            else:
                window_pairs = [(ts, close) for ts, close in pairs
                                if start_ts <= ts <= end_ts]

            rule = item.get("entry_rule") or {}
            level = rule.get("level")
            direction = rule.get("direction")
            if direction in ("long", "short") and isinstance(level, (int, float)) \
                    and not isinstance(level, bool) and isfinite(float(level)):
                level_f = float(level)
                fired_at, fired_price = None, None
                for ts, close in window_pairs:
                    if (direction == "long" and close >= level_f) or \
                       (direction == "short" and close <= level_f):
                        fired_at, fired_price = int(ts), round(close, 8)
                        break
                if fired_at is not None:
                    hourly = item.get("hourly_outcome") or {}
                    hit = hourly.get("direction_hit")
                    capture = hourly.get("move_capture_pct")
                    out.append({
                        "record_id": rec.get("id"), "symbol": sym,
                        "time": fired_at, "fired": True,
                        "price": fired_price, "level": float(level), "direction": direction,
                        "marker_type": "rule",
                        "size_pct": rule.get("size_pct") or 50,
                        "conviction": rule.get("conviction") or item.get("conviction"),
                        "basis": "engine", "status": (
                            "hit" if hit == 1 else "miss" if hit == -1 else
                            "graded" if hourly.get("status") == "graded" else "pending"),
                        "capture_pct": capture if isinstance(capture, (int, float)) else None,
                        "forecast_at": start.isoformat(),
                        "note": entry_rule_note(rule, direction, float(level)),
                    })

            # reversal_zones already carry their own before-the-fact condition.
            for zone in item.get("reversal_zones") or []:
                zlevel, expected = zone.get("level"), zone.get("direction_after_touch")
                if expected not in ("up", "down") or not isinstance(zlevel, (int, float)) \
                        or isinstance(zlevel, bool) or not isfinite(float(zlevel)):
                    continue
                zdir = "long" if expected == "up" else "short"
                zlevel_f = float(zlevel)
                outcome = zone.get("outcome") or {}
                fired_at, fired_price = None, None
                touch_at = outcome.get("touch_at")
                if isinstance(touch_at, str):
                    try:
                        touched = datetime.fromisoformat(touch_at.replace("Z", "+00:00")).astimezone(timezone.utc)
                        touch_ts = touched.timestamp()
                        if start_ts <= touch_ts <= end_ts:
                            fired_at, fired_price = int(touch_ts), zlevel_f
                    except ValueError:
                        pass
                if fired_at is None:
                    touched = False
                    for ts, close in window_pairs:
                        below = close <= zlevel_f
                        if not touched:
                            if (expected == "up" and below) or (expected == "down" and not below):
                                touched = True
                            continue
                        if (expected == "up" and not below) or (expected == "down" and below):
                            fired_at, fired_price = int(ts), round(close, 8)
                            break
                if fired_at is None:
                    continue
                if any(m["symbol"] == sym and m["direction"] == zdir
                       and abs(float(m["level"]) - float(zlevel)) < 1e-9
                       and abs(m["time"] - fired_at) <= 3600 for m in out):
                    continue
                hit = outcome.get("reaction_hit")
                out.append({
                    "record_id": rec.get("id"), "symbol": sym,
                    "time": fired_at, "fired": True,
                    "price": fired_price, "level": float(zlevel), "direction": zdir,
                    "marker_type": "zone",
                    "size_pct": None,
                    "conviction": item.get("conviction"),
                    "basis": zone.get("basis") or "reversal_zone",
                    "status": ("hit" if hit is True else "miss" if hit is False else
                               "graded" if outcome.get("status") in
                               ("touched_reacted", "touched_failed", "graded") else "pending"),
                    "capture_pct": None,
                    "probability_pct": zone.get("reaction_probability_pct"),
                    "forecast_at": start.isoformat(),
                    "note": f"{zone.get('condition') or 'зона из снимка'} — предзарегистрированное условие; not an executed order",
                })
    out.sort(key=lambda m: (m["time"], m["record_id"]), reverse=True)
    return out[:limit]


def entry_rule_note(rule: dict, direction: str, level: float) -> str:
    side = "выше" if direction == "long" else "ниже"
    return f"вход по закрытию H1 {side} {level} внутри горизонта; not an executed order"


def feedback_context() -> dict:
    """Compact, verified numeric feedback for the next model prompt."""
    all_records = _load()["records"]
    records = [r for r in all_records if r.get("record_type") == "ai_verdict"]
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
            "assistant": _assistant_feedback(all_records),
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
            with _locked():
                latest = _load()
                latest["last_ai_grade_check"] = now.isoformat()
                latest["last_ai_grade_errors"] = []
                _save(latest)
        return {"graded": 0, "pending_symbols": 0, "errors": [], "log": list_records()}

    if _FETCH_OVERRIDE is not None:
        fetcher = _FETCH_OVERRIDE
    else:
        import liquidity_desk.data.thesis as thesis
        fetcher, _label, _workers, _fidelity = thesis.pick_source()

    frames, errors = {}, []
    for sym in pending:
        try:
            from liquidity_desk.trading.strategy import YAHOO_SYMBOLS
            ticker = YAHOO_SYMBOLS.get(sym)
            if not ticker:
                continue
            frames[sym] = fetcher(ticker, "1d", "1y")
        except Exception as exc:
            errors.append(f"{sym}: {str(exc)[:120]}")

    graded_updates = []
    zone_updates = []
    scenario_updates = []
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
                if (rec.get("record_type") == "ai_verdict"
                        and rec.get("schema_version") == 2
                        and horizon == AI_SCENARIO_HORIZON_BARS
                        and isinstance(item.get("scenario_probabilities"), dict)
                        and (item.get("scenario_outcome") or {}).get("status") != "graded"):
                    atr = _snapshot_atr(rec, sym)
                    if atr:
                        scenario = _grade_scenario(
                            item, atr, close, AI_SCENARIO_HORIZON_HOURS)
                        if scenario:
                            scenario_updates.append((rec.get("id"), sym, scenario))

    graded = 0
    if graded_updates or zone_updates or scenario_updates or ai_only:
        # Merge into current archive under lock; do not overwrite a concurrent
        # verdict appended while candle requests were in flight.
        with _locked():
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
            for record_id, sym, scenario in scenario_updates:
                target = by_id.get(record_id)
                if not target:
                    continue
                slot = (target.get("symbols") or {}).get(sym)
                if not slot:
                    continue
                existing = slot.get("scenario_outcome") or {}
                if existing.get("status") == "graded":
                    continue
                slot["scenario_outcome"] = scenario
                graded += 1
            if ai_only:
                latest["last_ai_grade_check"] = now.isoformat()
                latest["last_ai_grade_errors"] = errors[:20]
            if graded or ai_only:
                _save(latest)
    return {"graded": graded, "pending_symbols": len(pending), "errors": errors,
            "log": list_records()}


# Критерии реакции на зону и классификации сценария регистрируются здесь, до
# первого грейдя, и сохраняются в каждый outcome — чтобы потом нельзя было
# подогнать порог под уже увиденный факт.
ZONE_POST_TOUCH_BARS = 6    # часовых баров после касания, в которых ждём реакцию
ZONE_BAND_ATR = 0.5         # порог реакции и отмены, в долях ATR H1 из снимка
SCENARIO_SIGMA_ATR = 0.5    # нейтральная полоса сценария = половина оценки разброса за горизонт
AI_SCENARIO_HORIZON_BARS = 3
AI_SCENARIO_HORIZON_HOURS = AI_SCENARIO_HORIZON_BARS * 24
# Единое определение сценария для промта v2 и грейдера: одна строка не может
# разойтись между моделью и кодом. N — число часов горизонта; полоса sideways =
# ATR(H1)*sqrt(N)/2*0.5.
SCENARIO_DEFINITION = (
    "Δ = close(горизонт) − price(снимок); N = число часов горизонта; "
    "sigma = ATR(H1)*sqrt(N)/2; полоса sideways = ATR(H1)*sqrt(N)/2*0.5; "
    "up: Δ > +полоса; down: Δ < -полоса; sideways: |Δ| ≤ полоса"
)


def scenario_sigma(atr: float, horizon_hours: int) -> float:
    return float(atr) * (float(horizon_hours) ** 0.5) / 2.0


def scenario_band(atr: float, horizon_hours: int) -> float:
    return SCENARIO_SIGMA_ATR * scenario_sigma(atr, horizon_hours)


def scenario_criterion_text(horizon_hours: int) -> str:
    return (f"N={int(horizon_hours)} ч; {SCENARIO_DEFINITION}; "
            f"сигма = ATR(H1)·sqrt({int(horizon_hours)})/2; "
            f"полоса = {SCENARIO_SIGMA_ATR}·сигма; "
            "Brier = среднее по 3 классам")
# Источник даёт не 36 баров на 36 часов: сессионные рынки (DAX) и пропуски в
# почасовой ленте. Наблюдение считается достаточным для терминального вердикта
# только при MIN_ZONE_BARS закрытых баров; после GRACE_HOURS новых баров в окне
# уже быть не может, поэтому pending становится терминальным, а не вечным.
MIN_ZONE_BARS = 24
SETTLE_GRACE_HOURS = 6
# Yahoo/провайдеры отдают H1 за конечные окна; грейд старых записей (реплей)
# должен запрашивать окно, покрывающее самый ранний снимок, иначе получаем
# 0 баров и ложное not_measurable (баг 16.12 на 40-дневном реплее: range=1mo).
H1_RANGES = (("1mo", 31), ("2mo", 62), ("3mo", 93), ("6mo", 186),
             ("1y", 366), ("2y", 730))


def _h1_range_for(now: datetime, oldest_snapshot: datetime) -> str:
    need_days = max(0.0, (now - oldest_snapshot).total_seconds() / 86400.0) + 2.0
    for label, days in H1_RANGES:
        if need_days <= days:
            return label
    return "2y"


def _snapshot_atr(record: dict, sym: str) -> float | None:
    """ATR H1 из зафиксированного снимка, а не из живых данных на момент грейда."""
    market = ((record.get("market_snapshot") or {}).get("symbols") or {}).get(sym) or {}
    atr = market.get("atr_h1")
    if isinstance(atr, bool) or not isinstance(atr, (int, float)) or not isfinite(float(atr)) or float(atr) <= 0:
        return None
    return float(atr)


def _as_utc_index(frame):
    idx = frame.index
    if getattr(idx, "tz", None) is None:
        frame = frame.set_axis(idx.tz_localize("UTC"))
    elif str(idx.tz) != "UTC":
        frame = frame.set_axis(idx.tz_convert("UTC"))
    return frame


def _window_bars(frame, snapshot_at, target_at):
    """Закрытые часовые бары, целиком внутри [snapshot, target].

    Бар, начавшийся до снимка, отброшен: часть его движения случилась до
    формулировки прогноза. Бар, заканчивающийся после цели, тоже: горизонт
    на нём уже вышел бы за заявленные 36 ч.
    """
    frame = _as_utc_index(frame)
    ends = frame.index + timedelta(hours=1)
    return frame.loc[(frame.index >= snapshot_at) & (ends <= target_at)]


def _capture_metrics(price: float, bias: str, window) -> dict:
    """Сколько движения в окне горизонта реально ловил бы выбранный bias.

    Это исход, а не обещание: favorable/excursion хранятся вместе с полным
    размахом окна, чтобы «угадал направление» и «поймал движение» не смешивать.
    """
    if bias not in ("long", "short") or not isfinite(float(price)) or float(price) <= 0:
        return {}
    bars = []
    for _ts, bar in window.iterrows():
        high, low = float(bar.get("high", float("nan"))), float(bar.get("low", float("nan")))
        if isfinite(high) and isfinite(low) and high > 0 and low > 0 and high >= low:
            bars.append((high, low))
    if not bars:
        return {}
    high = max(x[0] for x in bars)
    low = min(x[1] for x in bars)
    span = (high / low - 1) * 100
    if bias == "long":
        favorable = (high / float(price) - 1) * 100
        adverse = (1 - low / float(price)) * 100
        bar_to_favorable = max(range(len(bars)), key=lambda i: bars[i][0])
    else:
        favorable = (1 - low / float(price)) * 100
        adverse = (high / float(price) - 1) * 100
        bar_to_favorable = min(range(len(bars)), key=lambda i: bars[i][1])
    return {
        "window_high": round(high, 8), "window_low": round(low, 8),
        "window_range_pct": round(span, 4),
        "favorable_excursion_pct": round(favorable, 4),
        "adverse_excursion_pct": round(adverse, 4),
        "move_capture_pct": (round(min(100.0, max(0.0, favorable / span * 100)), 1)
                             if span > 0 else None),
        "bars_to_favorable": bar_to_favorable + 1,
        "bars_observed": len(bars),
        "capture_semantics": "favorable excursion from snapshot price as share of full H1 window range; not a guaranteed fill or PnL",
    }


def _zone_criterion(band: float, horizon_hours: int) -> str:
    return (f"касание = уровень внутри low/high закрытого H1-бара источника внутри горизонта "
            f"[{horizon_hours} ч]; реакция = ход {ZONE_BAND_ATR}·ATR(H1) = {band:.6g} в ожидаемую "
            f"сторону уровня в течение {ZONE_POST_TOUCH_BARS} закрытых H1-баров после касания; "
            f"отмена = закрытие H1 на {band:.6g} по другую сторону уровня; "
            f"исход терминален при ≥{MIN_ZONE_BARS} закрытых баров наблюдения либо после "
            f"{SETTLE_GRACE_HOURS} ч грации (новых баров в окне быть не может)")


def _grade_zone(zone: dict, window, atr: float, horizon_hours: int, settled: bool) -> dict:
    level = float(zone.get("level"))
    expected = zone.get("direction_after_touch")
    band = ZONE_BAND_ATR * atr
    observed = len(window)
    base = {
        "horizon_hours": horizon_hours, "bars_observed": observed,
        "bars_expected": horizon_hours, "observation_partial": observed < horizon_hours,
        "atr_h1": atr, "reaction_band": round(band, 8),
        "expected_direction": expected, "criterion": _zone_criterion(band, horizon_hours),
        "bar_finality": "assumed_completed_by_bar_end_timestamp; provider does not certify finality",
    }
    gap_note = ("" if observed >= horizon_hours else
                f"; источник дал {observed} закрытых H1-баров из {horizon_hours} (сессии/пропуски ленты)")
    lows, highs = window["low"].tolist(), window["high"].tolist()
    touches = [i for i in range(observed) if float(lows[i]) <= level <= float(highs[i])]
    if not touches:
        if observed < MIN_ZONE_BARS and not settled:
            return {**base, "status": "pending", "bars_to_touch": None, "touch_at": None,
                    "post_touch_bars": 0, "reaction_hit": None,
                    "note": f"наблюдено {observed} баров из нужных {MIN_ZONE_BARS}{gap_note}"}
        if observed < MIN_ZONE_BARS:
            return {**base, "status": "not_measurable", "bars_to_touch": None, "touch_at": None,
                    "post_touch_bars": 0, "reaction_hit": None,
                    "note": f"наблюдение исчерпано: {observed} закрытых баров меньше порога "
                            f"{MIN_ZONE_BARS}{gap_note} — ни вердикт, ни опровержение"}
        return {**base, "status": "not_touched", "bars_to_touch": None, "touch_at": None,
                "post_touch_bars": 0, "reaction_hit": None,
                "note": f"уровень не касался ни в одном из {observed} закрытых H1-баров{gap_note}"}

    touch_i = touches[0]
    after = window.iloc[touch_i + 1: touch_i + 1 + ZONE_POST_TOUCH_BARS]
    if after.empty:
        if not settled:
            return {**base, "status": "pending", "bars_to_touch": touch_i + 1,
                    "touch_at": window.index[touch_i].isoformat(), "post_touch_bars": 0,
                    "reaction_hit": None, "note": "касание в последнем закрытом баре окна"}
        return {**base, "status": "touched_no_followup", "bars_to_touch": touch_i + 1,
                "touch_at": window.index[touch_i].isoformat(), "post_touch_bars": 0,
                "reaction_hit": None,
                "note": f"касание в последнем баре окна — баров после касания нет{gap_note}"}
    closes, highs_a, lows_a = after["close"].tolist(), after["high"].tolist(), after["low"].tolist()
    reach_i = fail_i = None
    for j in range(len(after)):
        if expected == "up":
            if float(highs_a[j]) - level >= band and reach_i is None:
                reach_i = j
            if float(closes[j]) < level - band and fail_i is None:
                fail_i = j
        else:
            if level - float(lows_a[j]) >= band and reach_i is None:
                reach_i = j
            if float(closes[j]) > level + band and fail_i is None:
                fail_i = j
    if expected == "up":
        mfe = (float(max(highs_a)) - level) / atr
        mae = (level - float(min(lows_a))) / atr
    else:
        mfe = (level - float(min(lows_a))) / atr
        mae = (float(max(highs_a)) - level) / atr
    mfe_pct = mfe * atr / level * 100.0
    mae_pct = mae * atr / level * 100.0

    if reach_i is not None and (fail_i is None or reach_i <= fail_i):
        status, hit = "touched_reacted", True
    elif fail_i is not None:
        status, hit = "touched_failed", False
    elif len(after) < ZONE_POST_TOUCH_BARS and not settled:
        return {**base, "status": "pending", "bars_to_touch": touch_i + 1,
                "touch_at": window.index[touch_i].isoformat(), "post_touch_bars": len(after),
                "reaction_hit": None,
                "note": f"касание есть, после него закрыто {len(after)} из {ZONE_POST_TOUCH_BARS} баров"}
    else:
        status, hit = "touched_inconclusive", None
    note = ("реакция/отмена определены по зарегистрированному критерию" if hit is not None
            else f"за {len(after)} закрытых H1-бара после касания ни порог реакции, ни порог отмены "
                 f"не достигнуты{gap_note}")
    return {**base, "status": status, "bars_to_touch": touch_i + 1,
            "touch_at": window.index[touch_i].isoformat(),
            "post_touch_bars": len(after),
            "bars_to_reaction": reach_i + 1 if reach_i is not None else None,
            "bars_to_cancellation": fail_i + 1 if fail_i is not None else None,
            "post_touch_mfe_atr": round(mfe, 4), "post_touch_mae_atr": round(mae, 4),
            "post_touch_mfe_pct": round(mfe_pct, 4), "post_touch_mae_pct": round(mae_pct, 4),
            "reaction_hit": hit, "note": note}


def _grade_scenario(item: dict, atr: float, close_end: float, horizon_hours: int) -> dict | None:
    """Реализованный сценарий и Brier против заявленных процентов."""
    probs = item.get("scenario_probabilities") or {}
    price = item.get("price")
    if not isinstance(price, (int, float)) or not isfinite(float(price)) or float(price) <= 0:
        return None
    keys = {"up": "up_pct", "down": "down_pct", "sideways": "sideways_pct"}
    if not all(isinstance(probs.get(v), (int, float)) and not isinstance(probs.get(v), bool)
               for v in keys.values()):
        return None
    # Разброс за горизонт оценивается как случайное блуждание: почасовой ATR
    # примерно равен размаху бара, стандартное отклонение закрытия ~ ATR/2 за
    # бар, за N баров ~ ATR/2·sqrt(N). Боковик = |Δ| меньше половины этой сигмы.
    sigma = scenario_sigma(atr, horizon_hours)
    band = scenario_band(atr, horizon_hours)
    delta = float(close_end) - float(price)
    realized = "up" if delta > band else "down" if delta < -band else "sideways"
    brier = sum((float(probs[keys[k]]) / 100.0 - (1.0 if k == realized else 0.0)) ** 2
                for k in keys) / 3.0
    return {
        "status": "graded", "horizon_hours": horizon_hours,
        "realized_class": realized, "delta_price": round(delta, 8),
        "delta_pct": round(delta / float(price) * 100.0, 4),
        "sigma_estimate_price": round(sigma, 8), "sideways_band_price": round(band, 8),
        "brier_score": round(brier, 5),
        "criterion": (f"{scenario_criterion_text(horizon_hours)}; "
                      f"сигма={sigma:.6g}; полоса={band:.6g}"),
        "bar_finality": "assumed_completed_by_bar_end_timestamp; provider does not certify finality",
    }


def _scenario_input_error(item: dict) -> str | None:
    """Причина терминальной неизмеримости сценария или None, если входы есть."""
    probs = item.get("scenario_probabilities")
    keys = ("up_pct", "down_pct", "sideways_pct")
    if not isinstance(probs, dict) or not all(
            isinstance(probs.get(k), (int, float)) and not isinstance(probs.get(k), bool)
            for k in keys):
        return ("сценарий не заявлен: scenario_probabilities отсутствуют/неполны "
                "(вердикт skip/wait без классов)")
    price = item.get("price")
    if (not isinstance(price, (int, float)) or isinstance(price, bool)
            or not isfinite(float(price)) or float(price) <= 0):
        return "цена снимка отсутствует или не положительна — сценарий не измерить"
    return None


def _scenario_not_measurable(reason: str, horizon_hours: int) -> dict:
    return {
        "status": "not_measurable", "horizon_hours": horizon_hours,
        "note": reason,
        "criterion": ("Brier по трём классам требует заявленных scenario_probabilities "
                      "и положительной цены снимка; отсутствующий вход невосстановим"),
        "bar_finality": "terminal: no future bar can create missing forecast inputs",
    }


def _expired_pending_count(data: dict, now: datetime) -> int:
    """Сколько просроченных слотов assistant_forecast ещё не получили исход."""
    pending = 0
    for rec in data.get("records") or []:
        if rec.get("record_type") != "assistant_forecast" or rec.get("timestamp_order_valid") is not True:
            continue
        try:
            forecast_at = rec.get("forecast_at") or rec.get("response_at") or rec["snapshot_at"]
            snapshot_at = datetime.fromisoformat(forecast_at.replace("Z", "+00:00")).astimezone(timezone.utc)
        except (KeyError, ValueError):
            continue
        hours = int(rec.get("forecast_horizon_hours") or 36)
        if now < snapshot_at + timedelta(hours=hours):
            continue
        for item in (rec.get("symbols") or {}).values():
            scenario = item.get("scenario_outcome") or {}
            if ((item.get("hourly_outcome") or {}).get("status") == "pending"
                    or any((z.get("outcome") or {}).get("status") == "pending"
                           for z in item.get("reversal_zones") or [])
                    or not scenario or scenario.get("status") == "pending"):
                pending += 1
    return pending


def grade_assistant(now: datetime | None = None, force: bool = False) -> dict:
    """Grade assistant forecasts at elapsed-hour horizon using completed 1h bars.

    Проверяются три независимые части прогноза: направление по закрытию бара на
    горизонте, каждая зона разворота (касание + реакция против заранее
    зарегистрированного порога) и класс сценария с Brier-оценкой заявленных
    процентов. Source timestamps/session boundaries are not certified: outcome
    хранит target и фактический bar-end, чтобы перелёт оставался виден.
    """
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    data = _load()
    pending = []
    direct_scenario = []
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
            hourly_pending = (item.get("hourly_outcome") or {}).get("status") == "pending"
            zones_pending = any((z.get("outcome") or {}).get("status") == "pending"
                                for z in item.get("reversal_zones", []))
            scenario = item.get("scenario_outcome") or {}
            scenario_pending = not scenario or scenario.get("status") == "pending"
            scenario_reason = _scenario_input_error(item) if scenario_pending else None
            if scenario_reason:
                # Skip/wait-снимок без вероятностей не измерим ни на одном баре:
                # держать его вечным pending значит врать счётчиком и жечь сеть.
                direct_scenario.append((rec.get("id"), sym,
                                        _scenario_not_measurable(scenario_reason, hours)))
                scenario_pending = False
            if hourly_pending or zones_pending or scenario_pending:
                pending.append((rec, sym, snapshot_at, target_at, hours))
                symbols.add(sym)

    if _FETCH_OVERRIDE is not None:
        fetcher = _FETCH_OVERRIDE
    else:
        import liquidity_desk.data.thesis as thesis
        fetcher, _label, _workers, _fidelity = thesis.pick_source()
    from liquidity_desk.trading.strategy import YAHOO_SYMBOLS
    oldest = min((snapshot_at for _rec, _sym, snapshot_at, _target, _h in pending),
                 default=now)
    h1_range = _h1_range_for(now, oldest)
    frames, errors = {}, []
    for sym in symbols:
        ticker = YAHOO_SYMBOLS.get(sym)
        if not ticker:
            errors.append(f"{sym}: no ticker mapping")
            continue
        try:
            frames[sym] = fetcher(ticker, "1h", h1_range)
        except Exception as exc:
            errors.append(f"{sym}: {str(exc)[:120]}")

    updates = []
    for rec, sym, snapshot_at, target_at, hours in pending:
        frame = frames.get(sym)
        if frame is None or frame.empty or not {"high", "low", "close"}.issubset(frame.columns):
            continue
        frame = _as_utc_index(frame)
        item = (rec.get("symbols") or {}).get(sym) or {}
        price = item.get("price")
        has_price = isinstance(price, (int, float)) and isfinite(float(price)) and float(price) != 0
        atr = _snapshot_atr(rec, sym)

        # Направление: первый закрытый часовой бар, закончившийся на/после цели,
        # но не позже +3 ч (иначе это уже разрыв через закрытый рынок).
        ends = frame.index + timedelta(hours=1)
        mask = (ends >= target_at) & (ends <= now) & (ends <= target_at + timedelta(hours=3))
        candidates = frame.loc[mask]
        settled = now >= target_at + timedelta(hours=SETTLE_GRACE_HOURS)
        window = _window_bars(frame, snapshot_at, target_at)
        hourly = None
        if candidates.empty and settled and has_price:
            # Сессионный рынок или разрыв ленты: бара на горизонте не будет никогда.
            hourly = {
                "status": "not_measurable", "horizon_hours": hours,
                "target_at": target_at.isoformat(),
                "bars_observed": len(window),
                "note": "в источнике нет закрытого H1-бара на горизонте в пределах грации "
                        f"{SETTLE_GRACE_HOURS} ч (сессионный рынок или разрыв ленты)",
                "bar_finality": "no bar available; provider does not certify finality",
            }
        elif not candidates.empty and has_price:
            bar = candidates.iloc[0]
            bar_start = candidates.index[0]
            bar_end = bar_start + timedelta(hours=1)
            ret = (float(bar["close"]) / float(price) - 1) * 100
            bias = item.get("bias")
            hourly = {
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
            if has_price:
                hourly.update(_capture_metrics(float(price), bias, window))

        # Зоны и сценарий смотрят только на закрытые бары целиком внутри горизонта.
        zone_updates = []
        for zi, zone in enumerate(item.get("reversal_zones") or []):
            if (zone.get("outcome") or {}).get("status") != "pending":
                continue
            level = zone.get("level")
            if not isinstance(level, (int, float)) or not isfinite(float(level)):
                zone_updates.append((zi, {"status": "not_measurable",
                                          "note": "уровень зоны не числовой"}))
                continue
            if not atr:
                zone_updates.append((zi, {
                    "status": "not_measurable", "horizon_hours": hours,
                    "bars_observed": len(window),
                    "note": "в снимке нет ATR H1 — порог реакции не определить",
                    "criterion": "нет базовой волатильности в зафиксированном снимке"}))
                continue
            zone_updates.append((zi, _grade_zone(zone, window, atr, hours, settled)))

        scenario = None
        if hourly is not None and hourly["status"] == "graded" and atr:
            scenario = _grade_scenario(item, atr, float(hourly["close"]), hours)
            if scenario is None:
                reason = _scenario_input_error(item) or "сценарий не оценён по входам снимка"
                scenario = _scenario_not_measurable(reason, hours)
        elif hourly is not None and hourly["status"] == "graded":
            scenario = {"status": "not_measurable", "horizon_hours": hours,
                        "note": "в снимке нет ATR H1 — сигма горизонта не оценить",
                        "criterion": "нет базовой волатильности в зафиксированном снимке"}
        elif hourly is not None:
            scenario = {"status": "not_measurable", "horizon_hours": hours,
                        "note": hourly.get("note") or "нет закрытого H1-бара на горизонте",
                        "criterion": "класс сценария требует закрытый H1-бар на горизонте"}
        if hourly is not None or zone_updates or scenario:
            updates.append((rec.get("id"), sym, hourly, zone_updates, scenario))

    changed_slots = set()
    latest = data
    if updates or direct_scenario:
        with _locked():
            latest = _load()
            by_id = {r.get("id"): r for r in latest["records"]}
            dirty = False
            for record_id, sym, scenario in direct_scenario:
                target = by_id.get(record_id)
                slot = ((target or {}).get("symbols") or {}).get(sym)
                existing = (slot or {}).get("scenario_outcome") or {}
                if not slot or (existing and existing.get("status") != "pending"):
                    continue
                slot["scenario_outcome"] = scenario
                changed_slots.add((record_id, sym))
                dirty = True
            for record_id, sym, hourly, zone_updates, scenario in updates:
                target = by_id.get(record_id)
                slot = ((target or {}).get("symbols") or {}).get(sym)
                if not slot:
                    continue
                changed = False
                if hourly is not None and (slot.get("hourly_outcome") or {}).get("status") == "pending":
                    slot["hourly_outcome"] = hourly
                    changed = True
                for zi, outcome in zone_updates:
                    zones = slot.get("reversal_zones") or []
                    if zi < len(zones) and (zones[zi].get("outcome") or {}).get("status") == "pending":
                        zones[zi]["outcome"] = outcome
                        changed = True
                existing_scenario = slot.get("scenario_outcome") or {}
                if scenario is not None and (not existing_scenario
                                             or existing_scenario.get("status") == "pending"):
                    slot["scenario_outcome"] = scenario
                    changed = True
                if changed:
                    changed_slots.add((record_id, sym))
                    dirty = True
            # Один сейв на весь пакет: раньше журнал писался после каждого
            # обновления (835 записей × 20 МБ = десятки ГБ I/O и минуты).
            if dirty:
                _save(latest)
    graded = len(changed_slots)
    return {"graded": graded, "pending_until_horizon": _expired_pending_count(latest, now),
            "errors": errors, "log": list_records()}
