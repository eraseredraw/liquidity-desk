# -*- coding: utf-8 -*-
"""Heartbeat файлов для фоновых демонов.

Зачем: процесс в tmux может умереть молча (сеть, OOM, выгрузка Termux), а
/api/health продолжал показывать живые фиды. Файл heartbeat пишется каждым
циклом демона; health читает свежесть и называет мёртвого по имени.
Это наблюдение, не фильтр входа и не меняет решения стратегий.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
HEARTBEAT_DIR = HERE / "var" / "heartbeats"


def _path(name: str) -> Path:
    return HEARTBEAT_DIR / f"{name}.json"


def beat(name: str, *, interval_s: float, now: float | None = None,
         meta: dict | None = None) -> dict:
    """Записать heartbeat атомарной заменой файла."""
    ts = time.time() if now is None else float(now)
    payload = {
        "name": name,
        "ts": ts,
        "at": datetime.fromtimestamp(ts, timezone.utc).isoformat(),
        "interval_s": float(interval_s),
    }
    if meta:
        payload.update(meta)
    HEARTBEAT_DIR.mkdir(parents=True, exist_ok=True)
    path = _path(name)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{name}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, sort_keys=True)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return payload


def status(name: str, *, now: float | None = None,
           max_age_s: float | None = None) -> dict:
    """Свежесть heartbeat: alive только если файл есть и не старше порога."""
    now = time.time() if now is None else float(now)
    out = {
        "alive": False, "stale": True, "age_s": None,
        "last_heartbeat_at": None, "interval_s": None,
        "max_age_s": None, "last_error": None,
    }
    path = _path(name)
    if not path.is_file():
        return out
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("heartbeat payload must be an object")
        ts = float(payload.get("ts"))
    except (OSError, ValueError, TypeError):
        out["error"] = "heartbeat файл не читается"
        return out
    interval = payload.get("interval_s")
    try:
        interval = float(interval) if interval is not None else None
    except (TypeError, ValueError):
        interval = None
    limit = (float(max_age_s) if max_age_s is not None
             else max(90.0, (interval or 60.0) * 3.0 + 30.0))
    age = round(max(0.0, now - ts), 1)
    alive = age <= limit
    out.update({
        "alive": alive, "stale": not alive, "age_s": age,
        "last_heartbeat_at": payload.get("at"),
        "interval_s": interval, "max_age_s": round(limit, 1),
        "last_error": payload.get("last_error"),
    })
    return out
