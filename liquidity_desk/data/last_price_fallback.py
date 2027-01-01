"""last_price_fallback.py — запасная последняя цена из публичных веб-источников.

Только для ОТОБРАЖЕНИЯ последней цены и health, когда основные провайдеры
котировок (Yahoo API 429, Kraken/Binance недоступны) молчат или данные
устарели. Никогда не используется для генерации баров, сигналов, бэктеста и
accuracy: здесь нет OHLC, только одно число с явной пометкой источника,
времени получения, флага задержки и caveat.

Источники (без ключей и платных API, порядок = приоритет):
  1. web:tradingview — публичный JSON-эндпоинт виджета TradingView
     scanner.tradingview.com/symbol (close, update_mode, update_time);
     ~0.6 c, все 10 инструментов; XETR:DAX помечен delayed_streaming_900.
  2. web:yahoo_html — HTML-страница котировки Yahoo Finance
     finance.yahoo.com/quote/<ticker>/ (цена в data-testid="qsp-price");
     ~1.5-2.5 c, ~730 КБ; совпадает с Yahoo chart API.
  3. web:metatrader — публичный JSON страницы MetaTrader
     metatrader.com/api/quotes/symbol/<symbol> (last, last_date);
     ~0.5 c, все 10 инструментов (DAX = de40).

Кэш — in-memory TTL 60 c; при allow_network=False читается только кэш
(API-запросы не ходят в сеть). При недоступности всех источников функция не
падает: возвращает последний кэш с stale=True или None.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import requests

CACHE_TTL_SECONDS = 60.0
MAX_CACHE_AGE_SECONDS = 900.0
HTTP_TIMEOUT = 6.0
ENV_DISABLE = "LD_LAST_PRICE_FALLBACK"
ENV_TIMEOUT = "LD_LAST_PRICE_TIMEOUT"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0 Safari/537.36"),
    "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

# symbol -> {tradingview, yahoo, metatrader}
INSTRUMENTS: dict[str, dict[str, str]] = {
    "XAUUSD": {"tradingview": "OANDA:XAUUSD", "yahoo": "GC=F",
               "metatrader": "xauusd"},
    "GBPUSD": {"tradingview": "FX_IDC:GBPUSD", "yahoo": "GBPUSD=X",
               "metatrader": "gbpusd"},
    "EURUSD": {"tradingview": "FX_IDC:EURUSD", "yahoo": "EURUSD=X",
               "metatrader": "eurusd"},
    "GBPJPY": {"tradingview": "FX_IDC:GBPJPY", "yahoo": "GBPJPY=X",
               "metatrader": "gbpjpy"},
    "DAX": {"tradingview": "XETR:DAX", "yahoo": "^GDAXI",
            "metatrader": "de40"},
    "BTCUSD": {"tradingview": "BITSTAMP:BTCUSD", "yahoo": "BTC-USD",
               "metatrader": "btcusd"},
    "USDJPY": {"tradingview": "FX_IDC:USDJPY", "yahoo": "USDJPY=X",
               "metatrader": "usdjpy"},
    "AUDUSD": {"tradingview": "FX_IDC:AUDUSD", "yahoo": "AUDUSD=X",
               "metatrader": "audusd"},
    "EURJPY": {"tradingview": "FX_IDC:EURJPY", "yahoo": "EURJPY=X",
               "metatrader": "eurjpy"},
    "USDCHF": {"tradingview": "FX_IDC:USDCHF", "yahoo": "USDCHF=X",
               "metatrader": "usdchf"},
}

SOURCE_LABELS = {
    "web:tradingview": "TradingView",
    "web:yahoo_html": "Yahoo Finance (HTML)",
    "web:metatrader": "MetaTrader",
}
SOURCE_ORDER = ("web:tradingview", "web:yahoo_html", "web:metatrader")

_CACHE: dict[str, dict] = {}
_CACHE_LOCK = threading.RLock()


def enabled() -> bool:
    return os.environ.get(ENV_DISABLE, "1").strip().lower() not in (
        "0", "false", "off", "no")


def _timeout() -> float:
    raw = os.environ.get(ENV_TIMEOUT, "").strip()
    if raw:
        try:
            value = float(raw)
            if value > 0:
                return value
        except ValueError:
            pass
    return HTTP_TIMEOUT


def _now_ts(now: Any = None) -> float:
    if now is None:
        return time.time()
    if isinstance(now, (int, float)):
        return float(now)
    if isinstance(now, datetime):
        dt = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    if isinstance(now, str):
        try:
            dt = datetime.fromisoformat(now.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            return time.time()
    return time.time()


def _iso_utc(ts: float | None) -> str | None:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def _finite_positive(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f <= 0:
        return None
    return f


def parse_number(text: Any) -> float | None:
    """Число из строки вида '1.0552', '3,588.90', '26 585,06'."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return _finite_positive(text)
    if not isinstance(text, str):
        return None
    raw = text.replace("\u00a0", " ").replace("\u202f", " ").strip()
    raw = raw.replace(" ", "")
    if not raw:
        return None
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", raw):
        raw = raw.replace(",", "")
    elif "," in raw and "." not in raw:
        if re.fullmatch(r"-?\d{1,3}(,\d{3})+", raw):
            raw = raw.replace(",", "")
        else:
            raw = raw.replace(",", ".")
    try:
        return _finite_positive(float(raw))
    except ValueError:
        return None


def normalize_symbol(symbol: str) -> str | None:
    sym = str(symbol or "").strip().upper()
    if sym in INSTRUMENTS:
        return sym
    try:
        from liquidity_desk.core.symbols import YAHOO_SYMBOLS
        for name, yahoo in YAHOO_SYMBOLS.items():
            if str(yahoo).upper() == sym:
                return name
    except Exception:
        pass
    return None


# ── парсеры (публичные для тестов на фикстурах) ─────────────────────────────

def parse_tradingview_payload(payload: Any) -> dict | None:
    if not isinstance(payload, dict):
        return None
    price = _finite_positive(payload.get("close"))
    if price is None:
        return None
    mode = payload.get("update_mode")
    mode_str = str(mode).lower() if mode is not None else ""
    update_time = payload.get("update_time")
    source_time = None
    if isinstance(update_time, (int, float)) and not isinstance(update_time, bool):
        try:
            if math.isfinite(float(update_time)) and float(update_time) > 0:
                source_time = float(update_time)
        except (TypeError, ValueError):
            source_time = None
    currency = payload.get("currency")
    return {
        "price": price,
        "delayed": "delayed" in mode_str,
        "update_mode": mode if isinstance(mode, str) else None,
        "currency": currency if isinstance(currency, str) else None,
        "source_time": source_time,
    }


_QSP_RE = re.compile(r'data-testid=["\']qsp-price["\']')
_QSP_ARIA_RE = re.compile(r'aria-label=["\']([^"\']+)["\']')
_QSP_SPAN_RE = re.compile(
    r"<span>\s*([0-9][0-9\s.,]*?)\s*</span>\s*<!--\s*HTML_TAG_END\s*-->")
_PRICES_RE = re.compile(
    r'<div[^>]+class=["\'][^"\']*\bprices\b[^"\']*["\'][^>]*>'
    r'\s*<span[^>]*>\s*([0-9][0-9\s.,]*)')


def parse_yahoo_html(html: Any) -> dict | None:
    if not isinstance(html, str) or not html:
        return None
    price = None
    match = _QSP_RE.search(html)
    if match:
        window = html[match.start():match.start() + 12000]
        aria = _QSP_ARIA_RE.search(window)
        if aria:
            price = parse_number(aria.group(1))
        if price is None:
            span = _QSP_SPAN_RE.search(window)
            if span:
                price = parse_number(span.group(1))
    if price is None:
        fallback = _PRICES_RE.search(html)
        if fallback:
            price = parse_number(fallback.group(1))
    if price is None:
        return None
    delayed = ('data-testid="cme-delayed-placeholder"' in html
               or 'data-testid="cme-delayed-mark"' in html)
    return {"price": price, "delayed": delayed, "source_time": None}


def parse_metatrader_payload(payload: Any, *, now: Any = None) -> dict | None:
    if not isinstance(payload, dict):
        return None
    price = _finite_positive(payload.get("last"))
    if price is None:
        return None
    source_time = None
    raw_ts = payload.get("last_date")
    if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool):
        try:
            if math.isfinite(float(raw_ts)) and float(raw_ts) > 0:
                source_time = float(raw_ts)
        except (TypeError, ValueError):
            source_time = None
    delayed = False
    if source_time is not None:
        delayed = max(0.0, _now_ts(now) - source_time) > 900.0
    digits = payload.get("digits")
    currency = payload.get("cur_profit")
    return {
        "price": price,
        "delayed": delayed,
        "source_time": source_time,
        "digits": digits if isinstance(digits, int) else None,
        "currency": currency if isinstance(currency, str) else None,
    }


# ── HTTP-источники ──────────────────────────────────────────────────────────

def _http_get(url: str, *, params: dict | None = None,
              timeout: float | None = None) -> requests.Response:
    resp = requests.get(url, params=params, headers=HEADERS,
                        timeout=timeout or _timeout())
    status = getattr(resp, "status_code", 200)
    if isinstance(status, int) and status >= 400:
        raise RuntimeError(f"HTTP {status}")
    return resp


def _fetch_tradingview(symbol: str, spec: dict, timeout: float,
                       now_ts: float) -> dict:
    resp = _http_get(
        "https://scanner.tradingview.com/symbol",
        params={"symbol": spec["tradingview"],
                "fields": "close,change,update_mode,currency,update_time"},
        timeout=timeout)
    parsed = parse_tradingview_payload(resp.json())
    if not parsed:
        raise ValueError("tradingview: нет close в ответе")
    return {
        "source": "web:tradingview",
        "source_symbol": spec["tradingview"],
        **parsed,
    }


def _fetch_yahoo_html(symbol: str, spec: dict, timeout: float,
                      now_ts: float) -> dict:
    ticker = quote(str(spec["yahoo"]), safe="")
    resp = _http_get(f"https://finance.yahoo.com/quote/{ticker}/",
                     timeout=timeout)
    parsed = parse_yahoo_html(getattr(resp, "text", ""))
    if not parsed:
        raise ValueError("yahoo_html: цена не найдена в HTML")
    return {
        "source": "web:yahoo_html",
        "source_symbol": str(spec["yahoo"]),
        **parsed,
    }


def _fetch_metatrader(symbol: str, spec: dict, timeout: float,
                      now_ts: float) -> dict:
    resp = _http_get(
        f"https://www.metatrader.com/api/quotes/symbol/{spec['metatrader']}",
        params={"lang": "ru"}, timeout=timeout)
    parsed = parse_metatrader_payload(resp.json(), now=now_ts)
    if not parsed:
        raise ValueError("metatrader: нет last в ответе")
    return {
        "source": "web:metatrader",
        "source_symbol": spec["metatrader"],
        **parsed,
    }


_FETCHERS = {
    "web:tradingview": _fetch_tradingview,
    "web:yahoo_html": _fetch_yahoo_html,
    "web:metatrader": _fetch_metatrader,
}


# ── кэш и публичный API ─────────────────────────────────────────────────────

def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _caveat(source: str, *, delayed: bool, stale: bool, age_sec: float) -> str:
    label = SOURCE_LABELS.get(source, source)
    parts = [f"Цена из веб-источника ({label})"]
    if delayed:
        parts.append("источник помечен как delayed")
    if stale and age_sec > 0:
        parts.append(f"кэш {int(round(age_sec))} с")
    parts.append("возможна задержка")
    return (", ".join(parts)
            + "; только для отображения, не для баров, сигналов и бэктеста.")


def _view(entry: dict, *, age_sec: float, from_cache: bool,
          stale: bool | None = None) -> dict:
    out = dict(entry)
    age = max(0.0, float(age_sec))
    is_stale = bool(age > CACHE_TTL_SECONDS) if stale is None else bool(stale)
    out["age_sec"] = round(age, 1)
    out["from_cache"] = bool(from_cache)
    out["stale"] = is_stale
    out["caveat"] = _caveat(out.get("source") or "web",
                            delayed=bool(out.get("delayed")),
                            stale=is_stale, age_sec=age)
    return out


def _build_payload(symbol: str, raw: dict, *, now_ts: float) -> dict:
    source = str(raw.get("source") or "web")
    source_time = raw.get("source_time")
    source_age = None
    if isinstance(source_time, (int, float)):
        source_age = round(max(0.0, now_ts - float(source_time)), 1)
    payload = {
        "symbol": symbol,
        "price": float(raw["price"]),
        "source": source,
        "source_label": SOURCE_LABELS.get(source, source),
        "source_symbol": raw.get("source_symbol"),
        "fetched_at": float(now_ts),
        "fetched_at_utc": _iso_utc(now_ts),
        "delayed": bool(raw.get("delayed")),
        "currency": raw.get("currency"),
        "source_time": float(source_time) if isinstance(source_time, (int, float)) else None,
        "source_time_utc": _iso_utc(source_time) if isinstance(source_time, (int, float)) else None,
        "source_age_sec": source_age,
        "update_mode": raw.get("update_mode"),
    }
    if raw.get("digits") is not None:
        payload["digits"] = raw.get("digits")
    return _view(payload, age_sec=0.0, from_cache=False, stale=False)


def fetch_last_price(symbol: str, *, allow_network: bool = True,
                     now: Any = None, timeout: float | None = None,
                     force: bool = False) -> dict | None:
    """Последняя цена из веб-источника или None. Никогда не бросает.

    allow_network=False — только чтение кэша (для API/чтения без сети).
    Кэш TTL 60 c; более старый кэш возвращается с stale=True до 900 c.
    """
    try:
        if not enabled():
            return None
        sym = normalize_symbol(symbol)
        if sym is None:
            return None
        spec = INSTRUMENTS[sym]
        now_ts = _now_ts(now)
        with _CACHE_LOCK:
            entry = _CACHE.get(sym)
        if entry is not None and not force:
            age = max(0.0, now_ts - float(entry.get("fetched_at") or 0.0))
            if age <= CACHE_TTL_SECONDS:
                return _view(entry, age_sec=age, from_cache=True)
            if not allow_network:
                if age <= MAX_CACHE_AGE_SECONDS:
                    return _view(entry, age_sec=age, from_cache=True, stale=True)
                return None
        if not allow_network:
            if entry is not None:
                age = max(0.0, now_ts - float(entry.get("fetched_at") or 0.0))
                if age <= MAX_CACHE_AGE_SECONDS:
                    return _view(entry, age_sec=age, from_cache=True, stale=True)
            return None

        errors: list[str] = []
        for source in SOURCE_ORDER:
            fetcher = _FETCHERS[source]
            try:
                raw = fetcher(sym, spec, timeout or _timeout(), now_ts)
                if not raw or _finite_positive(raw.get("price")) is None:
                    raise ValueError("нет валидной цены")
                payload = _build_payload(sym, raw, now_ts=now_ts)
                with _CACHE_LOCK:
                    _CACHE[sym] = payload
                return dict(payload)
            except Exception as exc:
                errors.append(f"{source}: {type(exc).__name__}: {str(exc)[:120]}")

        if entry is not None:
            age = max(0.0, now_ts - float(entry.get("fetched_at") or 0.0))
            if age <= MAX_CACHE_AGE_SECONDS:
                out = _view(entry, age_sec=age, from_cache=True, stale=True)
                out["errors"] = errors[:4]
                return out
        return None
    except Exception:
        return None


def last_price_snapshot(symbols: list[str] | None = None, *,
                        allow_network: bool = True,
                        now: Any = None) -> dict[str, dict | None]:
    out: dict[str, dict | None] = {}
    names = symbols or list(INSTRUMENTS.keys())
    for sym in names:
        out[str(sym).upper()] = fetch_last_price(
            sym, allow_network=allow_network, now=now)
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="Запасная последняя цена из веб-источников (только отображение)")
    parser.add_argument("symbols", nargs="*", help="например EURUSD BTCUSD")
    parser.add_argument("--timeout", type=float, default=None)
    args = parser.parse_args(argv)
    syms = [s.upper() for s in (args.symbols or list(INSTRUMENTS.keys()))]
    result = {}
    for sym in syms:
        result[sym] = fetch_last_price(sym, allow_network=True,
                                       timeout=args.timeout)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
