"""context.py — карточка инструмента: свечи, уровни, зоны, режим, контекст.

Сеть — только в явном refresh/fetch (фон или --sync). API читает кэш
var/desk_cache/ с TTL и честно помечает stale. OHLC-фильтр собственный:
бары с <=0, high<low, high<max(o,c), low>min(o,c), NaN отбрасываются.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from liquidity_desk.desk.models import (
    all_symbols, finite, iso_utc, parse_iso, symbol_meta, symbol_name,
    symbol_precision, tf_seconds, utc_now,
)

HERE = Path(__file__).resolve().parents[2]
ENV_CACHE_DIR = "LD_DESK_CACHE_DIR"
DEFAULT_CACHE_DIR = HERE / "var" / "desk_cache"
TTL_SECONDS = {"15m": 300, "1h": 600, "4h": 1800, "1d": 3600}
RANGE_BY_TF = {"15m": "60d", "1h": "2mo", "4h": "2mo", "1d": "6mo"}
STALE_AFTER_BARS = 3
MAX_CANDLES = 500


def cache_dir(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_CACHE_DIR, "").strip()
    return Path(env) if env else DEFAULT_CACHE_DIR


def _cache_file(symbol: str, tf: str, base: Path | None = None) -> Path:
    return cache_dir(base) / f"{str(symbol).upper()}_{tf}.json"


DEFAULT_MARKET_CALENDAR = HERE / "config" / "market_calendar.json"
_ASSET_CLASS_BY_SYMBOL = {"BTCUSD": "crypto", "XAUUSD": "metal", "DAX": "index"}


def _calendar() -> dict:
    try:
        from liquidity_desk.data import market_calendar as mc
        env = os.environ.get(mc.ENV_CALENDAR, "").strip()
        if env:
            return mc.load_calendar()
        if DEFAULT_MARKET_CALENDAR.is_file():
            return mc.load_calendar(DEFAULT_MARKET_CALENDAR)
    except Exception:
        return {}
    return {}


def asset_class_for(symbol: str) -> str:
    sym = str(symbol or "").upper()
    if sym in _ASSET_CLASS_BY_SYMBOL:
        return _ASSET_CLASS_BY_SYMBOL[sym]
    if sym.startswith("BTC") or sym.startswith("ETH"):
        return "crypto"
    return "forex"


def market_status(symbol: str, now: Any = None) -> dict:
    """Статус рынка по config/market_calendar.json (full/early/late closures)."""
    now_dt = utc_now(now)
    cal = _calendar()
    cls = asset_class_for(symbol)
    base = {"market_closed": False, "reason": None, "asset_class": cls,
            "calendar_configured": bool(cal)}
    if cls == "crypto":
        return base
    try:
        from liquidity_desk.data import market_calendar as mc
        classes = cal.get("asset_classes") or {}
        use_class = cls
        if use_class not in classes and "forex" in classes:
            use_class = "forex"
        if use_class not in classes:
            return base
        state = mc.closure_state(now_dt.timestamp(), use_class, cal)
        base["market_closed"] = bool(state.get("closed"))
        base["reason"] = state.get("reason")
        return base
    except Exception:
        return base


def market_closed(symbol: str, now: Any = None) -> bool:
    return bool(market_status(symbol, now).get("market_closed"))


def is_synthetic_bar(bar: dict, tf: str | None = None) -> bool:
    try:
        o, h, l, c = (float(bar["open"]), float(bar["high"]),
                      float(bar["low"]), float(bar["close"]))
        t = int(bar["time"])
    except (KeyError, TypeError, ValueError):
        return True
    if o == h == l == c:
        return True
    if tf and str(tf).lower() != "1d":
        step = tf_seconds(tf)
        if step and t % step != 0:
            return True
    return False


def _age_sec(last_bar_time: int | None, now_dt, tf: str = "15m") -> float | None:
    if last_bar_time is None:
        return None
    return round(max(0.0, now_dt.timestamp() - (int(last_bar_time) + tf_seconds(tf))), 1)


def stale_for(last_bar_time: int | None, age_sec: float | None, *,
              market_closed_flag: bool, tf: str = "15m") -> bool:
    """Единое правило stale для /now и /health."""
    if last_bar_time is None or age_sec is None:
        return True
    step = tf_seconds(tf)
    if market_closed_flag:
        return age_sec > step
    return age_sec > STALE_AFTER_BARS * step


LAST_PRICE_FALLBACK_ENV = "LD_LAST_PRICE_FALLBACK"


def _fallback_enabled() -> bool:
    return os.environ.get(LAST_PRICE_FALLBACK_ENV, "1").strip().lower() not in (
        "0", "false", "off", "no")


def _last_price_fallback(symbol: str, *, allow_network: bool, now_dt,
                         cutoff_ts: float | None = None,
                         price: float | None = None, stale: bool = True,
                         closed: bool = False) -> dict | None:
    """LAST-RESORT последняя цена из веба — только для отображения/health.

    Никогда не вызывается для бара/сигналов/бэктеста: только карточка/сводка
    инструмента и health. В training-режиме (cutoff_ts) отключён, чтобы не
    подглядывать будущую цену.
    """
    if cutoff_ts is not None or not _fallback_enabled():
        return None
    need = price is None or (bool(stale) and not bool(closed))
    if not need:
        return None
    try:
        from liquidity_desk.data import last_price_fallback as lpf
        res = lpf.fetch_last_price(symbol, allow_network=bool(allow_network),
                                   now=now_dt)
    except Exception:
        return None
    if not isinstance(res, dict):
        return None
    try:
        if float(res.get("price") or 0) <= 0:
            return None
    except (TypeError, ValueError):
        return None
    return res


def instrument_freshness(symbol: str, *, allow_network: bool = False,
                         now: Any = None, cache_base: Path | None = None) -> dict:
    sym = str(symbol or "").upper()
    now_dt = utc_now(now)
    data = load_bars(sym, "15m", allow_network=allow_network, now=now_dt,
                     cache_base=cache_base)
    bars = data.get("bars") or []
    last_bar = bars[-1]["time"] if bars else None
    age = _age_sec(last_bar, now_dt, "15m")
    closed = market_closed(sym, now_dt)
    status = market_status(sym, now_dt)
    stale = stale_for(last_bar, age, market_closed_flag=closed, tf="15m")
    price = float(bars[-1]["close"]) if bars else None
    fb = _last_price_fallback(sym, allow_network=allow_network, now_dt=now_dt,
                              price=price, stale=stale, closed=closed)
    return {
        "last_bar_utc": iso_utc(last_bar) if last_bar else None,
        "age_sec": age,
        "stale": stale,
        "market_closed": closed,
        "market_closed_reason": status.get("reason"),
        "provider": data.get("provider"),
        "price_source": fb["source"] if fb else (data.get("provider") if price is not None else None),
        "last_price_fallback": fb,
    }


def _filter_rows(rows: list[dict], tf: str | None = None) -> list[dict]:
    out = []
    seen = set()
    step = tf_seconds(tf) if tf and str(tf).lower() != "1d" else 0
    for row in rows:
        try:
            t_raw = row.get("time")
            if isinstance(t_raw, str):
                dt = parse_iso(t_raw)
                if dt is None:
                    continue
                t = int(dt.timestamp())
            else:
                t = int(t_raw)
            o, h, l, c = (float(row["open"]), float(row["high"]),
                          float(row["low"]), float(row["close"]))
            v = float(row.get("volume", 0.0) or 0.0)
        except (KeyError, TypeError, ValueError):
            continue
        vals = (o, h, l, c)
        if any(not math.isfinite(x) or x <= 0 for x in vals):
            continue
        if h < l or h < max(o, c) or l > min(o, c):
            continue
        if not math.isfinite(v) or v < 0:
            v = 0.0
        if t in seen:
            continue
        if o == h == l == c:
            continue
        if step and t % step != 0:
            continue
        seen.add(t)
        out.append({"time": t, "open": o, "high": h, "low": l, "close": c, "volume": v})
    out.sort(key=lambda b: b["time"])
    return out


def _df_to_rows(df: Any) -> list[dict]:
    rows = []
    if df is None:
        return rows
    try:
        for ts, row in df.iterrows():
            try:
                t = int(ts.timestamp()) if hasattr(ts, "timestamp") else int(ts)
            except Exception:
                continue
            rows.append({
                "time": t,
                "open": row.get("open"), "high": row.get("high"),
                "low": row.get("low"), "close": row.get("close"),
                "volume": row.get("volume", 0.0),
            })
    except Exception:
        return []
    return rows


_CACHE_MEM: dict[str, tuple[tuple[int, int], dict | None]] = {}
_CACHE_MEM_LOCK = threading.RLock()


def _cache_sig(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return (0, 0)


def _read_cache(symbol: str, tf: str, base: Path | None = None) -> dict | None:
    path = _cache_file(symbol, tf, base)
    if not path.is_file():
        return None
    key = str(path)
    sig = _cache_sig(path)
    with _CACHE_MEM_LOCK:
        entry = _CACHE_MEM.get(key)
        if entry is not None and entry[0] == sig:
            cached = entry[1]
            return cached
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(blob, dict):
        return None
    bars = _filter_rows(blob.get("bars") if isinstance(blob.get("bars"), list) else [], tf)
    result = None
    if bars:
        result = {
            "bars": bars,
            "fetched_at": float(blob.get("fetched_at") or 0.0),
            "provider": blob.get("provider"),
            "tf": tf,
        }
    with _CACHE_MEM_LOCK:
        _CACHE_MEM[key] = (sig, result)
    return result


def _write_cache(symbol: str, tf: str, payload: dict, base: Path | None = None) -> None:
    path = _cache_file(symbol, tf, base)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
        with _CACHE_MEM_LOCK:
            _CACHE_MEM.pop(str(path), None)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def fetch_bars(symbol: str, tf: str = "15m", *, fetcher=None,
               now: Any = None, cache_base: Path | None = None) -> dict | None:
    """Сетевой fetch свечей через data/providers.py + OHLC-фильтр + кэш."""
    sym = str(symbol or "").upper()
    tf = str(tf or "15m").lower()
    try:
        from liquidity_desk.core.symbols import YAHOO_SYMBOLS
        yahoo = YAHOO_SYMBOLS.get(sym, sym)
    except Exception:
        yahoo = sym
    if fetcher is None:
        try:
            from liquidity_desk.data.providers import fetch as providers_fetch
            fetcher = providers_fetch
        except Exception:
            fetcher = None
    if fetcher is None:
        return None
    try:
        df = fetcher(yahoo, tf, RANGE_BY_TF.get(tf, "60d"))
    except Exception:
        return None
    provider = None
    try:
        provider = getattr(df, "attrs", {}).get("provider") if df is not None else None
    except Exception:
        provider = None
    rows = _filter_rows(_df_to_rows(df), tf)
    if not rows:
        return None
    payload = {
        "symbol": sym, "tf": tf, "provider": provider or "unknown",
        "fetched_at": time.time() if now is None else parse_iso(now).timestamp()
        if parse_iso(now) else time.time(),
        "bars": rows,
    }
    _write_cache(sym, tf, payload, cache_base)
    return {"bars": rows, "fetched_at": payload["fetched_at"],
            "provider": payload["provider"], "tf": tf}


def load_bars(symbol: str, tf: str = "15m", *, allow_network: bool = False,
              fetcher=None, now: Any = None, cache_base: Path | None = None) -> dict:
    """Кэш с TTL; сеть только если allow_network=True. Всегда возвращает dict."""
    sym = str(symbol or "").upper()
    tf = str(tf or "15m").lower()
    now_dt = utc_now(now)
    now_ts = now_dt.timestamp()
    cached = _read_cache(sym, tf, cache_base)
    ttl = TTL_SECONDS.get(tf, 300)
    fresh = bool(cached and now_ts - float(cached.get("fetched_at") or 0.0) <= ttl)
    if fresh:
        return {**cached, "stale": False, "source": "cache", "age_sec": round(
            max(0.0, now_ts - cached["bars"][-1]["time"] - tf_seconds(tf)), 1)}
    if allow_network:
        fetched = fetch_bars(sym, tf, fetcher=fetcher, now=now_dt, cache_base=cache_base)
        if fetched is not None:
            return {**fetched, "stale": False, "source": "network",
                    "age_sec": round(max(0.0, now_ts - fetched["bars"][-1]["time"]
                                         - tf_seconds(tf)), 1)}
    if cached is not None:
        age = round(max(0.0, now_ts - cached["bars"][-1]["time"] - tf_seconds(tf)), 1)
        return {**cached, "stale": True, "source": "cache-stale", "age_sec": age}
    return {"bars": [], "fetched_at": None, "provider": None, "tf": tf,
            "stale": True, "source": "none", "age_sec": None}


def get_bars_for_grading(symbol: str, tf: str, *, allow_network: bool = False,
                         fetcher=None, now: Any = None,
                         cache_base: Path | None = None) -> list[dict]:
    data = load_bars(symbol, tf, allow_network=allow_network, fetcher=fetcher,
                     now=now, cache_base=cache_base)
    return data.get("bars") or []


_REFRESH_LOCKS: dict[tuple[str, str, str], threading.Lock] = {}
_REFRESH_LOCKS_GUARD = threading.Lock()


def _refresh_lock(sym: str, tf: str, base: Path | None) -> threading.Lock:
    key = (str(cache_dir(base)), sym, tf)
    with _REFRESH_LOCKS_GUARD:
        lock = _REFRESH_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _REFRESH_LOCKS[key] = lock
        return lock


def refresh_symbol(symbol: str, *, timeframes=("15m", "1d"), fetcher=None,
                   now: Any = None, cache_base: Path | None = None,
                   force: bool = False) -> dict:
    """Обновить свечи с сетью только если кэш старше TTL (или force).

    Свежий кэш — no-op без сети. Параллельные refresh одного (symbol, tf)
    не дублируют сетевой запрос; блокировка не удерживается во время
    чтения кэша API-запросами.
    """
    sym = str(symbol or "").upper()
    now_dt = utc_now(now)
    now_ts = now_dt.timestamp()
    out = {}
    for tf in timeframes:
        tf = str(tf or "15m").lower()
        ttl = TTL_SECONDS.get(tf, 300)
        cached = _read_cache(sym, tf, cache_base)
        fresh = bool(cached and now_ts - float(cached.get("fetched_at") or 0.0) <= ttl)
        if fresh and not force:
            out[tf] = True
            continue
        lock = _refresh_lock(sym, tf, cache_base)
        if not lock.acquire(blocking=False):
            out[tf] = bool(cached)
            continue
        try:
            cached = _read_cache(sym, tf, cache_base)
            if not force and cached and now_ts - float(cached.get("fetched_at") or 0.0) <= ttl:
                out[tf] = True
                continue
            res = fetch_bars(sym, tf, fetcher=fetcher, now=now_dt,
                             cache_base=cache_base)
            out[tf] = bool(res)
        finally:
            lock.release()
    if fetcher is None and cache_base is None and _fallback_enabled():
        try:
            tfs = [str(t or "15m").lower() for t in timeframes] or ["15m"]
            check_tf = "15m" if "15m" in tfs else tfs[0]
            cached = _read_cache(sym, check_tf, cache_base)
            bars = cached.get("bars") if cached else []
            price = float(bars[-1]["close"]) if bars else None
            last_bar = bars[-1]["time"] if bars else None
            age = _age_sec(last_bar, now_dt, check_tf)
            closed = market_closed(sym, now_dt)
            stale = (cached is None) or stale_for(
                last_bar, age, market_closed_flag=closed, tf=check_tf)
            if price is None or (stale and not closed):
                from liquidity_desk.data import last_price_fallback as lpf
                lpf.fetch_last_price(sym, allow_network=True, now=now_dt)
        except Exception:
            pass
    return out


# ── сессии / kill-zone (try core.sessions, иначе локальный фолбэк) ─────────

def session_label(now: Any = None, symbol: str | None = None) -> str:
    now_dt = utc_now(now)
    if symbol and market_closed(symbol, now_dt):
        return "Рынок закрыт"
    try:
        from liquidity_desk.core import sessions as sess
        for name in ("session_label", "current_session", "session_for", "session"):
            fn = getattr(sess, name, None)
            if not callable(fn):
                continue
            try:
                val = fn(now_dt, symbol)
            except TypeError:
                try:
                    val = fn(now_dt)
                except TypeError:
                    try:
                        val = fn()
                    except Exception:
                        continue
                except Exception:
                    continue
            if isinstance(val, dict):
                val = val.get("label") or val.get("name") or val.get("session")
            if isinstance(val, str) and val.strip():
                return val
    except Exception:
        pass
    try:
        from liquidity_desk.core.sessions import is_crypto_symbol, CRYPTO_SESSION_LABEL
        if is_crypto_symbol(symbol):
            return CRYPTO_SESSION_LABEL
    except Exception:
        if str(symbol or "").upper() == "BTCUSD":
            return "Крипта 24/7 — сессий нет"
    hour = now_dt.hour
    if 0 <= hour < 7:
        return "Азия"
    if 7 <= hour < 12:
        return "Лондон"
    if 12 <= hour < 17:
        return "Нью-Йорк (оверлап)"
    if 17 <= hour < 22:
        return "Нью-Йорк"
    return "Азия (поздняя)"


def session_short(label: str | None, symbol: str | None = None) -> str:
    """Короткое имя сессии для UI («Азия», «Лондон», «Нью-Йорк», «24/7»)."""
    try:
        from liquidity_desk.core.sessions import is_crypto_symbol
        if is_crypto_symbol(symbol):
            return "24/7"
    except Exception:
        if str(symbol or "").upper() == "BTCUSD":
            return "24/7"
    text = str(label or "")
    for needle, short in (("Рынок закрыт", "Рынок закрыт"),
                          ("Азия", "Азия"), ("Лондон", "Лондон"),
                          ("Нью-Йорк", "Нью-Йорк"),
                          ("Тихоокеанский", "Тихий океан"),
                          ("Крипта", "24/7")):
        if needle in text:
            return short
    return text or "—"


def kill_zone_label(symbol: str, now: Any = None) -> str | None:
    sym = str(symbol or "").upper()
    now_dt = utc_now(now)
    if market_closed(sym, now_dt):
        return None
    try:
        from liquidity_desk.core import sessions as sess
        for name in ("kill_zone", "in_kill_zone", "kill_zone_for"):
            fn = getattr(sess, name, None)
            if not callable(fn):
                continue
            try:
                val = fn(now_dt, sym)
            except TypeError:
                try:
                    val = fn(now_dt)
                except Exception:
                    continue
            if isinstance(val, (tuple, list)) and len(val) == 2:
                active, label = val
                return str(label) if active and label else None
            if isinstance(val, dict):
                val = val.get("name") or val.get("label")
            if isinstance(val, str) and val.strip():
                text = val.strip()
                return None if text.startswith("(") else text
            if val is None:
                return None
    except Exception:
        pass
    try:
        from liquidity_desk.core.sessions import is_crypto_symbol
        if is_crypto_symbol(sym):
            return None
    except Exception:
        pass
    try:
        from liquidity_desk.trading.strategy import in_kill_zone
        ok, name = in_kill_zone(now_dt)
        return name if ok else None
    except Exception:
        return None


# ── индикаторы (чистые функции) ────────────────────────────────────────────

def _ema(values: list[float], span: int) -> list[float]:
    if not values:
        return []
    alpha = 2.0 / (span + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(alpha * v + (1 - alpha) * out[-1])
    return out


def _atr_series(bars: list[dict], period: int = 14) -> list[float]:
    if len(bars) < 2:
        return []
    trs = []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["high"], bars[i]["low"], bars[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return _ema(trs, period)


def _percentile_rank(values: list[float], value: float) -> int | None:
    if not values or not finite(value):
        return None
    below = sum(1 for v in values if v <= value)
    return int(round(100.0 * below / len(values)))


def _swings(bars: list[dict], k: int = 2, lookback: int = 160) -> tuple[list[float], list[float]]:
    chunk = bars[-lookback:]
    highs, lows = [], []
    for i in range(k, len(chunk) - k):
        window = chunk[i - k:i + k + 1]
        if chunk[i]["high"] == max(b["high"] for b in window):
            highs.append(chunk[i]["high"])
        if chunk[i]["low"] == min(b["low"] for b in window):
            lows.append(chunk[i]["low"])
    return highs, lows


def _dedupe_levels(levels: list[float], tol: float) -> list[float]:
    merged: list[float] = []
    for p in sorted(levels):
        if merged and abs(merged[-1] - p) <= tol:
            merged[-1] = (merged[-1] + p) / 2
        else:
            merged.append(p)
    return merged


def _build_levels(bars: list[dict], price: float | None, atr_val: float | None,
                  daily_bars: list[dict]) -> dict:
    if price is None or not finite(price):
        return {"up": [], "down": []}
    atr_ref = float(atr_val) if finite(atr_val) and float(atr_val) > 0 else price * 0.002
    highs, lows = _swings(bars)
    if daily_bars:
        recent = daily_bars[-20:]
        highs.append(max(b["high"] for b in recent))
        lows.append(min(b["low"] for b in recent))
    tol = max(0.3 * atr_ref, price * 0.0005)
    merged = _dedupe_levels(highs + lows, tol)

    def _item(lvl: float, source: str) -> dict:
        return {
            "price": round(lvl, 5),
            "label": f"{source} {round(lvl, 5)}",
            "dist_pct": round((lvl - price) / price * 100.0, 2),
            "dist_atr": round(abs(lvl - price) / atr_ref, 2),
            "source": source,
        }

    up = sorted([lvl for lvl in merged if lvl > price], key=lambda x: x)[:8]
    down = sorted([lvl for lvl in merged if lvl < price], key=lambda x: -x)[:8]
    return {
        "up": [_item(lvl, "swing/уровень") for lvl in up],
        "down": [_item(lvl, "swing/уровень") for lvl in down],
    }


def _build_zones(bars: list[dict], price: float | None,
                 atr_val: float | None) -> list[dict]:
    if len(bars) < 5 or price is None:
        return []
    atr_ref = float(atr_val) if finite(atr_val) and float(atr_val) > 0 else price * 0.002
    zones = []
    recent = bars[-80:]
    for i in range(2, len(recent)):
        a, c = recent[i - 2], recent[i]
        if a["high"] < c["low"]:
            frm, to = a["high"], c["low"]
            if abs(to - price) <= 4 * atr_ref:
                zones.append({"kind": "fvg", "direction": "up",
                              "from": round(frm, 5), "to": round(to, 5),
                              "label": "FVG (бычий имбаланс)"})
        elif a["low"] > c["high"]:
            frm, to = c["high"], a["low"]
            if abs(frm - price) <= 4 * atr_ref:
                zones.append({"kind": "fvg", "direction": "down",
                              "from": round(frm, 5), "to": round(to, 5),
                              "label": "FVG (медвежий имбаланс)"})
    highs, lows = _swings(bars, lookback=200)
    for arr, direction in ((highs, "up"), (lows, "down")):
        for lvl in _dedupe_levels(arr, max(0.15 * atr_ref, price * 0.0003)):
            if (direction == "up" and lvl > price) or (direction == "down" and lvl < price):
                if abs(lvl - price) <= 5 * atr_ref:
                    zones.append({
                        "kind": "liquidity", "direction": direction,
                        "from": round(lvl - 0.1 * atr_ref, 5),
                        "to": round(lvl + 0.1 * atr_ref, 5),
                        "label": "Пул ликвидности (свинг)",
                    })
    # дедуп по (kind, direction, from, to) и ограничение
    seen = set()
    out = []
    for z in reversed(zones):
        key = (z["kind"], z["direction"], z["from"], z["to"])
        if key in seen:
            continue
        seen.add(key)
        out.append(z)
        if len(out) >= 20:
            break
    return list(reversed(out))


def _crypto_context(symbol: str, allow_network: bool, now: Any = None,
                    cache_base: Path | None = None) -> dict:
    sym = str(symbol or "").upper()
    if sym != "BTCUSD":
        return {"funding_pct": None, "oi_change_pct": None}
    base = cache_dir(cache_base)
    path = base / "crypto_context.json"
    now_ts = utc_now(now).timestamp()
    cached = None
    if path.is_file():
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = None
    fresh = bool(cached and now_ts - float(cached.get("fetched_at") or 0) <= 300)
    if allow_network and not fresh:
        try:
            from liquidity_desk.data.crypto_context import fetch_all
            data = fetch_all()
            payload = {"fetched_at": time.time(), "data": data}
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            cached = payload
        except Exception:
            pass
    if not cached or not isinstance(cached.get("data"), dict):
        return {"funding_pct": None, "oi_change_pct": None}
    row = (cached["data"].get("BTCUSDT") or {}) if isinstance(cached["data"], dict) else {}
    funding = row.get("funding_rate")
    funding_pct = round(float(funding) * 100.0, 4) if finite(funding) else None
    oi_now = row.get("open_interest_value")
    oi_prev = cached.get("prev_oi")
    oi_change_pct = None
    if finite(oi_now) and finite(oi_prev) and float(oi_prev) > 0:
        oi_change_pct = round((float(oi_now) / float(oi_prev) - 1.0) * 100.0, 3)
    if finite(oi_now):
        cached["prev_oi"] = oi_now
        try:
            path.write_text(json.dumps(cached, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    return {"funding_pct": funding_pct, "oi_change_pct": oi_change_pct}


def _next_event(symbol: str, now: Any = None, allow_network: bool = False) -> dict | None:
    now_dt = utc_now(now)
    events = None
    try:
        from liquidity_desk.data import econ_calendar
        if allow_network:
            try:
                events = econ_calendar.fetch_calendar_detail().get("events")
            except Exception:
                events = None
        if events is None:
            cached = econ_calendar._load_calendar_cache()
            events = econ_calendar._cached_events(cached) if cached else []
    except Exception:
        return None
    if not events:
        return None
    try:
        from liquidity_desk.core.symbols import SYMBOL_CURRENCIES
        currencies = SYMBOL_CURRENCIES.get(str(symbol).upper(), ["USD"])
        from liquidity_desk.data.econ_calendar import RELEVANT_COUNTRIES
    except Exception:
        currencies = ["USD"]
        RELEVANT_COUNTRIES = {"USD": "US", "EUR": "EU", "GBP": "UK", "JPY": "JP",
                              "AUD": "AU", "CHF": "CH"}
    best = None
    for ev in events:
        if not isinstance(ev, dict):
            continue
        country = str(ev.get("country") or "").upper()
        relevant = any(RELEVANT_COUNTRIES.get(c, "") == country or c in country
                       for c in currencies)
        if not relevant:
            continue
        dt = parse_iso(ev.get("date"))
        if dt is None or dt < now_dt:
            continue
        if best is None or dt < best[0]:
            best = (dt, ev)
    if best is None:
        return None
    return {"title": best[1].get("title") or "", "time_utc": iso_utc(best[0]),
            "symbol": str(symbol).upper()}


def _fmt_candle(bar: dict) -> dict:
    return {
        "time": iso_utc(bar["time"]),
        "open": bar["open"], "high": bar["high"], "low": bar["low"],
        "close": bar["close"], "volume": bar.get("volume", 0.0),
    }


def build_instrument(symbol: str, *, signals: list[dict] | None = None,
                     allow_network: bool = False, fetcher=None,
                     now: Any = None, cache_base: Path | None = None,
                     cutoff_ts: float | None = None) -> dict:
    """Полная карточка инструмента по контракту. KeyError на неизвестный символ."""
    sym = str(symbol or "").upper()
    known = {s["symbol"] for s in all_symbols()}
    if sym not in known:
        raise KeyError(sym)
    now_dt = utc_now(now)
    m15 = load_bars(sym, "15m", allow_network=allow_network, fetcher=fetcher,
                    now=now_dt, cache_base=cache_base)
    d1 = load_bars(sym, "1d", allow_network=allow_network, fetcher=fetcher,
                   now=now_dt, cache_base=cache_base)
    bars = m15.get("bars") or []
    daily = d1.get("bars") or []
    if cutoff_ts is not None:
        bars = [b for b in bars if int(b["time"]) <= int(cutoff_ts)]
        daily = [b for b in daily if int(b["time"]) <= int(cutoff_ts)]
    price = float(bars[-1]["close"]) if bars else (
        float(daily[-1]["close"]) if daily else None)
    change_24h_pct = None
    if bars and len(bars) >= 2:
        target_ts = bars[-1]["time"] - 86400
        ref = None
        for b in bars:
            if b["time"] <= target_ts:
                ref = b
        if ref is not None and ref["close"] > 0:
            change_24h_pct = round((price / ref["close"] - 1.0) * 100.0, 2)
    elif len(daily) >= 2 and daily[-2]["close"] > 0:
        change_24h_pct = round((price / daily[-2]["close"] - 1.0) * 100.0, 2)

    atr_vals = _atr_series(bars, 14)
    atr_val = atr_vals[-1] if atr_vals else None
    atr_pctile = None
    volatility = None
    if len(atr_vals) >= 20:
        window = atr_vals[-100:]
        atr_pctile = _percentile_rank(window, atr_val)
        if atr_pctile is not None:
            volatility = "low" if atr_pctile < 33 else ("high" if atr_pctile >= 66 else "normal")
    trend = "range"
    if bars and len(bars) >= 50:
        closes = [b["close"] for b in bars]
        ema_fast = _ema(closes, 50)[-1]
        ema_slow = _ema(closes, 200)[-1] if len(closes) >= 200 else None
        if price is not None:
            if ema_slow is not None:
                if price > ema_fast > ema_slow:
                    trend = "up"
                elif price < ema_fast < ema_slow:
                    trend = "down"
            elif price > ema_fast:
                trend = "up"
            elif price < ema_fast:
                trend = "down"
    htf_bias = "neutral"
    if daily and price is not None:
        dcloses = [b["close"] for b in daily]
        if len(dcloses) >= 50:
            ema50 = _ema(dcloses, 50)[-1]
            htf_bias = "bullish" if price > ema50 else "bearish"
        elif len(dcloses) >= 20:
            ema20 = _ema(dcloses, 20)[-1]
            htf_bias = "bullish" if price > ema20 else "bearish"
    levels = _build_levels(bars, price, atr_val, daily)
    zones = _build_zones(bars, price, atr_val)

    spread_bps = None
    try:
        from liquidity_desk.core.costs import symbol_costs
        c = symbol_costs(sym)
        spread_bps = round(float(c.get("spread_pct") or 0.0) * 10000.0, 2)
    except Exception:
        spread_bps = None
    volume_vs_avg = None
    if len(bars) >= 21:
        prev = [b.get("volume") or 0.0 for b in bars[-21:-1]]
        avg = sum(prev) / len(prev) if prev else 0.0
        last_v = bars[-1].get("volume") or 0.0
        if avg > 0 and last_v > 0:
            volume_vs_avg = round(last_v / avg, 2)
    crypto_ctx = _crypto_context(sym, allow_network, now=now_dt, cache_base=cache_base)

    last_bar_time = bars[-1]["time"] if bars else (daily[-1]["time"] if daily else None)
    age_sec = _age_sec(last_bar_time, now_dt, "15m")
    mstat = market_status(sym, now_dt)
    closed = bool(mstat.get("market_closed"))
    stale = stale_for(last_bar_time, age_sec, market_closed_flag=closed, tf="15m")
    if cutoff_ts is None and m15.get("source") == "none":
        stale = True
    provider = m15.get("provider") or d1.get("provider")
    fb = _last_price_fallback(sym, allow_network=allow_network, now_dt=now_dt,
                              cutoff_ts=cutoff_ts, price=price, stale=stale,
                              closed=closed)
    if fb is not None:
        price = float(fb["price"])
    price_source = (fb["source"] if fb is not None
                    else ("bars" if price is not None else None))
    freshness = {
        "last_bar_utc": iso_utc(last_bar_time) if last_bar_time else None,
        "age_sec": age_sec,
        "stale": stale,
        "market_closed": closed,
        "market_closed_reason": mstat.get("reason"),
        "provider": provider,
        "price_source": price_source,
        "price_delayed": bool(fb.get("delayed")) if fb is not None else False,
        "last_price_fallback": fb,
    }
    session_full = session_label(now_dt, sym)
    session = session_short(session_full, sym)
    kz = kill_zone_label(sym, now_dt)
    event = _next_event(sym, now_dt, allow_network=allow_network)
    sigs = [s for s in (signals or []) if str(s.get("symbol") or "").upper() == sym]
    if signals is None:
        try:
            from liquidity_desk.desk import journal as journal_mod
            sigs = [s for s in journal_mod.load_signals()
                    if str(s.get("symbol") or "").upper() == sym][:20]
        except Exception:
            sigs = []
    notes = [
        f"Свечи 15m: {provider or 'нет данных'}, {len(bars)} баров, "
        f"источник: {m15.get('source')}",
        f"Дневные свечи: {d1.get('provider') or 'нет данных'}, {len(daily)} баров",
        "Спред/издержки — оценка (assumption), не измерение",
    ]
    if crypto_ctx.get("funding_pct") is None and sym == "BTCUSD":
        notes.append("funding/OI: данных нет (кэш crypto_context пуст)")
    if stale:
        notes.append("Данные устарели или отсутствуют (stale)")
    if fb is not None:
        notes.append(fb.get("caveat") or "цена из веб-источника, возможна задержка")
    if event:
        notes.append(f"Ближайшее событие: {event['title']} ({event['time_utc']})")
    return {
        "symbol": sym,
        "name": symbol_name(sym),
        "precision": symbol_precision(sym),
        "price": round(price, 6) if price is not None else None,
        "price_source": price_source,
        "last_price_fallback": fb,
        "change_24h_pct": change_24h_pct,
        "server_time_utc": iso_utc(now_dt),
        "freshness": freshness,
        "session": session,
        "session_label": session_full,
        "market_closed": closed,
        "kill_zone": kz,
        "regime": {"trend": trend, "atr_pctile": atr_pctile, "volatility": volatility},
        "htf_bias": htf_bias,
        "microstructure": {
            "spread_bps": spread_bps,
            "volume_vs_avg": volume_vs_avg,
            "funding_pct": crypto_ctx.get("funding_pct"),
            "oi_change_pct": crypto_ctx.get("oi_change_pct"),
        },
        "levels": levels,
        "zones": zones,
        "candles": {"tf": "15m",
                    "bars": [_fmt_candle(b) for b in bars[-MAX_CANDLES:]]},
        "signals": sigs,
        "context_notes": notes,
        "next_event": event,
    }


def instrument_summary(symbol: str, *, allow_network: bool = False,
                       fetcher=None, now: Any = None,
                       cache_base: Path | None = None,
                       cutoff_ts: float | None = None) -> dict:
    """Короткая сводка для /now (без полного списка свечей/сигналов)."""
    card = build_instrument(symbol, signals=[], allow_network=allow_network,
                            fetcher=fetcher, now=now, cache_base=cache_base,
                            cutoff_ts=cutoff_ts)
    up = card["levels"]["up"][0] if card["levels"]["up"] else None
    down = card["levels"]["down"][0] if card["levels"]["down"] else None
    return {
        "symbol": card["symbol"], "name": card["name"], "precision": card["precision"],
        "price": card["price"], "price_source": card.get("price_source"),
        "last_price_fallback": card.get("last_price_fallback"),
        "change_24h_pct": card["change_24h_pct"],
        "session": card["session"],
        "session_label": card.get("session_label"),
        "market_closed": card.get("market_closed", False),
        "kill_zone": card["kill_zone"],
        "nearest_level_up": up, "nearest_level_down": down,
        "data_age_sec": card["freshness"]["age_sec"],
        "stale": card["freshness"]["stale"],
        "next_event": card.get("next_event"),
    }
