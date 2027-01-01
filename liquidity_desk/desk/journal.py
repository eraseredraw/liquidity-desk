"""journal.py — неизменяемый append-only журнал сигналов var/desk_predictions.jsonl.

Каждая строка — полный снимок сигнала + event (created|transition|graded) и
recorded_at_utc. Файл только дописывается: закрытые записи не переписываются,
повторная запись с тем же состоянием ничего не добавляет (идемпотентность).
Чтение сворачивает строки в последнее состояние по id.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from liquidity_desk.desk.models import (
    CLOSED_STATUSES, iso_utc, normalize_signal, parse_iso,
)

HERE = Path(__file__).resolve().parents[2]
DEFAULT_PATH = HERE / "var" / "desk_predictions.jsonl"
ENV_PATH = "LD_DESK_JOURNAL"
_LOCK = threading.RLock()

_IMMUTABLE_KEYS = (
    "id", "created_at_utc", "known_at_utc", "expires_at_utc", "window_bars",
    "tf", "symbol", "direction", "rule_id", "rule_version", "setup_name",
    "entry", "invalidation", "targets", "rr", "rationale", "context",
    "source", "bar_time", "strategy_version",
)


def journal_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_PATH, "").strip()
    return Path(env) if env else DEFAULT_PATH


def _read_lines(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                text = line.strip()
                if not text:
                    continue
                try:
                    obj = json.loads(text)
                except (ValueError, TypeError):
                    continue
                if isinstance(obj, dict) and obj.get("id"):
                    out.append(obj)
    except OSError:
        return []
    return out


_LATEST_CACHE: dict[str, tuple[tuple[int, int], dict[str, dict]]] = {}
_LINE_COUNT_CACHE: dict[str, tuple[tuple[int, int], int]] = {}


def _stat_sig(p: Path) -> tuple[int, int]:
    try:
        st = p.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return (0, 0)


def journal_version(path: str | Path | None = None) -> list:
    """Дешёвая версия журнала для ключей кэшей: [path, mtime_ns, size]."""
    p = journal_path(path)
    sig = _stat_sig(p)
    return [str(p), sig[0], sig[1]]


def _merge_rows(rows: list[dict]) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for row in rows:
        sid = str(row.get("id"))
        prev = latest.get(sid)
        if prev is None:
            latest[sid] = row
            continue
        merged = dict(prev)
        # immutable identity fields never change after creation
        for key in _IMMUTABLE_KEYS:
            if merged.get(key) is None and row.get(key) is not None:
                merged[key] = row[key]
        for key, value in row.items():
            if key in _IMMUTABLE_KEYS or key in ("event", "recorded_at_utc"):
                continue
            merged[key] = value
        # terminal outcome is immutable
        if prev.get("status") in CLOSED_STATUSES and prev.get("outcome") is not None:
            merged["status"] = prev.get("status")
            merged["outcome"] = prev.get("outcome")
        latest[sid] = merged
    return latest


def _cache_store(p: Path, latest: dict[str, dict], *, added_lines: int = 0) -> None:
    sig = _stat_sig(p)
    key = str(p)
    _LATEST_CACHE[key] = (sig, latest)
    if added_lines:
        prev = _LINE_COUNT_CACHE.get(key)
        if prev is not None:
            _LINE_COUNT_CACHE[key] = (sig, prev[1] + added_lines)
        else:
            _LINE_COUNT_CACHE.pop(key, None)


def load_latest(path: str | Path | None = None) -> dict[str, dict]:
    """id -> последний снимок сигнала (свёртка append-only лога).

    Парсинг JSONL кэшируется в памяти по (path, mtime_ns, size): повторные
    запросы не читают и не парсят 13+MB файл. Запись через record_* обновляет
    кэш на месте; внешние изменения ловятся по stat.
    """
    p = journal_path(path)
    key = str(p)
    with _LOCK:
        if not p.is_file():
            _LATEST_CACHE.pop(key, None)
            return {}
        sig = _stat_sig(p)
        entry = _LATEST_CACHE.get(key)
        if entry is not None and entry[0] == sig:
            return entry[1]
        latest = _merge_rows(_read_lines(p))
        _LATEST_CACHE[key] = (sig, latest)
        return latest


def load_signals(path: str | Path | None = None) -> list[dict]:
    """Все сигналы журнала, новые сверху (по known_at/created_at)."""
    p = journal_path(path)
    with _LOCK:
        latest = load_latest(p)
        signals = list(latest.values())
    signals.sort(key=lambda s: (
        str(s.get("known_at_utc") or s.get("created_at_utc") or ""),
        str(s.get("id") or ""),
    ), reverse=True)
    return signals


def _comparable(signal: dict) -> dict:
    data = normalize_signal(signal)
    return {k: data.get(k) for k in sorted(data) if k not in ("event", "recorded_at_utc")}


def _append(path: Path, event: str, signal: dict, now: Any = None) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    record = dict(signal)
    record["event"] = event
    record["recorded_at_utc"] = iso_utc(now) or iso_utc(time.time())
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    with _LOCK:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line)
        key = str(path)
        entry = _LATEST_CACHE.get(key)
        if entry is not None and record.get("id"):
            latest = dict(entry[1])
            latest[str(record["id"])] = record
            _cache_store(path, latest, added_lines=1)
        else:
            _LATEST_CACHE.pop(key, None)
    return record


def record_signal(signal: dict, path: str | Path | None = None,
                  now: Any = None, event: str | None = None) -> dict:
    """Записать сигнал идемпотентно.

    Новый id -> append (event=created). Существующий id: если состояние
    (status/outcome/...) не изменилось — ничего не пишем; если статус
    продвинулся — append перехода с сохранением неизменяемых полей. Закрытая
    запись не меняет исход.
    """
    p = journal_path(path)
    normalized = normalize_signal(signal)
    sid = str(normalized.get("id") or "")
    if not sid:
        raise ValueError("signal id is required")
    with _LOCK:
        latest = load_latest(p).get(sid)
        if latest is None:
            rec = _append(p, event or "created", normalized, now=now)
            return {"id": sid, "created": True, "updated": True, "record": rec}
        if latest.get("status") in CLOSED_STATUSES and latest.get("outcome") is not None:
            return {"id": sid, "created": False, "updated": False, "record": latest}
        merged = dict(latest)
        for key in _IMMUTABLE_KEYS:
            if merged.get(key) is None and normalized.get(key) is not None:
                merged[key] = normalized.get(key)
        changed = False
        for key in ("status", "outcome", "rulebook_status", "stats", "strength"):
            new_val = normalized.get(key)
            if new_val is not None and merged.get(key) != new_val:
                merged[key] = new_val
                changed = True
        if not changed:
            return {"id": sid, "created": False, "updated": False, "record": latest}
        merged = normalize_signal(merged)
        rec = _append(p, event or "transition", merged, now=now)
        return {"id": sid, "created": False, "updated": True, "record": rec}


def record_many(signals: list[dict], path: str | Path | None = None,
                now: Any = None, event: str | None = None) -> dict:
    """Пакетная идемпотентная запись: читает журнал один раз, пишет одним append."""
    p = journal_path(path)
    with _LOCK:
        latest = dict(load_latest(p))
        lines: list[str] = []
        created = updated = unchanged = 0
        for signal in signals or []:
            if not isinstance(signal, dict):
                continue
            normalized = normalize_signal(signal)
            sid = str(normalized.get("id") or "")
            if not sid:
                continue
            prev = latest.get(sid)
            if prev is None:
                rec = dict(normalized)
                rec["event"] = event or "created"
                rec["recorded_at_utc"] = iso_utc(now) or iso_utc(time.time())
                lines.append(json.dumps(rec, ensure_ascii=False, sort_keys=True))
                latest[sid] = rec
                created += 1
                continue
            if prev.get("status") in CLOSED_STATUSES and prev.get("outcome") is not None:
                unchanged += 1
                continue
            merged = dict(prev)
            for key in _IMMUTABLE_KEYS:
                if merged.get(key) is None and normalized.get(key) is not None:
                    merged[key] = normalized.get(key)
            changed = False
            for key in ("status", "outcome", "rulebook_status", "stats", "strength"):
                new_val = normalized.get(key)
                if new_val is not None and merged.get(key) != new_val:
                    merged[key] = new_val
                    changed = True
            if not changed:
                unchanged += 1
                continue
            merged = normalize_signal(merged)
            rec = dict(merged)
            rec["event"] = event or "transition"
            rec["recorded_at_utc"] = iso_utc(now) or iso_utc(time.time())
            lines.append(json.dumps(rec, ensure_ascii=False, sort_keys=True))
            latest[sid] = rec
            updated += 1
        if lines:
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            _cache_store(p, latest, added_lines=len(lines))
        return {"created": created, "updated": updated, "unchanged": unchanged,
                "signals": len(latest)}


def append_transition(signal_id: str, status: str, outcome: dict | None = None,
                      path: str | Path | None = None, now: Any = None,
                      extra: dict | None = None) -> dict | None:
    """Дописать переход статуса к существующему сигналу."""
    p = journal_path(path)
    with _LOCK:
        latest = load_latest(p).get(str(signal_id))
        if latest is None:
            return None
        if latest.get("status") in CLOSED_STATUSES and latest.get("outcome") is not None:
            return latest
        merged = dict(latest)
        merged["status"] = status
        if outcome is not None:
            merged["outcome"] = outcome
        if extra:
            for key, value in extra.items():
                if key not in _IMMUTABLE_KEYS:
                    merged[key] = value
        merged = normalize_signal(merged)
        return _append(p, "graded" if outcome is not None else "transition",
                       merged, now=now)


def get_signal(signal_id: str, path: str | Path | None = None) -> dict | None:
    return load_latest(path).get(str(signal_id))


def count_lines(path: str | Path | None = None) -> int:
    p = journal_path(path)
    key = str(p)
    with _LOCK:
        if not p.is_file():
            _LINE_COUNT_CACHE.pop(key, None)
            return 0
        sig = _stat_sig(p)
        entry = _LINE_COUNT_CACHE.get(key)
        if entry is not None and entry[0] == sig:
            return entry[1]
        try:
            with p.open("r", encoding="utf-8") as fh:
                count = sum(1 for line in fh if line.strip())
        except OSError:
            return 0
        _LINE_COUNT_CACHE[key] = (sig, count)
        return count


def today_bounds_utc(now: Any = None) -> tuple[float, float]:
    dt = parse_iso(now) or datetime.now(timezone.utc)
    start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(hour=23, minute=59, second=59, microsecond=999999)
    return start.timestamp(), end.timestamp()
