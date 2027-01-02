"""hypothesis_data.py — единый point-in-time слой баров, издержек и фандинга
для движка гипотез (конвейер гипотез).

Что гарантирует модуль:
  * ``load_bars(symbol, tf, allow_network=True, refresh=False)`` возвращает
    ТОЛЬКО ЗАКРЫТЫЕ на момент вызова бары (``time + tf_seconds <= now``) в UTC,
    отсортированные по времени, без дублей, с проверенной OHLC-геометрией.
    Бары лево-помеченные: ``time`` — открытие бара. D1 нормализуется к 00:00
    UTC; H4 строится агрегацией H1 по UTC-бакетам 4ч (не качается отдельно).
  * Пропуски не заполняются и не выдумываются: они только считаются в
    ``hygiene`` (``missing_bars``, ``max_gap_hours``, ``gaps_over_3d``).
  * Гигиена отбрасывает: невалидные/нечисловые OHLC, нулевой диапазон
    (high == low), дубликаты (остаётся последний), невыровненные интрадей-бары
    (time % tf != 0), выходные D1 для не-крипты, формирующийся бар.
  * H4 из H1: для крипты (24/7) неполный 4ч-бакет (<4 H1-баров) отбрасывается
    как пропуск данных; для FX/XAU/DAX частичные бакеты на краях сессии
    сохраняются (реальные неполные часы торгов), формирующийся бакет
    отбрасывается всегда.
  * Кэш: ``var/hyp_cache/{SYMBOL}_{tf}.json`` (переопределяется env
    ``LD_HYP_CACHE_DIR`` или аргументом ``cache_dir``). ``refresh=False`` при
    наличии кэша отдаёт его без сети; ``refresh=True`` докачивает историю и
    сливает с кэшем (новые строки перекрывают старые по времени);
    ``allow_network=False`` никогда не ходит в сеть и работает по кэшу,
    архиву ``var/history`` (data/bar_archive.py) и кэшу контекста
    ``var/desk_cache`` (desk/context.py, только чтение).
  * Источники сети: Yahoo через data/providers.py (там уже есть повторы,
    ротация query1/query2, backoff и уважение 429/Retry-After). D1 — максимально
    длинная доступная история (range=50y, на практике 20-35 лет, где есть);
    H1 — до ~730 дней (range=2y через цепочку провайдеров); 15m — 60d.
  * ``hypothesis_cost_r`` — обёртка над core.costs.cost_r (не меняет его) плюс
    аддитивная модель ``execution="maker_both"`` (maker_both_v1 как в
    desk/experiments.py: 0.5*commission + 0.5*spread + swap + slippage).
  * ``funding_history`` — публичная история фандинга Binance fapi для крипты
    (BTCUSD -> BTCUSDT, ETHUSD -> ETHUSDT и др.), best-effort с кэшем; для
    FX/XAU/DAX возвращает [] без сети; при ошибке сети отдаёт кэш или [].
  * ``data_report`` — покрытие по 10 символам и 4 ТФ из кэша (без сети).

Модуль не меняет core/costs.py, data/providers.py, data/bar_archive.py и
desk/context.py — только читает/импортирует их.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import random
import time
from pathlib import Path
from typing import Any

import requests

from liquidity_desk.core.progress import http_timeout

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CACHE_DIR = ROOT / "var" / "hyp_cache"
DEFAULT_ARCHIVE_DIR = ROOT / "var" / "history"
DEFAULT_CONTEXT_CACHE_DIR = ROOT / "var" / "desk_cache"
CACHE_DIR_ENV = "LD_HYP_CACHE_DIR"

TIMEFRAMES = ("15m", "1h", "4h", "1d")
TF_SECONDS = {"15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
CACHE_SCHEMA = "hyp_bars_v1"
FUNDING_SCHEMA = "hyp_funding_v1"

HTTP_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
HTTP_TIMEOUT = 15
HTTP_ATTEMPTS = 3
HTTP_BACKOFF_BASE = 0.4
HTTP_BACKOFF_MAX = 4.0
HTTP_RETRY_AFTER_CAP = 10.0

FUNDING_URL = "https://fapi.binance.com/fapi/v1/fundingRate"
FUNDING_LIMIT = 1000
FUNDING_MAX_PAGES = 20
FUNDING_INTERVAL = 8 * 3600
FUNDING_HTTP_ATTEMPTS = 3
FUNDING_PAIRS = {
    "BTCUSD": "BTCUSDT",
    "ETHUSD": "ETHUSDT",
    "XRPUSD": "XRPUSDT",
    "SOLUSD": "SOLUSDT",
    "BNBUSD": "BNBUSDT",
    "DOGEUSD": "DOGEUSDT",
    "LTCUSD": "LTCUSDT",
    "ADAUSD": "ADAUSDT",
    "AVAXUSD": "AVAXUSDT",
    "LINKUSD": "LINKUSDT",
    "DOTUSD": "DOTUSDT",
    "BCHUSD": "BCHUSDT",
}


# ── общие хелперы ───────────────────────────────────────────────────────────
def _iso(ts: Any) -> str | None:
    if ts is None:
        return None
    try:
        val = float(ts)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val <= 0:
        return None
    return dt.datetime.fromtimestamp(val, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value: Any) -> dt.datetime | None:
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=dt.timezone.utc) if value.tzinfo is None \
            else value.astimezone(dt.timezone.utc)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not math.isfinite(float(value)):
            return None
        return dt.datetime.fromtimestamp(float(value), dt.timezone.utc)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _now_ts(now: Any = None) -> float:
    if now is None:
        return time.time()
    if isinstance(now, (int, float)) and not isinstance(now, bool):
        if math.isfinite(float(now)) and float(now) > 0:
            return float(now)
        return time.time()
    parsed = _parse_iso(now)
    return parsed.timestamp() if parsed is not None else time.time()


def cache_dir(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(CACHE_DIR_ENV, "").strip()
    return Path(env) if env else DEFAULT_CACHE_DIR


def _norm_tf(tf: str) -> str:
    value = str(tf or "").strip().lower()
    if value not in TIMEFRAMES:
        raise ValueError(f"неизвестный таймфрейм: {tf!r} (ожидается один из {TIMEFRAMES})")
    return value


def _symbol_meta(symbol: str) -> tuple[str, dict]:
    from liquidity_desk.core.symbols import SYMBOLS
    sym = str(symbol or "").strip().upper()
    meta = SYMBOLS.get(sym)
    if meta is None:
        raise ValueError(f"неизвестный символ: {symbol!r} (ожидается один из {sorted(SYMBOLS)})")
    return sym, meta


def _cache_path(symbol: str, tf: str, base: Path | None = None) -> Path:
    sym = str(symbol or "").strip().upper()
    if not sym or not sym.replace("_", "").isalnum():
        raise ValueError("bad symbol")
    tf = _norm_tf(tf)
    return cache_dir(base) / f"{sym}_{tf}.json"


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{time.time_ns()}")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


# ── гигиена баров ───────────────────────────────────────────────────────────
def _parse_bar(row: Any) -> dict | None:
    if not isinstance(row, dict):
        return None
    raw_t = row.get("time")
    if isinstance(raw_t, str):
        parsed = _parse_iso(raw_t)
        if parsed is None:
            return None
        t = int(parsed.timestamp())
    else:
        try:
            t_val = float(raw_t)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(t_val):
            return None
        t = int(t_val)
    if t > 10_000_000_000:  # миллисекунды → секунды
        t //= 1000
    if t <= 0:
        return None
    try:
        o = float(row["open"])
        h = float(row["high"])
        low = float(row["low"])
        c = float(row["close"])
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) and v > 0 for v in (o, h, low, c)):
        return None
    if h < low or h < max(o, c) or low > min(o, c):
        return None
    try:
        v = float(row.get("volume", 0.0) or 0.0)
    except (TypeError, ValueError):
        v = 0.0
    if not math.isfinite(v) or v < 0:
        v = 0.0
    return {"time": t, "open": o, "high": h, "low": low, "close": c, "volume": v}


def sanitize_bars(rows: Any, tf: str, *, now_ts: Any = None,
                  crypto: bool = False) -> tuple[list[dict], dict]:
    """Почистить бары, не выдумывая пропуски; вернуть (clean_rows, hygiene)."""
    tf = _norm_tf(tf)
    step = TF_SECONDS[tf]
    now_val = _now_ts(now_ts)
    stats: dict[str, Any] = {
        "rows_raw": len(rows) if isinstance(rows, list) else 0,
        "removed_invalid": 0,
        "removed_unaligned": 0,
        "removed_duplicates": 0,
        "removed_zero_range": 0,
        "removed_weekend": 0,
        "removed_forming": 0,
    }
    if not isinstance(rows, list):
        rows = []
    parsed: list[dict] = []
    for row in rows:
        item = _parse_bar(row)
        if item is None:
            stats["removed_invalid"] += 1
            continue
        parsed.append(item)

    normalized: list[dict] = []
    for item in parsed:
        t = item["time"]
        if tf == "1d":
            item["time"] = (t // 86400) * 86400
        elif t % step != 0:
            stats["removed_unaligned"] += 1
            continue
        normalized.append(item)
    normalized.sort(key=lambda b: b["time"])

    dedup: dict[int, dict] = {}
    for item in normalized:
        t = item["time"]
        if t in dedup:
            stats["removed_duplicates"] += 1
        dedup[t] = item
    ordered = [dedup[t] for t in sorted(dedup)]

    clean: list[dict] = []
    for item in ordered:
        t = item["time"]
        if item["high"] == item["low"]:
            stats["removed_zero_range"] += 1
            continue
        if tf == "1d" and not crypto:
            weekday = dt.datetime.fromtimestamp(t, dt.timezone.utc).weekday()
            if weekday >= 5:
                stats["removed_weekend"] += 1
                continue
        if t + step > now_val:
            stats["removed_forming"] += 1
            continue
        clean.append(item)

    stats["rows_clean"] = len(clean)
    if clean:
        stats["start_utc"] = _iso(clean[0]["time"])
        stats["end_utc"] = _iso(clean[-1]["time"])
        span_days = max(0.0, (clean[-1]["time"] - clean[0]["time"]) / 86400.0)
        stats["span_days"] = round(span_days, 3)
        stats["years"] = round(span_days / 365.25, 3)
        diffs = [clean[i + 1]["time"] - clean[i]["time"] for i in range(len(clean) - 1)]
        if diffs:
            stats["max_gap_hours"] = round(max(diffs) / 3600.0, 2)
            stats["gaps_over_3d"] = sum(1 for d in diffs if d > 3 * 86400)
            missing = 0
            for d in diffs:
                if step < d <= 3 * 86400:
                    missing += max(0, int(round(d / step)) - 1)
            stats["missing_bars"] = missing
        else:
            stats["max_gap_hours"] = 0.0
            stats["gaps_over_3d"] = 0
            stats["missing_bars"] = 0
    else:
        stats.update({
            "start_utc": None, "end_utc": None, "span_days": 0.0, "years": 0.0,
            "max_gap_hours": 0.0, "gaps_over_3d": 0, "missing_bars": 0,
        })
    return clean, stats


def aggregate_h4(h1_rows: Any, *, crypto: bool = False,
                 now_ts: Any = None) -> tuple[list[dict], dict]:
    """Агрегировать H1 (UTC, лево-помеченные) в H4 по бакетам 4ч.

    Возвращает (h4_rows, stats). Формирующиеся бакеты (конец > now_ts)
    отбрасываются. Для крипты неполные бакеты (<4 H1-баров) отбрасываются;
    для FX/XAU/DAX частичные бакеты сохраняются (края сессии).
    """
    now_val = _now_ts(now_ts)
    rows = sorted(
        [r for r in (h1_rows or []) if isinstance(r, dict) and "time" in r],
        key=lambda r: int(r["time"]),
    )
    buckets: dict[int, list[dict]] = {}
    for row in rows:
        t = int(row["time"])
        bucket = (t // 14400) * 14400
        buckets.setdefault(bucket, []).append(row)

    out: list[dict] = []
    partial = 0
    dropped_partial = 0
    removed_forming = 0
    counts: list[int] = []
    for bucket in sorted(buckets):
        bars = buckets[bucket]
        count = len(bars)
        counts.append(count)
        if count < 4:
            partial += 1
            if crypto:
                dropped_partial += 1
                continue
        if bucket + 14400 > now_val:
            removed_forming += 1
            continue
        out.append({
            "time": bucket,
            "open": float(bars[0]["open"]),
            "high": max(float(b["high"]) for b in bars),
            "low": min(float(b["low"]) for b in bars),
            "close": float(bars[-1]["close"]),
            "volume": sum(float(b.get("volume", 0.0) or 0.0) for b in bars),
        })
    counts.sort()
    median = None
    if counts:
        mid = len(counts) // 2
        median = counts[mid] if len(counts) % 2 else 0.5 * (counts[mid - 1] + counts[mid])
    stats = {
        "rows_h4": len(out),
        "partial_buckets": partial,
        "dropped_partial_crypto": dropped_partial,
        "removed_forming": removed_forming,
        "median_h1_bars_per_h4": median,
    }
    return out, stats


# ── кэш и источники баров ───────────────────────────────────────────────────
def _row_time_key(row: Any) -> int | None:
    if not isinstance(row, dict):
        return None
    raw = row.get("time")
    if isinstance(raw, str):
        parsed = _parse_iso(raw)
        return int(parsed.timestamp()) if parsed is not None else None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val):
        return None
    t = int(val)
    if t > 10_000_000_000:
        t //= 1000
    return t if t > 0 else None


def _merge_raw(*sources: Any, tf: str | None = None) -> list[dict]:
    by_time: dict[int, dict] = {}
    for source in sources:
        for row in source or []:
            if not isinstance(row, dict):
                continue
            key = _row_time_key(row)
            if key is None:
                continue
            item = row
            if tf == "1d":
                day = (key // 86400) * 86400
                key = day
                if row.get("time") != day:
                    item = dict(row)
                    item["time"] = day
            by_time[key] = item
    return [by_time[t] for t in sorted(by_time)]


def _read_bars_cache(path: Path) -> dict | None:
    try:
        if not path.is_file():
            return None
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(blob, dict):
        return None
    rows = blob.get("rows")
    if not isinstance(rows, list) or not rows:
        return None
    fetched_at = blob.get("fetched_at")
    try:
        fetched_at = float(fetched_at) if fetched_at is not None else None
    except (TypeError, ValueError):
        fetched_at = None
    return {
        "rows": rows,
        "source": blob.get("source"),
        "fetched_at": fetched_at,
        "hygiene": blob.get("hygiene") if isinstance(blob.get("hygiene"), dict) else None,
    }


def _backoff_delay(attempt: int) -> float:
    delay = min(HTTP_BACKOFF_MAX, HTTP_BACKOFF_BASE * (2 ** max(0, int(attempt))))
    return random.uniform(delay / 2.0, delay)


def _retry_call(fn, *, attempts: int = 3) -> Any:
    last: Exception | None = None
    for attempt in range(max(1, attempts)):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - пробуем ещё раз с бэкоффом
            last = exc
            retry_after = getattr(exc, "retry_after", None)
            if isinstance(retry_after, (int, float)) and retry_after > 10:
                break
            if attempt + 1 < attempts:
                time.sleep(_backoff_delay(attempt))
    if last is not None:
        raise last
    raise RuntimeError("retry: нет попыток")


def _df_to_rows(df: Any) -> list[dict]:
    if df is None:
        return []
    if isinstance(df, list):
        return [r for r in df if isinstance(r, dict)]
    try:
        iterator = df.iterrows()
    except Exception:
        return []
    rows: list[dict] = []
    for ts, row in iterator:
        try:
            t = int(ts.timestamp()) if hasattr(ts, "timestamp") else int(ts)
            o = float(row.get("open"))
            h = float(row.get("high"))
            low = float(row.get("low"))
            c = float(row.get("close"))
            v = float(row.get("volume", 0.0) or 0.0)
        except (KeyError, TypeError, ValueError):
            continue
        rows.append({"time": t, "open": o, "high": h, "low": low,
                     "close": c, "volume": v})
    return rows


def _fetch_network(symbol: str, tf: str, *, now_ts: float) -> tuple[list[dict], str | None, str | None]:
    """Сетевой fetch: D1 — Yahoo 50y (длинная история), H1/15m — цепочка провайдеров."""
    del now_ts  # отсечение по времени делается в sanitize_bars
    errors: list[str] = []
    try:
        from liquidity_desk.data import providers
        from liquidity_desk.core.symbols import YAHOO_SYMBOLS
    except Exception as exc:  # noqa: BLE001
        return [], None, f"import providers: {type(exc).__name__}: {str(exc)[:120]}"
    yahoo = YAHOO_SYMBOLS.get(symbol, symbol)
    yahoo_range = {"1d": "50y", "1h": "2y", "15m": "60d"}[tf]
    try:
        df = _retry_call(lambda: providers.yahoo(yahoo, tf, yahoo_range), attempts=2)
        rows = _df_to_rows(df)
        if rows:
            return rows, f"yahoo:{tf}/{yahoo_range}", None
        errors.append(f"yahoo:{tf}/{yahoo_range}: empty")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"yahoo:{tf}/{yahoo_range}: {type(exc).__name__}: {str(exc)[:140]}")

    # Фолбэк цепочкой провайдеров (Kraken/Binance/candle-cache) только если Yahoo не дал баров.
    fallback_range = "2y" if tf in ("1d", "1h") else "60d"
    try:
        df = providers.fetch(yahoo, tf, fallback_range)
        rows = _df_to_rows(df)
        attrs = getattr(df, "attrs", {}) or {}
        if rows:
            source = (f"{attrs.get('provider') or 'providers'}:{tf}/"
                      f"{attrs.get('actual_range') or fallback_range}")
            if attrs.get("stale"):
                source += ":stale"
            if attrs.get("history_truncated"):
                source += ":truncated"
            return rows, source, None
        errors.append(f"providers:{tf}/{fallback_range}: empty")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"providers:{tf}/{fallback_range}: {type(exc).__name__}: {str(exc)[:140]}")
    return [], None, "; ".join(errors)


def _offline_rows(symbol: str, tf: str) -> tuple[list[dict], list[str]]:
    """Локальные источники без сети: архив баров и кэш контекста (только чтение)."""
    rows: list[dict] = []
    labels: list[str] = []
    if tf in ("15m", "1h"):
        try:
            from liquidity_desk.data.bar_archive import load_archive
            data = load_archive(symbol, tf, root=DEFAULT_ARCHIVE_DIR)
            archive_rows = data.get("rows") or []
            if archive_rows:
                rows.extend(archive_rows)
                labels.append("archive:var/history")
        except Exception:  # noqa: BLE001
            pass
    try:
        path = Path(DEFAULT_CONTEXT_CACHE_DIR) / f"{symbol}_{tf}.json"
        if path.is_file():
            blob = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(blob, dict) and isinstance(blob.get("bars"), list):
                bars = blob["bars"]
                if bars:
                    rows.extend(bars)
                    labels.append(f"context_cache:{blob.get('provider') or 'cache'}")
    except (OSError, ValueError):
        pass
    return rows, labels


def _result(symbol: str, tf: str, bars: list[dict], *, source: str | None,
            origin: str, fetched_at: Any, hygiene: dict | None, path: Path,
            cached: bool, error: str | None = None) -> dict:
    fetched_val = None
    if fetched_at is not None:
        try:
            fetched_val = float(fetched_at)
        except (TypeError, ValueError):
            fetched_val = None
    return {
        "symbol": symbol,
        "tf": tf,
        "bars": bars,
        "n": len(bars),
        "source": source,
        "origin": origin,
        "cached": bool(cached),
        "fetched_at": fetched_val,
        "fetched_at_utc": _iso(fetched_val),
        "hygiene": hygiene or {},
        "cache_path": str(path),
        "error": error,
    }


def _obtain_bars(symbol: str, tf: str, *, crypto: bool, allow_network: bool,
                 refresh: bool, now_ts: float, cache_base: Path) -> dict:
    path = _cache_path(symbol, tf, cache_base)
    cached = _read_bars_cache(path)
    cached_rows: list[dict] = []
    if cached is not None:
        cached_rows, _ = sanitize_bars(cached["rows"], tf, now_ts=now_ts, crypto=crypto)
    if cached_rows and not refresh:
        return _result(symbol, tf, cached_rows, source=cached.get("source") or "cache",
                       origin="cache", fetched_at=cached.get("fetched_at"),
                       hygiene=cached.get("hygiene"), path=path, cached=True)

    fetched_rows: list[dict] = []
    fetched_source: str | None = None
    fetch_error: str | None = None
    if allow_network:
        fetched_rows, fetched_source, fetch_error = _fetch_network(symbol, tf, now_ts=now_ts)

    if fetched_rows:
        old_rows = cached["rows"] if cached is not None else []
        offline_raw, _ = _offline_rows(symbol, tf)
        merged_raw = _merge_raw(offline_raw, old_rows, fetched_rows, tf=tf)
        rows, hygiene = sanitize_bars(merged_raw, tf, now_ts=now_ts, crypto=crypto)
        if rows:
            payload = {
                "schema": CACHE_SCHEMA,
                "symbol": symbol,
                "tf": tf,
                "source": fetched_source,
                "fetched_at": now_ts,
                "rows": rows,
                "hygiene": hygiene,
            }
            _write_json(path, payload)
            return _result(symbol, tf, rows, source=fetched_source, origin="network",
                           fetched_at=now_ts, hygiene=hygiene, path=path, cached=False,
                           error=fetch_error)

    if cached_rows:
        return _result(symbol, tf, cached_rows, source=cached.get("source") or "cache",
                       origin="cache", fetched_at=cached.get("fetched_at"),
                       hygiene=cached.get("hygiene"), path=path, cached=True,
                       error=fetch_error)

    offline_raw, labels = _offline_rows(symbol, tf)
    if offline_raw:
        rows, hygiene = sanitize_bars(offline_raw, tf, now_ts=now_ts, crypto=crypto)
        if rows:
            return _result(symbol, tf, rows, source="+".join(labels) or "offline",
                           origin="archive", fetched_at=None, hygiene=hygiene,
                           path=path, cached=False, error=fetch_error)

    return _result(symbol, tf, [], source=None, origin="missing", fetched_at=None,
                   hygiene=None, path=path, cached=False, error=fetch_error)


def _load_h4_meta(symbol: str, crypto: bool, *, allow_network: bool, refresh: bool,
                  now_ts: float, cache_base: Path) -> dict:
    path4 = _cache_path(symbol, "4h", cache_base)
    cached4 = _read_bars_cache(path4)
    cached4_rows: list[dict] = []
    if cached4 is not None:
        cached4_rows, _ = sanitize_bars(cached4["rows"], "4h", now_ts=now_ts, crypto=crypto)
    if cached4_rows and not refresh:
        return _result(symbol, "4h", cached4_rows, source=cached4.get("source") or "agg:1h",
                       origin="cache", fetched_at=cached4.get("fetched_at"),
                       hygiene=cached4.get("hygiene"), path=path4, cached=True)

    h1_refresh = refresh
    if refresh and allow_network:
        # H1 только что обновлён другим вызовом (например, 1h перед 4h в одном
        # проходе) — не дёргаем сеть повторно, агрегируем свежий кэш.
        h1_cache = _read_bars_cache(_cache_path(symbol, "1h", cache_base))
        fetched_at = h1_cache.get("fetched_at") if h1_cache else None
        if isinstance(fetched_at, (int, float)) and 0 <= now_ts - float(fetched_at) <= 60.0:
            h1_refresh = False
    h1_meta = _obtain_bars(symbol, "1h", crypto=crypto, allow_network=allow_network,
                           refresh=h1_refresh, now_ts=now_ts, cache_base=cache_base)
    h1_rows = h1_meta.get("bars") or []
    if h1_rows:
        h4_raw, agg_stats = aggregate_h4(h1_rows, crypto=crypto, now_ts=now_ts)
        rows, hygiene = sanitize_bars(h4_raw, "4h", now_ts=now_ts, crypto=crypto)
        hygiene = {
            **hygiene,
            "aggregated_from": "1h",
            "partial_buckets": agg_stats.get("partial_buckets", 0),
            "dropped_partial_crypto": agg_stats.get("dropped_partial_crypto", 0),
            "removed_forming_buckets": agg_stats.get("removed_forming", 0),
            "median_h1_bars_per_h4": agg_stats.get("median_h1_bars_per_h4"),
        }
        if rows:
            source = f"agg:1h({h1_meta.get('source') or 'unknown'})"
            origin = "network" if h1_meta.get("origin") == "network" else h1_meta.get("origin") or "cache"
            fetched_at = h1_meta.get("fetched_at")
            if allow_network:
                payload = {
                    "schema": CACHE_SCHEMA,
                    "symbol": symbol,
                    "tf": "4h",
                    "source": source,
                    "fetched_at": now_ts,
                    "rows": rows,
                    "hygiene": hygiene,
                }
                _write_json(path4, payload)
                fetched_at = now_ts
            return _result(symbol, "4h", rows, source=source, origin=origin,
                           fetched_at=fetched_at, hygiene=hygiene, path=path4,
                           cached=(origin != "network"), error=h1_meta.get("error"))

    if cached4_rows:
        return _result(symbol, "4h", cached4_rows, source=cached4.get("source") or "agg:1h",
                       origin="cache", fetched_at=cached4.get("fetched_at"),
                       hygiene=cached4.get("hygiene"), path=path4, cached=True,
                       error=h1_meta.get("error"))

    return _result(symbol, "4h", [], source=None, origin="missing", fetched_at=None,
                   hygiene=None, path=path4, cached=False, error=h1_meta.get("error"))


def load_bars_meta(symbol: str, tf: str, *, allow_network: bool = True,
                   refresh: bool = False, now: Any = None,
                   cache_dir: str | Path | None = None) -> dict:
    """Загрузить закрытые бары и вернуть метаданные (source/origin/hygiene)."""
    sym, meta = _symbol_meta(symbol)
    tf_norm = _norm_tf(tf)
    now_val = _now_ts(now)
    base = cache_dir_fn(cache_dir)
    crypto = bool(meta.get("crypto"))
    if tf_norm == "4h":
        return _load_h4_meta(sym, crypto, allow_network=allow_network, refresh=refresh,
                             now_ts=now_val, cache_base=base)
    return _obtain_bars(sym, tf_norm, crypto=crypto, allow_network=allow_network,
                        refresh=refresh, now_ts=now_val, cache_base=base)


def load_bars(symbol: str, tf: str, *, allow_network: bool = True,
              refresh: bool = False, now: Any = None,
              cache_dir: str | Path | None = None) -> list[dict]:
    """Бары {time, open, high, low, close, volume}: только закрытые, UTC, по времени.

    См. docstring модуля: H4 агрегируется из H1, D1 нормализуется к 00:00 UTC,
    пропуски не заполняются, формирующийся бар на момент ``now`` отбрасывается.
    """
    return load_bars_meta(symbol, tf, allow_network=allow_network, refresh=refresh,
                          now=now, cache_dir=cache_dir)["bars"]


def cache_dir_fn(path: str | Path | None = None) -> Path:
    return cache_dir(path)


# ── издержки ────────────────────────────────────────────────────────────────
def hypothesis_cost_r(symbol: str, entry: float, stop: float, days: float = 0.0,
                      *, execution: str = "market") -> dict:
    """Издержки сделки в R: обёртка над core.costs.cost_r (без правки costs.py).

    execution="market" (default) — ровно core.costs.cost_r.
    execution="maker_both" — модель maker_both_v1 как в desk/experiments.py:
        total_pct = 0.5*spread + 0.5*commission + swap*days + slippage
        cost_r = entry * total_pct / |entry - stop|
    Поля cost_r, cost_price, total_pct, measured, source сохраняются.
    """
    sym = str(symbol or "").strip().upper()
    try:
        entry_f = float(entry)
        stop_f = float(stop)
        days_f = max(0.0, float(days or 0.0))
    except (TypeError, ValueError) as exc:
        raise ValueError("entry, stop и days должны быть числами") from exc
    if not all(math.isfinite(v) for v in (entry_f, stop_f, days_f)):
        raise ValueError("entry, stop и days должны быть конечными числами")
    if entry_f <= 0 or stop_f <= 0:
        raise ValueError("entry и stop должны быть положительными")
    risk = abs(entry_f - stop_f)
    if risk <= 0:
        raise ValueError("entry и stop не могут совпадать")
    mode = str(execution or "market").strip().lower()
    if mode in ("maker_both", "maker_both_v1", "maker"):
        from liquidity_desk.core.costs import symbol_costs
        c = symbol_costs(sym)
        spread = float(c.get("spread_pct") or 0.0)
        commission = float(c.get("commission_pct") or 0.0)
        swap = float(c.get("swap_pct_per_day") or 0.0) * days_f
        slippage = float(c.get("slippage_pct") or 0.0)
        total_pct = max(0.0, 0.5 * spread + 0.5 * commission + swap + slippage)
        cost_price = abs(entry_f) * total_pct
        base_source = str(c.get("source") or "assumption")
        return {
            "symbol": sym,
            "execution": "maker_both",
            "cost_model": "maker_both_v1",
            "spread_pct": spread,
            "commission_pct": commission,
            "swap_pct": swap,
            "slippage_pct": slippage,
            "total_pct": total_pct,
            "cost_price": cost_price,
            "cost_r": cost_price / risk,
            "risk": risk,
            "days": days_f,
            "measured": bool(c.get("measured")),
            "source": f"maker_both_v1:{base_source}",
            "base_source": base_source,
        }
    if mode not in ("market", "taker", "taker_market"):
        raise ValueError(f"неизвестное исполнение: {execution!r} (market|maker_both)")
    from liquidity_desk.core.costs import cost_r as _core_cost_r
    res = dict(_core_cost_r(sym, entry_f, stop_f, days=days_f))
    res.update({
        "symbol": sym,
        "execution": "market",
        "cost_model": "core_costs_v1",
        "risk": risk,
        "days": days_f,
    })
    return res


# ── фандинг Binance fapi ────────────────────────────────────────────────────
def _retry_after_seconds(resp: Any) -> float | None:
    headers = getattr(resp, "headers", None)
    if not headers:
        return None
    try:
        raw = headers.get("Retry-After") or headers.get("retry-after")
    except Exception:  # noqa: BLE001
        return None
    if raw is None:
        return None
    try:
        return max(0.0, float(str(raw).strip()))
    except (TypeError, ValueError):
        return None


def _http_get_json(url: str, *, params: dict | None = None,
                   timeout: float = HTTP_TIMEOUT, attempts: int = HTTP_ATTEMPTS,
                   label: str = "http") -> Any:
    last: Exception | None = None
    for attempt in range(max(1, attempts)):
        try:
            resp = requests.get(url, params=params, timeout=http_timeout(timeout),
                                headers=HTTP_HEADERS)
        except Exception as exc:  # noqa: BLE001
            last = RuntimeError(f"{label}: {type(exc).__name__}: {str(exc)[:120]}")
            if attempt + 1 < attempts:
                time.sleep(_backoff_delay(attempt))
            continue
        status = getattr(resp, "status_code", 200)
        if status == 429:
            retry_after = _retry_after_seconds(resp)
            last = RuntimeError(f"{label}: HTTP 429 rate limited")
            if attempt + 1 < attempts:
                if retry_after is not None:
                    time.sleep(min(retry_after, HTTP_RETRY_AFTER_CAP))
                else:
                    time.sleep(_backoff_delay(attempt))
            continue
        if status >= 400:
            last = RuntimeError(f"{label}: HTTP {status}")
            if attempt + 1 < attempts:
                time.sleep(_backoff_delay(attempt))
            continue
        try:
            return resp.json()
        except Exception as exc:  # noqa: BLE001
            last = RuntimeError(f"{label}: invalid JSON: {type(exc).__name__}: {str(exc)[:120]}")
            if attempt + 1 < attempts:
                time.sleep(_backoff_delay(attempt))
    raise last or RuntimeError(f"{label}: unavailable")


def _funding_pair(symbol: str) -> str | None:
    sym = str(symbol or "").strip().upper()
    if sym in FUNDING_PAIRS:
        return FUNDING_PAIRS[sym]
    if sym in FUNDING_PAIRS.values():
        return sym
    return None


def _funding_cache_path(pair: str, base: Path | None = None) -> Path:
    return cache_dir(base) / f"funding_{pair}.json"


def _read_funding_cache(path: Path) -> dict | None:
    try:
        if not path.is_file():
            return None
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(blob, dict):
        return None
    rows: list[dict] = []
    for row in blob.get("rows") or []:
        if not isinstance(row, dict):
            continue
        try:
            t = int(row["time"])
            rate = float(row["rate"])
        except (KeyError, TypeError, ValueError):
            continue
        if t > 0 and math.isfinite(rate):
            rows.append({"time": t, "rate": rate})
    rows.sort(key=lambda r: r["time"])

    def _num(key: str) -> float:
        try:
            val = float(blob.get(key) or 0.0)
        except (TypeError, ValueError):
            return 0.0
        return val if math.isfinite(val) else 0.0

    return {
        "rows": rows,
        "window_start": _num("window_start"),
        "window_end": _num("window_end"),
        "fetched_at": _num("fetched_at"),
    }


def _fetch_funding(pair: str, start_ts: float, end_ts: float) -> list[dict]:
    rows: list[dict] = []
    cursor_ms = int(start_ts * 1000)
    end_ms = int(end_ts * 1000)
    if end_ms <= cursor_ms:
        return []
    for _ in range(FUNDING_MAX_PAGES):
        payload = _http_get_json(
            FUNDING_URL,
            params={"symbol": pair, "startTime": cursor_ms,
                    "endTime": end_ms, "limit": FUNDING_LIMIT},
            timeout=HTTP_TIMEOUT, attempts=FUNDING_HTTP_ATTEMPTS,
            label="binance-fapi",
        )
        if not isinstance(payload, list):
            raise RuntimeError(f"binance-fapi: неожиданный ответ: {str(payload)[:120]}")
        if not payload:
            break
        last_ms: int | None = None
        for item in payload:
            if not isinstance(item, dict):
                continue
            try:
                ft = int(item["fundingTime"])
                rate = float(item["fundingRate"])
            except (KeyError, TypeError, ValueError):
                continue
            if ft <= 0 or not math.isfinite(rate):
                continue
            rows.append({"time": int(ft // 1000), "rate": rate})
            last_ms = ft if last_ms is None else max(last_ms, ft)
        if len(payload) < FUNDING_LIMIT or last_ms is None:
            break
        nxt = last_ms + 1
        if nxt <= cursor_ms:
            break
        cursor_ms = nxt
        if cursor_ms >= end_ms:
            break
    by_time: dict[int, dict] = {}
    for row in rows:
        by_time[row["time"]] = row
    return [by_time[t] for t in sorted(by_time)]


def funding_history(symbol: str, days: float = 365, *, allow_network: bool = True,
                    refresh: bool = False, now: Any = None,
                    cache_dir: str | Path | None = None) -> list[dict]:
    """История фандинга Binance fapi: [{time (unix sec), rate (float)}].

    Только крипта (BTCUSD -> BTCUSDT, ETHUSD -> ETHUSDT, ...); для FX/XAU/DAX
    и неизвестных символов — [] без сети. Best-effort: при ошибке сети/HTTP
    возвращает кэш или []; пустой ответ — [] и не падает. Кэш:
    var/hyp_cache/funding_{PAIR}.json.
    """
    pair = _funding_pair(symbol)
    if pair is None:
        return []
    try:
        days_f = float(days)
    except (TypeError, ValueError):
        return []
    if not math.isfinite(days_f) or days_f <= 0:
        return []
    now_val = _now_ts(now)
    cutoff = now_val - days_f * 86400.0
    base = cache_dir_fn(cache_dir)
    path = _funding_cache_path(pair, base)
    cached = _read_funding_cache(path)
    cached_rows = cached["rows"] if cached else []
    cached_slice = [r for r in cached_rows if cutoff <= r["time"] <= now_val]
    cached_slice.sort(key=lambda r: r["time"])
    covers = bool(
        cached
        and cached["window_start"] <= cutoff + FUNDING_INTERVAL
        and cached["window_end"] >= now_val - 86400.0
    )
    if not refresh and covers:
        return cached_slice
    if not allow_network:
        return cached_slice
    try:
        fetched = _fetch_funding(pair, cutoff, now_val)
    except Exception:  # noqa: BLE001 - best-effort: не падаем
        return cached_slice
    if not fetched:
        return cached_slice
    by_time: dict[int, dict] = {r["time"]: r for r in cached_rows}
    for row in fetched:
        by_time[row["time"]] = row
    merged = [by_time[t] for t in sorted(by_time)]
    starts = [cutoff]
    ends = [now_val]
    if cached and cached["window_start"] > 0:
        starts.append(cached["window_start"])
    if cached and cached["window_end"] > 0:
        ends.append(cached["window_end"])
    payload = {
        "schema": FUNDING_SCHEMA,
        "symbol": str(symbol or "").strip().upper(),
        "pair": pair,
        "source": "binance_fapi:fundingRate",
        "fetched_at": now_val,
        "window_start": min(starts),
        "window_end": max(ends),
        "rows": merged,
    }
    _write_json(path, payload)
    return [r for r in merged if cutoff <= r["time"] <= now_val]


# ── отчёт о покрытии ────────────────────────────────────────────────────────
def _coverage_for(symbol: str, tf: str, base: Path, now_ts: float,
                  crypto: bool) -> dict:
    path = _cache_path(symbol, tf, base)
    cached = _read_bars_cache(path)
    if cached is None:
        return {
            "symbol": symbol, "tf": tf,
            "start": None, "end": None, "n": 0,
            "days": 0.0, "years": 0.0,
            "source": None, "origin": "missing", "cache": False,
            "cache_path": str(path), "fetched_at": None, "fetched_at_utc": None,
            "removed": {}, "missing_bars": 0, "max_gap_hours": 0.0,
        }
    rows, stats = sanitize_bars(cached["rows"], tf, now_ts=now_ts, crypto=crypto)
    fetched_at = cached.get("fetched_at")
    stored_hygiene = cached.get("hygiene") or {}
    return {
        "symbol": symbol,
        "tf": tf,
        "start": stats.get("start_utc"),
        "end": stats.get("end_utc"),
        "n": stats.get("rows_clean", 0),
        "days": stats.get("span_days", 0.0),
        "years": stats.get("years", 0.0),
        "source": cached.get("source"),
        "origin": "cache" if rows else "missing",
        "cache": bool(rows),
        "cache_path": str(path),
        "fetched_at": fetched_at,
        "fetched_at_utc": _iso(fetched_at),
        "removed": {
            key: stored_hygiene.get(key, stats.get(key, 0))
            for key in ("removed_invalid", "removed_unaligned", "removed_duplicates",
                        "removed_zero_range", "removed_weekend", "removed_forming")
        },
        "missing_bars": stored_hygiene.get("missing_bars", stats.get("missing_bars", 0)),
        "max_gap_hours": stored_hygiene.get("max_gap_hours", stats.get("max_gap_hours", 0.0)),
        "hygiene": stored_hygiene,
    }


def data_report() -> dict:
    """Покрытие кэша по 10 символам и 4 ТФ (только чтение, без сети)."""
    from liquidity_desk.core.symbols import SYMBOLS
    base = cache_dir()
    now_val = time.time()
    symbols_report: dict[str, dict] = {}
    for sym, meta in SYMBOLS.items():
        crypto = bool(meta.get("crypto"))
        symbols_report[sym] = {
            tf: _coverage_for(sym, tf, base, now_val, crypto) for tf in TIMEFRAMES
        }
    summary: dict[str, dict] = {}
    for tf in TIMEFRAMES:
        infos = [symbols_report[sym][tf] for sym in SYMBOLS]
        present = [i for i in infos if i["n"] > 0]
        summary[tf] = {
            "symbols_with_data": len(present),
            "symbols_total": len(SYMBOLS),
            "total_bars": sum(i["n"] for i in present),
            "start": min((i["start"] for i in present if i.get("start")), default=None),
            "end": max((i["end"] for i in present if i.get("end")), default=None),
            "sources": sorted({str(i["source"]) for i in present if i.get("source")}),
        }
    return {
        "schema": "hyp_data_report_v1",
        "generated_at_utc": _iso(now_val),
        "cache_dir": str(base),
        "timeframes": list(TIMEFRAMES),
        "symbols": symbols_report,
        "summary": summary,
    }
