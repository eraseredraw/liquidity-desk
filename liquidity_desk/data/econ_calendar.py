"""calendar.py — экономический календарь: вето за 30 мин до high-impact событий.

Бесплатный API: https://nfs.faireconomy.media/ff_calendar_thisweek.json
Кэш 1 час. Graceful fallback: любые ошибки → {"veto": False}.
"""

import json
import math
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from liquidity_desk.core.progress import http_timeout

HERE = Path(__file__).resolve().parents[2]
CACHE_FILE = HERE / "var" / "calendar_cache.json"
CACHE_TTL = 3600

# Единый источник — liquidity_desk/core/symbols.py; имя оставлено для
# совместимости импортов (econ_calendar.SYMBOL_CURRENCIES).
from liquidity_desk.core.symbols import SYMBOL_CURRENCIES  # noqa: E402,F401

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


def _cache_ts(cached: dict) -> float:
    raw = cached.get("fetched_at", 0) if isinstance(cached, dict) else 0
    if isinstance(raw, bool):
        return 0.0
    try:
        ts = float(raw or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return ts if math.isfinite(ts) else 0.0


def _cached_events(cached: dict) -> list:
    events = cached.get("events") if isinstance(cached, dict) else None
    if not isinstance(events, list):
        return []
    return [e for e in events if isinstance(e, dict)]


def cache_status() -> dict:
    """Статус дискового кэша календаря без сетевого запроса.

    Нужен /api/health: «календарь error/протух» должен быть виден даже тогда,
    когда fetcher не вызывался. Отсутствие кэша — status=missing, не ok.
    """
    cached = _load_calendar_cache()
    if not cached:
        return {"status": "missing", "stale": True, "age_s": None, "events": 0}
    age = max(0.0, time.time() - _cache_ts(cached))
    return {
        "status": str(cached.get("status") or "ok"),
        "stale": age >= CACHE_TTL,
        "age_s": round(age, 1),
        "events": len(_cached_events(cached)),
    }


def fetch_calendar_detail() -> dict:
    """High-impact события недели с явным статусом.

    Прежний fail-open писал «событий нет» в кэш как УСПЕХ на целый TTL при
    любой сетевой ошибке — вето по новостям молчало и было неотличимо от
    реального отсутствия событий. Теперь: ошибка не кэшируется как успех;
    протухший, но честно полученный кэш отдаётся с пометкой stale — для вето
    недельной давности это лучше, чем уверенность в пустом календаре."""
    cached = _load_calendar_cache()
    age = (time.time() - _cache_ts(cached)) if cached else None
    # status без поля = кэш прежней версии: честно полученный, отдаём как ok
    ok = bool(cached) and cached.get("status", "ok") == "ok"
    if ok and age is not None and age < CACHE_TTL:
        return {"events": _cached_events(cached), "status": "ok", "stale": False,
                "error": None, "age_sec": age}

    try:
        url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
        resp = requests.get(url, timeout=http_timeout(10.0),
                            headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        raw = resp.json()
        if not isinstance(raw, list):
            raise ValueError(f"календарь вернул {type(raw).__name__}, а не список")
        events = []
        for e in raw:
            if not isinstance(e, dict):
                continue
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
            return {"events": _cached_events(cached), "status": "ok", "stale": True,
                    "error": err, "age_sec": age}
        return {"events": [], "status": "error", "stale": False, "error": err, "age_sec": None}


def fetch_calendar() -> list:
    """Совместимая обёртка: только события. Статус — в fetch_calendar_detail()."""
    return fetch_calendar_detail()["events"]


def _now_utc(now) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now.replace(tzinfo=timezone.utc) if now.tzinfo is None \
            else now.astimezone(timezone.utc)
    if isinstance(now, (int, float)) and not isinstance(now, bool):
        return datetime.fromtimestamp(float(now), timezone.utc)
    if isinstance(now, str) and now.strip():
        try:
            dt = datetime.fromisoformat(now.strip().replace("Z", "+00:00"))
        except ValueError:
            return datetime.now(timezone.utc)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None \
            else dt.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def check_news_veto(symbol: str, window_minutes: int = 30, *,
                    now=None, allow_network: bool = True,
                    events: list | None = None) -> dict:
    """High-impact событие для валют символа в ближайшие window_minutes
    или прошедшее < 15 мин назад → вето. Иначе {"veto": False}.

    now — точка отсчёта (datetime/ISO/epoch); events — готовый список
    событий (для тестов и офлайна); allow_network=False — только дисковый
    кэш календаря, без сетевого запроса. Ошибки источника fail-open.
    """
    currencies = SYMBOL_CURRENCIES.get(str(symbol or "").upper(), ["USD"])
    now_dt = _now_utc(now)
    if events is None:
        if allow_network:
            events = fetch_calendar()
        else:
            cached = _load_calendar_cache()
            events = _cached_events(cached) if cached else []
    events = events if isinstance(events, list) else []

    for event in events:
        if not isinstance(event, dict):
            continue
        title = str(event.get("title", ""))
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

        delta_minutes = (event_dt - now_dt).total_seconds() / 60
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