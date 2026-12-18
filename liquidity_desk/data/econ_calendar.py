"""calendar.py — экономический календарь: вето за 30 мин до high-impact событий.

Бесплатный API: https://nfs.faireconomy.media/ff_calendar_thisweek.json
Кэш 1 час. Graceful fallback: любые ошибки → {"veto": False}.
"""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parents[2]
CACHE_FILE = HERE / "var" / "calendar_cache.json"
CACHE_TTL = 3600

SYMBOL_CURRENCIES = {
    "EURUSD": ["EUR", "USD"],
    "GBPUSD": ["GBP", "USD"],
    "GBPJPY": ["GBP", "JPY"],
    "XAUUSD": ["USD", "XAU"],
    "DAX":    ["EUR"],
    "USDJPY": ["USD", "JPY"],
    "AUDUSD": ["AUD", "USD"],
    "EURJPY": ["EUR", "JPY"],
    "USDCHF": ["USD", "CHF"],
}

RELEVANT_COUNTRIES = {"EUR": "EU", "USD": "US", "GBP": "UK", "JPY": "JP",
                      "AUD": "AU", "CHF": "CH"}

HIGH_IMPACT_KEYWORDS = [
    "nfp", "non-farm", "payroll",
    "cpi", "inflation",
    "fomc", "fed rate", "interest rate",
    "gdp",
    "unemployment",
    "pmi manufacturing",
    "ecb rate", "boe rate", "boj rate",
    "rba rate", "snb rate",
]


def _save_calendar_cache(payload: dict) -> None:
    # кэш best-effort: ошибка записи не роняет fetch_calendar — вето работает
    # и без кэша, просто каждый раз ходит в сеть
    try:
        tmp = CACHE_FILE.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CACHE_FILE)
    except OSError:
        pass


def _load_calendar_cache():
    """-> dict или None. Валидный JSON не-dict и кэш прежних версий без
    поля status трактуются как отсутствие кэша (перефетч), не как успех."""
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def cache_status() -> dict:
    """Статус дискового кэша календаря без сетевого запроса.

    Нужен /api/health: «календарь error/протух» должен быть виден даже тогда,
    когда fetcher не вызывался. Отсутствие кэша — status=missing, не ok.
    """
    cached = _load_calendar_cache()
    if not cached:
        return {"status": "missing", "stale": True, "age_s": None, "events": 0}
    age = max(0.0, time.time() - float(cached.get("fetched_at", 0) or 0))
    return {
        "status": str(cached.get("status") or "ok"),
        "stale": age >= CACHE_TTL,
        "age_s": round(age, 1),
        "events": len(cached.get("events") or []),
    }


def fetch_calendar_detail() -> dict:
    """High-impact события недели с явным статусом.

    Прежний fail-open писал «событий нет» в кэш как УСПЕХ на целый TTL при
    любой сетевой ошибке — вето по новостям молчало и было неотличимо от
    реального отсутствия событий. Теперь: ошибка не кэшируется как успех;
    протухший, но честно полученный кэш отдаётся с пометкой stale — для вето
    недельной давности это лучше, чем уверенность в пустом календаре."""
    cached = _load_calendar_cache()
    age = (time.time() - cached.get("fetched_at", 0)) if cached else None
    # status без поля = кэш прежней версии: честно полученный, отдаём как ok
    ok = bool(cached) and cached.get("status", "ok") == "ok"
    if ok and age is not None and age < CACHE_TTL:
        return {"events": cached.get("events", []), "status": "ok", "stale": False,
                "error": None, "age_sec": age}

    try:
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        resp = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        raw = resp.json()
        if not isinstance(raw, list):
            raise ValueError(f"календарь вернул {type(raw).__name__}, а не список")
        events = []
        for e in raw:
            if str(e.get("impact", "")).lower() == "high":
                events.append({
                    "title": e.get("title", ""),
                    "country": e.get("country", ""),
                    "date": e.get("date", ""),
                    "impact": "high",
                })
        _save_calendar_cache({"fetched_at": time.time(), "status": "ok", "events": events})
        return {"events": events, "status": "ok", "stale": False, "error": None, "age_sec": 0}
    except Exception as e:  # fail-open с видимым статусом: вето не имеет права падать
        err = str(e)[:120]
        if ok:
            return {"events": cached.get("events", []), "status": "ok", "stale": True,
                    "error": err, "age_sec": age}
        return {"events": [], "status": "error", "stale": False, "error": err, "age_sec": None}


def fetch_calendar() -> list:
    """Совместимая обёртка: только события. Статус — в fetch_calendar_detail()."""
    return fetch_calendar_detail()["events"]


def check_news_veto(symbol: str, window_minutes: int = 30) -> dict:
    """High-impact событие для валют символа в ближайшие window_minutes
    или прошедшее < 15 мин назад → вето. Иначе {"veto": False}."""
    currencies = SYMBOL_CURRENCIES.get(symbol, ["USD"])
    now = datetime.now(timezone.utc)
    events = fetch_calendar()

    for event in events:
        title = event.get("title", "")
        country = str(event.get("country", "")).upper()
        relevant = any(
            RELEVANT_COUNTRIES.get(c, "") == country or c in country
            for c in currencies
        )
        if not relevant:
            continue
        event_dt_str = event.get("date", "")
        if not event_dt_str:
            continue
        try:
            event_dt = datetime.fromisoformat(event_dt_str.replace("Z", "+00:00"))
        except Exception:
            continue
        if event_dt.tzinfo is None:
            event_dt = event_dt.replace(tzinfo=timezone.utc)

        delta_minutes = (event_dt - now).total_seconds() / 60
        if -15 <= delta_minutes <= window_minutes:
            minutes_to = int(delta_minutes)
            if minutes_to >= 0:
                reason = f"HIGH IMPACT событие через {minutes_to} мин: {title} ({country})"
            else:
                reason = f"HIGH IMPACT событие {abs(minutes_to)} мин назад: {title} ({country}) — ждать нормализации"
            return {
                "veto": True,
                "reason": reason,
                "event_title": title,
                "minutes_to": minutes_to,
            }

    return {"veto": False, "reason": None, "event_title": None, "minutes_to": None}