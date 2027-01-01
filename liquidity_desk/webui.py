"""webui.py — локальная веб-морда: свечки + зоны + сигналы.
Запуск: python webui.py  ->  http://localhost:8000
Роуты: / (решение), /screen, /chart, /classic, /reviews, /faq;
API: /api/status, /api/chart, /api/analysis и остальные.
"""
import base64
import binascii
import hmac
import html
import json
import math
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Body, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

sys.path.insert(0, str(Path(__file__).parent))
from liquidity_desk.trading.strategy import SYMBOL_PARAMS, YAHOO_SYMBOLS, analyze_symbol
import liquidity_desk.data.providers as providers
import liquidity_desk.trading.paper_samples as paper_samples

from contextlib import asynccontextmanager

HERE = Path(__file__).resolve().parents[1]
GRADE_INTERVAL_S = int(os.environ.get("LD_GRADE_INTERVAL_S", "300"))
_last_auto_grade = {"at": 0.0, "graded": 0, "error": None}
# Autonomous paper cycle (S4). Disabled by default: no background thread runs
# unless LD_PAPER_TICK_S is explicitly set to a positive interval. The
# interval is clamped to >= one closed H1 bar (3600 s).
PAPER_TICK_ENV = "LD_PAPER_TICK_S"
PAPER_TICK_MIN_INTERVAL_S = 3600
PAPER_TICK_REFRESH_WAIT_S = 15
PAPER_TICK_REFRESH_STAGGER_S = 0.5


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)) or default)
    except (TypeError, ValueError):
        return default


PAPER_TICK_INTERVAL_S = _env_int(PAPER_TICK_ENV, 0)
_last_paper_tick = {"at": 0.0, "error": None, "ticked": 0}
PAPER_SAMPLES_PATH = paper_samples.DEFAULT_PATH


@asynccontextmanager
async def lifespan(app):
    import logging
    import threading

    stop = threading.Event()

    def grade_once():
        try:
            import liquidity_desk.core.verdict_log as verdict_log
            r = verdict_log.grade_assistant(force=True)
            _last_auto_grade.update(at=time.time(), graded=r.get("graded", 0),
                                    error=None)
        except Exception as exc:  # noqa: BLE001 — петля не должна умирать
            _last_auto_grade.update(at=time.time(), error=f"{type(exc).__name__}: {exc}")
            logging.getLogger("webui.autograde").warning(
                "auto-grade failed: %s: %s", type(exc).__name__, exc)

    def loop():
        # Первый проход сразу на старте: иначе после рестарта просроченные
        # исходы висят ещё GRADE_INTERVAL_S секунд, а health показывает
        # last_auto_grade_count=0. Event.wait — чтобы shutdown не ждал интервал.
        grade_once()
        while not stop.wait(GRADE_INTERVAL_S):
            grade_once()

    thread = threading.Thread(target=loop, daemon=True, name="auto-grade")
    thread.start()

    def warm():
        # Прогрев после старта: первый посетитель не должен платить 20 с за
        # каждый инструмент. Дисковый кэш переживает рестарт, так что обычно
        # это только проверка свежести.
        for sym in YAHOO_SYMBOLS:
            if stop.is_set():
                return
            _candle_refresh_async(sym, "1h", "2mo")

    threading.Thread(target=warm, daemon=True, name="candle-warm").start()

    tick_thread = None
    if PAPER_TICK_INTERVAL_S > 0:
        def paper_tick_loop():
            import logging
            import liquidity_desk.trading.paper_engine as paper_engine
            interval = max(PAPER_TICK_MIN_INTERVAL_S, PAPER_TICK_INTERVAL_S)
            while not stop.is_set():
                # Stagger launches: a simultaneous burst of ~10 Yahoo requests
                # gets rate-limited and leaves the D1 cache empty.
                for sym in YAHOO_SYMBOLS:
                    if stop.is_set():
                        return
                    # _candle_refresh_async deduplicates in-flight requests,
                    # so repeat calls only wait on caches still in flight.
                    _candle_refresh_async(sym, "1h", "2mo")
                    if stop.wait(PAPER_TICK_REFRESH_STAGGER_S):
                        return
                if stop.wait(PAPER_TICK_REFRESH_WAIT_S):
                    return
                # Fetch completion is asynchronous; wait up to 60 s for missing
                # caches (slow Yahoo responses) before settling the tick.
                deadline = time.monotonic() + 60.0
                while time.monotonic() < deadline:
                    missing = [s for s in YAHOO_SYMBOLS
                               if _candles_peek(s, "1h", "2mo") is None]
                    if not missing or stop.wait(1.0):
                        break
                if any(_candles_peek(s, "1h", "2mo") is None
                       for s in YAHOO_SYMBOLS):
                    # First pass timed out: one short retry for empty caches.
                    for sym in YAHOO_SYMBOLS:
                        if stop.is_set():
                            return
                        if _candles_peek(sym, "1h", "2mo") is None:
                            _candle_refresh_async(sym, "1h", "2mo")
                            if stop.wait(PAPER_TICK_REFRESH_STAGGER_S):
                                return
                    if stop.wait(PAPER_TICK_REFRESH_WAIT_S):
                        return
                # Exit marking and auto-analysis both need daily bars (D1) and
                # the validated H1 6mo fallback. Refresh them on a 1h TTL, not
                # only when missing, otherwise D1 exits never advance.
                for sym in YAHOO_SYMBOLS:
                    if stop.is_set():
                        return
                    d1_cached = _candles_peek(sym, "1d", "6mo")
                    d1_age = _paper_cache_age_s(d1_cached)
                    if d1_cached is None or d1_age is None or d1_age > PAPER_D1_REFRESH_TTL_S:
                        _candle_refresh_async(sym, "1d", "6mo")
                        if stop.wait(PAPER_TICK_REFRESH_STAGGER_S):
                            return
                    h1_6 = _candles_peek(sym, "1h", "6mo")
                    h1_6_age = _paper_cache_age_s(h1_6)
                    if h1_6 is None or h1_6_age is None or h1_6_age > PAPER_D1_REFRESH_TTL_S:
                        # Yahoo FX D1 is often rejected by OHLC validation;
                        # keep a validated H1 6mo fallback for D1 resampling.
                        _candle_refresh_async(sym, "1h", "6mo")
                        if stop.wait(PAPER_TICK_REFRESH_STAGGER_S):
                            return
                if stop.wait(PAPER_TICK_REFRESH_WAIT_S):
                    return
                try:
                    _paper_tick_once()
                except Exception as exc:  # noqa: BLE001 — цикл не должен умирать
                    _last_paper_tick.update(
                        at=time.time(), error=f"{type(exc).__name__}: {exc}")
                    logging.getLogger("webui.papertick").warning(
                        "paper tick failed: %s: %s", type(exc).__name__, exc)
                if stop.wait(max(1.0, interval - PAPER_TICK_REFRESH_WAIT_S)):
                    return

        tick_thread = threading.Thread(
            target=paper_tick_loop, daemon=True, name="paper-tick")
        tick_thread.start()

    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=5)
        if tick_thread is not None:
            tick_thread.join(timeout=5)


app = FastAPI(title="Trading Dashboard", lifespan=lifespan)
# Large JSON (verdict journal list) compresses ~10x; additive, no payload shape change.
app.add_middleware(GZipMiddleware, minimum_size=1024)
STARTED_AT = time.time()


@app.middleware("http")
async def guard_writes(request, call_next):
    """POST меняют данные. Через туннель разрешаем только с токеном.

    Без LD_API_TOKEN доступ остаётся локальным (127.0.0.1) — как и было.
    """
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        token = os.environ.get("LD_API_TOKEN", "")
        origin = (request.headers.get("origin") or "").strip()
        if origin and not _origin_allowed(origin, request.headers.get("host", "")):
            # CSRF: браузер с чужого сайта может послать простой POST на
            # 127.0.0.1 без префлайта. Origin отсекает это до валидации тела.
            return JSONResponse({"detail": "origin not allowed"}, status_code=403)
        if token:
            given = request.headers.get("x-ld-token") or ""
            # compare_digest на str не принимает не-ASCII (заголовок может
            # содержать что угодно) — сравниваем байты.
            if not hmac.compare_digest(given.encode("utf-8"), token.encode("utf-8")):
                return JSONResponse({"detail": "invalid token"}, status_code=401)
        elif request.client and request.client.host not in ("127.0.0.1", "::1", "localhost"):
            return JSONResponse({"detail": "write disabled beyond localhost"}, status_code=403)
    return await call_next(request)


def _origin_allowed(origin: str, host: str = "") -> bool:
    """Только same-origin + явный allowlist.

    Сравнение с Host, а не жёсткий localhost: UI открывается и через
    trycloudflare-туннель, где Host — его домен. Браузер не может подделать
    Origin, поэтому совпадение с Host отсекает CSRF и не ломает туннель.
    """
    from urllib.parse import urlparse
    origin_host = (urlparse(origin).hostname or "").lower()
    request_host = (urlparse("//" + host).hostname or "").lower() if host else ""
    if not origin_host:
        return False
    if request_host and origin_host == request_host:
        return True
    loopback = {"127.0.0.1", "localhost", "::1"}
    if origin_host in loopback and request_host in loopback:
        return True
    extra = os.environ.get("LD_ALLOWED_ORIGINS", "")
    allowed = {h.strip().lower() for h in extra.split(",") if h.strip()}
    return origin_host in allowed


def _basic_ok(header: str, user: str, password: str) -> bool:
    """Сравнение Basic-кредов в константное время."""
    scheme, sep, value = header.partition(" ")
    if scheme.lower() != "basic" or not sep or not value.strip():
        return False
    try:
        raw = base64.b64decode(value.strip(), validate=True).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return False
    given_user, sep, given_password = raw.partition(":")
    if not sep:
        return False
    return (hmac.compare_digest(given_user.encode("utf-8"), user.encode("utf-8"))
            and hmac.compare_digest(given_password.encode("utf-8"), password.encode("utf-8")))


@app.middleware("http")
async def guard_basic_auth(request, call_next):
    """Публичный туннель без пароля — читает и пишет кто угодно.

    Если заданы LD_UI_USER/LD_UI_PASS, закрываем весь UI и API, включая
    /api/health (он читает журнал). Браузер запрашивает креды один раз и дальше шлёт их сам,
    поэтому Token в JS не нужен — его всё равно можно было бы прочитать из
    публично доступного HTML.
    """
    user = os.environ.get("LD_UI_USER", "")
    password = os.environ.get("LD_UI_PASS", "")
    if not user or not password:
        return await call_next(request)
    if not _basic_ok(request.headers.get("authorization", ""), user, password):
        return JSONResponse(
            {"detail": "authentication required"}, status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="Liquidity Desk"'})
    return await call_next(request)

CACHE_TTL = 120  # сек
_analysis_cache = {}
_chart_cache = {}
_overview_cache = {"ts": 0.0, "data": None}
OVERVIEW_TTL = 60  # сек; дешёвые данные (без обращения к провайдеру свечей)

# Свечи — самый дорогой вызов: провайдерский каскад на этой машине отдаёт
# инструмент за 17–25 с, а UI успевал показать пустой экран. Дисковый кэш
# переживает рестарт, а страница всегда получает последний удачный снимок;
# обновление идёт в фоне (stale-while-revalidate).
CANDLE_DIR = Path(os.environ.get("LD_CANDLE_CACHE", str(HERE / "var" / "cache" / "candles")))
CANDLE_TTL = int(os.environ.get("LD_CANDLE_TTL", "300"))


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)) or default)
    except (TypeError, ValueError):
        return default


CROSS_SOURCE_TOLERANCE_PCT = _env_float("LD_CROSS_SOURCE_TOLERANCE_PCT", 0.5)
_candle_threads = {}
_candle_threads_lock = threading.Lock()


def _candle_path(symbol: str, interval: str, range_: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", f"{symbol}_{interval}_{range_}")
    return CANDLE_DIR / f"{safe}.json"


def _candle_alt_path(symbol: str, interval: str, range_: str) -> Path:
    """Sideways snapshot of the last different provider for the same cache key."""
    return Path(str(_candle_path(symbol, interval, range_)) + ".alt.json")


def _candle_read_disk(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("candles"):
        return None
    return data


def _candle_write_disk(path: Path, payload: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass  # кэш не имеет права ронять график


def _candle_fetch(symbol: str, interval: str, range_: str) -> dict:
    """Сначала дешёвый прямой Yahoo: полный каскад с Kraken стоит +16 с."""
    request_started_at = time.time()
    try:
        df = providers.fetch(YAHOO_SYMBOLS[symbol], interval, range_, prefer="yahoo")
    except Exception:
        df = providers.fetch(YAHOO_SYMBOLS[symbol], interval, range_)
    if df is None or len(df) < 2:
        raise RuntimeError(f"no candles for {symbol} {interval}/{range_}")
    attrs = getattr(df, "attrs", {})
    env = providers.provenance_envelope(df)
    provider = attrs.get("provider")
    source_symbol = attrs.get("source_symbol")
    fidelity = attrs.get("instrument_fidelity")
    payload = {
        "symbol": symbol, "interval": interval, "range": range_,
        "request_started_at": request_started_at,
        "fetched_at": time.time(),
        "provider": provider,
        "source_symbol": source_symbol,
        "instrument_fidelity": fidelity,
        "normalized_symbol": env.get("normalized_symbol"),
        "asset_class": env.get("asset_class"),
        "timeframe": env.get("timeframe"),
        "interval_seconds": env.get("interval_seconds"),
        "last_bar_final": env.get("last_bar_final"),
        "bar_open_semantics": env.get("bar_open_semantics"),
        "validation_status": env.get("validation_status"),
        "integrity": attrs.get("integrity"),
        "candles": [{
            "time": int(ts.timestamp()),
            "open": float(row["open"]), "high": float(row["high"]),
            "low": float(row["low"]), "close": float(row["close"]),
        } for ts, row in df.iterrows()],
    }
    primary_path = _candle_path(symbol, interval, range_)
    previous = _candle_read_disk(primary_path)
    alt_path = _candle_alt_path(symbol, interval, range_)
    alt = _candle_read_disk(alt_path)
    # Preserve the last snapshot from a different provider for read-only
    # cross-source comparison. No extra network call: this only happens on
    # provider failover / recovery (e.g. Yahoo ↔ Kraken for the same key).
    if previous and previous.get("provider") and previous.get("provider") != provider:
        if not alt or alt.get("provider") == provider:
            _candle_write_disk(alt_path, previous)
    _candle_write_disk(primary_path, payload)
    return payload


def _candle_refresh_async(symbol: str, interval: str, range_: str) -> None:
    key = (symbol, interval, range_)
    with _candle_threads_lock:
        if key in _candle_threads:
            return
        _candle_threads[key] = True

    def run():
        try:
            payload = _candle_fetch(symbol, interval, range_)
            _cache_put(_chart_cache, key, payload)
        except Exception:  # noqa: BLE001 — фоновое обновление best-effort
            pass
        finally:
            with _candle_threads_lock:
                _candle_threads.pop(key, None)

    threading.Thread(target=run, daemon=True, name=f"candles-{symbol}").start()


def _candles_get(symbol: str, interval: str, range_: str) -> dict:
    """Горячая память → диск → блокирующая загрузка (только первый раз)."""
    key = (symbol, interval, range_)
    hit = _chart_cache.get(key)
    if hit:
        fetched_at, payload = hit
        age = time.time() - fetched_at
        if age < CANDLE_TTL:
            return payload
        _candle_refresh_async(symbol, interval, range_)
        return payload
    disk = _candle_read_disk(_candle_path(symbol, interval, range_))
    if disk:
        fetched_at = float(disk.get("fetched_at") or 0)
        _chart_cache[key] = (fetched_at, disk)
        if time.time() - fetched_at >= CANDLE_TTL:
            _candle_refresh_async(symbol, interval, range_)
        return disk
    payload = _candle_fetch(symbol, interval, range_)
    _cache_put(_chart_cache, key, payload)
    return payload


def _candles_peek(symbol: str, interval: str, range_: str):
    """Только кэш, без сети: для котировок, которые не должны ждать провайдера."""
    key = (symbol, interval, range_)
    hit = _chart_cache.get(key)
    if hit:
        return hit[1]
    disk = _candle_read_disk(_candle_path(symbol, interval, range_))
    if disk:
        _chart_cache[key] = (float(disk.get("fetched_at") or 0), disk)
        return disk
    return None


def _cross_source_groups(symbol: str | None = None, interval: str | None = None) -> dict:
    """Cached primary + alternative-provider snapshots, grouped by chart key.

    Pure cache read: no network calls and no candle mutation. Groups with one
    provider are kept so the monitor reports an honest insufficient_sources.
    """
    groups = {}
    for key in sorted(_chart_cache, key=str):
        if not isinstance(key, tuple) or len(key) != 3:
            continue
        sym, itv, rng = key
        if symbol and sym != symbol:
            continue
        if interval and itv != interval:
            continue
        primary = _candles_peek(sym, itv, rng)
        alt = _candle_read_disk(_candle_alt_path(sym, itv, rng))
        payloads = [p for p in (primary, alt) if p]
        if payloads:
            groups[f"{sym} {itv} {rng}"] = payloads
    try:
        paths = sorted(CANDLE_DIR.glob("*.json"))
    except OSError:
        paths = []
    for path in paths:
        if path.name.endswith(".alt.json"):
            continue
        primary = _candle_read_disk(path)
        alt = _candle_read_disk(Path(str(path) + ".alt.json"))
        payloads = [p for p in (primary, alt) if p]
        if not payloads:
            continue
        ref = primary or alt
        if symbol and ref.get("symbol") != symbol:
            continue
        if interval and ref.get("interval") != interval:
            continue
        label = f"{ref.get('symbol')} {ref.get('interval')} {ref.get('range')}"
        if label not in groups:
            groups[label] = payloads
    return groups


def _cross_source_report(*, symbol: str | None = None,
                         interval: str | None = None) -> dict:
    """Read-only cross-source discrepancy report over cached snapshots."""
    import liquidity_desk.data.cross_source_monitor as csm
    return csm.compare_groups(
        _cross_source_groups(symbol=symbol, interval=interval),
        close_tolerance_pct=CROSS_SOURCE_TOLERANCE_PCT)


def _read_json(name: str):
    """Прочитать JSON-артефакт прогона. None, если файла нет или он битый."""
    path = HERE / name
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _epoch(iso) -> int | None:
    """ISO-строка -> epoch-секунды для фронтенда. None при мусоре."""
    if not iso:
        return None
    try:
        from datetime import datetime
        return int(datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp())
    except Exception:
        return None


def _validation_table() -> dict:
    """DEV -> OOS -> HOLDOUT по символам из grid_backtest.

    holdout_ok — решение протокола, оно важнее dev-expectancy: конфиг,
    не прошедший холдаут, переобучен. Сюда не добавляем свои выводы.
    """
    grid = _read_json("reports/backtest_grid.json")
    out = {}
    for sym, d in (grid.get("symbols") or {}).items() if isinstance(grid, dict) else []:
        def cell(key):
            c = d.get(key) or {}
            return {"exp": c.get("exp"), "trades": c.get("trades"),
                    "winrate": c.get("winrate"), "maxdd": c.get("maxdd")}
        out[sym] = {
            "dev": cell("best"),
            "oos": cell("best_oos_6m"),
            "holdout": cell("best_holdout_6m"),
            "holdout_ok": d.get("holdout_ok"),
            "generated": grid.get("generated"),
            "generated_ms": _epoch(grid.get("generated")),
        }
    return out


def _watched_symbols() -> set:
    cfg = _read_json("config/sentinel_config.json") or {}
    return set(cfg.get("symbols") or [])


def _backtest_table() -> dict:
    data = _read_json("reports/backtest_stats.json") or {}
    return {s.get("symbol"): s for s in (data.get("symbols") or []) if s.get("symbol")}


CACHE_MAX_ENTRIES = int(os.environ.get("LD_CACHE_MAX_ENTRIES", "256"))


def _cache_get(cache: dict, key: str):
    hit = cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    if hit:
        cache.pop(key, None)  # просроченная запись не должна занимать память
    return None


def _cache_put(cache: dict, key: str, value):
    cache[key] = (time.time(), value)
    if len(cache) <= CACHE_MAX_ENTRIES:
        return
    now = time.time()
    for stale in [k for k, v in cache.items() if now - v[0] >= CACHE_TTL]:
        cache.pop(stale, None)
    while len(cache) > CACHE_MAX_ENTRIES:  # дольше всех не использованные — первыми
        cache.pop(min(cache, key=lambda k: cache[k][0]), None)


def _page(name: str):
    """Отдать HTML-страницу без кэша. 404 — если файла нет, а не пустой экран."""
    from fastapi.responses import Response
    path = HERE / "web" / name
    if not path.is_file():
        raise HTTPException(404, f"missing page: web/{name}")
    return Response(content=path.read_text(encoding="utf-8"), media_type="text/html",
                    headers={"Cache-Control": "no-store"})


@app.get("/vendor/lightweight-charts.js", include_in_schema=False)
def lightweight_charts_js():
    """Локальная копия TradingView Lightweight Charts (Apache-2.0) без CDN."""
    path = HERE / "web" / "vendor_lwc.js"
    if not path.is_file():
        raise HTTPException(404, "missing vendor/lightweight-charts.js")
    return Response(content=path.read_bytes(), media_type="application/javascript",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.get("/mode.js", include_in_schema=False)
def mode_js():
    """Переключатель «Просто / Детально»: общий для всех страниц."""
    path = HERE / "web" / "mode.js"
    if not path.is_file():
        raise HTTPException(404, "missing mode.js")
    return Response(content=path.read_bytes(), media_type="application/javascript",
                    headers={"Cache-Control": "no-store"})


@app.get("/i18n.js", include_in_schema=False)
def i18n_js():
    """Переключатель языка RU/EN: общий для всех страниц."""
    path = HERE / "web" / "i18n.js"
    if not path.is_file():
        raise HTTPException(404, "missing i18n.js")
    return Response(content=path.read_bytes(), media_type="application/javascript",
                    headers={"Cache-Control": "no-store"})


def _web_static(name: str, media_type: str):
    """Общий статический ресурс web/ (F11 tokens/components/shell) без кэша."""
    path = HERE / "web" / name
    if not path.is_file():
        raise HTTPException(404, f"missing {name}")
    return Response(content=path.read_bytes(), media_type=media_type,
                    headers={"Cache-Control": "no-store"})


@app.get("/tokens.css", include_in_schema=False)
def tokens_css():
    """F11: единый источник палитры, радиусов, отступов, типа и мест B5."""
    return _web_static("tokens.css", "text/css")


@app.get("/components.css", include_in_schema=False)
def components_css():
    """F11: общие блоки, B1 shell bar и B9 статус-бар."""
    return _web_static("components.css", "text/css")


@app.get("/redesign.css", include_in_schema=False)
def redesign_css():
    """Modern terminal skin loaded after page-local CSS."""
    return _web_static("redesign.css", "text/css")


@app.get("/shell.js", include_in_schema=False)
def shell_js():
    """F11: меню/подменю, темы, язык, B9 статус-бар (без :root)."""
    return _web_static("shell.js", "application/javascript")


@app.get("/strip.js", include_in_schema=False)
def strip_js():
    """B2: общая лента инструментов (sparkline 48 H1, Δ24Ч, бейджи) на всех страницах."""
    return _web_static("strip.js", "application/javascript")


@app.get("/v2", response_class=HTMLResponse)
def desk_v2():
    """Старый адрес решения: теперь главная живёт на /."""
    return RedirectResponse("/", status_code=307)


@app.get("/desk", response_class=HTMLResponse)
def desk():
    """Старый адрес оксида: главная теперь на /."""
    return RedirectResponse("/", status_code=307)


@app.get("/screen", response_class=HTMLResponse)
def screen_page():
    """Скринер: одна таблица на весь рынок, пресеты,
    фильтр по классу и сортировка по любому столбцу."""
    return _page("screen.html")


@app.get("/faq", response_class=HTMLResponse)
def faq():
    """Отдельная страница-справка: что где значит и как читать деск."""
    return _page("faq.html")


@app.get("/", response_class=HTMLResponse)
def index():
    """Главная: что делать сейчас, журнал и настройки."""
    return _page("desk_v2.html")


@app.get("/classic", response_class=HTMLResponse)
def classic():
    """Классический дашборд слит с главной (вкладка «Глубже»): одна страница
    вместо двух. Редирект держим ради старых ссылок и закладок."""
    return RedirectResponse("/", status_code=307)


@app.get("/tv", response_class=HTMLResponse)
def tradingview():
    """Совместимость со старой ссылкой /tv: главная страница."""
    return RedirectResponse("/", status_code=307)


@app.get("/chart", response_class=HTMLResponse)
def chart_page():
    """Full-size chart for one symbol: every level labelled, plus the verdict review."""
    return _page("chart.html")


@app.get("/reviews", response_class=HTMLResponse)
def reviews_page():
    """Cross-symbol verdict post-mortems: what was expected, what happened, why."""
    return _page("reviews.html")


@app.get("/api/symbols")
def symbols_api():
    """Единый источник инструментов: Yahoo-тикер, геометрия, параметры, валюты."""
    from liquidity_desk.core.symbols import SYMBOLS
    return {"count": len(SYMBOLS), "symbols": SYMBOLS}


@app.get("/api/status")
def status():
    import liquidity_desk.core.trading_gates as trading_gates
    return {
        sym: {"enabled": SYMBOL_PARAMS.get(sym) is not None,
              "tradable": trading_gates.is_enabled(sym),
              "mode": trading_gates.gate_mode(sym),
              "gate_reason": trading_gates.gate_reason(sym),
              "params": SYMBOL_PARAMS.get(sym)}
        for sym in YAHOO_SYMBOLS
    }

@app.get("/api/gates")
def gates():
    """Holdout-гейты по инструментам: что торгуем и почему (PLAN P2.2)."""
    import liquidity_desk.core.trading_gates as trading_gates
    return trading_gates.status()


_setups_cache = {"mtime": None, "data": None}


@app.get("/api/setups")
def setups_api():
    """Сетапы reversal/breakout и их честный бэктест (additive, no lookahead)."""
    import json as _json
    path = HERE / "reports" / "setups_backtest_report.json"
    if not path.exists():
        return {"status": "no_report", "symbols": {}}
    mtime = path.stat().st_mtime
    if _setups_cache["mtime"] != mtime:
        try:
            _setups_cache["data"] = _json.loads(path.read_text(encoding="utf-8"))
            _setups_cache["mtime"] = mtime
        except (OSError, ValueError):
            return {"status": "error", "symbols": {}}
    report = _setups_cache["data"] or {}
    symbols = {}
    for sym, kinds in (report.get("symbols") or {}).items():
        symbols[sym] = {}
        for kind, block in (kinds or {}).items():
            if not isinstance(block, dict):
                continue
            summary = block.get("summary") or {}
            kill = block.get("kill") or {}
            symbols[sym][kind] = {
                "n_closed": summary.get("n_closed"),
                "winrate_net": summary.get("winrate_net"),
                "ci_low": summary.get("ci_low"),
                "ci_high": summary.get("ci_high"),
                "gross_exp": summary.get("gross_exp"),
                "net_exp": summary.get("net_exp"),
                "measured": summary.get("measured"),
                "killed": bool(kill.get("killed")),
                "kill_reasons": kill.get("reasons") or [],
                "kill_warnings": kill.get("warnings") or [],
                "bootstrap": block.get("bootstrap"),
                "p_value": block.get("p_value"),
                "split_70_30": block.get("split_70_30"),
                "walk_forward": block.get("walk_forward"),
                "buy_and_hold": block.get("buy_and_hold"),
                "zone_count": block.get("zone_count"),
            }
    return {
        "status": "ok",
        "generated": report.get("generated"),
        "costs": report.get("costs"),
        "symbols": symbols,
        "multiple_testing": report.get("multiple_testing"),
    }


@app.get("/api/sizing")
def sizing_api(symbol: str = "", entry: float | None = None,
               stop: float | None = None, equity: float = 1000.0,
               risk_pct: float | None = None):
    """Position sizing with quarter-Kelly limits, holdout gate and anti-martingale."""
    import liquidity_desk.core.sizing as sizing
    limits = sizing.load_limits()
    if not symbol or entry is None or stop is None:
        return {"limits": limits,
                "rule": "quarter Kelly (cap max_risk_pct), anti-martingale after losses, holdout gate"}
    return {**sizing.size_trade(symbol, entry, stop, equity,
                                limits["min_risk_pct"] if risk_pct is None else risk_pct),
            "limits": limits}


@app.get("/api/stocks")
def stocks():
    """Акции через Finnhub free: цена + консенсус аналитиков. Не источник
    свечей/сигналов (candle-endpoint'ы на этом тире — 403); отдельный рынок,
    в symbol_gates не входит."""
    import liquidity_desk.data.finnhub_stocks as finnhub_stocks
    return finnhub_stocks.snapshot()


@app.get("/api/news")
def news(hours: int = 24):
    """Новостной срез для вкладки «Парсер»: живые заголовки + здоровье каждого фида.
    Мёртвый фид — состояние в ответе, а не тихий ноль: «новостей нет» обязано
    отличаться от «парсер упал». Кэш FIXED_TTL в самом trade_signal, здесь только
    защита от параллельных запросов дашборда."""
    import liquidity_desk.trading.trade_signal as ts
    hours = max(1, min(int(hours), 168))
    return ts.fetch_news_detail(fresh_hours=hours)


CHART_INTERVALS = ("15m", "30m", "1h", "4h", "1d")
CHART_RANGES = ("5d", "1mo", "2mo", "3mo", "6mo", "1y")


@app.get("/api/chart")
def chart(symbol: str, interval: str = "1h", range_: str = "2mo"):
    if symbol not in YAHOO_SYMBOLS:
        raise HTTPException(404, f"no such symbol: {symbol}")
    # Произвольные строки из query дали бы бесконечный рост кэша.
    if interval not in CHART_INTERVALS:
        raise HTTPException(400, f"interval must be one of {CHART_INTERVALS}")
    if range_ not in CHART_RANGES:
        raise HTTPException(400, f"range_ must be one of {CHART_RANGES}")
    try:
        payload = _candles_get(symbol, interval, range_)
    except Exception as exc:
        if interval == "30m":
            # 30m is served directly by Yahoo only; Kraken/TwelveData have no
            # 30m base timeframe. Refuse loudly instead of substituting data.
            raise HTTPException(
                503, f"interval 30m requires Yahoo availability "
                     f"(no other provider serves a 30m base timeframe); "
                     f"refusing to substitute or fabricate: {exc}")
        raise HTTPException(502, f"data fetch failed ({interval}): {exc}")
    # Прозрачность ответа: полный provenance-envelope + integrity (P0-3, P1-1).
    return {"symbol": symbol, "interval": interval,
            "candles": payload.get("candles") or [],
            "provenance": {"provider": payload.get("provider"),
                           "source_symbol": payload.get("source_symbol"),
                           "instrument_fidelity": payload.get("instrument_fidelity"),
                           "fetched_at": payload.get("fetched_at"),
                           "normalized_symbol": payload.get("normalized_symbol"),
                           "asset_class": payload.get("asset_class"),
                           "timeframe": payload.get("timeframe"),
                           "interval_seconds": payload.get("interval_seconds"),
                           "last_bar_final": payload.get("last_bar_final"),
                           "bar_open_semantics": payload.get("bar_open_semantics"),
                           "validation_status": payload.get("validation_status")},
            "integrity": payload.get("integrity")}


@app.get("/api/analysis")
def analysis(symbol: str):
    import liquidity_desk.core.analysis_context as ac
    with _thesis_lock:
        ctx = ac.request_context()
    cached = _cache_get(_analysis_cache, (ctx.snapshot_sha256, symbol))
    if cached:
        return cached
    rows = ctx.analysis_for(symbol)
    if not rows:
        raise HTTPException(502, f"no analysis for {symbol} in shared context")
    a = rows[0]
    out = {
        "symbol": symbol,
        "enabled": a.get("params") is not None,
        "last_price": a.get("last_price"),
        "signal": a.get("signal"),
        "trends": {"h1": a.get("trend_h1"), "h4": a.get("trend_h4"),
                   "d1": a.get("trend_d1"), "w1": a.get("trend_w1")},
        "confluence": a.get("confluence"),
        "rsi_h1": a.get("rsi_h1"),
        "atr_h1": a.get("atr_h1"),
        "equilibrium": a.get("equilibrium"),
        "liquidity_pool_above": a.get("liquidity_pool_above"),
        "liquidity_pool_below": a.get("liquidity_pool_below"),
        "h4_resistance": a.get("h4_resistance"),
        "h4_support": a.get("h4_support"),
        "nearest_resistance": a.get("nearest_resistance"),
        "nearest_support": a.get("nearest_support"),
        "h1_ema200": a.get("h1_ema200"),
        "h4_ema50": a.get("h4_ema50"),
        "params": a.get("params"),
    }
    _cache_put(_analysis_cache, (ctx.snapshot_sha256, symbol), out)
    return out


_RU_KEY_STOP = (
    "сигнал:", "цена:", "вход-скор", "уверенность", "действие",
    "волатильность", "mean-reversion", "фибо", "трендовые линии",
    "уровни по", "сессия:", "индивидуальная", "факторы скора",
    "структура:", "журнал", "новости:", "дисциплина:", "kill zone",
    "kz:", "m5 снайпер", "asian range", "бэктест", "дисклеймер",
    "disclaimer", "цены закрытия", "тренды",
)


def _parse_advice(text: str) -> dict:
    """Parse advice .md (RU labels) into dashboard fields. Falls back to EN keys."""
    out: dict = {}
    last_price = signal = entry_score = entry = sl = tp = lot = None
    rsi_h1 = atr_h1 = None
    trends = {}
    reasons = []

    def _f(v):
        try:
            s = str(v).strip().rstrip(".,;)]}% ")
            return float(s.replace(",", "."))
        except Exception:
            return None

    for raw in text.split("\n"):
        line = raw.strip()
        if not line:
            continue
        body = re.sub(r"^[-*]\s*", "", line).replace("\u2022", "").strip()
        low = body.lower()

        # ВЕТО / СТОП-ТОРГОВЛЯ
        if "вето" in low or "стоп-торговля" in low:
            out["veto"] = html.escape(line.strip("*").strip())
            continue

        # ВХОД-СКОР: 80/100
        if "вход-скор" in low or "вход скор" in low:
            m = re.search(r"(\d+)\s*/\s*100", line)
            if m:
                entry_score = int(m.group(1))
            continue

        # - Цена: 1.353 | Тренды D1 bullish / ...
        if low.startswith("- цена:") or low.startswith("цена:"):
            after = line.split(":", 1)[1] if ":" in line else line
            last_price = _f(after.split("|")[0])
            continue

        # Тренды D1 x / H4 y / H1 z / W1 w
        if "тренды" in low:
            for tf in ("w1", "d1", "h4", "h1"):
                m = re.search(rf"\b{tf}\b\s*[:=]?\s*([a-z]+)", low)
                if m:
                    trends[tf] = m.group(1)
            continue

        # Сигнал: NEUTRAL / BUY / SELL
        if low.startswith("сигнал:"):
            val = line.split(":", 1)[1].strip().lower()
            signal = "buy" if "buy" in val else "sell" if "sell" in val else "neutral"
            continue

        # ДЕЙСТВИЕ: шорт от 1.158 (...), SL 1.164, TP 1.152
        if low.startswith("действие"):
            m = re.search(r"\b(?:от|у)\s+([\d.,]+)", low)
            if m:
                entry = _f(m.group(1))
            m = re.search(r"\bsl\s+([\d.,]+)", low)
            if m:
                sl = _f(m.group(1))
            m = re.search(r"\btp\s+([\d.,]+)", low)
            if m:
                tp = _f(m.group(1))
            continue

        # Mean-reversion: RSI H1 = 41.5 ...
        if "rsi" in low and "=" in low:
            m = re.search(r"rsi\s*h?1?\s*=\s*([\d.,]+)", low)
            if m:
                rsi_h1 = _f(m.group(1))
            continue

        # Волатильность H1 ATR: 0.001
        if "atr" in low:
            m = re.search(r"atr\s*[:=]\s*([\d.,]+)", low)
            if m:
                atr_h1 = _f(m.group(1))
            continue

        # --- EN fallbacks ---
        if "signal:" in low:
            val = line.split(":", 1)[1].strip().lower()
            signal = signal or ("buy" if "buy" in val else "sell" if "sell" in val else "neutral")
            continue
        if "entry_score:" in low and entry_score is None:
            m = re.search(r"(\d+)", line.split(":", 1)[1])
            if m:
                entry_score = int(m.group(1))
            continue
        if "last_price:" in low and last_price is None:
            last_price = _f(line.split(":", 1)[1])
            continue
        if "entry:" in low and "entry_score" not in low and entry is None:
            entry = _f(line.split(":", 1)[1])
            continue
        if "sl:" in low and sl is None:
            sl = _f(line.split(":", 1)[1])
            continue
        if "tp:" in low and tp is None:
            tp = _f(line.split(":", 1)[1])
            continue
        if "lot:" in low and lot is None:
            lot = _f(line.split(":", 1)[1])
            continue
        if "rsi_h1:" in low and rsi_h1 is None:
            rsi_h1 = _f(line.split(":", 1)[1])
            continue
        if "atr_h1:" in low and atr_h1 is None:
            atr_h1 = _f(line.split(":", 1)[1])
            continue
        en_trend = False
        for tf in ("d1", "h4", "h1"):
            if f"trend_{tf}:" in low and tf not in trends:
                trends[tf] = line.split(":", 1)[1].strip()
                en_trend = True
        if en_trend:
            continue

        # bullet reasons (skip structured/header lines)
        if (line.startswith("- ") or line.startswith("• ")) and len(line) > 3:
            reason = line.lstrip("- ").lstrip("• ").strip()
            if reason and not any(k in reason.lower() for k in _RU_KEY_STOP):
                reasons.append(reason)

    if last_price is not None:
        out["last_price"] = last_price
    if signal:
        out["signal"] = signal
    if entry_score is not None:
        out["entry_score"] = entry_score
    if entry is not None:
        out["entry"] = entry
    if sl is not None:
        out["sl"] = sl
    if tp is not None:
        out["tp"] = tp
    if lot is not None:
        out["lot"] = lot
    if rsi_h1 is not None:
        out["rsi_h1"] = rsi_h1
    if atr_h1 is not None:
        out["atr_h1"] = atr_h1
    if trends:
        out["trends"] = {tf: html.escape(v) for tf, v in trends.items()}
    if reasons:
        out["entry_reasons"] = [html.escape(r) for r in reasons[:8]]
    return out


def _latest_advice(sym: str) -> dict | None:
    """Свежий advice-файл по символу или None. Только чтение — без догадок."""
    adv_dir = HERE / "var" / "advices"
    if not adv_dir.is_dir():
        return None
    files = sorted(adv_dir.glob(f"advice_{sym}_*.md"), reverse=True)
    if not files:
        return None
    try:
        return {"text": files[0].read_text(encoding="utf-8"), "file": files[0].name,
                "mtime": int(files[0].stat().st_mtime)}
    except Exception:
        return None


def _latest_snapshot(sym: str) -> str | None:
    """Имя PNG-снапшота чарта, если он есть."""
    chart_dir = HERE / "var" / "snapshots"
    if not chart_dir.is_dir():
        return None
    charts = sorted(chart_dir.glob(f"chart_{sym}_*.png"), reverse=True)
    return charts[0].name if charts else None


@app.get("/api/advices")
def advices():
    """Последние advice по всем символам универсума.

    Раньше при отсутствии каталога advices/ возвращался пустой {} — и whole
    dashboard рисовал «нет символов». Теперь структура всегда полная, а
    отсутствие advice — отдельный честный флаг, а не причина для пустого экрана.
    Текст отдаём без экранирования: фронт рендерит сам (иначе двойной escape).
    """
    stats = _backtest_table()
    result = {}
    for sym in YAHOO_SYMBOLS:
        adv = _latest_advice(sym)
        row = {
            "engine_enabled": sym in SYMBOL_PARAMS,
            "watched": sym in _watched_symbols(),
            "backtest": stats.get(sym),
            "advice": None,
        }
        if adv:
            parsed = _parse_advice(adv["text"])
            parsed.setdefault("signal", "neutral")
            parsed["advice_text"] = adv["text"]
            parsed["advice_file"] = adv["file"]
            parsed["advice_at"] = adv["mtime"]
            snap = _latest_snapshot(sym)
            if snap:
                parsed["chart_name"] = snap
            row["advice"] = parsed
        result[sym] = row
    return result


@app.get("/api/overview")
def overview(refresh: bool = False):
    """Один дешёвый вызов на загрузку страницы.

    ВАЖНО: здесь нет ни одного обращения к провайдеру свечей. analyze_symbol
    тянет ~7 запросов на символ, а TwelveData лимитирован 8 запросами/мин и
    800/день — на шесть символов это сожрало бы дневной бюджет при каждой
    перезагрузке вкладки. Живой анализ и свечи — ленивые, по /api/analysis
    и /api/chart для выбранного символа.
    """
    now = time.time()
    if not refresh and _overview_cache["data"] and now - _overview_cache["ts"] < OVERVIEW_TTL:
        return _overview_cache["data"]

    adv = advices()
    val = _validation_table()
    sent = {}
    try:
        import liquidity_desk.data.fxssi as fxssi_mod
        snap = fxssi_mod.fetch_sentiment()
        if snap:
            for sym, fpair in fxssi_mod.FXSSI_SYMBOLS.items():
                p = (snap.get("pairs") or {}).get(fpair)
                if not p:
                    continue
                b = fxssi_mod.bias(sym)
                sent[sym] = {"pair": fpair, "buy_pct": p["buy"], "sell_pct": p["sell"],
                             "spread": p.get("spread"), "bias": b.get("bias", "neutral"),
                             "reason": b.get("reason", "")}
            sent["_meta"] = {"server_time_text": snap.get("server_time_text"),
                             "formed": snap.get("formed"), "fetched": snap.get("fetched")}
    except Exception as exc:
        sent["_error"] = str(exc)

    state = _read_json("sentinel_state.json") or {}
    data = {
        "generated": int(now),
        "symbols": list(YAHOO_SYMBOLS),
        "params": {s: SYMBOL_PARAMS.get(s) for s in YAHOO_SYMBOLS},
        "advice": adv,
        "validation": val,
        "sentiment": sent,
        "sentinel": {k: v for k, v in state.items() if isinstance(v, dict)},
        "limits": {"provider_rate": "TwelveData 8 запр/мин, 800/день",
                   "live_analysis": "лениво, по клику на символ"},
    }
    _overview_cache["ts"] = now
    _overview_cache["data"] = data
    return data


# ── рабочий контур: срез -> вердикт -> журнал сигналов ──────────────────────
# Разные эндпоинты, а не один: холодный thesis ~40 с, вердикт ИИ может идти
# минуты (каскад по free-моделям). Страница обязана показать числа сразу, а
# вывод ИИ догружается вторым запросом.
_thesis_lock = threading.Lock()
_verdict_lock = threading.Lock()


@app.get("/api/thesis")
def thesis_api(refresh: bool = False):
    """Куда смотреть по каждому инструменту: направление, уровни, kill-zone,
    сентимент, новости и качество данных. Все шесть символов, включая BTCUSD.

    Один AnalysisContext на обращение: collect() вызывается最多 один раз и его
    результат переиспользуется /api/verdict и /api/overview в том же цикле.
    """
    import liquidity_desk.core.analysis_context as ac
    with _thesis_lock:
        return ac.request_context(force=refresh).thesis


@app.get("/api/verdict")
def verdict_api(refresh: bool = False):
    """Вердикт ИИ на всём срезе сразу. Только поверх thesis — сам он ничего
    не считает и не может переопределить уровни или SL/TP.

    Тезис берётся из того же AnalysisContext, что и /api/thesis: второй collect
    за один цикл страницы больше не запускается.
    """
    import liquidity_desk.core.analysis_context as ac
    import liquidity_desk.llm.verdict as verdict_mod
    # Порядок локов (_verdict → thesis) сохраняем: обратного в файле нет.
    # LLM-вызов идёт без блокировки на расчёт — он может ждать минуты.
    with _verdict_lock:
        with _thesis_lock:
            ctx = ac.request_context(force=refresh)
        return verdict_mod.get_verdict(ctx.thesis, force=refresh)


@app.get("/api/ledger")
def ledger_api():
    """Журнал сигналов и измеренные тиражи. Это единственное место, где
    «80% прибыльных» может стать фактом, а не обещанием."""
    import liquidity_desk.core.signals_log as slog
    rows = slog.load()
    st = slog.stats()
    return {
        "stats": st,
        "recent": sorted(rows, key=lambda r: r.get("ts", ""), reverse=True)[:40],
        "tiers": slog.TIERS,
    }


@app.post("/api/ledger/record")
def ledger_record(refresh: bool = False):
    """Зафиксировать текущие сигналы в журнал. Вызывается кнопкой, а не
    автоматически при каждом просмотре: просмотр страницы не должен менять
    данные, на которых потом считается статистика."""
    import liquidity_desk.core.analysis_context as ac
    import liquidity_desk.core.signals_log as slog
    with _thesis_lock:
        ctx = ac.request_context(force=refresh)
    added, kept, added_ids = slog.record(ctx.thesis)
    graded = slog.grade()
    # added_ids наружу: кнопка на карточке GBPJPY записывает весь срез, и
    # сообщение «GBPJPY: добавлено 1» без перечня фактически врало
    return {"added": added, "already": kept, "added_ids": added_ids, "grade": graded}


@app.post("/api/ledger/grade")
def ledger_grade():
    import liquidity_desk.core.signals_log as slog
    return slog.grade()


@app.get("/api/pyramid")
def pyramid_api(symbol: str, refresh: bool = False):
    """Демо «пирамида»: план аддонов на текущем срезе.

    Только чтение: в журнал не пишет, ордер не ставит, ожидания не гарантирует.
    Страница нужна, чтобы увидеть разницу между двумя техниками, которые на
    слух звучат одинаково — «увеличить объём»: по прибыли (блоки с собственным
    стопом, пиковый риск = исходный) и по убытку (усреднение, общего стопа нет,
    и именно поэтому журнал такую сделку не может разобрать).
    """
    import liquidity_desk.data.thesis as thesis_mod
    import liquidity_desk.core.signals_log as slog
    from liquidity_desk.trading.advice import addon_plan, ADDON_MAX, ADDON_TAIL_MULT, ADDON_TRIGGER_R

    with _thesis_lock:
        all_th = thesis_mod.collect(force=refresh)
    th = (all_th.get("symbols") or {}).get(symbol)
    if not th or not th.get("ok"):
        raise HTTPException(404, f"{symbol}: нет данных в текущем срезе")

    cls = slog.classify(symbol, th)
    lv = th.get("levels") or {}
    ev = th.get("event") or {}
    mins = (ev.get("event") or {}).get("mins_until")
    past_mins = (ev.get("past") or {}).get("mins_since")
    calendar_unknown = ev.get("calendar_status") != "ok" or bool(ev.get("calendar_stale"))
    locked = (bool((th.get("timing") or {}).get("veto")) or calendar_unknown
              or (isinstance(mins, (int, float)) and 0 < mins <= slog.EVENT_BEFORE_MIN)
              or (isinstance(past_mins, (int, float)) and 0 <= past_mins <= slog.EVENT_AFTER_MIN))
    side = cls.get("side")
    plan = addon_plan(lv.get("entry"), lv.get("sl"), lv.get("tp"), side,
                      risk_pct=1.0, event_lock=locked)

    # Иллюстрация усреднения: второй равный блок добавлен на -0.5R, пока старый
    # стоп ещё не задет. Общий стоп остаётся исходным, но риск возрастает с 1R
    # до 1.5R. Это измеримо при учёте обеих ног; текущая схема журнала хранит
    # только один entry и потому пока не умеет честно разобрать multi-leg.
    entry, sl = lv.get("entry"), lv.get("sl")
    avg = None
    if isinstance(entry, (int, float)) and isinstance(sl, (int, float)) and abs(entry - sl) > 0:
        r = abs(entry - sl)
        sign = 1 if side == "long" else -1
        avg = {
            "against_price": round(entry - sign * 0.5 * r, 6),
            "risk_if_old_stop": round(1.5 * r, 6),
            "risk_pct_total": 1.5,  # два одинаковых лота, второй добавлен на -0.5R
            "breakeven_price": round(entry - sign * 0.25 * r, 6),
            "note": ("общий исходный стоп есть; два входа дают 1.5R риска вместо "
                     "1R. Усреднение само по себе измеримо, но текущий журнал "
                     "хранит одну ногу — нужен multi-leg учёт"),
        }

    # Когда живой срез не даёт геометрии (движок neutral по всем инструментам —
    # обычное состояние), страница показывала бы пустой блок и человек не видел
    # бы, что вообще имеется в виду. Ниже — пример на круглых числах, помеченный
    # как пример: механика та же, цифры не рыночные, и называть их сигналом
    # нельзя. Порядок веток важен: пример подставляется только вместо плана,
    # настоящий срез при этом остаётся показан как «геометрии нет».
    example = False
    if not plan:
        plan = addon_plan(entry=1.10, sl=1.095, tp=1.115, side="long", risk_pct=1.0)
        plan["example"] = True
        example = True
        side = side or "long"
        entry, sl, tp_x = 1.10, 1.095, 1.115
        avg = {
            "against_price": 1.0975,
            "risk_if_old_stop": 0.0075,
            "risk_pct_total": 1.5,
            "breakeven_price": 1.09875,
            "note": ("общий исходный стоп есть; два входа дают 1.5R риска вместо "
                     "1R. Усреднение само по себе измеримо, но текущий журнал "
                     "хранит одну ногу — нужен multi-leg учёт"),
        }
    else:
        tp_x = lv.get("tp")

    return {
        "symbol": symbol,
        "tier": cls.get("tier"),
        "side": side,
        "engine_signal": lv.get("engine_signal"),
        "no_geometry_reason": (None if plan and not example else
                               f"движок: {lv.get('engine_signal')}, тираж {cls.get('tier')}"),
        "entry": entry, "sl": sl, "tp": tp_x,
        "price": lv.get("price"),
        "rr": None if not (tp_x and entry and sl) else
              round(abs(tp_x - entry) / max(abs(entry - sl), 1e-9), 2),
        "plan": plan,
        "averaging": avg,
        "example": example,
        "event": {
            "title": (ev.get("event") or {}).get("title"),
            "mins_until": mins,
            "past_title": (ev.get("past") or {}).get("title"),
            "mins_since": past_mins,
            "locked": locked,
            "calendar_unknown": calendar_unknown,
        },
        "rules": {
            "addon_max": ADDON_MAX,
            "addon_trigger_r": ADDON_TRIGGER_R,
            "tail_mult": ADDON_TAIL_MULT,
            "preregistered": "правила зафиксированы 24.11.2026, до первой закрытой выборки",
        },
    }


@app.get("/api/crypto/context")
def crypto_context():
    """Контекст ликвидных криптопар: цена, объём, funding, OI, базис. Без сигналов."""
    import liquidity_desk.data.crypto_context as crypto_context
    return crypto_context.fetch_all()


@app.get("/api/healthz")
def healthz():
    """Fast liveness probe: no journal parse, no provider calls."""
    import liquidity_desk.core.verdict_log as verdict_log
    path = Path(verdict_log.LOG_FILE)
    return {
        "ok": True,
        "ts": datetime.now(timezone.utc).isoformat(),
        "uptime_s": round(time.time() - STARTED_AT, 1),
        "journal_exists": path.exists(),
        "journal_bytes": path.stat().st_size if path.exists() else 0,
    }


def _thesis_cache_fidelity(raw):
    """(proxy_count, no_source_count) из fidelity кэша тезиса; None если нет."""
    try:
        fidelity = ((raw or {}).get("data") or {}).get("fidelity")
    except AttributeError:
        return None, None
    if not isinstance(fidelity, dict) or not fidelity:
        return None, None
    return (sum(1 for v in fidelity.values() if v == "proxy"),
            sum(1 for v in fidelity.values() if v == "none"))


def _feed_status(raw_cache, cal, yahoo_alive, now, cache_ttl_s=900):
    """Наблюдаемость фидов для /api/health: только факты, без новых порогов входа.

    `alerts` — человекочитаемые причины тревоги; их нет, пока все фиды живы.
    Битый фид не выдумывается: статус берётся из кэша тезиса и
    результат последнего пробника Yahoo.
    """
    data = (raw_cache or {}).get("data") if isinstance(raw_cache, dict) else None
    data = data if isinstance(data, dict) else {}
    ts = 0.0
    try:
        ts = float(raw_cache.get("ts") or 0) if isinstance(raw_cache, dict) else 0.0
    except (TypeError, ValueError):
        ts = 0.0
    age_s = round(max(0.0, now - ts), 1) if ts > 0 else None
    stale = age_s is None or age_s > cache_ttl_s

    news = {}
    raw_news = data.get("news_feeds")
    if isinstance(raw_news, dict):
        for name, value in sorted(raw_news.items()):
            if not isinstance(value, dict):
                continue
            news[name] = {
                "status": value.get("status"),
                "n_items": value.get("n_items"),
                "cached": bool(value.get("cached")),
            }

    feeds = {
        "yahoo": {"alive": bool(yahoo_alive)},
        "calendar": {"status": (cal or {}).get("status"),
                     "age_s": (cal or {}).get("age_s"),
                     "stale": bool((cal or {}).get("stale"))},
        "thesis": {"age_s": age_s, "stale": stale,
                   "source": data.get("source"),
                   "symbols_ok": sum(1 for v in (data.get("symbols") or {}).values()
                                     if isinstance(v, dict) and v.get("ok"))},
        "news": news,
    }

    alerts = []
    if not yahoo_alive:
        alerts.append("yahoo: пробник не отвечает")
    cal_status = (cal or {}).get("status")
    if cal_status == "error" or (cal or {}).get("stale"):
        if cal_status and cal_status != "ok":
            alerts.append(f"calendar: {cal_status}")
        else:
            age = (cal or {}).get("age_s")
            alerts.append(f"calendar: stale ({age:g} s)" if isinstance(age, (int, float))
                          else "calendar: stale")
    if stale:
        alerts.append(f"thesis cache: {age_s if age_s is not None else 'нет'} s")
    dead = [name for name, v in news.items()
            if v["status"] == "dead" and not v["cached"]]
    if dead:
        alerts.append("news dead: " + ", ".join(dead))
    return {**feeds, "alerts": alerts, "ok": not alerts}


NO_SIGNAL_ALERT_H = float(os.environ.get("LD_NO_SIGNAL_ALERT_H", "48"))


def _signal_status(rows, now, max_age_h=None):
    """Свежесть журнала сигналов для /api/health (только наблюдение).

    Тишина в signals_log не должна выглядеть как «всё ок»: пустой журнал или
    последняя запись старше max_age_h (по умолчанию NO_SIGNAL_ALERT_H) дают
    предупреждение. Это не фильтр входа и не меняет решения движка.
    """
    limit = NO_SIGNAL_ALERT_H if max_age_h is None else max_age_h
    last_at, last_dt = None, None
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        raw = row.get("ts")
        if not isinstance(raw, str) or not raw:
            continue
        try:
            at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if last_dt is None or at > last_dt:
            last_at, last_dt = raw, at
    if last_dt is None:
        return {"last_signal_at": None, "age_h": None, "stale": True,
                "alerts": ["signals_log: записей пока нет"]}
    age_h = round(max(0.0, now - last_dt.timestamp()) / 3600.0, 1)
    stale = age_h > limit
    alerts = [f"signals_log: сигналов нет {age_h:g} ч"] if stale else []
    return {"last_signal_at": last_at, "age_h": age_h, "stale": stale,
            "alerts": alerts}


def _attach_signal_status(feeds, rows, now):
    """Влить статус signals_log в feeds для /api/health, не пряча причину."""
    sig = _signal_status(rows, now)
    feeds["signals"] = {
        k: v for k, v in sig.items() if k != "alerts"}
    if sig["alerts"]:
        feeds.setdefault("alerts", []).extend(sig["alerts"])
        feeds["ok"] = False
    return feeds


def _service_status(now=None):
    """Heartbeat фоновых демонов (sentinel, alerts, bot) для /api/health.

    Мёртвый процесс не должен выглядеть как «всё ок»: отсутствующий или
    протухший heartbeat даёт тревогу в feeds.alerts, не влияя на вход.
    """
    import liquidity_desk.core.heartbeat as heartbeat
    now = time.time() if now is None else float(now)
    services, alerts = {}, []
    for name in ("sentinel", "alerts", "bot"):
        st = heartbeat.status(name, now=now)
        services[name] = st
        if not st.get("alive"):
            if st.get("age_s") is None:
                reason = st.get("error") or "heartbeat не найден (демон не запущен?)"
                alerts.append(f"{name}: {reason}")
            else:
                alerts.append(f"{name}: heartbeat устарел {st['age_s']:g} с "
                              f"(порог {st.get('max_age_s')} с)")
    return {"ok": not alerts, "services": services, "alerts": alerts}


def _attach_service_status(feeds, now=None, status_data=None):
    """Влить heartbeat сервисов в feeds для /api/health."""
    svc = status_data if status_data is not None else _service_status(now)
    feeds["services"] = svc["services"]
    if svc["alerts"]:
        feeds.setdefault("alerts", []).extend(svc["alerts"])
        feeds["ok"] = False
    return feeds


def _overdue_pending_counts(recs, now):
    """Просроченные (now >= target_at) pending-исходы assistant_forecast."""
    from datetime import timedelta
    now_dt = datetime.fromtimestamp(float(now), timezone.utc)
    out = {"symbol": 0, "zone": 0, "scenario": 0}
    for rec in recs:
        if rec.get("record_type") != "assistant_forecast" or rec.get("timestamp_order_valid") is not True:
            continue
        try:
            forecast_at = rec.get("forecast_at") or rec.get("response_at") or rec["snapshot_at"]
            snap = datetime.fromisoformat(str(forecast_at).replace("Z", "+00:00"))
            if snap.tzinfo is None:
                snap = snap.replace(tzinfo=timezone.utc)
            hours = int(rec.get("forecast_horizon_hours") or 36)
            target_at = snap.astimezone(timezone.utc) + timedelta(hours=hours)
        except (KeyError, TypeError, ValueError):
            continue
        if now_dt < target_at:
            continue
        for item in (rec.get("symbols") or {}).values():
            if (item.get("hourly_outcome") or {}).get("status") == "pending":
                out["symbol"] += 1
            for zone in item.get("reversal_zones") or []:
                if (zone.get("outcome") or {}).get("status") in ("pending", "pending_post_touch"):
                    out["zone"] += 1
            scenario = item.get("scenario_outcome") or {}
            if not scenario or scenario.get("status") == "pending":
                out["scenario"] += 1
    return out


def _last_alert_event():
    """Последняя строка alerts_log.jsonl — без чтения всего файла в память."""
    path = HERE / "var" / "alerts_log.jsonl"
    if not path.is_file():
        return None
    try:
        with path.open("rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            if not size:
                return None
            fh.seek(max(0, size - 8192))
            tail = fh.read().decode("utf-8", "replace").splitlines()
        for line in reversed(tail):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            return {"kind": row.get("kind"), "sym": row.get("sym"),
                    "sent": row.get("sent"), "ts": row.get("ts")}
    except OSError:
        return None
    return None


@app.get("/api/health")
def health():
    """Диагностика: провайдер, кэши, календарь, журнал, последний грейдинг."""
    import liquidity_desk.core.verdict_log as verdict_log
    import liquidity_desk.data.thesis as thesis_mod
    import liquidity_desk.data.econ_calendar as econ_calendar
    now = time.time()
    # Возраст кэша тезиса читаем из файла даже протухшим: иначе «кэш есть, но
    # просрочен» выглядел бы как None и скрывал причину деградации.
    thesis_cache_age_s = None
    substituted_count = None
    no_source_count = None
    raw_cache = None
    try:
        raw_cache = json.loads(Path(thesis_mod.CACHE_FILE).read_text(encoding="utf-8"))
        raw = raw_cache
        ts = float(raw.get("ts") or 0)
        if ts > 0:
            thesis_cache_age_s = round(max(0.0, now - ts), 1)
        substituted_count, no_source_count = _thesis_cache_fidelity(raw)
    except (OSError, ValueError, TypeError):
        thesis_cache_age_s = None
        substituted_count = None
        no_source_count = None
    log = verdict_log._load()
    recs = log.get("records") or []
    last = max((r.get("created_at", "") for r in recs), default="")
    symbols = [x for r in recs if r.get("record_type") == "assistant_forecast"
               for x in (r.get("symbols") or {}).values()]
    graded = sum(1 for x in symbols
                 if (x.get("hourly_outcome") or {}).get("status") == "graded")
    pending = sum(1 for x in symbols
                  if (x.get("hourly_outcome") or {}).get("status") == "pending")
    graded_zones = sum(1 for x in symbols for z in (x.get("reversal_zones") or [])
                       if (z.get("outcome") or {}).get("status") in
                       ("touched_reacted", "touched_failed", "touched_inconclusive",
                        "touched_no_followup", "not_touched", "not_measurable"))
    pending_zones = sum(1 for x in symbols for z in (x.get("reversal_zones") or [])
                        if (z.get("outcome") or {}).get("status") in
                        ("pending", "pending_post_touch"))
    graded_scenario = sum(1 for x in symbols
                          if (x.get("scenario_outcome") or {}).get("status") == "graded")
    pending_scenario = sum(
        1 for x in symbols
        if not x.get("scenario_outcome")
        or (x.get("scenario_outcome") or {}).get("status") == "pending")
    overdue = _overdue_pending_counts(recs, now)
    journal = Path(verdict_log.LOG_FILE)
    cal = econ_calendar.cache_status()
    yahoo = thesis_mod.yahoo_alive()
    try:
        import liquidity_desk.core.signals_log as slog
        sig_rows = slog.load()
    except Exception:
        sig_rows = []
    svc = _service_status(now)
    feeds = _attach_signal_status(
        _feed_status(raw_cache, cal, yahoo, now, thesis_mod.CACHE_TTL), sig_rows, now)
    feeds = _attach_service_status(feeds, status_data=svc)
    provider_label = thesis_mod.pick_source()[1]
    return {
        "ok": True,
        "provider": thesis_mod.pick_source_code(),
        "provider_label": provider_label,
        "yahoo_alive": yahoo,
        "feeds": feeds,
        "services": svc["services"],
        "last_alert_event": _last_alert_event(),
        "thesis_cache_age_s": thesis_cache_age_s,
        "substituted_count": substituted_count,
        "no_source_count": no_source_count,
        "calendar_status": cal["status"],
        "calendar_cache_age_s": cal["age_s"],
        "calendar_stale": cal["stale"],
        "assistant_records": sum(1 for r in recs if r.get("record_type") == "assistant_forecast"),
        "total_records": len(recs),
        "graded_symbol_outcomes": graded,
        "pending_symbol_outcomes": pending,
        "graded_zone_outcomes": graded_zones,
        "pending_zone_outcomes": pending_zones,
        "graded_scenario_outcomes": graded_scenario,
        "pending_scenario_outcomes": pending_scenario,
        "overdue_pending_symbol_outcomes": overdue["symbol"],
        "overdue_pending_zone_outcomes": overdue["zone"],
        "overdue_pending_scenario_outcomes": overdue["scenario"],
        "last_record_at": last,
        "journal_bytes": journal.stat().st_size if journal.exists() else 0,
        "context_ttl_s": 300,
        "auto_grade_interval_s": GRADE_INTERVAL_S,
        "last_auto_grade_at": _last_auto_grade["at"] or None,
        "last_grade_at": (datetime.fromtimestamp(_last_auto_grade["at"], timezone.utc).isoformat()
                          if _last_auto_grade["at"] else None),
        "last_auto_grade_count": _last_auto_grade["graded"],
        "last_grade_error": _last_auto_grade.get("error"),
        "paper_tick_interval_s": PAPER_TICK_INTERVAL_S,
        "paper_tick_min_interval_s": PAPER_TICK_MIN_INTERVAL_S,
        "started_at": STARTED_AT,
        "uptime_s": round(time.time() - STARTED_AT, 1),
        "last_paper_tick_at": _last_paper_tick["at"] or None,
        "last_paper_tick_count": _last_paper_tick.get("ticked", 0),
        "last_paper_tick_error": _last_paper_tick.get("error"),
        "last_paper_tick_sample_error": _last_paper_tick.get("sample_error"),
        "paper_samples_path": str(PAPER_SAMPLES_PATH),
        "paper_samples_count": paper_samples.count_samples(path=PAPER_SAMPLES_PATH),
    }


@app.get("/api/report/html")
def report_html():
    """Экспорт текущего снимка: прогнозы, цены, зоны, исходы — один HTML."""
    import liquidity_desk.core.verdict_log as verdict_log
    import html as html_mod
    rec = verdict_log.latest_assistant_forecast() or {}
    rows = []
    for sym, x in sorted((rec.get("symbols") or {}).items()):
        p = x.get("scenario_probabilities") or {}
        g = x.get("hourly_outcome") or {}
        s = x.get("scenario_outcome") or {}
        zones = " · ".join(
            f"{z.get('basis')}={z.get('level')} ({(z.get('outcome') or {}).get('status', 'pending')})"
            for z in x.get("reversal_zones") or [])
        rows.append(f"<tr><td>{html_mod.escape(sym)}</td><td>{html_mod.escape(str(x.get('price')))}</td>"
                    f"<td>{html_mod.escape(str(x.get('bias')))}</td>"
                    f"<td>{html_mod.escape(str(p.get('up_pct')))}/{html_mod.escape(str(p.get('down_pct')))}"
                    f"/{html_mod.escape(str(p.get('sideways_pct')))}</td>"
                    f"<td>{html_mod.escape(str(g.get('status')))} "
                    f"{html_mod.escape(str(g.get('return_pct','')))}</td>"
                    f"<td>{html_mod.escape(str(s.get('realized_class') or s.get('status') or '-'))}</td>"
                    f"<td>{html_mod.escape(zones)}</td></tr>")
    return HTMLResponse("<!DOCTYPE html><html><head><meta charset='utf-8'><title>Liquidity Desk report</title></head>"
                        "<body><h1>Liquidity Desk — snapshots report</h1><p>НЕ инвестиционная рекомендация. "
                        "Детерминированная аннотация снимка, не калиброванный прогноз.</p>"
                        f"<p>ID: {html_mod.escape(str(rec.get('id') or '-'))} · снимок: {html_mod.escape(str(rec.get('snapshot_at') or '-'))}</p>"
                        "<table border='1' cellpadding='4'><tr><th>символ</th><th>цена</th><th>bias</th>"
                        "<th>u/d/s</th><th>исход</th><th>сценарий</th><th>зоны</th></tr>"
                        + "".join(rows) + "</table></body></html>")


@app.get("/api/market/quotes")
def market_quotes():
    """Живые цены из последнего ЗАКРЫТОГО H1-бара провайдера.

    Не использует архивный снимок: в Оксиде цена должна быть текущей, а не
    замороженной на момент записи предикта. Источник тот же, что и /api/chart.
    """
    out = {}
    for sym in YAHOO_SYMBOLS:
        cached = _candles_peek(sym, "1h", "2mo")
        if not cached:
            # Страница не ждёт провайдера: цена появится следующим тиком.
            _candle_refresh_async(sym, "1h", "2mo")
            out[sym] = {"status": "loading"}
            continue
        candles = cached.get("candles") or []
        if candles:
            last = candles[-1]
            out[sym] = {"price": last["close"], "bar_time": last["time"],
                        "source": "provider H1 bar (live)",
                        "fetched_at": cached.get("fetched_at")}
        else:
            out[sym] = {"status": "empty"}
    return {"quotes": out, "note": "последний закрытый H1-бар; провайдер не подтверждает финальность"}


@app.get("/api/verdict-log")
def verdict_log_api(limit: int = 100):
    import liquidity_desk.core.verdict_log as verdict_log
    return verdict_log.list_records(limit)


@app.get("/api/assistant-forecast/latest")
def assistant_forecast_latest():
    """Latest assistant forecast with server-side spec + conditional plan."""
    import liquidity_desk.core.verdict_log as verdict_log
    from liquidity_desk.trading.conditional_plan import attach_plans
    record = verdict_log.latest_assistant_forecast()
    if not record:
        return {"symbols": {}, "status": "no_forecast"}
    return attach_plans(record)


@app.get("/api/ui-journal")
def ui_journal_get():
    """Server sync for the DECISION page trade journal (C2 localStorage stays)."""
    import liquidity_desk.core.ui_journal as ui_journal
    return ui_journal.payload()


@app.put("/api/ui-journal")
def ui_journal_put(body: object = Body(...)):
    """Replace (default) or merge the UI journal; returns normalized list + stats."""
    import liquidity_desk.core.ui_journal as ui_journal
    if isinstance(body, dict):
        entries = body.get("entries")
        mode = str(body.get("mode") or "replace")
    else:
        entries, mode = body, "replace"
    try:
        ui_journal.save_entries(entries, mode=mode)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ui_journal.payload()


@app.post("/api/ui-journal/import")
def ui_journal_import(body: object = Body(...)):
    """Import JSON entries (merge by id by default)."""
    import liquidity_desk.core.ui_journal as ui_journal
    if isinstance(body, dict):
        entries = body.get("entries")
        mode = str(body.get("mode") or "merge")
    else:
        entries, mode = body, "merge"
    try:
        ui_journal.save_entries(entries, mode=mode)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ui_journal.payload()


@app.get("/api/projection")
def projection_api():
    """Forward scenario map: куда может уйти цена и условные точки входа.

    Additive endpoint: old contracts unchanged. Projection is not an executed
    signal; it is a forward-looking layer built from the latest forecast zones.
    """
    import liquidity_desk.trading.projection as projection
    import liquidity_desk.core.verdict_log as verdict_log
    record = verdict_log.latest_assistant_forecast()
    return projection.build_projection(record)


_projection_cache = {"mtime_ns": None, "data": None}


def _latest_projection_cached():
    """Проекция последнего прогноза с кэшем по mtime журнала вердиктов."""
    import liquidity_desk.trading.projection as projection
    import liquidity_desk.core.verdict_log as verdict_log
    path = Path(verdict_log.LOG_FILE)
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        mtime = None
    if _projection_cache["mtime_ns"] != mtime or _projection_cache["data"] is None:
        data = projection.build_projection(verdict_log.latest_assistant_forecast())
        _projection_cache.update({"mtime_ns": mtime, "data": data})
    return _projection_cache["data"]


def _indicator_snapshot() -> dict | None:
    """Тезис для индикатора без лишнего похода к провайдеру: свежий кэш,
    иначе обычный AnalysisContext (как /api/thesis)."""
    import liquidity_desk.data.thesis as thesis
    cached = thesis.read_cache()
    if cached:
        return cached
    try:
        import liquidity_desk.core.analysis_context as ac
        with _thesis_lock:
            return ac.request_context().thesis
    except Exception:
        return None


@app.get("/api/indicator")
def indicator_api(symbol: str | None = None):
    """Композитный индикатор входа: скор сходимости + условный план + честная
    историческая статистика. Эвристика, не вероятность и не ордер."""
    import liquidity_desk.trading.indicator as indicator
    thesis_data = _indicator_snapshot()
    proj = _latest_projection_cached()
    report = indicator.load_report()
    payload = indicator.build(thesis_data, proj, report)
    if symbol:
        sym = str(symbol).upper()
        row = (payload.get("symbols") or {}).get(sym)
        if row is None:
            raise HTTPException(404, f"no such symbol in indicator: {sym}")
        return {
            **row,
            "kind": "indicator",
            "status": payload.get("status"),
            "generated": payload.get("generated"),
            "snapshot_at": payload.get("snapshot_at"),
            "forecast_id": payload.get("forecast_id"),
            "disclaimer": payload["disclaimer"],
            "weights": payload["weights"],
        }
    return payload


@app.get("/api/calibration")
def calibration_api(include_replay: bool = True):
    """Калибровка по закрытым H1-барам: Brier, conviction-корзины, reliability, события."""
    import liquidity_desk.trading.calibration as calibration
    return calibration.report(include_replay=include_replay)


@app.get("/api/replay-report")
def replay_report_api():
    """Replay-сводка: H1/M15-зоны, исходы, Brier. Файл создаётся replay.py --report."""
    import json as _json
    path = HERE / "var" / "replay_report.json"
    if not path.exists():
        return {"status": "no_report"}
    try:
        return _json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "no_report"}


@app.get("/api/replay-pnl")
def replay_pnl_api():
    """PnL-проверка зон на истории: touch/break, sl/tp, train/test."""
    import json as _json
    path = HERE / "var" / "replay_pnl_report.json"
    if not path.exists():
        return {"status": "no_report"}
    try:
        return _json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "no_report"}


@app.get("/api/alerts")
def alerts_api(limit: int = 20):
    """Что двухстадийный алертер отправил (или отправил бы) в Telegram.

    Пока live_send выключен, события всё равно пишутся в alerts_log.jsonl:
    так логику можно смотреть с телефона и решать, стоит ли включать отправку.
    """
    import liquidity_desk.trading.alerts as al
    rows = _read_alerts_log(al.LOG_PATH)
    events = rows[-max(limit, 0):] if limit else []
    counts: dict[str, dict] = {}
    for row in rows:
        kind = str(row.get("kind") or "unknown")
        bucket = counts.setdefault(kind, {"total": 0, "sent": 0, "not_sent": 0})
        bucket["total"] += 1
        if row.get("sent") is True:
            bucket["sent"] += 1
        else:
            bucket["not_sent"] += 1
    cfg = al.load_config()
    return {
        "events": list(reversed(events)),
        "config": {"live_send": cfg.get("live_send"), "pre_lead_min": cfg.get("pre_lead_min"),
                   "max_pre_per_bar": cfg.get("max_pre_per_bar"), "cooldown_min": cfg.get("cooldown_min"),
                   "symbols": cfg.get("symbols"), "enabled": cfg.get("enabled"),
                   "equity": cfg.get("equity"), "risk_pct": cfg.get("risk_pct"),
                   "min_prob_pct": cfg.get("min_prob_pct")},
        "state": al.load_state(),
        "total": len(rows),
        "counts": counts,
    }


AGENT_SEATS = (
    "CHIEF", "SCOUT", "SIGNAL", "SNIPER", "RISK",
    "EXIT", "WHALE", "RUG", "VERIFY", "JOURNAL",
)


@app.get("/api/agents")
def agents_api():
    """Additive B5: read-only 10-seat roster with activity from agent events.

    A seat is never reported as online or profitable: only the number of
    recorded events and the latest event are returned. Seats without events
    stay ``state="no_events"`` and ``last_event=None``.
    """
    import liquidity_desk.trading.chain as chain
    events = chain.load_events(limit=1000)
    by_seat: dict[str, list[dict]] = {seat: [] for seat in AGENT_SEATS}
    for ev in events:
        seat = str(ev.get("seat") or "").upper()
        if seat in by_seat:
            by_seat[seat].append(ev)
    seats = []
    for seat in AGENT_SEATS:
        rows = by_seat[seat]
        last = rows[0] if rows else None
        seats.append({
            "seat": seat,
            "events_count": len(rows),
            "state": "events_recorded" if rows else "no_events",
            "last_event": None if last is None else {
                "ts": last.get("ts"),
                "kind": last.get("kind"),
                "text": last.get("text"),
            },
        })
    return {
        "ok": True,
        "mode": "research/demo",
        "read_only": True,
        "orders_sent": False,
        "count": len(seats),
        "events_total": len(events),
        "seats_with_events": sum(1 for s in seats if s["events_count"]),
        "seats": seats,
        "source": "agent_events.jsonl",
        "note": "Seat activity is derived only from recorded agent events; no orders are placed.",
    }


@app.get("/api/desk/events")
def desk_events(limit: int = 100, kind: str | None = None):
    """Additive B6в: recent agent events (chain_candidate / expired / blocked)."""
    import liquidity_desk.trading.chain as chain
    events = chain.load_events(limit=limit, kind=kind)
    return {"events": events, "count": len(events), "source": "agent_events.jsonl"}


_replay_records_cache: dict = {"key": None, "records": []}
_replay_records_lock = threading.Lock()


def _replay_journal_records() -> list[dict]:
    """Walk-forward replay records, cached by file mtime/size (26 MB file)."""
    # Runtime journals live in var/; legacy root location kept as fallback.
    dirs = (HERE / "var", HERE)
    paths = sorted(
        (p for d in dirs for p in d.glob("replay_journal*.json")),
        key=lambda p: p.stat().st_mtime if p.exists() else 0,
        reverse=True,
    )
    if not paths:
        return []
    path = paths[0]
    try:
        st = path.stat()
    except OSError:
        return []
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _replay_records_lock:
        if _replay_records_cache.get("key") == key:
            return _replay_records_cache["records"]
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        records = data.get("records") if isinstance(data, dict) else data
        records = records if isinstance(records, list) else []
        _replay_records_cache.update(key=key, records=records)
        return records


@app.get("/api/d1-signals")
def d1_signals_api():
    """Latest D1 breakout markers (research candidate; not an executed order)."""
    path = HERE / "var" / "d1_signals.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        raw = {"signals": []}
    signals = raw.get("signals") if isinstance(raw, dict) else raw
    signals = signals if isinstance(signals, list) else []
    signals = sorted(signals, key=lambda m: (m.get("time") or 0), reverse=True)
    try:
        from liquidity_desk.trading import telegram_alert
        tg_on = telegram_alert.configured()
    except Exception:
        tg_on = False
    paper_summary = None
    try:
        import liquidity_desk.trading.paper_engine as paper_engine
        snap = paper_engine.snapshot("d1_breakout")
        orders_by_signal = {
            o.get("signal_id"): o for o in snap.get("orders") or []
            if o.get("signal_id")
        }
        enriched = []
        for m in signals:
            if not isinstance(m, dict):
                continue
            m = dict(m)
            o = orders_by_signal.get(m.get("id"))
            if o:
                m["paper_account"] = "d1_breakout"
                m["paper_order_id"] = o.get("id")
                m["paper_status"] = o.get("status")
                m["paper_lots"] = o.get("lots")
                m["paper_closed_r"] = o.get("closed_r")
                m["paper_pnl_usd"] = o.get("pnl_usd")
                m["paper_close_reason"] = o.get("close_reason")
            enriched.append(m)
        signals = enriched
        paper_summary = {
            "account": "d1_breakout",
            "equity": snap.get("equity"),
            "open": (snap.get("stats") or {}).get("open"),
            "closed": (snap.get("stats") or {}).get("closed"),
            "realized_r": snap.get("realized_r"),
            "realized_pnl": snap.get("realized_pnl"),
        }
    except Exception:
        paper_summary = None
    return JSONResponse({
        "signals": signals,
        "count": len(signals),
        "updated": raw.get("updated") if isinstance(raw, dict) else None,
        "telegram_configured": tg_on,
        "paper": paper_summary,
        "note": ("D1 Donchian-20 breakout candidate; virtual paper orders live in "
                 "account d1_breakout; not a live execution; costs assumption."),
    }, headers={"Cache-Control": "no-store"})


@app.get("/api/d1-validation")
def d1_validation_api():
    """Read-only D1 validation scorecard report (no recomputation on request)."""
    path = HERE / "reports" / "d1_validation.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return JSONResponse({"status": "empty", "scorecard": None},
                            headers={"Cache-Control": "no-store"})
    return JSONResponse({
        "status": "ok",
        "generated": data.get("generated"),
        "scorecard": data.get("scorecard"),
        "full": data.get("full"),
        "train": data.get("train"),
        "oos": data.get("oos"),
        "paper_replay_oos": {k: v for k, v in (data.get("paper_replay_oos") or {}).items()
                             if k != "per_symbol"},
        "note": "Descriptive scorecard; costs assumption; DSR 0.120 (N=64) does not pass 95%.",
    }, headers={"Cache-Control": "no-store"})


@app.get("/api/mtf-signals")
def mtf_signals_api():
    """Latest validated M15 ORB research/paper signals + intraday paper summary."""
    path = HERE / "var" / "mtf_signals.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        raw = {"signals": []}
    signals = raw.get("signals") if isinstance(raw, dict) else raw
    signals = signals if isinstance(signals, list) else []
    signals = sorted(signals, key=lambda m: (m.get("time") or 0), reverse=True)
    try:
        from liquidity_desk.trading import telegram_alert
        tg_on = telegram_alert.configured()
    except Exception:
        tg_on = False
    paper_summary = None
    try:
        import liquidity_desk.trading.paper_engine as paper_engine
        snap = paper_engine.snapshot("intraday")
        orders_by_signal = {
            o.get("signal_id"): o for o in snap.get("orders") or []
            if o.get("signal_id")
        }
        enriched = []
        for m in signals:
            if not isinstance(m, dict):
                continue
            m = dict(m)
            o = orders_by_signal.get(m.get("id"))
            if o:
                m["paper_account"] = "intraday"
                m["paper_order_id"] = o.get("id")
                m["paper_status"] = o.get("status")
                m["paper_lots"] = o.get("lots")
                m["paper_closed_r"] = o.get("closed_r")
                m["paper_pnl_usd"] = o.get("pnl_usd")
                m["paper_close_reason"] = o.get("close_reason")
            enriched.append(m)
        signals = enriched
        paper_summary = {
            "account": "intraday",
            "equity": snap.get("equity"),
            "open": (snap.get("stats") or {}).get("open"),
            "closed": (snap.get("stats") or {}).get("closed"),
            "realized_r": snap.get("realized_r"),
            "realized_pnl": snap.get("realized_pnl"),
        }
    except Exception:
        paper_summary = None
    return JSONResponse({
        "signals": signals,
        "count": len(signals),
        "updated": raw.get("updated") if isinstance(raw, dict) else None,
        "telegram_configured": tg_on,
        "paper": paper_summary,
        "note": ("M15 ORB research/paper candidate (H4/H1/M15 EMA and H1 Zone are research-only, see docs/MTF_VALIDATION.md); virtual orders live in "
                 "account intraday; not a live execution; costs assumption."),
    }, headers={"Cache-Control": "no-store"})


@app.get("/api/entry-markers")
def entry_markers_api(symbol: str | None = None, limit: int = 120, source: str = "live"):
    """Preregistered entry arrows from the archive, placed on real H1 bars.

    ``source``: live (verdict journal, default), replay (walk-forward file) or
    all. Replay is kept separate in the response (``source`` field) so the UI
    can label simulated history instead of passing it off as live entries.
    """
    import liquidity_desk.core.verdict_log as verdict_log

    source = str(source or "live").lower()
    if source not in ("live", "replay", "all"):
        raise HTTPException(400, "source must be one of: live, replay, all")

    def lookup(sym):
        if sym not in YAHOO_SYMBOLS:
            return []
        try:
            return _candles_get(sym, "1h", "2mo").get("candles") or []
        except Exception:
            return []

    markers: list[dict] = []
    counts = {"live": 0, "replay": 0}
    if source in ("live", "all"):
        live = verdict_log.entry_markers(symbol=symbol, candle_lookup=lookup, limit=limit)
        for m in live:
            m["source"] = "live"
        d1_path = HERE / "var" / "d1_signals.json"
        try:
            raw = json.loads(d1_path.read_text(encoding="utf-8"))
            stored = raw.get("signals") if isinstance(raw, dict) else raw
            stored = stored if isinstance(stored, list) else []
        except Exception:
            stored = []
        for m in stored:
            if not isinstance(m, dict):
                continue
            sym = m.get("symbol")
            if symbol and sym != symbol:
                continue
            if sym not in YAHOO_SYMBOLS:
                continue
            try:
                t = int(m.get("time") or m.get("bar_time") or 0)
            except (TypeError, ValueError):
                continue
            if t <= 0:
                continue
            placed_t, placed_px = t, m.get("price")
            candles = lookup(sym) or []
            if candles:
                best = None
                for c in candles:
                    ct = c.get("time")
                    if not isinstance(ct, (int, float)):
                        continue
                    if t - 86400 <= ct <= t + 86400 and (best is None or ct > best.get("time", 0)):
                        best = c
                if best is not None:
                    placed_t = int(best["time"])
                    if isinstance(best.get("close"), (int, float)):
                        placed_px = float(best["close"])
            item = dict(m)
            item.update({
                "symbol": sym,
                "time": placed_t,
                "price": placed_px,
                "fired": True,
                "marker_type": "rule",
                "basis": "d1_breakout",
                "direction": "long" if m.get("direction") == "long" else "short",
                "status": m.get("status") or "pending",
                "source": "live",
                "record_id": m.get("record_id") or m.get("id") or f"d1_{sym}_{t}",
            })
            live.append(item)
        mtf_path = HERE / "var" / "mtf_signals.json"
        try:
            raw_mtf = json.loads(mtf_path.read_text(encoding="utf-8"))
            stored_mtf = raw_mtf.get("signals") if isinstance(raw_mtf, dict) else raw_mtf
            stored_mtf = stored_mtf if isinstance(stored_mtf, list) else []
        except Exception:
            stored_mtf = []
        for m in stored_mtf:
            if not isinstance(m, dict):
                continue
            sym = m.get("symbol")
            if symbol and sym != symbol:
                continue
            if sym not in YAHOO_SYMBOLS:
                continue
            try:
                t = int(m.get("time") or m.get("bar_time") or 0)
            except (TypeError, ValueError):
                continue
            if t <= 0:
                continue
            placed_t, placed_px = t, m.get("price")
            candles = lookup(sym) or []
            if candles:
                best = None
                for c in candles:
                    ct = c.get("time")
                    if not isinstance(ct, (int, float)):
                        continue
                    if abs(ct - t) <= 7200 and (best is None or abs(ct - t) < abs(best.get("time", 0) - t)):
                        best = c
                if best is not None:
                    placed_t = int(best["time"])
                    if isinstance(best.get("close"), (int, float)):
                        placed_px = float(best["close"])
            item = dict(m)
            item.update({
                "symbol": sym,
                "time": placed_t,
                "price": placed_px,
                "fired": True,
                "marker_type": "mtf",
                "basis": "mtf",
                "direction": "long" if m.get("direction") == "long" else "short",
                "status": m.get("status") or "pending",
                "source": "live",
                "record_id": m.get("record_id") or m.get("id") or f"mtf_{sym}_{t}",
            })
            live.append(item)
        live.sort(key=lambda m: (m.get("time") or 0, str(m.get("record_id") or "")), reverse=True)
        live = live[:limit]
        counts["live"] = len(live)
        markers.extend(live)
    if source in ("replay", "all"):
        replay = verdict_log.entry_markers(
            symbol=symbol, candle_lookup=lookup, limit=limit,
            records=_replay_journal_records())
        for m in replay:
            m["source"] = "replay"
        counts["replay"] = len(replay)
        markers.extend(replay)
    markers.sort(key=lambda m: (m.get("time") or 0, str(m.get("record_id") or "")),
                 reverse=True)
    # Live markers change with every new H1 bar/grade; never let a proxy cache them.
    return JSONResponse({"markers": markers[:limit], "sources": counts},
                        headers={"Cache-Control": "no-store"})


@app.post("/api/verdict-log")
def verdict_log_capture(payload: dict = Body(default=None)):
    """Manually capture current prices, bias, wait/buy/sell action and reasons."""
    import liquidity_desk.core.analysis_context as ac
    import liquidity_desk.core.verdict_log as verdict_log
    # Через контекст, а не thesis.collect(force=True): иначе один запрос
    # собирает два независимых снимка и пишет запись не о том рынке, который
    # уже разошёлся по остальным эндпоинтам.
    with _thesis_lock:
        # record=False: эндпоинт пишет свой manual_system_snapshot, а не
        # второй assistant_forecast за один и тот же запрос.
        th = ac.request_context(force=True, record=False).thesis
    payload = payload if isinstance(payload, dict) else {}
    return verdict_log.capture(th, str(payload.get("note") or ""))


@app.post("/api/verdict-log/grade")
def verdict_log_grade():
    import liquidity_desk.core.verdict_log as verdict_log
    daily = verdict_log.grade(force=True)
    hourly = verdict_log.grade_assistant(force=True)
    daily["assistant_hourly"] = {k: hourly.get(k) for k in ("graded", "pending_until_horizon", "errors")}
    return daily


@app.get("/api/verdict-log/{record_id}")
def verdict_log_record(record_id: str):
    import liquidity_desk.core.verdict_log as verdict_log
    record = verdict_log.get_record(record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="verdict record not found")
    return record


def _review_candles(symbol: str) -> list[dict]:
    if symbol not in YAHOO_SYMBOLS:
        raise HTTPException(404, f"no such symbol: {symbol}")
    return _candles_get(symbol, "1h", "2mo").get("candles") or []


@app.get("/api/verdict-review")
def verdict_review(symbol: str, record_id: str | None = None):
    """Why this forecast was made and what actually happened, with alternatives."""
    import liquidity_desk.core.verdict_log as verdict_log
    import liquidity_desk.llm.verdict_review as vr

    if record_id:
        record = verdict_log.get_record(record_id)
    else:
        record = verdict_log.latest_assistant_forecast()
    if record is None:
        raise HTTPException(404, "no forecast record")
    review = vr.build_review(record, symbol, _review_candles(symbol))
    if review is None:
        raise HTTPException(404, f"symbol {symbol} is not in record {record.get('id')}")
    return review


@app.get("/api/verdict-reviews")
def verdict_reviews(symbol: str | None = None, limit: int = 50):
    """Archived forecasts with post-mortem verdicts, one symbol or all."""
    import liquidity_desk.core.verdict_log as verdict_log
    import liquidity_desk.llm.verdict_review as vr

    records = verdict_log.list_records(limit=500).get("records") or []
    if symbol:
        symbols = [symbol]
    else:
        latest = verdict_log.latest_assistant_forecast() or {}
        symbols = sorted((latest.get("symbols") or {}).keys())
    reviews = []
    for sym in symbols:
        try:
            candles = _review_candles(sym)
        except HTTPException:
            continue
        reviews.extend(vr.build_reviews(records, sym, candles, limit=limit))
    for review in reviews:
        review["summary"] = vr.summary_line(review)
    reviews.sort(key=lambda r: str(r.get("created_at") or ""), reverse=True)
    return {"symbol": symbol, "count": len(reviews), "reviews": reviews[:max(1, min(limit, 500))]}


@app.get("/api/fxssi")
def fxssi():
    """Настроение рынка FXSSI по всем нашим символам (% розничных покупок)."""
    try:
        import liquidity_desk.data.fxssi as fxssi_mod
        pairs = fxssi_mod.fetch_sentiment()
    except Exception as exc:
        raise HTTPException(502, f"fxssi fetch failed: {exc}")
    if not pairs:
        raise HTTPException(502, "fxssi недоступен")
    rows = {}
    for sym, fpair in fxssi_mod.FXSSI_SYMBOLS.items():
        p = pairs["pairs"].get(fpair)
        if not p:
            continue
        b = fxssi_mod.bias(sym)
        rows[sym] = {
            "pair": fpair,
            "buy_pct": p["buy"],
            "sell_pct": p["sell"],
            "broker_spread": p.get("spread"),
            "bias": b.get("bias", "neutral"),
            "reason": b.get("reason", ""),
        }
    return {
        "symbols": rows,
        "server_time": pairs.get("server_time_text"),
        "formed": pairs.get("formed"),
        "fetched": pairs.get("fetched"),
    }


@app.get("/snapshots/{filename}")
def snapshot(filename: str):
    from fastapi.responses import FileResponse
    name = Path(filename).name
    if name != filename or not name.lower().endswith((".png", ".jpg", ".jpeg")):
        raise HTTPException(400, "bad filename")
    path = HERE / "var" / "snapshots" / name
    if not path.is_file():
        raise HTTPException(404, "snapshot not found")
    return FileResponse(str(path), media_type="image/png")


# ── Seven «скоро» menu features: read-only views of already computed facts ──


@app.get("/zones-map", response_class=HTMLResponse)
def zones_map_page():
    """Карта зон: все уровни из текущего снимка тезиса."""
    return _page("zones_map.html")


@app.get("/api/zones-map")
def zones_map_data(refresh: bool = False):
    """Уровни по символам из одного AnalysisContext. Без новых расчётов."""
    import liquidity_desk.core.analysis_context as ac
    ctx = ac.request_context(force=refresh)
    thesis = ctx.thesis
    rows = {}
    for sym, item in (thesis.get("symbols") or {}).items():
        if not isinstance(item, dict) or not item.get("ok"):
            continue
        lv = item.get("levels") or {}
        d = item.get("direction") or {}
        rows[sym] = {
            "symbol": sym,
            "price": lv.get("price"),
            "direction": d.get("direction"),
            "conviction": d.get("conviction"),
            "trends": d.get("trends") or {},
            "zone_below": lv.get("zone_below"),
            "zone_above": lv.get("zone_above"),
            "support": lv.get("support"),
            "resistance": lv.get("resistance"),
            "h4_support": lv.get("h4_support"),
            "resistance_h4": lv.get("h4_resistance"),
            "equilibrium": lv.get("equilibrium"),
            "atr_h1": lv.get("atr_h1"),
            "dist_atr": item.get("dist_atr"),
            "fib": lv.get("fib") or {},
            "mtf": lv.get("mtf") or {},
            "tline_support": lv.get("tline_support"),
            "tline_resistance": lv.get("tline_resistance"),
            "tline_break": lv.get("tline_break"),
            "rsi_h1": lv.get("rsi_h1"),
            "tier": item.get("tier"),
            "tier_text": item.get("tier_text"),
            "blocking": item.get("blocking") or [],
            "tradable": item.get("tradable"),
            "gate_mode": item.get("gate_mode"),
            "price_fidelity": item.get("price_fidelity"),
            "engine_signal": lv.get("engine_signal") or item.get("engine_signal"),
            "quality": item.get("quality") or {},
        }
    return {
        "status": "ok" if rows else "empty",
        "generated": thesis.get("generated"),
        "source": thesis.get("source"),
        "count": len(rows),
        "symbols": rows,
        "note": "Уровни из снимка тезиса; не ордера и не подтверждение финальности бара.",
    }


@app.get("/reversals", response_class=HTMLResponse)
def reversals_page():
    """Развороты: сетап M5 BOS в зоне и его честная статистика."""
    return _page("reversals.html")


@app.get("/breakouts", response_class=HTMLResponse)
def breakouts_page():
    """Пробои: H1-сетап и его train/test разбор."""
    return _page("breakouts.html")


@app.get("/pipeline", response_class=HTMLResponse)
def pipeline_page():
    """Конвейер E3: трассировка шагов из sentinel_state.json."""
    return _page("pipeline.html")


@app.get("/api/pipeline")
def pipeline_data():
    """Трассировка E3 + 10 мест + события из одного файла событий."""
    import liquidity_desk.trading.sentinel as sentinel
    state = sentinel.load_state()
    symbols = {}
    for sym, item in state.items():
        if not isinstance(item, dict):
            continue
        symbols[sym] = {
            "last_check": item.get("last_check"),
            "loop": item.get("loop") or {},
            "trace": item.get("trace") or [],
            "evaluations": item.get("evaluations") or [],
        }
    return {
        "status": "ok" if symbols else "no_state",
        "source": "sentinel_state.json",
        "symbols": symbols,
        "agents": agents_api(),
        "note": "Трассировка research/demo: только записанные шаги, без исполнения ордеров.",
    }


@app.get("/llm-review", response_class=HTMLResponse)
def llm_review_page():
    """Бык/Медведь/Судья: прочитанные голоса и пропуски."""
    return _page("llm_review.html")


@app.get("/api/llm-review")
def llm_reviews_data(limit: int = 100):
    """События llm_review / llm_review_skipped из agent_events.jsonl."""
    import liquidity_desk.llm.llm_review as llm_review
    import liquidity_desk.trading.chain as chain
    events = chain.load_events(limit=max(limit, 200))
    rows = [e for e in events
            if str(e.get("kind") or "").startswith("llm_review")]
    reviewed = [e for e in rows if e.get("kind") == "llm_review"]
    for row in reviewed:
        art = row.get("artifact") or {}
        if isinstance(art, dict):
            row["stance"] = llm_review.parse_judge_stance(art.get("judge", ""))
    skipped = [e for e in rows if e.get("kind") == "llm_review_skipped"]
    try:
        configured = bool(llm_review.router_configured())
    except Exception:
        configured = False
    return {
        "status": "ok" if rows else "empty",
        "source": "agent_events.jsonl",
        "router_configured": configured,
        "read_only": True,
        "counts": {"reviewed": len(reviewed), "skipped": len(skipped),
                   "total": len(rows)},
        "reviews": reviewed[:max(limit, 1)],
        "skipped": skipped[:max(limit, 1)],
        "note": "Ревью-analysis only: не источник сигнала; без роутера пишется честный пропуск.",
    }


@app.get("/oracle", response_class=HTMLResponse)
def oracle_page():
    """Оракул: проверка прошлых советов против факта."""
    return _page("oracle.html")


@app.get("/api/oracle")
def oracle_data():
    """Записанный отчёт oracle.py; без перезапуска офлайн-CLI на запрос."""
    import liquidity_desk.llm.oracle as oracle
    report_path = oracle.REPORT_JSON
    db_path = oracle.DB_PATH
    md_path = oracle.REPORT_MD
    report = {}
    if report_path.is_file():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report = {}
    db = {}
    if db_path.is_file():
        try:
            db = json.loads(db_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            db = {}
    generated = report.get("generated")
    age_h = None
    if generated:
        try:
            age_h = round((datetime.now(timezone.utc) -
                           datetime.fromisoformat(generated)).total_seconds() / 3600, 1)
        except (TypeError, ValueError):
            age_h = None
    return {
        "status": "ok" if report else "no_report",
        "generated": generated,
        "age_hours": age_h,
        "stale": age_h is None or age_h > 24,
        "checked": report.get("checked", len(db)),
        "by_symbol": report.get("by_symbol") or {},
        "db_count": len(db),
        "report_md": md_path.read_text(encoding="utf-8") if md_path.is_file() else "",
        "advices_dir_present": oracle.ADVICE_DIR.is_dir(),
        "note": "Статистика прошлых советов; пересчёт — офлайн CLI: python -m liquidity_desk.llm.oracle.",
    }


# ── Heat liquidity: эмпирическая плотность касаний по сохранённой истории ──


@app.get("/heat", response_class=HTMLResponse)
def heat_page():
    """Карта плотности касаний цены (не стакан, не объём)."""
    return _page("heat.html")


@app.get("/api/heat")
def heat_data(symbol: str | None = None, window: str = "2y",
              range_pct: float = 8.0, step_pct: float = 0.25):
    """Плотность касаний H1-баров по интервалам; без сети и новых провайдеров."""
    import liquidity_desk.core.heat as heat
    out = {
        "status": "ok",
        "symbols": heat.available_symbols(),
        "windows": list(heat.WINDOWS),
        "disclaimer": heat.DISCLAIMER,
    }
    if symbol:
        try:
            cached = _candles_peek(symbol, "1h", "2mo") or {}
            candles = cached.get("candles") or []
            last = candles[-1] if candles else {}
            out["heat"] = heat.compute_heat(
                symbol, window=window, range_pct=range_pct, step_pct=step_pct,
                price=last.get("close"), as_of=last.get("time"),
            )
            out["magnets"] = heat.compute_magnet_stats(
                symbol, window=window, current_candles=candles, as_of=time.time(),
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc))
    return out


# ── Offline L2 order-book / trade-flow analytics (user-supplied data only) ──


@app.get("/api/orderbook")
def orderbook_data(symbol: str | None = None, depth_levels: int = 5,
                   stale_after_s: float = 5.0):
    """Read-only analysis of a local L2 JSONL dataset; UNAVAILABLE by default."""
    import liquidity_desk.data.orderbook as ob

    out = {
        "status": "ok",
        "read_only": True,
        "production_change_allowed": False,
        "disclaimer": ob.DISCLAIMER,
        "configured_dataset": False,
        "orderbook": ob.unavailable_result("no_local_l2_dataset"),
    }
    try:
        path = ob.configured_path()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if path is None or not path.is_file():
        return out
    out["configured_dataset"] = True
    try:
        events = ob.load_events(path)
        result = ob.analyze_orderbook(events, depth_levels=depth_levels,
                                      stale_after_s=stale_after_s, now=time.time())
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    if symbol and result.get("source") and result["source"]["symbol"].upper() != symbol.strip().upper():
        raise HTTPException(422, f"dataset symbol {result['source']['symbol']!r} != {symbol!r}")
    out["orderbook"] = result
    return out


# ── Read-only cross-source discrepancy report (cached snapshots only) ──────


@app.get("/api/cross-source")
def cross_source_data(symbol: str | None = None, interval: str | None = None):
    """Read-only cross-source discrepancy report over cached distinct providers."""
    return _cross_source_report(symbol=symbol, interval=interval)


# ── Optional operator market calendar (holidays / early closes) ────────────


@app.get("/api/market-calendar")
def market_calendar_data():
    """Read-only status of the optional verified holiday/early-close calendar."""
    import liquidity_desk.data.market_calendar as mc

    raw = os.environ.get(mc.ENV_CALENDAR, "").strip()
    out = {
        "status": "ok",
        "read_only": True,
        "production_change_allowed": False,
        "affects_gap_detection": bool(raw),
        "affects_order_logic": False,
        "disclaimer": mc.DISCLAIMER,
        "env_var": mc.ENV_CALENDAR,
        "configured": bool(raw),
        "path": raw or None,
        "calendar": mc.describe_calendar({}),
    }
    try:
        calendar = mc.load_calendar()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    out["calendar"] = mc.describe_calendar(calendar)
    if not raw:
        out["note"] = (
            "операторский календарь не задан; используются встроенные "
            "эмпирические правила сессий/выходных")
    return out


# ── Offline daily range / ADR / PDH-PDL / session context ──────────────────


@app.get("/api/daily-range")
def daily_range_data(symbol: str | None = None, adr_period: int = 14,
                     stale_after_h: float = 48.0, now: float | None = None):
    """Read-only daily-range context from cached closed H1 bars; no network."""
    import liquidity_desk.core.daily_range as dr
    import liquidity_desk.core.heat as heat

    available = heat.available_symbols()
    out = {
        "status": "ok",
        "read_only": True,
        "production_change_allowed": False,
        "disclaimer": dr.DISCLAIMER,
        "symbols": [row["symbol"] for row in available],
    }
    if not symbol:
        out["note"] = "pass symbol=<SYMBOL> for daily-range context"
        return out
    sym = symbol.strip().upper()
    if not heat.SYMBOL_RE.match(sym):
        raise HTTPException(422, "invalid symbol")
    try:
        out["daily_range"] = dr.analyze_daily_range(
            heat._load_rows(sym), symbol=sym,
            now=time.time() if now is None else now,
            adr_period=adr_period, stale_after_h=stale_after_h,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return out


# ── Offline breakout quality + daily-range context (no trade signals) ──────


@app.get("/api/breakout-quality")
def breakout_quality_data(symbol: str | None = None, level_type: str = "pdh",
                          custom_level: float | None = None,
                          now: float | None = None, lookback_bars: int = 48,
                          stale_after_h: float = 48.0):
    """Read-only breakout diagnostics anchored to PDH/PDL, session or custom level."""
    import liquidity_desk.core.breakout_quality as bq
    import liquidity_desk.core.daily_range as dr
    import liquidity_desk.core.heat as heat

    allowed = ("pdh", "pdl", "session_high", "session_low", "custom")
    if level_type not in allowed:
        raise HTTPException(422, f"level_type must be one of {allowed}")
    as_of = time.time() if now is None else now
    out = {
        "status": "ok",
        "read_only": True,
        "production_change_allowed": False,
        "disclaimer": bq.DISCLAIMER,
    }
    if not symbol:
        out["note"] = "pass symbol=<SYMBOL> and level_type for breakout diagnostics"
        return out
    sym = symbol.strip().upper()
    if not heat.SYMBOL_RE.match(sym):
        raise HTTPException(422, "invalid symbol")
    rows = heat._load_rows(sym)
    if not rows:
        out["breakout"] = bq.analyze_breakout_quality([], level=1.0, direction="up", now=as_of)
        out["breakout"]["level_type"] = level_type
        return out

    try:
        context = dr.analyze_daily_range(rows, symbol=sym, now=as_of,
                                         stale_after_h=stale_after_h)
        level, direction, level_source = None, None, None
        if level_type == "pdh" and context["previous_day"]:
            level, direction = context["previous_day"]["high"], "up"
            level_source = f"PDH {context['previous_day']['date']}"
        elif level_type == "pdl" and context["previous_day"]:
            level, direction = context["previous_day"]["low"], "down"
            level_source = f"PDL {context['previous_day']['date']}"
        elif level_type in ("session_high", "session_low") and context["sessions"]:
            wins = context["sessions"]["windows"]
            target = next((name for name, w in wins.items() if w["bars"] and w["high"] is not None), None)
            if target:
                w = wins[target]
                level = w["high"] if level_type == "session_high" else w["low"]
                direction = "up" if level_type == "session_high" else "down"
                level_source = f"{target.upper()} {context['sessions']['date']} {w['utc_window']}"
        elif level_type == "custom" and custom_level is not None:
            level = float(custom_level)
            last = context["current_day"]["close"] if context["current_day"] else (
                context["previous_day"]["close"] if context["previous_day"] else None)
            if last is None or level <= 0:
                raise ValueError("custom_level requires positive level and valid price history")
            direction = "up" if last < level else "down"
            level_source = "custom_level (direction from last closed bar vs level)"

        if level is None:
            out["breakout"] = {
                "status": "UNAVAILABLE", "classification": "insufficient_data",
                "level_type": level_type, "level": None,
                "reason": "no_reference_level_derived_from_closed_bars",
                "disclaimer": bq.DISCLAIMER, "read_only": True,
                "production_change_allowed": False,
            }
            out["daily_range"] = context
            return out

        breakout = bq.analyze_breakout_quality(
            rows, level=level, direction=direction, now=as_of,
            lookback_bars=lookback_bars, stale_after_h=stale_after_h)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    breakout["level_type"] = level_type
    breakout["level_source"] = level_source
    out["breakout"] = breakout
    out["daily_range"] = {
        "status": context["status"],
        "quality": context["quality"],
        "previous_day": context["previous_day"],
        "current_day": context["current_day"],
        "adr": context["adr"],
        "volatility_regime": context["volatility_regime"],
        "sessions": context["sessions"],
    }
    out["scenario_evaluation"] = {
        "adr_used_pct": (context["current_day"] or {}).get("range_used_pct_of_adr"),
        "volatility_regime": context["volatility_regime"]["label"],
        "level": level,
        "level_source": level_source,
        "breakout_classification": breakout["classification"],
        "book_depth": "unavailable_no_l2_dataset",
        "ofi": "unavailable_no_l2_dataset",
        "trade_flow_delta": "unavailable_no_executed_trades",
        "execution_cost": "unavailable_measured_costs_missing",
        "invalidation": "not_computed_no_trade_plan",
        "verdict": "insufficient_confirmations_for_trade_decision",
        "note": "Descriptive integration only; never a trade signal or order instruction.",
    }
    return out


# ── Virtual trading terminal (paper only, no broker, no AI order authority) ──


def _paper_prices() -> dict:
    """Последние закрытые H1-бары для пересчёта PnL и курсов."""
    out = {}
    from liquidity_desk.core.symbols import SYMBOL_SPECS
    required = set(YAHOO_SYMBOLS)
    if any(SYMBOL_SPECS.get(sym, {}).get("quote") == "JPY" for sym in required):
        required.add("USDJPY")
    if any(SYMBOL_SPECS.get(sym, {}).get("quote") == "CHF" for sym in required):
        required.add("USDCHF")
    if any(SYMBOL_SPECS.get(sym, {}).get("quote") == "EUR" for sym in required):
        required.add("EURUSD")
    for sym in required:
        cached = _candles_peek(sym, "1h", "2mo")
        candles = (cached or {}).get("candles") or []
        quality = _paper_data_quality(sym, cached)
        if candles and quality["ok"]:
            if sym not in YAHOO_SYMBOLS:
                out[sym] = {"price": quality["price"], "bar_time": quality["bar_time"]}
                continue
            candle = next((bar for bar in reversed(candles)
                           if int(bar.get("time", -1)) == quality["bar_time"]), None)
            if candle is None:
                continue
            out[sym] = {
                "price": candle["close"],
                "bar_time": candle["time"],
                "fetched_at": cached.get("fetched_at"),
                "provider": cached.get("provider"),
                "source_symbol": cached.get("source_symbol"),
                "instrument_fidelity": cached.get("instrument_fidelity"),
                "interval": cached.get("interval"),
            }
            continue
        if not isinstance(cached, dict) or cached.get("symbol") != sym:
            continue
        if cached.get("interval") != "1h" or not cached.get("provider"):
            continue
        now = time.time()
        rows = _cache_final_rows(cached, 3600, now=now)
        if not rows:
            continue
        last = rows[-1]
        snapshot_time = _cache_snapshot_time(cached)
        if snapshot_time is None or snapshot_time - (last["time"] + 3600) > PAPER_MAX_BAR_AGE_S:
            continue
        out[sym] = {
            "price": last["close"],
            "bar_time": last["time"],
            "fetched_at": cached.get("fetched_at"),
            "provider": cached.get("provider"),
            "source_symbol": cached.get("source_symbol"),
            "instrument_fidelity": cached.get("instrument_fidelity"),
            "interval": cached.get("interval"),
            "quality_fallback": quality.get("reason"),
        }
    return out


PAPER_MAX_BAR_AGE_S = int(os.environ.get("LD_PAPER_MAX_H1_AGE_S", "10800"))
PAPER_D1_REFRESH_TTL_S = 3600


def _cache_fetched_at(cached) -> float | None:
    if not isinstance(cached, dict):
        return None
    try:
        fetched = float(cached.get("fetched_at"))
    except (TypeError, ValueError, OverflowError):
        return None
    return fetched if math.isfinite(fetched) else None


def _paper_cache_age_s(cached) -> float | None:
    fetched = _cache_fetched_at(cached)
    if fetched is None:
        return None
    age = time.time() - fetched
    return age if age >= 0 else None


def _paper_data_quality(symbol: str, cached: dict | None, *, now: float | None = None,
                        integrity_policy: str = "reject") -> dict:
    """Fail closed unless a recent, closed H1 bar is attributed to this instrument."""
    now = time.time() if now is None else float(now)
    if not isinstance(cached, dict):
        return {"ok": False, "reason": "нет кэшированных H1-данных"}
    if cached.get("symbol") != symbol:
        return {"ok": False, "reason": "символ кэшированного источника не совпадает"}
    if cached.get("interval") != "1h":
        return {"ok": False, "reason": "источник не подтверждает интервал H1"}
    if cached.get("instrument_fidelity") != "exact":
        return {"ok": False, "reason": "инструмент источника не подтверждён как точный"}
    if not isinstance(cached.get("provider"), str) or not cached["provider"]:
        return {"ok": False, "reason": "не атрибутирован провайдер данных"}
    if cached["provider"] not in ("yahoo", "twelvedata", "finnhub", "kraken"):
        return {"ok": False, "reason": "неизвестный провайдер данных"}
    if not isinstance(cached.get("source_symbol"), str) or not cached["source_symbol"]:
        return {"ok": False, "reason": "не атрибутирован символ источника"}
    source_symbol, fidelity = providers.source_attribution(
        YAHOO_SYMBOLS.get(symbol, ""), cached["provider"])
    if fidelity != "exact" or source_symbol != cached["source_symbol"]:
        return {"ok": False, "reason": "атрибуция источника не соответствует инструменту"}
    candles = cached.get("candles")
    if not isinstance(candles, list) or not candles:
        return {"ok": False, "reason": "нет H1-свечей"}
    try:
        fetched_at = float(cached["fetched_at"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return {"ok": False, "reason": "нет времени снимка свечей"}
    if not math.isfinite(fetched_at):
        return {"ok": False, "reason": "время снимка свечей некорректно"}
    fetch_age_s = now - fetched_at
    if fetch_age_s < 0 or fetch_age_s > PAPER_MAX_BAR_AGE_S:
        return {"ok": False, "reason": "снимок свечей устарел или имеет время из будущего"}
    completed = []
    previous_time = None
    for candle in candles:
        if not isinstance(candle, dict):
            return {"ok": False, "reason": "H1-свеча повреждена"}
        try:
            bar_time = float(candle["time"])
            values = [float(candle[key]) for key in ("open", "high", "low", "close")]
        except (KeyError, TypeError, ValueError, OverflowError):
            return {"ok": False, "reason": "нет времени или OHLC последней H1-свечи"}
        if (not math.isfinite(bar_time)
                or not all(map(math.isfinite, values))
                or any(value <= 0 for value in values)):
            return {"ok": False, "reason": "время или OHLC H1-свечи некорректны"}
        if previous_time is not None and bar_time <= previous_time:
            return {"ok": False, "reason": "H1-свечи не упорядочены по времени"}
        previous_time = bar_time
        open_, high, low, close = values
        if low > high or low > min(open_, close) or high < max(open_, close):
            return {"ok": False, "reason": "геометрия OHLC H1-свечи некорректна"}
        if bar_time + 3600 <= now:
            completed.append((bar_time, close))
    if not completed:
        return {"ok": False, "reason": "нет завершённой H1-свечи"}
    bar_time, price = completed[-1]
    if fetched_at < bar_time + 3600:
        return {"ok": False, "reason": "снимок получен до закрытия последней H1-свечи"}
    age_s = now - bar_time
    if age_s > PAPER_MAX_BAR_AGE_S:
        return {"ok": False, "reason": f"последняя H1-свеча устарела ({int(age_s)} с)"}
    # Data-integrity fail-closed gate (P1-1): paper settlement rejects datasets
    # with gaps / abnormal jumps / stale fetches. Research path stays "flag".
    integrity = providers.integrity_check(
        candles, fetched_at=fetched_at, interval_seconds=3600,
        asset_class=providers.asset_class(symbol), policy=integrity_policy,
        provider=cached.get("provider"))
    if not integrity.get("ok"):
        return {"ok": False,
                "reason": f"целостность данных: {integrity.get('reject_reason')}",
                "integrity": integrity}
    return {
        "ok": True, "reason": "",
        "symbol": symbol,
        "provider": cached.get("provider"),
        "source_symbol": cached.get("source_symbol"),
        "instrument_fidelity": cached.get("instrument_fidelity"),
        "bar_time": int(bar_time), "bar_age_s": int(age_s), "price": price,
        "fetched_at": fetched_at,
        "integrity": {"stale": integrity.get("stale"),
                      "gap_count": integrity.get("gap_count"),
                      "jump_flags": len(integrity.get("jump_flags") or []),
                      "calendar_configured": integrity.get("calendar_configured"),
                      "calendar_source": integrity.get("calendar_source"),
                      "calendar_closures_skipped": integrity.get(
                          "calendar_closures_skipped"),
                      "calendar_error": integrity.get("calendar_error")},
    }


@app.get("/paper", response_class=HTMLResponse)
def paper_page():
    """Терминал виртуальной торговли."""
    return _page("paper.html")


@app.get("/api/paper/scoreboard")
def paper_scoreboard_route():
    """Forward paper scoreboard: closed virtual trades decide model continuation."""
    import liquidity_desk.core.paper_scoreboard as paper_scoreboard
    return paper_scoreboard.scoreboard()


@app.get("/api/paper")
def paper_snapshot(account: str | None = None):
    """Счёт, ордера, события терминала (account: single_entry | lot_acceleration | d1_breakout)."""
    import liquidity_desk.trading.paper_engine as paper_engine
    try:
        return paper_engine.snapshot(account)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.post("/api/paper/mark")
def paper_mark():
    """Проверить pending-исполнение и SL/TP по закрытым H1-барам."""
    import liquidity_desk.trading.paper_engine as paper_engine
    prices = _paper_prices()
    candles = {}
    quality = {}
    for sym in YAHOO_SYMBOLS:
        cached = _candles_peek(sym, "1h", "2mo")
        quality[sym] = _paper_data_quality(sym, cached)
        if cached and quality[sym]["ok"]:
            candles[sym] = [bar for bar in cached.get("candles") or []
                            if float(bar["time"]) <= quality[sym]["bar_time"]]
    account_candles, account_timeframes = _paper_account_candles(
        YAHOO_SYMBOLS, candles, quality)
    res = paper_engine.mark_to_bars(
        candles, prices, account="all",
        account_candles=account_candles,
        account_timeframes=account_timeframes)
    return {**res, "data_quality": quality, "snapshot": paper_engine.snapshot()}


_paper_tick_lock = threading.Lock()


def _paper_cached_df(cached: dict | None):
    """Closed-candle cache → DataFrame for the existing strategy engine.

    Uses cache only (no network): the tick never invents bars. Missing volume
    stays NaN; `analyze_symbol` already treats unavailable volume honestly.
    """
    if not isinstance(cached, dict):
        return None
    bars = cached.get("candles")
    if not isinstance(bars, list) or not bars:
        return None
    try:
        import pandas as pd
        rows = []
        for bar in bars:
            if not isinstance(bar, dict):
                return None
            ts = float(bar["time"])
            values = {key: float(bar[key]) for key in ("open", "high", "low", "close")}
            if not (math.isfinite(ts) and all(math.isfinite(v) and v > 0
                                               for v in values.values())):
                return None
            volume = bar.get("volume")
            values["volume"] = (float(volume)
                                if _num_finite(volume) else float("nan"))
            values["time"] = ts
            rows.append(values)
        df = pd.DataFrame(rows)
        df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
        return df.set_index("time").sort_index()
    except Exception:
        return None


def _num_finite(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _paper_d1_for_analysis(symbol: str) -> tuple[object | None, str, dict]:
    """Higher-timeframe D1 input for `analyze_symbol`, cache-only.

    Prefers native validated D1 cache. Yahoo FX D1 often contains malformed
    OHLC bars rejected by `_validate_candles` (fail-closed, never relaxed);
    in that case a validated 6-month H1 cache is resampled to daily OHLC —
    derived from real closed bars, explicitly labeled `resampled_h1_6mo`.
    D1-resampling allows at most 6 H1 missing slots over 6 months (holiday
    gaps) but rejects staleness, future bars and abnormal jumps; the exact
    integrity summary is attached to the analysis and sample record.
    Settlement/orders still use the strict `policy="reject"` gate on H1 2mo.
    No network call, no fabricated prices.
    """
    native = _paper_cached_df(_candles_peek(symbol, "1d", "6mo"))
    if native is not None and not native.empty:
        return native, "native_d1", {}
    cached_h1 = _candles_peek(symbol, "1h", "6mo")
    quality = _paper_data_quality(symbol, cached_h1, integrity_policy="flag")
    if not quality["ok"]:
        return None, "", {"reason": quality["reason"]}
    integrity = quality.get("integrity") or {}
    diagnostics = {
        "gap_count": integrity.get("gap_count"),
        "jump_flags": integrity.get("jump_flags"),
        "stale": integrity.get("stale"),
        "bar_age_s": quality.get("bar_age_s"),
        "calendar_configured": integrity.get("calendar_configured"),
        "calendar_closures_skipped": integrity.get(
            "calendar_closures_skipped"),
    }
    if (integrity.get("stale") is True
            or integrity.get("jump_flags")
            or (integrity.get("gap_count") or 0) > 6):
        return None, "", diagnostics
    h1 = _paper_cached_df(cached_h1)
    if h1 is None or h1.empty:
        return None, "", diagnostics
    d1 = h1.resample("1D").agg(
        {"open": "first", "high": "max", "low": "min",
         "close": "last", "volume": "sum"}).dropna()
    if len(d1) < 60:
        return None, "", diagnostics
    return d1, "resampled_h1_6mo", diagnostics


def _paper_tick_analysis(symbol: str, cached_h1: dict | None,
                         quality: dict) -> tuple[dict | None, str]:
    """Run the canonical `analyze_symbol` on cached closed H1/D1 snapshots."""
    h1 = None
    q_bar = quality.get("bar_time")
    if isinstance(cached_h1, dict) and _num_finite(q_bar):
        closed_bars = []
        for bar in cached_h1.get("candles") or []:
            if not isinstance(bar, dict) or not _num_finite(bar.get("time")):
                closed_bars = []
                break
            if float(bar["time"]) <= float(q_bar):
                closed_bars.append(bar)
        if closed_bars:
            h1 = _paper_cached_df({"candles": closed_bars})
    if h1 is None or h1.empty:
        return None, "нет закрытых H1-баров для анализа"
    d1, d1_source, d1_diagnostics = _paper_d1_for_analysis(symbol)
    if d1 is None or d1.empty:
        return None, ("нет валидного кэша D1/H1-6mo для анализа "
                      f"(сеть в тике не используется: {d1_diagnostics})")

    def fetcher(_yahoo_symbol, interval, range_):
        if interval == "1h" and range_ == "2mo":
            return h1
        if interval == "1d" and range_ == "6mo":
            return d1
        raise RuntimeError(f"paper tick uses cache only: {interval}/{range_}")

    try:
        analysis = analyze_symbol(symbol, YAHOO_SYMBOLS[symbol], fetcher=fetcher)
    except Exception as exc:  # noqa: BLE001 — surfaced per symbol, never fabricated
        return None, f"анализ невозможен: {type(exc).__name__}: {str(exc)[:160]}"
    if not isinstance(analysis, dict):
        return None, "анализ не вернул объект"
    analysis = dict(analysis)
    # The execution reference is the confirmed closed H1 close. `analyze_symbol`
    # uses the last D1 close as `last_price`; override it only after the engine
    # produced its features, then `build_signal` re-runs signal_from_features
    # and rejects the signal if geometry/direction no longer matches.
    analysis["last_price"] = float(quality["price"])
    analysis["d1_source"] = d1_source
    analysis["d1_integrity"] = d1_diagnostics
    return analysis, ""


def _paper_analysis_features(analysis: dict | None) -> dict:
    """Compact canonical signal features for the research sample (no fabrication)."""
    if not isinstance(analysis, dict):
        return {}
    keys = (
        "symbol", "signal", "tradable", "gate_mode", "confluence",
        "trend_h1", "trend_h4", "trend_d1", "trend_w1",
        "last_price", "h1_ema200", "h4_ema50", "atr_h1", "rsi_h1",
        "volume_z_d1", "liquidity_pool_below", "liquidity_pool_above",
        "nearest_support", "nearest_resistance", "equilibrium",
        "d1_source", "d1_integrity",
    )
    return {k: analysis[k] for k in keys if k in analysis}


def _paper_auto_tick(quality: dict, prices: dict) -> dict:
    """Opt-in auto lifecycle: existing engine signal → process_signal."""
    import liquidity_desk.trading.paper_engine as paper_engine
    if not paper_engine.auto_paper_enabled():
        return {"enabled": False, "account": None, "attempted": 0,
                "results": [], "skipped": []}
    from liquidity_desk.core import paper_scoreboard
    allowed, card = paper_scoreboard.model_allowed("single_entry")
    if not allowed:
        return {"enabled": True, "account": "single_entry", "attempted": 0,
                "results": [], "skipped": [], "model_status": card,
                "blocked": "demoted: forward paper avg closed_r <= 0"}
    import liquidity_desk.trading.strategy_intelligence as si
    results = []
    skipped = []
    for sym in YAHOO_SYMBOLS:
        q = quality.get(sym) or {}
        if q.get("ok") is not True:
            skipped.append({"symbol": sym,
                            "reason": f"качество данных: {q.get('reason', 'нет')}"})
            continue
        try:
            cached = _candles_peek(sym, "1h", "2mo")
            analysis, error = _paper_tick_analysis(sym, cached, q)
            if analysis is None:
                skipped.append({"symbol": sym, "reason": error})
                continue
            bar_time = int(q["bar_time"])
            signal_id = f"paper-tick:{sym}:{bar_time}"
            sig = si.build_signal(
                analysis, symbol=sym, strategy="single_entry",
                signal_id=signal_id, bar_time=bar_time)
            if sig is None:
                skipped.append({"symbol": sym,
                                "reason": "WAIT/NO TRADE (сигнал не подтверждён)",
                                "features": _paper_analysis_features(analysis)})
                continue
            res = paper_engine.process_signal(
                sig, prices, account="single_entry", data_quality=q,
                enabled=True)
            results.append({
                "symbol": sym, "signal_id": signal_id,
                "ok": res.get("ok"), "status": res.get("status"),
                "opened": res.get("opened"), "reason": res.get("reason"),
                "order_id": res.get("order_id"),
                "d1_source": analysis.get("d1_source"),
                "d1_integrity": analysis.get("d1_integrity"),
                "features": _paper_analysis_features(analysis),
            })
        except Exception as exc:  # noqa: BLE001 — one symbol cannot kill the tick
            skipped.append({"symbol": sym,
                            "reason": f"ошибка: {type(exc).__name__}: {str(exc)[:160]}"})
    return {"enabled": True, "account": "single_entry",
            "attempted": len(results), "results": results, "skipped": skipped}


def _closed_ohlc_rows(rows: list) -> list[dict]:
    out = []
    for bar in rows or []:
        if not isinstance(bar, dict):
            continue
        try:
            t = int(bar["time"])
            o, h, l, c = (float(bar["open"]), float(bar["high"]),
                          float(bar["low"]), float(bar["close"]))
        except (KeyError, TypeError, ValueError):
            continue
        if t <= 0 or not all(v > 0 and v == v and abs(v) != float("inf")
                             for v in (o, h, l, c)):
            continue
        if h < l or h < max(o, c) or l > min(o, c):
            continue
        out.append({"time": t, "open": o, "high": h, "low": l, "close": c})
    return out


def _cache_snapshot_time(cached) -> float | None:
    """Moment the snapshot's data can be trusted to contain: the request start
    (not the response time, which may straddle a bar boundary) when present."""
    fetched = _cache_fetched_at(cached)
    if fetched is None:
        return None
    started = None
    if isinstance(cached, dict):
        try:
            started = float(cached.get("request_started_at"))
        except (TypeError, ValueError, OverflowError):
            started = None
    if started is not None and math.isfinite(started) and 0 < started <= fetched:
        return started
    return fetched


def _cache_final_rows(cached, interval_s: int, *, now: float) -> list[dict]:
    """Closed rows from a cache snapshot only if bar end <= snapshot time and
    the snapshot itself is within PAPER_MAX_BAR_AGE_S (fail closed)."""
    fetched = _cache_fetched_at(cached)
    snapshot_time = _cache_snapshot_time(cached)
    if fetched is None or snapshot_time is None:
        return []
    age = now - fetched
    if age < 0 or age > PAPER_MAX_BAR_AGE_S:
        return []
    rows = _closed_ohlc_rows((cached or {}).get("candles") or [])
    return [r for r in rows if r["time"] + int(interval_s) <= snapshot_time]


def _daily_rows_from_h1(rows: list[dict], today: int, snapshot_time: float,
                        asset_class: str = "unknown",
                        calendar: str | None = None) -> list[dict]:
    """Aggregate closed H1 rows into daily bars only for complete sessions.

    A day D is admitted only when its whole UTC day ended by snapshot_time and
    the bar for the session's expected final open hour is actually present in
    the snapshot (calendar-aware; holidays fail closed instead of sealing a
    partial day)."""
    from liquidity_desk.data import providers

    days: dict[int, dict] = {}
    times_by_day: dict[int, set[int]] = {}
    for r in rows:
        day = int(r["time"] // 86400 * 86400)
        if day >= today or day + 86400 > snapshot_time:
            continue
        times_by_day.setdefault(day, set()).add(r["time"])
        cur = days.get(day)
        if cur is None:
            days[day] = {"time": day, "open": r["open"], "high": r["high"],
                         "low": r["low"], "close": r["close"]}
        else:
            cur["high"] = max(cur["high"], r["high"])
            cur["low"] = min(cur["low"], r["low"])
            cur["close"] = r["close"]
    out = []
    for day in sorted(days):
        expected = providers.expected_last_bar_start(day, asset_class, calendar)
        if expected is None or int(expected) not in times_by_day.get(day, set()):
            continue
        out.append(days[day])
    return out


def _paper_account_candles(symbols, h1_candles: dict, quality: dict):
    """Closed bars per account timeframe for faithful SL/TP and time exits.

    d1_breakout is marked on closed daily bars (max hold 20 trading days),
    intraday on closed M15 bars (32 bars = 8h), the legacy accounts keep H1.
    Cached rows are admitted only when their bar end is <= snapshot fetched_at
    and the snapshot is fresh; otherwise D1 fails closed and M15 relies on the
    closed bars archived by the scanner loop. No timeframe guessing.
    """
    now = time.time()
    slot = int(now // 900 * 900)
    today = int(now // 86400 * 86400)
    d1: dict[str, list] = {}
    m15: dict[str, list] = {}
    for sym in symbols:
        rows_by_time: dict[int, dict] = {}
        cached15 = _candles_peek(sym, "15m", "60d")
        for r in _cache_final_rows(cached15, 900, now=now):
            if r["time"] < slot:
                rows_by_time[r["time"]] = r
        try:
            from liquidity_desk.data import bar_archive
            archived = bar_archive.load_archive(sym, "15m").get("rows") or []
            for r in _closed_ohlc_rows(archived):
                if r["time"] < slot and r["time"] + 900 <= now:
                    rows_by_time[r["time"]] = r
        except Exception:  # noqa: BLE001 — archive is additive, cache still works
            pass
        if rows_by_time:
            m15[sym] = [rows_by_time[t] for t in sorted(rows_by_time)]
        d1_rows = [r for r in _cache_final_rows(
            _candles_peek(sym, "1d", "6mo"), 86400, now=now) if r["time"] < today]
        if not d1_rows:
            cached_h1_6 = _candles_peek(sym, "1h", "6mo")
            snapshot_time = _cache_snapshot_time(cached_h1_6)
            if snapshot_time is not None:
                h1_6 = _cache_final_rows(cached_h1_6, 3600, now=now)
                try:
                    from liquidity_desk.data import providers
                    asset_class = ((cached_h1_6 or {}).get("asset_class")
                                   or providers.asset_class(sym))
                    calendar = providers.session_calendar(
                        (cached_h1_6 or {}).get("provider"), asset_class)
                except Exception:  # noqa: BLE001 — fall back to fail-closed default
                    asset_class, calendar = "unknown", None
                d1_rows = _daily_rows_from_h1(h1_6, today, snapshot_time,
                                              asset_class, calendar)
        if d1_rows:
            d1[sym] = d1_rows
    account_candles = {
        "d1_breakout": d1,
        "intraday": m15,
        "single_entry": h1_candles,
        "lot_acceleration": h1_candles,
    }
    account_timeframes = {
        "d1_breakout": "1d",
        "intraday": "15m",
        "single_entry": "1h",
        "lot_acceleration": "1h",
    }
    return account_candles, account_timeframes


def _paper_tick_once() -> dict:
    """One deterministic paper tick: cached bars → quality gate → auto → mark."""
    import liquidity_desk.trading.paper_engine as paper_engine
    with _paper_tick_lock:
        try:
            quality = {}
            candles = {}
            for sym in YAHOO_SYMBOLS:
                cached = _candles_peek(sym, "1h", "2mo")
                q = _paper_data_quality(sym, cached)
                quality[sym] = q
                if cached and q["ok"]:
                    candles[sym] = [bar for bar in cached.get("candles") or []
                                    if float(bar["time"]) <= q["bar_time"]]
            prices = _paper_prices()
            auto = _paper_auto_tick(quality, prices)
            account_candles, account_timeframes = _paper_account_candles(
                YAHOO_SYMBOLS, candles, quality)
            res = paper_engine.mark_to_bars(
                candles, prices, account="all",
                account_candles=account_candles,
                account_timeframes=account_timeframes)
            try:
                cross_source = _cross_source_report()
            except Exception as exc:  # noqa: BLE001 — diagnostic cannot kill a tick
                cross_source = {
                    "status": "error", "error": f"{type(exc).__name__}: {exc}",
                    "read_only": True, "production_change_allowed": False,
                    "affects_signal_logic": False, "affects_order_logic": False,
                }
            now = time.time()
            result = {
                **res,
                "ok": True,
                "ticked_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
                "data_quality": quality,
                "auto_lifecycle": auto,
                "cross_source": cross_source,
                "snapshot": paper_engine.snapshot(),
            }
            _last_paper_tick.update(
                at=now, error=None,
                ticked=int(_last_paper_tick.get("ticked", 0)) + 1)
            try:
                paper_samples.append_tick(result, path=PAPER_SAMPLES_PATH)
                _last_paper_tick["sample_error"] = None
            except Exception as exc:  # noqa: BLE001 — never lose a settled tick
                result["sample_error"] = f"{type(exc).__name__}: {exc}"
                _last_paper_tick["sample_error"] = result["sample_error"]
            return result
        except Exception as exc:  # noqa: BLE001 — honest state, endpoint still surfaces it
            _last_paper_tick.update(
                at=time.time(), error=f"{type(exc).__name__}: {exc}")
            raise


@app.post("/api/paper/tick")
def paper_tick():
    """Автономный тик: quality/integrity gate → opt-in process_signal → mark."""
    return _paper_tick_once()


@app.get("/api/paper/samples")
def paper_samples_route(limit: int = 20):
    """Накопленная выборка автономных paper-тиков (JSONL, новые сверху)."""
    return paper_samples.read_samples(path=PAPER_SAMPLES_PATH, limit=limit)


@app.get("/api/paper/samples/summary")
def paper_samples_summary_route():
    """Сводка накопленной выборки: тики, качество, WAIT, сигналы, ордера, PnL."""
    return paper_samples.summary(path=PAPER_SAMPLES_PATH)


def _paper_min_lot_hint(sym: str, body: object) -> dict | None:
    """Info-only deposit hint for a 0.01 lot; never changes Risk Engine veto."""
    if not isinstance(body, dict) or body.get("entry") is None or body.get("stop") is None:
        return None
    try:
        import liquidity_desk.core.sizing as sizing
        prices = dict(_paper_prices() or {})
        try:
            entry = float(body.get("entry"))
            if math.isfinite(entry) and entry > 0:
                prices[sym] = entry
        except (TypeError, ValueError, OverflowError):
            pass
        return sizing.min_lot_required_deposit(
            sym, body.get("entry"), body.get("stop"),
            risk_pct=body.get("risk_pct", 0.5), prices=prices)
    except (TypeError, ValueError, KeyError, OverflowError):
        return None


@app.post("/api/paper/validate")
def paper_validate(body: object = Body(...)):
    """Предпросмотр заявки без открытия: вето Risk Engine и расчёт лота."""
    import liquidity_desk.trading.paper_engine as paper_engine
    if not isinstance(body, dict):
        raise HTTPException(422, "body must be an object")
    sym = str(body.get("symbol") or "").upper()
    cached = _candles_peek(sym, "1h", "2mo") if sym in YAHOO_SYMBOLS else None
    quality = _paper_data_quality(sym, cached)
    if not quality["ok"]:
        return {"veto": True, "reason": f"качество данных: {quality['reason']}",
                "symbol": sym, "data_quality": quality}
    try:
        result = paper_engine.validate_order(
            paper_engine.load_state(), body, _paper_prices(),
            account=body.get("account"))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    hint = _paper_min_lot_hint(sym, body) if result.get("veto") else None
    return {**result, "data_quality": quality, "min_lot_required_deposit": hint}


@app.post("/api/paper/orders")
def paper_open(body: object = Body(...)):
    """Открыть вирт-ордер: явная заявка + авторитетный Risk Engine."""
    import liquidity_desk.trading.paper_engine as paper_engine
    if not isinstance(body, dict):
        raise HTTPException(422, "body must be an object")
    sym = str(body.get("symbol") or "").upper()
    cached = _candles_peek(sym, "1h", "2mo") if sym in YAHOO_SYMBOLS else None
    quality = _paper_data_quality(sym, cached)
    if not quality["ok"]:
        return {"ok": False, "veto": True,
                "reason": f"качество данных: {quality['reason']}",
                "data_quality": quality}
    prices = _paper_prices()
    if sym not in prices:
        return {"ok": False, "veto": True,
                "reason": "нет валидных цен закрытых H1-свечей для расчёта риска",
                "data_quality": quality}
    try:
        result = paper_engine.place_order(
            {**body, "data_quality": quality}, prices, account=body.get("account"))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    hint = _paper_min_lot_hint(sym, body) if not result.get("ok") else None
    return {**result, "data_quality": quality, "min_lot_required_deposit": hint}


@app.post("/api/paper/orders/{order_id}/cancel")
def paper_cancel(order_id: str, body: object = Body(default=None),
                 account: str | None = None):
    """Отменить pending-ордер (limit/stop) до исполнения."""
    import liquidity_desk.trading.paper_engine as paper_engine
    if body is not None and not isinstance(body, dict):
        raise HTTPException(422, "body must be an object")
    reason = "cancelled by owner"
    if isinstance(body, dict) and body.get("reason") is not None:
        raw = body.get("reason")
        if not isinstance(raw, str):
            raise HTTPException(422, "reason must be a string")
        reason = raw.strip()[:300] or reason
    result = paper_engine.cancel_order(order_id, reason, account=account)
    return result


@app.post("/api/paper/orders/{order_id}/close")
def paper_close(order_id: str, account: str | None = None):
    """Закрыть вирт-ордер по последнему закрытому H1-бару."""
    import liquidity_desk.trading.paper_engine as paper_engine
    try:
        if account is None:
            account, order = paper_engine.locate_order(order_id)
        else:
            account, order = account.strip().lower(), None
            state = paper_engine.load_state()
            order = next((o for o in paper_engine._account(state, account)["orders"]
                          if o.get("id") == order_id), None)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if order and order.get("status") == "open":
        sym = str(order.get("symbol") or "").upper()
        cached = _candles_peek(sym, "1h", "2mo") if sym in YAHOO_SYMBOLS else None
        quality = _paper_data_quality(sym, cached)
        if not quality["ok"]:
            return {"ok": False, "reason": f"качество данных: {quality['reason']}",
                    "data_quality": quality}
    else:
        quality = {"ok": False, "reason": "ордер отсутствует или уже закрыт"}
    result = paper_engine.close_order(order_id, _paper_prices(), account=account)
    return {**result, "data_quality": quality}


@app.get("/api/strategy/regime")
def strategy_regime(symbol: str):
    """Рыночный режим по закрытым H1-барам — только диагностика, не сигнал."""
    import liquidity_desk.trading.strategy_intelligence as si
    sym = symbol.strip().upper()
    if sym not in YAHOO_SYMBOLS:
        raise HTTPException(422, f"неизвестный символ: {sym}")
    cached = _candles_peek(sym, "1h", "2mo")
    quality = _paper_data_quality(sym, cached)
    if not quality["ok"]:
        return {"symbol": sym, "regime": "unknown",
                "reason": f"качество данных: {quality['reason']}",
                "diagnostic_only": True, "data_quality": quality}
    bars = [bar for bar in cached.get("candles") or []
            if float(bar["time"]) <= quality["bar_time"]]
    return {"symbol": sym, **si.classify_regime(bars), "data_quality": quality}


@app.get("/api/strategy/paper")
def strategy_paper():
    """Диагностика и сравнение paper-счетов без заявлений о прибыльности."""
    import liquidity_desk.trading.strategy_intelligence as si
    return si.compare_accounts()


@app.get("/strategy", response_class=HTMLResponse)
def strategy_page():
    """Strategy research dashboard (Phase 2): regime, degradation, quality, exposure."""
    return _page("strategy.html")


@app.get("/api/strategy/regime/detailed")
def strategy_regime_detailed(symbol: str):
    """Детальная диагностика режима (10 классов, heuristic confidence)."""
    import liquidity_desk.trading.strategy_research as sr
    sym = symbol.strip().upper()
    if sym not in YAHOO_SYMBOLS:
        raise HTTPException(422, f"неизвестный символ: {sym}")
    cached = _candles_peek(sym, "1h", "2mo")
    quality = _paper_data_quality(sym, cached)
    if not quality["ok"]:
        return {"symbol": sym, "regime": "unclear", "classified": False,
                "confidence": 0.0,
                "reason": f"качество данных: {quality['reason']}",
                "diagnostic_only": True, "data_quality": quality}
    bars = [bar for bar in cached.get("candles") or []
            if float(bar["time"]) <= quality["bar_time"]]
    detail = sr.classify_regime_detailed(bars)
    transitions = sr.regime_transitions(bars, window=120, step=40)
    return {"symbol": sym, **detail,
            "transitions": transitions["transitions"],
            "transition_windows": transitions["windows"],
            "data_quality": quality}


def _strategy_snapshots():
    import liquidity_desk.trading.paper_engine as paper_engine
    errors = []
    snaps = {}
    for name in ("single_entry", "lot_acceleration"):
        try:
            snaps[name] = paper_engine.snapshot(name)
        except Exception as exc:  # surfaced, not hidden
            snaps[name] = None
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
    return snaps["single_entry"], snaps["lot_acceleration"], errors


@app.get("/api/strategy/research")
def strategy_research():
    """Read-only Phase 2 research dashboard payload (never mutates state)."""
    import liquidity_desk.trading.strategy_intelligence as si
    import liquidity_desk.trading.strategy_research as sr
    single, lot, errors = _strategy_snapshots()
    out = {
        "paper_only": True, "budget_usd": 0.0,
        "production_change_allowed": False,
        "degradation": {
            "single_entry": sr.degradation_monitor(single),
            "lot_acceleration": sr.degradation_monitor(lot),
        },
        "entry_quality": {
            "single_entry": sr.entry_quality_report(single),
            "lot_acceleration": sr.entry_quality_report(lot),
        },
        "oracle_feedback": sr.oracle_feedback(single, lot,
                                              experiments=si.load_experiments()),
        "comparison": si.compare_accounts(single, lot),
        "limitations": [
            "Все метрики — paper/diagnostics; costs measured=false.",
            "Режим рынка и confidence — эвристика, не вероятность и не сигнал.",
            "Капитал-симуляция доступна только как offline функция без API.",
            "Production-стратегии и лимиты риска не изменяются.",
        ],
        "note": sr.NOTE,
    }
    try:
        out["governance"] = sr.load_governance()
        out["experiments"] = si.load_experiments()
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if errors:
        out["snapshot_errors"] = errors
    return out


@app.get("/api/scenario/diagnostics")
def scenario_diagnostics_api(refresh: bool = False):
    """Read-only bull/bear/neutral scenario diagnostics over the shared context.

    No second signal engine, no calibrated probabilities, no orders or capital.
    """
    import liquidity_desk.core.analysis_context as ac
    import liquidity_desk.core.scenario_diagnostics as sd
    try:
        with _thesis_lock:
            ctx = ac.request_context(force=refresh, record=False)
        return sd.build_scenario_diagnostics(ctx)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, str(exc))


@app.get("/api/strategy/degradation")
def strategy_degradation():
    """Strategy degradation monitor for both independent paper accounts."""
    import liquidity_desk.trading.strategy_research as sr
    single, lot, errors = _strategy_snapshots()
    out = {"paper_only": True,
           "degradation": {"single_entry": sr.degradation_monitor(single),
                           "lot_acceleration": sr.degradation_monitor(lot)},
           "production_change_allowed": False}
    if errors:
        out["snapshot_errors"] = errors
    return out


@app.get("/api/strategy/quality")
def strategy_quality():
    """Entry quality / calibration report from closed paper trades."""
    import liquidity_desk.trading.strategy_research as sr
    single, lot, errors = _strategy_snapshots()
    out = {"paper_only": True,
           "entry_quality": {"single_entry": sr.entry_quality_report(single),
                             "lot_acceleration": sr.entry_quality_report(lot)},
           "production_change_allowed": False}
    if errors:
        out["snapshot_errors"] = errors
    return out


@app.get("/api/strategy/exposure")
def strategy_exposure():
    """Aggregate open exposure in R units (advisory, does not hit Risk Engine)."""
    import liquidity_desk.trading.strategy_research as sr
    single, lot, errors = _strategy_snapshots()
    orders = []
    for snap in (single, lot):
        if isinstance(snap, dict):
            orders.extend(o for o in snap.get("orders") or []
                          if isinstance(o, dict) and o.get("status") == "open")
    out = {"paper_only": True, **sr.portfolio_exposure(orders)}
    if errors:
        out["snapshot_errors"] = errors
    return out


@app.get("/api/strategy/governance")
def strategy_governance():
    """Append-only research governance records (changes are never auto-activated)."""
    import liquidity_desk.trading.strategy_research as sr
    try:
        rows = sr.load_governance()
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return {"changes": rows, "production_change_allowed": False}


@app.post("/api/strategy/governance")
def strategy_governance_register(body: object = Body(...)):
    """Register a proposed strategy change record; active status is forbidden."""
    import liquidity_desk.trading.strategy_research as sr
    if not isinstance(body, dict):
        raise HTTPException(422, "body must be an object")
    result = sr.register_governance_change(body)
    if not result.get("ok"):
        raise HTTPException(422, result.get("reason") or "governance rejected")
    return result


@app.get("/api/strategy/experiments")
def strategy_experiments():
    """Append-only реестр paper-экспериментов."""
    import liquidity_desk.trading.strategy_intelligence as si
    try:
        rows = si.load_experiments()
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return {"experiments": rows}


@app.post("/api/strategy/experiments")
def strategy_experiment_register(body: object = Body(...)):
    """Зарегистрировать paper-эксперимент; HOLDOUT запрещён."""
    import liquidity_desk.trading.strategy_intelligence as si
    if not isinstance(body, dict):
        raise HTTPException(422, "body must be an object")
    result = si.register_experiment(
        str(body.get("experiment_id") or ""),
        strategy=str(body.get("strategy") or ""),
        hypothesis=str(body.get("hypothesis") or ""),
        params_fp=str(body.get("params_fp") or ""),
        split=str(body.get("split") or "paper"),
    )
    if not result.get("ok"):
        raise HTTPException(422, result.get("reason") or "experiment rejected")
    return result


@app.get("/api/venue-specs")
def venue_specs_status():
    """Read-only status of the opt-in venue specification layer."""
    import liquidity_desk.core.venue_specs as vs
    try:
        return vs.summary()
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.get("/api/provider-capabilities")
def provider_capabilities_route(intervals: str = "1h", symbols: str = "",
                                 mode: str = "readiness"):
    """Read-only provider x symbol x interval capability matrix (no network)."""
    import liquidity_desk.data.provider_capabilities as pc
    if mode not in ("readiness", "matrix"):
        raise HTTPException(422, "mode must be readiness or matrix")
    iv = tuple(x.strip() for x in intervals.split(",") if x.strip())
    syms = tuple(x.strip() for x in symbols.split(",") if x.strip()) or None
    try:
        if mode == "matrix":
            return pc.capability_matrix(symbols=syms, intervals=iv)
        return pc.readiness(symbols=syms, intervals=iv)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.get("/api/metrics")
def shared_metrics():
    """Shared deterministic metrics for paper orders and shadow observations."""
    import liquidity_desk.core.metrics as m
    import liquidity_desk.trading.paper_engine as paper_engine
    import liquidity_desk.trading.shadow_mode as shadow
    try:
        state = paper_engine.load_state()
        orders = list(state.get("orders") or [])
        for acct in (state.get("accounts") or {}).values():
            if isinstance(acct, dict):
                orders.extend(acct.get("orders") or [])
        equity = float(paper_engine.EQUITY_DEFAULT)
        equity_points = [{"equity": equity}]
        for o in orders:
            if o.get("status") == "closed" and m._num(o.get("pnl_usd")) is not None:
                equity += float(o["pnl_usd"])
                equity_points.append({"equity": round(equity, 2)})
        return m.combined_report(
            paper_orders=orders,
            shadow_observations=shadow.load_observations(),
            equity_points=equity_points,
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, str(exc))


@app.get("/api/lifecycle-comparison")
def lifecycle_comparison_route():
    """Read-only comparison of single_entry vs lot_acceleration paper ledgers."""
    import liquidity_desk.research.lifecycle_comparison as lc
    import liquidity_desk.trading.paper_engine as paper_engine
    try:
        return lc.compare_paper_accounts(paper_engine.load_state())
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, str(exc))


@app.get("/api/shadow-mode")
def shadow_mode_summary():
    """Observation-only shadow ledger summary (no orders, no capital)."""
    import liquidity_desk.trading.shadow_mode as shadow
    try:
        return shadow.summary()
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.get("/api/signal-registry")
def signal_registry_summary(limit: int = 20):
    """Append-only universal signal lifecycle registry (read-only summary)."""
    import liquidity_desk.core.signal_registry as reg
    try:
        records = reg.load_records()
        rows = list(records.values())[-max(1, min(int(limit), 100)):]
        return {**reg.summary(), "recent": rows[::-1]}
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.get("/api/signal-registry/{signal_id}")
def signal_registry_record(signal_id: str):
    """Full lifecycle of one signal, traceable to its immutable snapshot."""
    import liquidity_desk.core.signal_registry as reg
    try:
        record = reg.get_record(signal_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if record is None:
        raise HTTPException(404, "unknown signal_id")
    return record


@app.get("/api/research/results")
def research_results():
    """Append-only результаты offline research lab (paper-only, budget 0)."""
    import liquidity_desk.research.research_lab as lab
    try:
        rows = lab.load_results()
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return {"results": rows, "summary": lab.results_summary(rows)}


@app.get("/api/research/m15")
def research_m15(symbol: str | None = None, warm: bool = False, vembit: bool = False):
    """Read-only M15 entry research: impulse/range projection + strategy results.

    Uses only the local 15m cache (no network); a missing cache returns
    `no_cache` with a hint how to warm it via /api/chart. `vembit=1` adds
    the optional Vembit-style research layer (independent rules, no API or
    live connection); it is never wired to orders or alerts.
    """
    import liquidity_desk.core.heat as heat
    import liquidity_desk.research.m15_strategies as m15

    available = {
        name: {"title": spec["title"], "defaults": spec["defaults"],
               "source": spec["source"]}
        for name, spec in m15.STRATEGIES.items()
    }
    out = {
        "status": "ok", "read_only": True, "production_change_allowed": False,
        "available": available, "note": m15.NOTE,
        "costs": {"cost_r": 0.05, "measured": False, "source": "assumption"},
        "vembit": {"enabled": bool(vembit)},
    }
    layer = None
    if vembit:
        from liquidity_desk.research import vembit_layer
        layer = vembit_layer
        out["vembit"] = {**vembit_layer.metadata(), "enabled": True}
    if not symbol:
        out["note"] = "pass symbol=<SYMBOL> to run M15 projection and strategy checks"
        return out
    sym = symbol.strip().upper()
    if not heat.SYMBOL_RE.match(sym):
        raise HTTPException(422, "invalid symbol")
    cached = _candles_peek(sym, "15m", "60d")
    if not cached and warm:
        try:
            cached = _candles_get(sym, "15m", "60d")
        except Exception as exc:
            raise HTTPException(502, f"data fetch failed (15m): {exc}") from exc
    bars = (cached or {}).get("candles") or []
    if not bars:
        out.update({
            "status": "no_cache", "symbol": sym,
            "note": ("M15 cache missing; open /api/chart?symbol=" + sym
                     + "&interval=15m&range=60d to warm it, then retry."),
        })
        return out
    try:
        projection = m15.intraday_projection(bars)
        runs = m15.backtest_all(bars, cost_r=0.05)
        if layer is not None:
            runs.update(m15.backtest_all(bars, cost_r=0.05,
                                         registry=layer.VEMBIT_STRATEGIES))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    def _result(name: str, res: dict, layer_name: str) -> dict:
        return {
            "layer": layer_name,
            "title": res["title"], "source": res["source"],
            "params": res["params"], "summary": res["summary"],
            "events_count": len(res["events"]),
            "last_event": res["events"][-1] if res["events"] else None,
            "last_trade": res["trades"][-1] if res["trades"] else None,
        }

    core_names = set(m15.STRATEGIES)
    out.update({
        "symbol": sym, "bars": len(bars),
        "fetched_at": cached.get("fetched_at"),
        "provider": cached.get("provider"),
        "projection": projection,
        "results": {
            name: _result(name, res, "core" if name in core_names else "vembit")
            for name, res in runs.items()
        },
    })
    return out


@app.get("/research", response_class=HTMLResponse)
def research_page():
    """Autonomous Research Lab: read-only overview, proposals, audit."""
    return _page("research.html")


@app.get("/api/research/overview")
def research_overview():
    """Research Overview: evidence, hypotheses, experiments, proposals, audit.

    Read-only: paper snapshots are loaded only for diagnostics, never mutated.
    """
    import liquidity_desk.research.research_orchestrator as orch
    import liquidity_desk.trading.paper_engine as paper_engine
    snapshot_error = None
    try:
        single = paper_engine.snapshot("single_entry")
        lot = paper_engine.snapshot("lot_acceleration")
    except Exception as exc:  # surfaced, not hidden
        single = lot = None
        snapshot_error = f"{type(exc).__name__}: {exc}"
    try:
        data = orch.build_overview(single, lot)
    except (ValueError, OSError) as exc:
        raise HTTPException(422, str(exc))
    if snapshot_error:
        data["snapshot_error"] = snapshot_error
    return data


@app.post("/api/research/control")
def research_control(body: object = Body(...)):
    """Pause/resume future research cycles (explicit operator control, audited)."""
    import liquidity_desk.research.research_orchestrator as orch
    if not isinstance(body, dict) or not isinstance(body.get("paused"), bool):
        raise HTTPException(422, "paused must be boolean")
    try:
        payload = orch.set_research_paused(
            body["paused"], str(body.get("reason") or ""))
        orch.append_audit(
            "control_paused" if body["paused"] else "control_resumed",
            {"reason": payload.get("reason") or ""})
    except (ValueError, OSError) as exc:
        raise HTTPException(422, str(exc))
    return {"ok": True, **payload}


# ── Remaining menu views: read-only views of stored facts, no new signals ──


VALIDATION_STALE_HOURS = 14 * 24
ENTRY_SCORE_MIN_SAMPLE = 10
ENTRY_SCORE_BUCKETS = (
    (0, 39, "0-39"),
    (40, 59, "40-59"),
    (60, 69, "60-69"),
    (70, 84, "70-84"),
    (85, 100, "85-100"),
)


def _age_hours(iso) -> float | None:
    if not iso:
        return None
    try:
        then = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if then.tzinfo is None:
            then = then.replace(tzinfo=timezone.utc)
        return round((datetime.now(timezone.utc) - then).total_seconds() / 3600, 1)
    except (TypeError, ValueError):
        return None


def _read_alerts_log(path: Path) -> list[dict]:
    rows = []
    try:
        if not path.is_file():
            return rows
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    except OSError:
        pass
    return rows


def _validation_report_summary(report: dict | None) -> dict:
    """Краткая выжимка из отчёта F9/F9b; без пересчёта и без выводов."""
    if not isinstance(report, dict) or not report:
        return {"status": "no_report"}
    generated = report.get("generated")
    age = _age_hours(generated)
    verdict = report.get("verdict") if isinstance(report.get("verdict"), dict) else {}
    kill = report.get("kill_summary") if isinstance(report.get("kill_summary"), dict) else {}
    go = report.get("go_summary") if isinstance(report.get("go_summary"), dict) else {}
    h70 = report.get("h70") if isinstance(report.get("h70"), dict) else {}
    costs = report.get("costs") if isinstance(report.get("costs"), dict) else {}
    look = report.get("lookahead") if isinstance(report.get("lookahead"), dict) else {}
    surv = report.get("survivorship") if isinstance(report.get("survivorship"), dict) else {}
    killed_cells = kill.get("killed_cells")
    alive_cells = kill.get("alive_cells")
    killed_count = kill.get("killed_count")
    alive_count = kill.get("alive_count")
    if killed_count is None and isinstance(killed_cells, list):
        killed_count = len(killed_cells)
    if alive_count is None and isinstance(alive_cells, list):
        alive_count = len(alive_cells)
    return {
        "status": "ok",
        "generated": generated,
        "age_hours": age,
        "stale": age is None or age > VALIDATION_STALE_HOURS,
        "schema_version": report.get("schema_version"),
        "cells_count": report.get("cells_count"),
        "verdict": verdict,
        "go_count": go.get("go_count", 0),
        "go_criterion": go.get("criterion"),
        "killed_count": killed_count,
        "alive_count": alive_count,
        "h70": {"status": h70.get("status"), "verdict": h70.get("verdict"),
                "confirmed": h70.get("confirmed"),
                "hypothesis": h70.get("hypothesis")},
        "costs": {"source": costs.get("source"), "measured": costs.get("measured"),
                  "note": costs.get("note")},
        "lookahead_passed": look.get("all_passed"),
        "survivorship_passed": surv.get("passed"),
        "targets": report.get("targets"),
    }


@app.get("/diagnostics", response_class=HTMLResponse)
def diagnostics_page():
    """Read-only consolidated view of local diagnostic APIs (no network)."""
    return _page("diagnostics.html")


@app.get("/validation", response_class=HTMLResponse)
def validation_page():
    """DEV→OOS→HOLDOUT: grid-таблица, гейты и отчёты F9/F9b."""
    return _page("validation.html")


@app.get("/api/validation")
def validation_data():
    import liquidity_desk.core.trading_gates as trading_gates
    grid = _read_json("reports/backtest_grid.json")
    grid = grid if isinstance(grid, dict) else {}
    table = _validation_table()
    grid_age = _age_hours(grid.get("generated")) if grid else None
    gates = trading_gates.status()
    rows = {}
    for sym, item in table.items():
        row = dict(item)
        gate = gates.get(sym) or {}
        override = trading_gates.holdout_override(sym)
        row["gate_enabled"] = gate.get("enabled")
        row["gate_reason"] = gate.get("reason")
        row["override"] = ({"enabled": True, "reason": override[1]} if override else None)
        rows[sym] = row
    f9 = _validation_report_summary(_read_json("reports/f9_validation_report.json"))
    f9b = _validation_report_summary(_read_json("reports/f9b_validation_report.json"))
    has_any = bool(rows) or f9.get("status") == "ok" or f9b.get("status") == "ok"
    return {
        "status": "ok" if has_any else "empty",
        "grid": {
            "generated": grid.get("generated"),
            "age_hours": grid_age,
            "stale": grid_age is None or grid_age > VALIDATION_STALE_HOURS,
            "symbols": rows,
        },
        "gates": gates,
        "f9": f9,
        "f9b": f9b,
        "note": ("DEV→OOS→HOLDOUT: протокол и отчёты F9/F9b. Издержки — оценка "
                 "(measured=false); доходность не заявляется; override показан отдельно."),
    }


@app.get("/replay", response_class=HTMLResponse)
def replay_page():
    """Walk-forward/Replay: отчёты реплея и walk-forward из setups."""
    return _page("replay.html")


@app.get("/api/replay")
def replay_data():
    report = _read_json("var/replay_report.json")
    pnl = _read_json("var/replay_pnl_report.json")
    setups = _read_json("reports/setups_backtest_report.json")
    setups = setups if isinstance(setups, dict) else {}
    walk_forward = []
    for sym, kinds in (setups.get("symbols") or {}).items():
        if not isinstance(kinds, dict):
            continue
        for kind, block in kinds.items():
            if not isinstance(block, dict):
                continue
            wf = block.get("walk_forward") or {}
            if not isinstance(wf, dict):
                continue
            windows = wf.get("windows")
            if not isinstance(windows, list) or not windows:
                continue
            walk_forward.append({
                "symbol": sym,
                "kind": kind,
                "n_windows": len(windows),
                "windows": windows,
                "oos_summary": wf.get("oos_summary") or {},
            })
    report_ok = (isinstance(report, dict) and bool(report)
                 and report.get("status") != "no_report")
    pnl_ok = (isinstance(pnl, dict) and bool(pnl)
              and pnl.get("status") != "no_report")
    return {
        "status": "ok" if report_ok or pnl_ok or walk_forward else "no_report",
        "replay": report if report_ok else None,
        "pnl": pnl if pnl_ok else None,
        "walk_forward": walk_forward,
        "costs": setups.get("costs") or {},
        "multiple_testing": setups.get("multiple_testing") or {},
        "note": ("Walk-forward/Replay — исторические прогоны и сохранённые отчёты. "
                 "Издержки оценочные (measured=false); это не живая доходность."),
    }


@app.get("/verdicts", response_class=HTMLResponse)
def verdicts_page():
    """Вердикты+Brier: сводка журнала вердиктов и калибровка Brier."""
    return _page("verdicts.html")


@app.get("/api/verdicts-brier")
def verdicts_brier_data(limit: int = 30):
    import liquidity_desk.core.verdict_log as verdict_log
    import liquidity_desk.trading.calibration as calibration
    lim = max(1, min(int(limit), 100))
    listing = verdict_log.list_records(lim)
    live = calibration.report(include_replay=False).get("live") or {}
    recent = []
    for rec in listing.get("records") or []:
        syms_brief = {}
        for sym, item in (rec.get("symbols") or {}).items():
            if not isinstance(item, dict):
                continue
            hourly = item.get("hourly_outcome") or {}
            scenario = item.get("scenario_outcome") or {}
            syms_brief[sym] = {
                "bias": item.get("bias"),
                "ai_verdict": item.get("ai_verdict"),
                "conviction": item.get("ai_conviction", item.get("conviction")),
                "direction_status": hourly.get("status"),
                "direction_hit": hourly.get("direction_hit"),
                "bias_return_pct": hourly.get("bias_return_pct"),
                "scenario_realized": scenario.get("realized_class"),
                "brier_score": item.get("brier_score"),
            }
        recent.append({
            "id": rec.get("id"),
            "record_type": rec.get("record_type"),
            "created_at": rec.get("created_at"),
            "forecast_at": rec.get("forecast_at"),
            "model": rec.get("model"),
            "source": rec.get("source"),
            "symbols_count": len(syms_brief),
            "symbols": syms_brief,
        })
    return {
        "status": "ok" if listing.get("count") else "empty",
        "count": listing.get("count") or 0,
        "assistant_count": listing.get("assistant_count") or 0,
        "horizons": listing.get("horizons") or [],
        "summary": listing.get("summary") or {},
        "ai_summary": listing.get("ai_summary") or {},
        "abstention_summary": listing.get("abstention_summary") or {},
        "forecast_maturity": listing.get("forecast_maturity") or {},
        "brier": live.get("brier") or {},
        "scenario": live.get("scenario") or {},
        "direction": live.get("direction") or {},
        "zones": live.get("zones") or {},
        "reliability": live.get("reliability") or {},
        "meta": live.get("meta") or {},
        "recent": recent,
        "note": ("Вердикты и Brier считаются только по размеченным записям журнала; "
                 "ожидающие исходы не входят в n. Это не вероятность прибыли."),
    }


def _entry_score_readiness(advices_dir: Path | None = None) -> dict:
    """Честная готовность калибровки entry_score по var/advices.

    В архиве advice-файлов сейчас только текст совета; поля исхода нет,
    поэтому пар scored-advice + outcome невозможен без forward-демо/MT5.
    """
    directory = advices_dir if advices_dir is not None else (HERE / "var" / "advices")
    scored = []
    files = 0
    try:
        if directory.is_dir():
            for path in sorted(directory.glob("advice_*.md")):
                try:
                    parsed = _parse_advice(path.read_text(encoding="utf-8"))
                except OSError:
                    continue
                files += 1
                score = parsed.get("entry_score")
                if isinstance(score, int) and not isinstance(score, bool) and 0 <= score <= 100:
                    scored.append(score)
    except OSError:
        pass
    buckets = []
    for low, high, label in ENTRY_SCORE_BUCKETS:
        observed = sum(1 for score in scored if low <= score <= high)
        buckets.append({
            "bucket": label,
            "scored_advices": observed,
            "graded_n": 0,
            "wins": 0,
            "winrate_pct": None,
            "avg_r": None,
            "low_data": True,
        })
    return {
        "status": "no_data",
        "source": "var/advices",
        "advices_dir_present": directory.is_dir(),
        "advice_files": files,
        "scored_advices": len(scored),
        "graded_pairs": 0,
        "min_sample": ENTRY_SCORE_MIN_SAMPLE,
        "buckets": buckets,
        "reason": ("нет пар entry_score → размеченный исход: var/advices хранит только текст "
                   "совета, forward-демо/MT5 (F1) недоступен. Калибровка не заявляется."),
    }


@app.get("/calibration", response_class=HTMLResponse)
def calibration_page():
    """Калибровка entry_score: готовность архива + live-калибровка Brier."""
    return _page("calibration.html")


@app.get("/api/calibration/entry-score")
def calibration_entry_score():
    import liquidity_desk.trading.calibration as calibration
    try:
        live = calibration.report(include_replay=False).get("live") or {}
        live_error = None
    except Exception as exc:  # noqa: BLE001 — страница готовности не должна падать
        live = {}
        live_error = f"{type(exc).__name__}: {exc}"
    entry_score = _entry_score_readiness()
    return {
        "status": "ok",
        "entry_score": entry_score,
        "live": live,
        "live_error": live_error,
        "note": ("entry_score пока не калибруем: нужны сохранённые советы с исходом. "
                 "Справа/ниже — только то, что уже измерено по журналу вердиктов."),
    }


@app.get("/plans", response_class=HTMLResponse)
def plans_page():
    """Планы: условные планы последнего прогноза и открытые записи журналов."""
    return _page("plans.html")


@app.get("/api/plans")
def plans_data():
    import liquidity_desk.core.ui_journal as ui_journal
    import liquidity_desk.core.verdict_log as verdict_log
    import liquidity_desk.trading.projection as projection
    from liquidity_desk.trading.conditional_plan import attach_plans
    record = verdict_log.latest_assistant_forecast()
    forecast = None
    rows = []
    proj = None
    if isinstance(record, dict) and record:
        enriched = attach_plans(record)
        forecast = {
            "id": record.get("id"),
            "created_at": record.get("created_at"),
            "forecast_at": record.get("forecast_at"),
            "horizon_hours": record.get("forecast_horizon_hours"),
            "model": record.get("model"),
            "source": record.get("source"),
        }
        for sym, item in (enriched.get("symbols") or {}).items():
            if not isinstance(item, dict):
                continue
            rows.append({
                "symbol": sym,
                "bias": item.get("bias"),
                "ai_verdict": item.get("ai_verdict"),
                "ai_conviction": item.get("ai_conviction", item.get("conviction")),
                "engine_signal": item.get("engine_signal"),
                "entry": item.get("entry"),
                "sl": item.get("sl"),
                "tp": item.get("tp"),
                "veto": item.get("veto"),
                "kill_zone": item.get("kill_zone"),
                "holdout_ok": item.get("holdout_ok"),
                "conditional_plan": item.get("conditional_plan"),
                "addons_allowed": item.get("addons_allowed"),
            })
        proj_raw = projection.build_projection(record)
        entries = []
        for sym, prow in (proj_raw.get("symbols") or {}).items():
            if not isinstance(prow, dict):
                continue
            for ent in prow.get("conditional_entries") or []:
                if isinstance(ent, dict):
                    entries.append({**ent, "symbol": sym})
        proj = {
            "forecast_id": proj_raw.get("forecast_id"),
            "created_at": proj_raw.get("created_at"),
            "horizon_at": proj_raw.get("horizon_at"),
            "note": proj_raw.get("note"),
            "entries": entries,
        }
    legacy = _read_json("var/journal.json")
    legacy_rows = legacy if isinstance(legacy, list) else []
    journal_open = [
        dict(r) for r in legacy_rows
        if isinstance(r, dict) and r.get("status") != "closed"
    ]
    uj = ui_journal.payload()
    ui_open = [
        dict(r) for r in (uj.get("entries") or [])
        if isinstance(r, dict) and r.get("status") != "closed"
    ]
    counts = {
        "forecast_plans": len(rows),
        "projection_entries": len((proj or {}).get("entries") or []),
        "journal_open": len(journal_open),
        "ui_journal_open": len(ui_open),
    }
    return {
        "status": "ok" if (rows or journal_open or ui_open) else "empty",
        "forecast": forecast,
        "plans": rows,
        "projection": proj,
        "journal_open": journal_open,
        "ui_journal_open": ui_open,
        "counts": counts,
        "note": ("Условные планы из последнего прогноза и журналов; не ордера и не сигнал. "
                 "Actionable только при holdout и без вето."),
    }


@app.get("/closed", response_class=HTMLResponse)
def closed_page():
    """Закрытые: закрытые записи бумажного терминала и журналов."""
    return _page("closed.html")


@app.get("/api/closed")
def closed_data():
    import liquidity_desk.core.ui_journal as ui_journal
    import liquidity_desk.trading.paper_engine as paper_engine
    paper = paper_engine.snapshot()
    paper_closed = [
        o for o in (paper.get("orders") or [])
        if isinstance(o, dict) and o.get("status") == "closed"
    ]
    uj = ui_journal.payload()
    ui_closed = [
        e for e in (uj.get("entries") or [])
        if isinstance(e, dict) and e.get("status") == "closed"
    ]
    legacy = _read_json("var/journal.json")
    legacy_rows = legacy if isinstance(legacy, list) else []
    legacy_closed = [
        r for r in legacy_rows
        if isinstance(r, dict) and r.get("status") == "closed"
    ]
    signals = _read_json("var/signals_log.json")
    sig_rows = signals.get("signals") if isinstance(signals, dict) else []
    sig_closed = [
        r for r in (sig_rows or [])
        if isinstance(r, dict) and r.get("status") in ("win", "loss")
    ]
    total = len(paper_closed) + len(ui_closed) + len(legacy_closed)
    return {
        "status": "ok" if (total or sig_closed) else "empty",
        "paper": {"closed": paper_closed, "stats": paper.get("stats") or {}},
        "ui_journal": {"closed": ui_closed, "stats": uj.get("stats") or {}},
        "legacy_journal": {
            "closed": legacy_closed,
            "open": sum(1 for r in legacy_rows
                        if isinstance(r, dict) and r.get("status") != "closed"),
        },
        "graded_signals": sig_closed,
        "counts": {
            "closed_trades": total,
            "paper": len(paper_closed),
            "ui_journal": len(ui_closed),
            "legacy_journal": len(legacy_closed),
            "graded_signals": len(sig_closed),
        },
        "note": ("Закрытые записи из paper_engine, ui_journal и var/journal.json; "
                 "сигналы с исходом — не сделки. Брокерской истории нет."),
    }


def _export_rows(kind: str) -> tuple[list, str]:
    if kind == "journal":
        import liquidity_desk.core.ui_journal as ui_journal
        return ui_journal.payload().get("entries") or [], "ui-journal"
    if kind == "paper":
        import liquidity_desk.trading.paper_engine as paper_engine
        return paper_engine.snapshot().get("orders") or [], "paper-orders"
    if kind == "signals":
        data = _read_json("var/signals_log.json")
        rows = data.get("signals") if isinstance(data, dict) else []
        return rows or [], "signals-log"
    if kind == "alerts":
        import liquidity_desk.trading.alerts as alerts
        return _read_alerts_log(alerts.LOG_PATH), "alerts-log"
    raise HTTPException(404, f"unknown export: {kind}")


def _rows_to_csv(rows: list) -> str:
    import csv
    import io
    if not isinstance(rows, list) or not rows:
        return ""
    keys: list[str] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in row:
            if key not in seen:
                seen.add(key)
                keys.append(str(key))
    if not keys:
        return ""
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=keys, extrasaction="ignore",
                            lineterminator="\n")
    writer.writeheader()
    for row in rows:
        if not isinstance(row, dict):
            row = {"value": row}
        clean = {}
        for key in keys:
            val = row.get(key)
            if isinstance(val, (dict, list)):
                val = json.dumps(val, ensure_ascii=False)
            clean[key] = "" if val is None else val
        writer.writerow(clean)
    return out.getvalue()


EXPORT_KINDS = (
    ("journal", "Журнал планов"),
    ("paper", "Вирт-ордера"),
    ("signals", "Журнал сигналов"),
    ("alerts", "Лог алертов"),
)


@app.get("/export", response_class=HTMLResponse)
def export_page():
    """Экспорт: локальные записи как есть, JSON/CSV."""
    return _page("export.html")


@app.get("/api/export")
def export_manifest():
    kinds = []
    for key, label in EXPORT_KINDS:
        rows, _stem = _export_rows(key)
        kinds.append({
            "key": key,
            "label": label,
            "count": len(rows),
            "formats": ["json", "csv"],
            "json": f"/api/export/{key}?format=json",
            "csv": f"/api/export/{key}?format=csv",
        })
    return {
        "status": "ok",
        "kinds": kinds,
        "note": ("Экспорт локальных записей как есть; брокерских данных и секретов нет. "
                 "Пустой список — честный 0 записей."),
    }


@app.get("/api/export/{kind}")
def export_file(kind: str, format: str = "json"):
    fmt = str(format).lower()
    if fmt not in ("json", "csv"):
        raise HTTPException(422, "format must be json or csv")
    rows, stem = _export_rows(kind)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    if fmt == "json":
        content = json.dumps(rows, ensure_ascii=False, indent=2)
        media = "application/json; charset=utf-8"
    else:
        content = _rows_to_csv(rows)
        media = "text/csv; charset=utf-8"
    filename = f"liquidity-desk_{stem}_{stamp}.{fmt}"
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/capital", response_class=HTMLResponse)
def capital_page():
    """Капитал и риск: лимиты, размер счёта, издержки, гейты."""
    return _page("capital.html")


@app.get("/api/capital")
def capital_data():
    import liquidity_desk.core.risk_guard as risk_guard
    import liquidity_desk.core.sizing as sizing
    import liquidity_desk.core.trading_gates as trading_gates
    import liquidity_desk.trading.paper_engine as paper_engine
    rules = risk_guard.load_rules()
    limits = sizing.load_limits()
    costs_raw = _read_json("config/costs.json")
    costs_raw = costs_raw if isinstance(costs_raw, dict) else {}
    meta = costs_raw.get("_meta") if isinstance(costs_raw.get("_meta"), dict) else {}
    paper = paper_engine.snapshot()
    alerts_cfg = _read_json("config/alerts_config.json")
    alerts_cfg = alerts_cfg if isinstance(alerts_cfg, dict) else {}
    positions = _read_json("var/positions.json")
    pos_count = len(positions) if isinstance(positions, (list, dict)) else 0
    return {
        "status": "ok",
        "risk_guard": rules,
        "sizing": limits,
        "costs": {
            "source": meta.get("source"),
            "measured": meta.get("measured"),
            "date": meta.get("date"),
            "note": meta.get("note"),
            "defaults": costs_raw.get("defaults") or {},
            "symbols": costs_raw.get("symbols") or {},
        },
        "paper": {
            "equity": paper.get("equity"),
            "cash": paper.get("cash"),
            "initial_equity": paper.get("initial_equity"),
            "realized_pnl": paper.get("realized_pnl"),
            "realized_r": paper.get("realized_r"),
            "stats": paper.get("stats") or {},
        },
        "alerts_frame": {
            "equity": alerts_cfg.get("equity"),
            "risk_pct": alerts_cfg.get("risk_pct"),
        },
        "gates": trading_gates.status(),
        "open_positions": pos_count,
        "note": ("Лимиты риска и размер счёта из конфигов; доходность не заявляется, "
                 "costs measured=false."),
    }


@app.get("/alerts", response_class=HTMLResponse)
def alerts_page():
    """Алерты: что двухстадийный алертер записал в alerts_log.jsonl."""
    return _page("alerts.html")


if __name__ == "__main__":
    # Хост и порт — из окружения, но по умолчанию только localhost: дашборд
    # без аутентификации, а /api/ledger/record пишет в журнал. Выставить
    # LD_HOST=0.0.0.0 — значит отдать возможность менять журнал любому устройству
    # в той же wifi-сети; публичный туннель без токена опаснее вдвойне.
    host = os.environ.get("LD_HOST", "127.0.0.1")
    port = int(os.environ.get("LD_PORT", "8000"))
    uvicorn.run(app, host=host, port=port, log_level="warning")
