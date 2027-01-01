"""diary.py — дневник трейдера: отметки «взял / пропустил / против системы»
и недельная сверка «система vs ты».

Хранилище: var/desk_diary.json (атомарная запись tmp + os.replace, версия
схемы, файловый lock в стиле forward.py). Одна запись на сигнал (upsert).
Сигналы и их R берутся из журнала desk_predictions.jsonl: в журнале
outcome.r уже net (gross_r − cost_r), как в accuracy.py.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from liquidity_desk.desk import journal as journal_mod
from liquidity_desk.desk.models import (
    CLOSED_STATUSES, finite, iso_utc, parse_iso, utc_now,
)

HERE = Path(__file__).resolve().parents[2]
DEFAULT_PATH = HERE / "var" / "desk_diary.json"
ENV_PATH = "LD_DESK_DIARY"
SCHEMA_VERSION = 1
ACTIONS = ("took", "skipped", "against")
PERIOD_DAYS = {"7d": 7, "30d": 30, "90d": 90, "all": None}
MAX_NOTE_LEN = 2000
LOCK_STALE_S = 600.0
LOCK_WAIT_S = 5.0

DISCIPLINE_SHARE_DEF = "доля сигналов с отметкой среди всех сигналов периода"
WEEKLY_NOTE = (
    "Неделя — по времени сигнала (known_at UTC, начало — понедельник 00:00 UTC). "
    "system_r — сумма r_net всех закрытых сигналов журнала за неделю. "
    "you_r — сумма реализованного R: took — outcome_r, а если он не задан — r_net "
    "закрытого сигнала; against — только outcome_r. skipped — missed_r по r_net "
    "закрытых сигналов. «—» — данных нет; unspecified_n — закрытые took/against "
    "без своего outcome_r."
)

_LOCK = threading.RLock()


def diary_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_PATH, "").strip()
    return Path(env) if env else DEFAULT_PATH


def lock_path(path: str | Path | None = None) -> Path:
    return diary_path(path).with_suffix(".lock")


@contextmanager
def _file_lock(path: str | Path | None = None):
    """Кросс-процессный lock: O_EXCL файл рядом с хранилищем (как в forward.py)."""
    p = lock_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        deadline = time.time() + LOCK_WAIT_S
        acquired = False
        while True:
            try:
                if p.is_file() and time.time() - p.stat().st_mtime > LOCK_STALE_S:
                    p.unlink()
            except OSError:
                pass
            try:
                fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                acquired = True
                break
            except FileExistsError:
                if time.time() >= deadline:
                    raise RuntimeError("не удалось взять блокировку дневника")
                time.sleep(0.02)
            except OSError:
                acquired = True
                break
        try:
            yield
        finally:
            if acquired:
                try:
                    p.unlink()
                except OSError:
                    pass


def _clean_entry(raw: Any) -> dict | None:
    if not isinstance(raw, dict):
        return None
    action = str(raw.get("action") or "")
    if action not in ACTIONS:
        return None
    note = raw.get("note")
    if note is not None and not isinstance(note, str):
        note = None
    outcome = raw.get("outcome_r")
    if isinstance(outcome, bool) or not finite(outcome):
        outcome = None
    return {
        "action": action,
        "note": note,
        "outcome_r": round(float(outcome), 4) if outcome is not None else None,
        "created_utc": iso_utc(raw.get("created_utc")),
        "updated_utc": iso_utc(raw.get("updated_utc")),
    }


def _read(path: Path) -> dict:
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        blob = {}
    if not isinstance(blob, dict):
        blob = {}
    entries_raw = blob.get("entries")
    if not isinstance(entries_raw, dict):
        if blob and all(isinstance(v, dict) and "action" in v for v in blob.values()):
            entries_raw = blob
        else:
            entries_raw = {}
    entries: dict[str, dict] = {}
    for sid, raw in entries_raw.items():
        clean = _clean_entry(raw)
        if clean is not None:
            entries[str(sid)] = clean
    return {
        "version": SCHEMA_VERSION,
        "updated_utc": iso_utc(blob.get("updated_utc")),
        "entries": entries,
    }


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": SCHEMA_VERSION,
        "updated_utc": data.get("updated_utc"),
        "entries": data.get("entries") or {},
    }
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}-{time.time_ns()}")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2,
                                  sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def load_diary(path: str | Path | None = None) -> dict:
    return _read(diary_path(path))


def validate_action(action: Any) -> str:
    act = str(action or "").strip().lower()
    if act not in ACTIONS:
        raise ValueError("action должен быть одним из: took, skipped, against")
    return act


def validate_note(note: Any) -> str | None:
    if note is None:
        return None
    if not isinstance(note, str):
        raise ValueError("note должен быть строкой или null")
    text = note.strip()
    if not text:
        return None
    if len(text) > MAX_NOTE_LEN:
        raise ValueError(f"note слишком длинный (максимум {MAX_NOTE_LEN} символов)")
    return text


def validate_outcome_r(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("outcome_r должен быть числом или null")
    val = float(value)
    if not math.isfinite(val):
        raise ValueError("outcome_r должен быть конечным числом")
    return round(val, 4)


def upsert(signal_id: Any, action: Any, note: Any = None,
           outcome_r: Any = None, *, path: str | Path | None = None,
           now: Any = None) -> dict:
    sid = str(signal_id or "").strip()
    if not sid:
        raise ValueError("signal_id обязателен")
    act = validate_action(action)
    note_val = validate_note(note)
    out_r = validate_outcome_r(outcome_r)
    if act == "skipped":
        out_r = None
    p = diary_path(path)
    now_iso = iso_utc(utc_now(now))
    with _file_lock(p):
        data = _read(p)
        prev = data["entries"].get(sid)
        created = (prev or {}).get("created_utc") or now_iso
        entry = {
            "action": act,
            "note": note_val,
            "outcome_r": out_r,
            "created_utc": created,
            "updated_utc": now_iso,
        }
        data["entries"][sid] = entry
        data["updated_utc"] = now_iso
        _write(p, data)
    return {"signal_id": sid, **entry}


def delete(signal_id: Any, *, path: str | Path | None = None) -> bool:
    sid = str(signal_id or "").strip()
    if not sid:
        return False
    p = diary_path(path)
    with _file_lock(p):
        data = _read(p)
        if sid not in data["entries"]:
            return False
        data["entries"].pop(sid, None)
        data["updated_utc"] = iso_utc(utc_now())
        _write(p, data)
        return True


def _signals_or_load(signals: list[dict] | None) -> list[dict]:
    if signals is not None:
        return [s for s in signals if isinstance(s, dict)]
    try:
        return journal_mod.load_signals()
    except Exception:
        return []


def _signal_dt(sig: dict | None) -> datetime | None:
    if not isinstance(sig, dict):
        return None
    for key in ("known_at_utc", "created_at_utc"):
        dt = parse_iso(sig.get(key))
        if dt is not None:
            return dt
    bar = sig.get("bar_time")
    if finite(bar):
        return utc_now(float(bar))
    return None


def _r_net(sig: dict | None) -> float | None:
    if not isinstance(sig, dict):
        return None
    outcome = sig.get("outcome") if isinstance(sig.get("outcome"), dict) else {}
    for key in ("r", "r_net"):
        if finite(outcome.get(key)):
            return round(float(outcome[key]), 4)
    return None


def _closed_status(sig: dict | None) -> bool:
    return isinstance(sig, dict) and sig.get("status") in CLOSED_STATUSES


def _closed_with_r(sig: dict | None) -> bool:
    return _closed_status(sig) and _r_net(sig) is not None


def _signal_brief(sig: dict) -> dict:
    entry = sig.get("entry") if isinstance(sig.get("entry"), dict) else {}
    inval = sig.get("invalidation") if isinstance(sig.get("invalidation"), dict) else {}
    targets = sig.get("targets") if isinstance(sig.get("targets"), list) else []
    outcome = sig.get("outcome") if isinstance(sig.get("outcome"), dict) else {}
    target = None
    if targets and isinstance(targets[0], dict) and finite(targets[0].get("price")):
        target = float(targets[0]["price"])
    r_net = _r_net(sig)
    opened = sig.get("known_at_utc") or sig.get("created_at_utc")
    if not opened and finite(sig.get("bar_time")):
        opened = iso_utc(float(sig["bar_time"]))
    return {
        "rule": sig.get("rule_id"),
        "symbol": sig.get("symbol"),
        "tf": sig.get("tf"),
        "direction": sig.get("direction"),
        "entry": float(entry["price"]) if finite(entry.get("price")) else None,
        "stop": float(inval["price"]) if finite(inval.get("price")) else None,
        "target": target,
        "status": sig.get("status"),
        "r": r_net,
        "r_net": r_net,
        "opened_utc": iso_utc(opened) if opened else None,
        "reason": outcome.get("reason"),
        "closed_utc": iso_utc(outcome.get("exit_at_utc")) if outcome.get("exit_at_utc") else None,
        "source": sig.get("source"),
    }


def _week_start(value: Any) -> str | None:
    dt = parse_iso(value)
    if dt is None:
        return None
    d = dt.astimezone(timezone.utc)
    monday = d - timedelta(days=d.weekday())
    return monday.strftime("%Y-%m-%d")


def _realized_r(entry: dict, sig: dict | None) -> float | None:
    out_r = entry.get("outcome_r")
    if finite(out_r):
        return float(out_r)
    if entry.get("action") == "took" and _closed_status(sig):
        return _r_net(sig)
    return None


def _aggregate(rows: list[tuple[str, dict, dict | None]]) -> dict:
    counts = {"took": 0, "skipped": 0, "against": 0}
    you_vals: list[float] = []
    missed_vals: list[float] = []
    against_vals: list[float] = []
    unspecified = 0
    for _sid, entry, sig in rows:
        act = entry.get("action")
        if act not in counts:
            continue
        counts[act] += 1
        out_r = entry.get("outcome_r")
        if act in ("took", "against") and out_r is None and _closed_status(sig):
            unspecified += 1
        if act == "against" and finite(out_r):
            against_vals.append(float(out_r))
        realized = _realized_r(entry, sig)
        if realized is not None:
            you_vals.append(realized)
        if act == "skipped" and _closed_with_r(sig):
            missed_vals.append(float(_r_net(sig)))
    marked = len(rows)
    if you_vals:
        you_r: float | None = round(sum(you_vals), 4)
    elif marked > 0 and counts["took"] == 0 and counts["against"] == 0:
        you_r = 0.0
    else:
        you_r = None
    return {
        "took_n": counts["took"],
        "skipped_n": counts["skipped"],
        "against_n": counts["against"],
        "marked_n": marked,
        "unspecified_n": unspecified,
        "you_r": you_r,
        "missed_r": round(sum(missed_vals), 4),
        "missed_n": len(missed_vals),
        "against_r": round(sum(against_vals), 4),
    }


def _system_r(signals: list[dict]) -> tuple[float, int]:
    closed = [s for s in signals if _closed_with_r(s)]
    total = round(sum(float(_r_net(s)) for s in closed), 4) if closed else 0.0
    return total, len(closed)


def _entry_view(sid: str, entry: dict, sig: dict | None) -> dict:
    return {
        "signal_id": sid,
        "action": entry.get("action"),
        "note": entry.get("note"),
        "outcome_r": entry.get("outcome_r"),
        "created_utc": entry.get("created_utc"),
        "updated_utc": entry.get("updated_utc"),
        "signal": _signal_brief(sig) if isinstance(sig, dict) else None,
    }


def list_entries(*, path: str | Path | None = None, period: str = "30d",
                 limit: int = 100, now: Any = None,
                 signals: list[dict] | None = None) -> dict:
    p = str(period or "30d").strip().lower()
    if p not in PERIOD_DAYS:
        raise ValueError("period должен быть одним из: 7d, 30d, 90d, all")
    try:
        lim = int(limit)
    except (TypeError, ValueError):
        raise ValueError("limit должен быть целым числом")
    if lim < 1 or lim > 500:
        raise ValueError("limit должен быть от 1 до 500")
    now_dt = utc_now(now)
    days = PERIOD_DAYS[p]
    cutoff = now_dt.timestamp() - days * 86400 if days else None

    all_signals = _signals_or_load(signals)
    sig_map = {str(s.get("id")): s for s in all_signals if s.get("id")}
    period_signals = []
    for sig in all_signals:
        dt = _signal_dt(sig)
        if cutoff is not None and dt is not None and dt.timestamp() < cutoff:
            continue
        period_signals.append(sig)
    system_r, system_closed_n = _system_r(period_signals)

    diary = load_diary(path)
    rows: list[tuple[float, str, dict, dict | None]] = []
    for sid, entry in diary["entries"].items():
        sig = sig_map.get(sid)
        dt = _signal_dt(sig) if sig is not None else parse_iso(entry.get("updated_utc"))
        if cutoff is not None and dt is not None and dt.timestamp() < cutoff:
            continue
        ts = dt.timestamp() if dt is not None else 0.0
        rows.append((ts, sid, entry, sig))
    rows.sort(key=lambda r: (r[0], str(r[2].get("updated_utc") or ""), r[1]),
              reverse=True)
    agg = _aggregate([(sid, entry, sig) for _ts, sid, entry, sig in rows])
    total_signals = len(period_signals)
    marked = agg["marked_n"]
    discipline_share = (round(marked / total_signals, 4)
                        if total_signals > 0 else None)
    delta_r = (round(agg["you_r"] - system_r, 4)
               if agg["you_r"] is not None else None)
    entries = [_entry_view(sid, entry, sig)
               for _ts, sid, entry, sig in rows[:lim]]
    return {
        "period": p,
        "limit": lim,
        "entries": entries,
        "summary": {
            "took_n": agg["took_n"],
            "skipped_n": agg["skipped_n"],
            "against_n": agg["against_n"],
            "marked_n": marked,
            "total_signals": total_signals,
            "system_closed_n": system_closed_n,
            "discipline_share": discipline_share,
            "discipline_share_def": DISCIPLINE_SHARE_DEF,
            "you_r": agg["you_r"],
            "system_r": system_r,
            "missed_r": agg["missed_r"],
            "missed_n": agg["missed_n"],
            "against_r": agg["against_r"],
            "delta_r": delta_r,
            "unspecified_n": agg["unspecified_n"],
        },
    }


def weekly(*, path: str | Path | None = None, weeks: int = 8,
           now: Any = None, signals: list[dict] | None = None) -> dict:
    try:
        n_weeks = int(weeks)
    except (TypeError, ValueError):
        raise ValueError("weeks должен быть целым числом")
    if n_weeks < 1 or n_weeks > 52:
        raise ValueError("weeks должен быть от 1 до 52")
    now_dt = utc_now(now)
    current_monday = (now_dt - timedelta(days=now_dt.weekday())).date()
    allowed = [(current_monday - timedelta(weeks=i)).isoformat()
               for i in range(n_weeks)]
    allowed_set = set(allowed)
    buckets: dict[str, dict] = {
        ws: {"entries": [], "closed": [], "signals": 0} for ws in allowed}

    all_signals = _signals_or_load(signals)
    sig_map = {str(s.get("id")): s for s in all_signals if s.get("id")}
    for sig in all_signals:
        dt = _signal_dt(sig)
        if dt is None:
            continue
        ws = _week_start(dt)
        if ws not in allowed_set:
            continue
        bucket = buckets[ws]
        bucket["signals"] += 1
        if _closed_with_r(sig):
            bucket["closed"].append(sig)

    diary = load_diary(path)
    for sid, entry in diary["entries"].items():
        sig = sig_map.get(sid)
        dt = _signal_dt(sig) if sig is not None else parse_iso(entry.get("updated_utc"))
        if dt is None:
            continue
        ws = _week_start(dt)
        if ws not in allowed_set:
            continue
        buckets[ws]["entries"].append((sid, entry, sig))

    out: list[dict] = []
    for ws in sorted(allowed, reverse=True):
        bucket = buckets[ws]
        closed = bucket["closed"]
        system_r = round(sum(float(_r_net(s)) for s in closed), 4) if closed else 0.0
        agg = _aggregate(bucket["entries"])
        if not closed and agg["marked_n"] == 0:
            continue
        delta_r = (round(agg["you_r"] - system_r, 4)
                   if agg["you_r"] is not None else None)
        out.append({
            "week_start": ws,
            "system_r": system_r,
            "system_closed_n": len(closed),
            "you_r": agg["you_r"],
            "took_n": agg["took_n"],
            "skipped_n": agg["skipped_n"],
            "against_n": agg["against_n"],
            "marked_n": agg["marked_n"],
            "missed_r": agg["missed_r"],
            "missed_n": agg["missed_n"],
            "against_r": agg["against_r"],
            "delta_r": delta_r,
            "unspecified_n": agg["unspecified_n"],
        })
    return {
        "weeks": out,
        "weeks_requested": n_weeks,
        "note": WEEKLY_NOTE,
    }
