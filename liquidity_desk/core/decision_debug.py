"""Технический DEBUG-журнал решений.

Сюда уходит развёрнутая причина wait/skip (вето, kill-zone, спред, нет
триггера). Пользовательский лог показывает только маленькую бейдж-пометку:
решение не должно засорять основную картину, но для разбора должно быть
воспроизводимо, почему система воздержалась.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
DEBUG_FILE = HERE / "var" / "decision_debug.log"

_logger = logging.getLogger("liquidity_desk.decision_debug")
_logger.setLevel(logging.DEBUG)
_logger.propagate = False
_handler = None


def _ensure_handler() -> None:
    global _handler
    if _handler is not None:
        return
    try:
        # Ротация: файл пишется на каждый wait/skip и без неё растёт вечно.
        handler = logging.handlers.RotatingFileHandler(
            DEBUG_FILE, encoding="utf-8", maxBytes=512 * 1024, backupCount=2)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        _logger.addHandler(handler)
        _handler = handler
    except OSError:
        # Отказ файлового логгера не должен ломать анализ.
        _handler = False


def log_abstention(sym: str, action: str, reason: str, *, source: str,
                   detail: dict | None = None) -> None:
    if action not in ("wait", "skip"):
        return
    _ensure_handler()
    _logger.debug("%s", json.dumps({
        "symbol": sym, "action": action, "source": source,
        "reason": str(reason or "причина не указана")[:1000],
        "detail": detail or {},
    }, ensure_ascii=False, sort_keys=True, default=str))
