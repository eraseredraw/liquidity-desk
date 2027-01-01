"""sessions.py — единые UTC-таблицы торговых сессий и kill-zone.

Один источник правды для strategy.py, advice.py, indicator.py, thesis.py и
алертов: раньше в проекте жили три разные таблицы сессий и kill-zone, и один
экран в 04:28 UTC показывал «Азия» и «LONDON_SETUP» как разные ответы.
"""

from __future__ import annotations

from datetime import datetime, timezone

# Окна kill-zone по UTC: [start, end) в часах. Вне KZ — шум.
KILL_ZONES_UTC = {
    "london_setup": (2, 5),    # 02:00-05:00 — сбор ликвидности перед Лондоном
    "london":       (7, 10),   # 07:00-10:00 — основные движения
    "ny_overlap":   (12, 15),  # 12:00-15:00 — Нью-Йорк оверлап
    "ny":           (15, 17),  # 15:00-17:00 — NY продолжение
}

KILL_ZONE_LABELS_RU = {
    "london_setup": "Лондон-сетап (02:00–05:00 UTC)",
    "london": "Лондон (07:00–10:00 UTC)",
    "ny_overlap": "Нью-Йорк оверлап (12:00–15:00 UTC)",
    "ny": "Нью-Йорк (15:00–17:00 UTC)",
    "24/7": "Крипта 24/7",
}

# Сессии по UTC: [start, end) в часах.
SESSIONS_UTC = (
    (0, 7, "Азия (Токио) — низкая волатильность"),
    (7, 13, "Лондон — высокая волатильность"),
    (13, 21, "Нью-Йорк (13-16 — лондонский оверлап)"),
    (21, 24, "Тихоокеанский переход"),
)

CRYPTO_ALIASES = {"BTCUSD", "BTC-USD", "ETHUSD", "ETH-USD", "XRPUSD", "XRP-USD"}
CRYPTO_SESSION_LABEL = "Крипта 24/7 — сессий нет"


def _as_utc(now_utc) -> datetime:
    if now_utc is None:
        return datetime.now(timezone.utc)
    if isinstance(now_utc, (int, float)):
        return datetime.fromtimestamp(float(now_utc), timezone.utc)
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(timezone.utc)


def is_crypto_symbol(symbol: str | None) -> bool:
    if not symbol:
        return False
    sym = str(symbol).upper()
    if sym in CRYPTO_ALIASES:
        return True
    try:
        from liquidity_desk.core.symbols import SYMBOLS
        return bool((SYMBOLS.get(sym) or {}).get("crypto"))
    except Exception:
        return False


def kill_zone(now_utc=None, symbol: str | None = None) -> tuple[bool, str | None]:
    """(активна ли kill-zone, имя зоны). Крипта торгуется 24/7: (True, '24/7')."""
    if is_crypto_symbol(symbol):
        return True, "24/7"
    hour = _as_utc(now_utc).hour
    for name, (start, end) in KILL_ZONES_UTC.items():
        if start <= hour < end:
            return True, name
    return False, None


def in_kill_zone(now_utc=None, symbol: str | None = None) -> tuple[bool, str | None]:
    return kill_zone(now_utc, symbol)


def kill_zone_label(name: str | None) -> str:
    if not name:
        return "ВНЕ KILL ZONE"
    return KILL_ZONE_LABELS_RU.get(name, str(name).upper())


def session_label(now_utc=None, symbol: str | None = None) -> str:
    """Человекочитаемая сессия на момент now_utc (UTC)."""
    if is_crypto_symbol(symbol):
        return CRYPTO_SESSION_LABEL
    hour = _as_utc(now_utc).hour
    for start, end, label in SESSIONS_UTC:
        if start <= hour < end:
            return label
    return SESSIONS_UTC[-1][2]
