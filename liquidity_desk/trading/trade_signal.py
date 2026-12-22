#!/usr/bin/env python3
"""trade_signal.py — institutional liquidity strategy scanner.

Fetches H1/D1 candles from Yahoo Finance (no API key), computes bank levels,
liquidity pools, H1 EMA200 trend and H4 confluence. Pulls macro news from RSS
feeds for context. Emits JSON + markdown report.

Usage:
  python trade_signal.py [--symbol ALL|<имя из strategy.YAHOO_SYMBOLS>] [--out DIR]

Strategy source: mempalace.yaml (Institutional Level + Liquidity Pool Strategy).
"""

import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from pathlib import Path

import pandas as pd
import requests

YAHOO_SYMBOLS = {
    "XAUUSD": "GC=F",
    "GBPUSD": "GBPUSD=X",
    "EURUSD": "EURUSD=X",
    "GBPJPY": "GBPJPY=X",
    "USDJPY": "USDJPY=X",
    "AUDUSD": "AUDUSD=X",
    "EURJPY": "EURJPY=X",
    "USDCHF": "USDCHF=X",
}

RSS_FEEDS = [
    ("ForexLive", "https://www.forexlive.com/feed/news"),
    ("FXStreet", "https://feeds.fxstreet.com/news/forex-news"),
    ("Investing", "https://www.investing.com/rss/news.rss"),
]

NEWS_KEYWORDS = [
    "nfp", "cpi", "ppi", "fomc", "fed", "rate", "gold", "silver", "dollar",
    "inflation", "jobs", "gdp", "ecb", "boe", "gdp", "yield", "treasury",
    "dovish", "hawkish", "tariff", "powell", "nonfarm", "payrolls",
]

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

DISCLAIMER = (
    "DISCLAIMER: analysis framework increases probability, not guarantee. "
    "Backtest on demo first. Never risk more than 1-2% per trade. "
    "Market context changes; adapt or stop trading."
)


def fetch_candles(yahoo_symbol: str, interval: str, range_: str) -> pd.DataFrame:
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}"
        f"?interval={interval}&range={range_}&includePrePost=false"
    )
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    result = data["chart"]["result"][0]
    timestamps = result["timestamp"]
    quote = result["indicators"]["quote"][0]
    df = pd.DataFrame(
        {
            "ts": pd.to_datetime(timestamps, unit="s", utc=True),
            "open": quote["open"],
            "high": quote["high"],
            "low": quote["low"],
            "close": quote["close"],
            "volume": quote["volume"],
        }
    )
    df = df.dropna().set_index("ts")
    df = df[~df.index.duplicated(keep="last")]
    return df


def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def find_swings(df: pd.DataFrame, k: int = 2, max_points: int = 6) -> dict:
    highs, lows = df["high"], df["low"]
    swing_highs, swing_lows = [], []
    n = len(df)
    for i in range(k, n - k):
        if highs.iloc[i] == max(highs.iloc[i - k : i + k + 1]):
            swing_highs.append((df.index[i], float(highs.iloc[i])))
        if lows.iloc[i] == min(lows.iloc[i - k : i + k + 1]):
            swing_lows.append((df.index[i], float(lows.iloc[i])))
    swing_highs.sort(key=lambda x: x[0])
    swing_lows.sort(key=lambda x: x[0])
    return {
        "swing_highs": swing_highs[-max_points:],
        "swing_lows": swing_lows[-max_points:],
    }


def analyze_symbol(name: str, yahoo_symbol: str) -> dict:
    d1 = fetch_candles(yahoo_symbol, "1d", "6mo")
    h1 = fetch_candles(yahoo_symbol, "1h", "2mo")
    h4 = h1.resample("4h").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    ).dropna()

    last = float(d1["close"].iloc[-1])
    d1_high = float(d1["high"].max())
    d1_low = float(d1["low"].min())
    equilibrium = (d1_high + d1_low) / 2

    swings = find_swings(d1, k=2, max_points=6)
    sh = [p for _, p in swings["swing_highs"]]
    sl = [p for _, p in swings["swing_lows"]]

    liquidity_sell = max(sh) if sh else None  # above recent swing high — sell stops
    liquidity_buy = min(sl) if sl else None  # below recent swing low — buy stops

    h1_ema200 = float(ema(h1["close"], 200).iloc[-1])
    h4_ema50 = float(ema(h4["close"], 50).iloc[-1])

    h4_swings = find_swings(h4, k=2, max_points=4)
    h4_resistance = max([p for _, p in h4_swings["swing_highs"]], default=None)
    h4_support = min([p for _, p in h4_swings["swing_lows"]], default=None)

    nearest_above = min([lvl for lvl in sh + [equilibrium] if lvl > last], default=None)
    nearest_below = max([lvl for lvl in sl + [equilibrium] if lvl < last], default=None)

    trend = "bullish" if last > h1_ema200 else "bearish"
    h4_trend = "bullish" if last > h4_ema50 else "bearish"

    signal = "neutral"
    if nearest_below and nearest_above:
        rr = (nearest_above - last) / max(last - nearest_below, 1e-9)
        if last < h1_ema200 * 0.999 and nearest_below and liquidity_buy and last - liquidity_buy < (last - nearest_below):
            signal = "buy" if h4_trend == "bullish" else "wait"
        elif last > h1_ema200 * 1.001 and nearest_above and liquidity_sell and liquidity_sell - last < (nearest_above - last):
            signal = "sell" if h4_trend == "bearish" else "wait"

    return {
        "symbol": name,
        "last_price": round(last, 3),
        "d1_range": {"high": round(d1_high, 3), "low": round(d1_low, 3)},
        "equilibrium": round(equilibrium, 3),
        "swing_highs": [round(p, 3) for p in sh],
        "swing_lows": [round(p, 3) for p in sl],
        "liquidity_pool_above": round(liquidity_sell, 3) if liquidity_sell else None,
        "liquidity_pool_below": round(liquidity_buy, 3) if liquidity_buy else None,
        "h1_ema200": round(h1_ema200, 3),
        "h4_ema50": round(h4_ema50, 3),
        "h4_support": round(h4_support, 3) if h4_support else None,
        "h4_resistance": round(h4_resistance, 3) if h4_resistance else None,
        "nearest_resistance": round(nearest_above, 3) if nearest_above else None,
        "nearest_support": round(nearest_below, 3) if nearest_below else None,
        "trend_h1": trend,
        "trend_h4": h4_trend,
        "signal": signal,
        "confluence": (h4_trend == trend) and nearest_above is not None and nearest_below is not None,
    }


ASSET_KEYWORDS = {
    "XAUUSD": ["gold", "silver", "bullion", "metals", "xau"],
    "GBPUSD": ["pound", "sterling", "gbp", "uk", "boe", "britain"],
    "EURUSD": ["euro", "eur", "ecb", "germany", "france"],
    "GBPJPY": ["pound", "sterling", "gbp", "yen", "jpy", "japan", "boj", "uk"],
    "DAX": ["dax", "xetra", "german", "germany", "dax40", "frankfurt", "euro stoxx", "ifo", "zew"],
    "BTCUSD": ["bitcoin", "btc", "crypto", "cryptocurrency", "satoshi", "blockchain", "etf"],
    "USDJPY": ["dollar", "usd", "yen", "jpy", "japan", "boj", "fed", "fomc", "treasury"],
    "AUDUSD": ["aussie", "australian dollar", "aud", "rba", "australia", "dollar", "usd", "fed", "fomc"],
    "EURJPY": ["euro", "eur", "ecb", "yen", "jpy", "japan", "boj"],
    "USDCHF": ["swiss", "franc", "chf", "snb", "switzerland", "dollar", "usd", "fed", "fomc"],
}
MACRO_KEYWORDS = ["fed", "fomc", "nfp", "cpi", "ppi", "rate", "dollar", "inflation", "yield", "tariff", "powell"]

# ── типизированный смысл новостей (шаг 2 ROADMAP раздела 1) ────────────────
# Прежний API возвращал русскую строку, а скор делал `"про-риск" in строка`:
# формулировка строки меняла вердикт (дефект #9), и один ярлык обслуживал все
# инструменты (дефект #5). Теперь знак живёт в типе и считается через
# валютную атрибуцию: «hawkish Fed» — доллар вверх — золото и EURUSD вниз;
# «hawkish ECB» — евро вверх — EURUSD вверх, DAX вниз (своя ставка).
# Заголовки без_actor-центробанка падают в risk-on/off с табличной реакцией.
RISK_ON_KEYWORDS = [
    "risk appetite", "rally", "rallies", "recovery", "beats forecasts",
    "beats expectations", "surges", "jumps", "stimulus", "lower yields",
    "rate cut", "rate cuts", "cuts rates", "dovish", "easing",
]
RISK_OFF_KEYWORDS = [
    "risk aversion", "selloff", "sell-off", "plunges", "slides",
    "recession", "slowdown", "higher yields", "yields rise",
    "rate hike", "rate hikes", "hawkish", "tightening",
]
_CB_HAWKISH = ["hawkish", "rate hike", "rate hikes", "hikes rates",
               "tightening", "tighten", "raises rates", "higher rates"]
_CB_DOVISH = ["dovish", "rate cut", "rate cuts", "cuts rates", "easing",
              "lower rates", "stimulus"]
_USD_UP = ["strong dollar", "dollar strengthens", "dollar rallies", "dollar jumps"]
_USD_DOWN = ["weak dollar", "dollar weakens", "dollar slides", "dollar drops"]
_CB_ACTORS = {
    "USD": ["fed", "fomc", "powell", "dollar", "usd", "treasury"],
    "EUR": ["ecb", "lagarde", "eurozone", "euro"],
    "GBP": ["boe", "sterling", "pound", "bailey"],
    "JPY": ["boj", "yen", "japan", "ueda"],
}
# База/котировка инструмента; у индекса котировки нет — он номинирован
# в своей валюте, и своя ставка растёт → индекс падает.
_INSTRUMENT_LEGS = {
    "EURUSD": ("EUR", "USD"), "GBPUSD": ("GBP", "USD"), "GBPJPY": ("GBP", "JPY"),
    "XAUUSD": ("XAU", "USD"), "BTCUSD": ("BTC", "USD"), "DAX": ("EUR", None),
    "USDJPY": ("USD", "JPY"), "AUDUSD": ("AUD", "USD"),
    "EURJPY": ("EUR", "JPY"), "USDCHF": ("USD", "CHF"),
}
# Реакция на risk-on для заголовков без центробанка. Золото — хедж,
# risk-on его сливает; фиат против доллара и рисковые активы — наоборот.
REACTION_TO_RISK_ON = {
    "XAUUSD": -1, "GBPUSD": 1, "EURUSD": 1, "GBPJPY": 1,
    "DAX": 1, "BTCUSD": 1,
    "USDJPY": 1, "AUDUSD": 1, "EURJPY": 1, "USDCHF": 1,
}


def _kw_re(kw: str):
    return re.compile(r"\b" + re.escape(kw) + r"\b")


_ASSET_RE = {sym: [_kw_re(k) for k in kws] for sym, kws in ASSET_KEYWORDS.items()}
_MACRO_RE = [_kw_re(k) for k in MACRO_KEYWORDS]
_RISK_ON_RE = [_kw_re(k) for k in RISK_ON_KEYWORDS]
_RISK_OFF_RE = [_kw_re(k) for k in RISK_OFF_KEYWORDS]
_CB_HAWK_RE = [_kw_re(k) for k in _CB_HAWKISH]
_CB_DOV_RE = [_kw_re(k) for k in _CB_DOVISH]
_USD_UP_RE = [_kw_re(k) for k in _USD_UP]
_USD_DOWN_RE = [_kw_re(k) for k in _USD_DOWN]
_CB_ACTOR_RE = {c: [_kw_re(k) for k in kws] for c, kws in _CB_ACTORS.items()}


def _headline_sign(title: str) -> int:
    """+1 risk-on заголовок, −1 risk-off, 0 — ни то ни другое или смесь."""
    t = title.lower()
    on = any(r.search(t) for r in _RISK_ON_RE)
    off = any(r.search(t) for r in _RISK_OFF_RE)
    if on and not off:
        return 1
    if off and not on:
        return -1
    return 0


def _headline_ccy_sign(t: str) -> tuple:
    """(валюта, знак) политики центробанка в заголовке: hawkish → валюта
    вверх (+1), dovish → вниз (−1). Прямые стрелки доллара («strong dollar»)
    считаются направлением USD. Ни того ни другого → (None, 0)."""
    hawk = any(r.search(t) for r in _CB_HAWK_RE)
    dov = any(r.search(t) for r in _CB_DOV_RE)
    usd = 1 if any(r.search(t) for r in _USD_UP_RE) else \
        -1 if any(r.search(t) for r in _USD_DOWN_RE) else 0
    actors = [c for c, res in _CB_ACTOR_RE.items() if any(r.search(t) for r in res)]
    if usd and ("USD" in actors or not actors):
        return "USD", usd
    if (hawk != dov) and actors:
        return actors[0], 1 if hawk else -1
    return None, 0


def _sign_for(symbol: str, ccy: str, sgn: int, bias_sign: int) -> int:
    """Знак по инструменту. Валютный путь:hawkish USD → котировка вверх →
    пара вниз; hawkish базовой валюты → пара вверх; индекс (котировки нет)
    обратно своей ставке. Без атрибуции — табличная реакция на risk-on."""
    legs = _INSTRUMENT_LEGS.get(symbol)
    reaction = REACTION_TO_RISK_ON.get(symbol, 0)
    if ccy and sgn and legs:
        base, quote = legs
        if ccy == quote:
            return -sgn
        if ccy == base:
            return sgn if quote else -sgn
    return reaction * bias_sign


def news_bias(news: list, symbol: str, feeds: dict | None = None) -> dict:
    """Смысл новостей по инструменту в виде структуры, а не строки:
    {"bias": risk_on|risk_off|neutral, "asset_sign": +1|-1|0, "n_items": int,
     "items": [заголовки], "source_health": {...}}.
    У неизвестного инструмента реакции нет — знак не выдумывается."""
    matched = [n for n in news
               if any(r.search(n["title"].lower()) for r in _ASSET_RE.get(symbol, []))]
    if not matched:
        matched = [n for n in news
                   if any(r.search(n["title"].lower()) for r in _MACRO_RE)]
    on = sum(1 for n in matched if _headline_sign(n["title"]) == 1)
    off = sum(1 for n in matched if _headline_sign(n["title"]) == -1)
    bias = "risk_on" if on > off else "risk_off" if off > on else "neutral"
    bsign = 1 if bias == "risk_on" else -1 if bias == "risk_off" else 0
    # валютная атрибуция применима, когда все подписанные заголовки говорят
    # об одном центробанке в одну сторону; иначе — риск-модель
    cb = [_headline_ccy_sign(n["title"].lower()) for n in matched]
    cb = [(c, s) for c, s in cb if c and s]
    ccy, sgn = (cb[0] if cb and len(set(cb)) == 1 else (None, 0))
    return {"bias": bias, "asset_sign": _sign_for(symbol, ccy, sgn, bsign),
            "n_items": len(matched), "items": [n["title"] for n in matched],
            "source_health": feeds or {}}


NEWS_CACHE_FILE = Path(__file__).resolve().parents[2] / "var" / "news_cache.json"
FEED_TTL = 900  # сек: фиды не для секундной свежести, а 3 запроса на каждое нажатие /advice — расточительно


def _local(tag: str) -> str:
    """Локальное имя тега без XML-namespace: Atom живёт в
    http://www.w3.org/2005/Atom, и findtext("published") мимо него промахивается."""
    return tag.rsplit("}", 1)[-1]


def _child(el, names: tuple) -> object:
    for c in el:
        if _local(c.tag) in names:
            return c
    return None


def _child_text(el, names: tuple) -> str:
    c = _child(el, names)
    return (c.text or "").strip() if c is not None else ""


def _parse_feed_date(raw: str):
    """RFC 822 (RSS pubDate) или ISO 8601 (Atom published/updated) -> datetime,
    иначе None. Вызывающий код отбрасывает записи без даты: многослетний
    заголовок не имеет права притвориться свежим."""
    if not raw:
        return None
    try:
        d = parsedate_to_datetime(raw)  # RFC 822
    except (TypeError, ValueError):
        d = None
    if d is None:
        try:
            d = dt.datetime.fromisoformat(raw)
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d


def _iter_local(root, name: str):
    """iter() по локальному имени тега: Element.iter() матчит полный тег,
    и namespaced <entry> ({ns}entry) под голым "entry" не попадает."""
    for el in root.iter():
        if _local(el.tag) == name:
            yield el


def _parse_feed(content: bytes, feed_name: str) -> tuple:
    """Единый парсер RSS 2.0 и Atom. Прежний понимал только <item>: Atom
    (<entry>) давал ноль элементов молча, и «новостей нет» нельзя было
    отличить от сломанного парсера. -> (записи с pub_dt, статус)."""
    root = ET.fromstring(content)
    raw_entries = list(_iter_local(root, "item")) or list(_iter_local(root, "entry"))
    if not raw_entries:
        return [], "пусто: ни <item>, ни <entry>"
    out = []
    for el in raw_entries:
        title = _child_text(el, ("title",))
        if not title:
            continue
        # Atom title type="html" отдаёт разметку как текст: снимаем теги,
        # иначе <a href> уезжает в заголовки советника
        if "<" in title:
            title = re.sub(r"<[^>]+>", " ", title)
            title = re.sub(r"\s+", " ", title).strip()
        pub_raw = _child_text(el, ("pubDate", "published", "updated", "date"))
        pub_dt = _parse_feed_date(pub_raw)
        if pub_dt is None:
            continue  # без даты запись не проходит фильтр свежести — отбрасываем сразу
        out.append({"feed": feed_name, "title": title, "pub": pub_raw,
                    "pub_dt": pub_dt})
    return out, "ok"


CACHE_SCHEMA = 1  # смена структуры кэша: старые записи без v игнорируются


def _load_news_cache() -> dict:
    try:
        data = json.loads(NEWS_CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}  # валидный JSON не-dict: прежний код упал бы на .get
    return data


def _save_news_cache(cache: dict) -> None:
    # кэш best-effort: ошибка записи (диск, гонка процессов) не имеет права
    # ронять fetch_news — торговый советник работает и без кэша
    try:
        tmp = NEWS_CACHE_FILE.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
        tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, NEWS_CACHE_FILE)
    except OSError:
        pass


def _fetch_feed(feed_name: str, url: str):
    resp = requests.get(url, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    return _parse_feed(resp.content, feed_name)


def fetch_news_detail(fresh_hours: int = 24, ttl: int = FEED_TTL) -> dict:
    """Срез новостей со здоровьем каждого фида. «Фид мёртв» — состояние в
    ответе, а не тихий ноль в списке: иначе пустой список неотличим ни от
    сломанного парсера, ни от упавшей сети. Мёртвый фид отдаёт протухший кэш
    (свежесть всё равно срежет старые записи) и помечается dead."""
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=fresh_hours)
    cache = _load_news_cache()
    now = time.time()
    items, feeds = [], {}
    pending = []
    for feed_name, url in RSS_FEEDS:
        cached = cache.get(url)
        if (cached and cached.get("v") == CACHE_SCHEMA
                and now - cached.get("fetched_at", 0) < ttl):
            continue
        pending.append((feed_name, url))
    # Мёртвые RSS-хосты отдают таймаут 15 с каждый; последний сбор тезиса
    # проводил их последовательно и держал /api/indicator до минуты. Тянем
    # протухшие фиды параллельно, но кэш и результат собираем в порядке
    # RSS_FEEDS, чтобы выдача и тесты оставались детерминированными.
    fetched = {}
    if pending:
        with ThreadPoolExecutor(max_workers=min(4, len(pending)),
                                thread_name_prefix="news-feed") as pool:
            futures = {url: pool.submit(_fetch_feed, feed_name, url)
                       for feed_name, url in pending}
            for url, future in futures.items():
                try:
                    fetched[url] = (future.result(), None)
                except (ET.ParseError, requests.RequestException, ValueError) as exc:
                    fetched[url] = (None, exc)
    dirty = False
    for feed_name, url in RSS_FEEDS:
        cached = cache.get(url)
        if (cached and cached.get("v") == CACHE_SCHEMA
                and now - cached.get("fetched_at", 0) < ttl):
            items.extend(cached.get("items", []))
            feeds[feed_name] = {"status": cached.get("status", "ok"),
                                "n_items": len(cached.get("items", [])),
                                "cached": True, "error": cached.get("error")}
            continue
        result, error = fetched.get(url, (None, ValueError("feed fetch missing")))
        if error is None:
            parsed, status = result
            items.extend(parsed)
            feeds[feed_name] = {"status": status, "n_items": len(parsed),
                                "cached": False, "error": None}
            cache[url] = {"v": CACHE_SCHEMA, "fetched_at": now, "status": status,
                          "items": [{**it, "pub_dt": it["pub_dt"].isoformat()} for it in parsed]}
            dirty = True
        else:
            stale = cached.get("items", []) if cached else []
            items.extend(stale)
            feeds[feed_name] = {"status": "dead", "n_items": len(stale),
                                "cached": bool(stale), "error": str(error)[:120]}
            # Негативный результат тоже кэшируем: иначе мёртвый фид стоит
            # timeout=15 на каждом открытии страницы.
            cache[url] = {"v": CACHE_SCHEMA, "fetched_at": now, "status": "dead",
                          "items": stale, "error": str(error)[:120]}
            dirty = True
    if dirty:
        _save_news_cache(cache)
    # свежесть и сортировка по datetime применяются к merged-списку: и живые, и
    # кэшированные записи проходят один фильтр
    fresh = []
    for it in items:
        pd_ = it.get("pub_dt")
        pub_dt = pd_ if isinstance(pd_, dt.datetime) else _parse_feed_date(pd_)
        if pub_dt is None or pub_dt < cutoff:
            continue
        fresh.append({**it, "pub_dt": pub_dt})
    seen, unique = set(), []
    for it in fresh:
        key = it["title"].lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(it)
    unique.sort(key=lambda x: x["pub_dt"], reverse=True)
    relevant = [it for it in unique if any(kw in it["title"].lower() for kw in NEWS_KEYWORDS)]
    return {"items": relevant[:20], "feeds": feeds,
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat()}


def fetch_news(fresh_hours: int = 24) -> list:
    """Совместимая обёртка: только список записей. Здоровье фидов — в
    fetch_news_detail()["feeds"], дашборд и советник должны его показывать."""
    return fetch_news_detail(fresh_hours)["items"]


def news_for_symbol(news: list, symbol: str, limit: int = 4) -> list:
    # .get, а не индексация: добавление символа в YAHOO_SYMBOLS без ключевых
    # слов убивало весь advice-прогон KeyError-ом
    matched = [n for n in news
               if any(r.search(n["title"].lower()) for r in _ASSET_RE.get(symbol, []))]
    if matched:
        return matched[:limit]
    return [n for n in news
            if any(r.search(n["title"].lower()) for r in _MACRO_RE)][:limit]


def render_report(analysis: list, news: list, timestamp: str) -> str:
    lines = [f"# TRADE REPORT {timestamp}", ""]
    for a in analysis:
        plan_tp = a["nearest_resistance"] if a["nearest_resistance"] else "open (above structure — no resistance)"
        lines += [
            f"## {a['symbol']} — {a['last_price']}",
            f"- Signal: **{a['signal'].upper()}** (H1 {a['trend_h1']}, H4 {a['trend_h4']}, confluence={a['confluence']})",
            f"- D1 range: {a['d1_range']['high']} / {a['d1_range']['low']}, equilibrium {a['equilibrium']}",
            f"- Bank levels: swing highs {a['swing_highs']}, swing lows {a['swing_lows']}",
            f"- Liquidity: sell-stops above {a['liquidity_pool_above']}, buy-stops below {a['liquidity_pool_below']}",
            f"- H1 EMA200 {a['h1_ema200']} | H4 EMA50 {a['h4_ema50']} (support {a['h4_support']}, resistance {a['h4_resistance']})",
            f"- Plan: SL beyond {a['nearest_support']}, TP {plan_tp} (min RR 1:2)",
        ]
        symbol_news = news_for_symbol(news, a["symbol"])
        if symbol_news:
            lines.append("- News:")
            for n in symbol_news:
                lines.append(f"  - [{n['feed']}] {n['title']}")
        lines.append("")
    lines += [DISCLAIMER, ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Institutional liquidity strategy scanner")
    parser.add_argument("--symbol", default="ALL", choices=["ALL"] + sorted(YAHOO_SYMBOLS))
    parser.add_argument("--out", default=str(Path(__file__).parent))
    args = parser.parse_args()

    symbols = list(YAHOO_SYMBOLS.items()) if args.symbol == "ALL" else [(args.symbol, YAHOO_SYMBOLS[args.symbol])]

    analysis, errors = [], []
    for name, yahoo in symbols:
        try:
            analysis.append(analyze_symbol(name, yahoo))
        except Exception as exc:
            errors.append(f"{name}: {exc}")

    news = fetch_news()
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d_%H%M")
    report = render_report(analysis, news, timestamp)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"report_{timestamp}.md"
    json_path = out_dir / f"report_{timestamp}.json"
    md_path.write_text(report, encoding="utf-8")
    json_path.write_text(
        json.dumps({"generated": timestamp, "analysis": analysis, "news": news[:10], "errors": errors},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(report)
    if errors:
        print("ERRORS:", "; ".join(errors))
    print(f"Report: {md_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())