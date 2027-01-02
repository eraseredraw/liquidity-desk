# -*- coding: utf-8 -*-
"""history_download.py — free long-history bars for the 10 desk symbols.

Downloads history from free, key-less public sources and stores it in the
project bar archive (``var/history/{SYMBOL}_{tf}.json``, see bar_archive.py):

- Dukascopy public datafeed (no key): monthly H1/D1 candle archives (``bi5``,
  LZMA) for the 7 FX pairs, XAUUSD (spot gold) and DAX (DEUIDXEUR CFD), plus
  daily M1 candle archives resampled to 15m for XAUUSD and DAX.
- FXCM candledata (no key): weekly M1 bid/ask CSV for the 7 FX pairs,
  resampled to 15m (bid OHLC; the source publishes no volume, bid/ask spread
  is measured from the same files).
- Binance Vision / Binance USD-M API (no key): monthly 15m/1h/1d klines for
  BTCUSDT as the BTCUSD proxy (spot, base-asset volume), plus USD-M futures
  funding history (funding rate, mark price, spot close and basis).

Conventions:
- ``time`` is the bar OPEN in UTC epoch seconds (left label), matching
  bar_archive.py and Dukascopy/FXCM/Binance bar conventions.
- No-trade placeholders (volume == 0 and open == high == low == close) are
  dropped and counted; missing bars are never filled or forward-filled.
- D1 from Dukascopy is a UTC calendar day; Sunday rows cover only the
  22:00-24:00 UTC session and are dropped, so D1 stays full Mon-Fri days.
- The still-forming last bar (bar end > now) is dropped.
- Progress prints a heartbeat every ~30 s with elapsed/ETA; every request has
  a hard timeout and a run has ``--max-minutes`` cycle timeout.
- Raw downloads are cached under ``var/cache/history_raw`` so a rerun resumes
  instead of re-downloading.

CLI:
  python -m liquidity_desk.data.history_download                 # full run
  python -m liquidity_desk.data.history_download --skip-download # verify only
  python -m liquidity_desk.data.history_download --timeframes 15m --symbols EURUSD
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import gzip
import io
import json
import lzma
import math
import struct
import threading
import time
import urllib.parse
import zipfile
from pathlib import Path

import requests

from liquidity_desk.data import bar_archive as ba

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "var" / "history"
DEFAULT_CACHE = ROOT / "var" / "cache" / "history_raw"
DEFAULT_COVERAGE = ROOT / "docs" / "data" / "coverage.json"
DEFAULT_CROSSCHECK = ROOT / "docs" / "data" / "crosscheck.json"
DEFAULT_SPREADS = ROOT / "docs" / "data" / "spreads_fxcm.json"

SYMBOLS = ("EURUSD", "GBPUSD", "AUDUSD", "USDCHF", "USDJPY",
           "EURJPY", "GBPJPY", "XAUUSD", "DAX", "BTCUSD")
FX_SYMBOLS = ("EURUSD", "GBPUSD", "AUDUSD", "USDCHF", "USDJPY", "EURJPY", "GBPJPY")
DUKA_INSTRUMENT = {s: s for s in FX_SYMBOLS}
DUKA_INSTRUMENT.update({"XAUUSD": "XAUUSD", "DAX": "DEUIDXEUR"})
DUKA_DIGITS = {"EURUSD": 5, "GBPUSD": 5, "AUDUSD": 5, "USDCHF": 5, "USDJPY": 3,
               "EURJPY": 3, "GBPJPY": 3, "XAUUSD": 3, "DAX": 3, "BTCUSD": 1}
PIP = {"EURUSD": 1e-4, "GBPUSD": 1e-4, "AUDUSD": 1e-4, "USDCHF": 1e-4,
       "USDJPY": 1e-2, "EURJPY": 1e-2, "GBPJPY": 1e-2, "XAUUSD": 1e-1, "DAX": 1.0}
DUKA_YAHOO = {"EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "AUDUSD": "AUDUSD=X",
              "USDCHF": "USDCHF=X", "USDJPY": "USDJPY=X", "EURJPY": "EURJPY=X",
              "GBPJPY": "GBPJPY=X", "XAUUSD": "GC=F", "DAX": "^GDAXI"}
LICENSES = {
    "dukascopy": "Dukascopy public datafeed: free, no key, no SLA; not redistributed in git",
    "fxcm": "FXCM public candledata sample: free, no key; not redistributed in git",
    "binance": "Binance public market data: free, no key; not redistributed in git",
    "yahoo": "Yahoo Finance public chart API: free, no key; cross-check only",
    "kraken": "Kraken public OHLC API: free, no key; cross-check only",
}

DUKA_BASE = "http://datafeed.dukascopy.com/datafeed"
FXCM_BASE = "https://candledata.fxcorporate.com/m1"
BINANCE_VISION = "https://data.binance.vision/data/spot/monthly/klines"
BINANCE_FAPI = "https://fapi.binance.com"
YAHOO_BASE = "https://query1.finance.yahoo.com/v8/finance/chart"
KRAKEN_OHLC = "https://api.kraken.com/0/public/OHLC"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36")

_thread_local = threading.local()


def _session() -> requests.Session:
    sess = getattr(_thread_local, "session", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update({"User-Agent": UA, "Accept": "*/*"})
        _thread_local.session = sess
    return sess


def _reset_session() -> requests.Session:
    sess = getattr(_thread_local, "session", None)
    if sess is not None:
        try:
            sess.close()
        except Exception:  # noqa: BLE001
            pass
    _thread_local.session = None
    return _session()


# ── decoding / resampling ────────────────────────────────────────────────────

def decode_duka_candles(raw: bytes, anchor_ts: int, digits: int) -> list[dict]:
    """Decode a Dukascopy ``bi5`` candle file (24-byte big-endian records).

    Record layout: ``>5if`` = time offset in SECONDS from ``anchor_ts``
    (month start for monthly files, day start for daily files), open, close,
    low, high (integers scaled by 10**digits), volume (float32 tick volume).
    """
    blob = lzma.decompress(raw, format=lzma.FORMAT_ALONE)
    scale = float(10 ** digits)
    rows: list[dict] = []
    for i in range(0, len(blob) - 23, 24):
        off, o, c, lo, hi, vol = struct.unpack(">5if", blob[i:i + 24])
        rows.append({
            "time": int(anchor_ts) + int(off),
            "open": round(o / scale, digits),
            "high": round(hi / scale, digits),
            "low": round(lo / scale, digits),
            "close": round(c / scale, digits),
            "volume": float(vol),
        })
    return rows


def resample_rows(rows: list[dict], step_seconds: int) -> list[dict]:
    """Aggregate left-labelled bars into ``step_seconds`` buckets.

    Buckets are built only from rows that exist (no empty-bucket filling).
    Open = first, high = max, low = min, close = last, volume = sum when every
    row carries volume; otherwise volume is omitted.
    """
    buckets: dict[int, dict] = {}
    has_volume = bool(rows) and all("volume" in r for r in rows)
    for r in sorted(rows, key=lambda x: x["time"]):
        bucket = (int(r["time"]) // step_seconds) * step_seconds
        cur = buckets.get(bucket)
        if cur is None:
            buckets[bucket] = {
                "time": bucket, "open": r["open"], "high": r["high"],
                "low": r["low"], "close": r["close"],
                "volume": r.get("volume", 0.0) if has_volume else None,
            }
        else:
            cur["high"] = max(cur["high"], r["high"])
            cur["low"] = min(cur["low"], r["low"])
            cur["close"] = r["close"]
            if has_volume:
                cur["volume"] += r.get("volume", 0.0)
    out = []
    for t in sorted(buckets):
        row = buckets[t]
        if not has_volume:
            row.pop("volume", None)
        out.append(row)
    return out


def is_no_trade(row: dict) -> bool:
    """A Dukascopy placeholder bar: zero tick volume and a flat price."""
    vol = row.get("volume")
    return (vol is not None and float(vol) == 0.0
            and row["open"] == row["high"] == row["low"] == row["close"])


def drop_no_trade(rows: list[dict]) -> tuple[list[dict], int]:
    kept = [r for r in rows if not is_no_trade(r)]
    return kept, len(rows) - len(kept)


def sanitize_rows(rows: list[dict], step_seconds: int, now_ts: float) -> dict:
    """Sort, dedupe by time (last wins), drop invalid and still-forming bars."""
    by_time: dict[int, dict] = {}
    invalid = 0
    for row in rows:
        try:
            t = int(row["time"])
            o, h, lo, c = (float(row["open"]), float(row["high"]),
                           float(row["low"]), float(row["close"]))
        except (KeyError, TypeError, ValueError):
            invalid += 1
            continue
        if t <= 0 or not all(math.isfinite(v) and v > 0 for v in (o, h, lo, c)):
            invalid += 1
            continue
        if h < lo or h < max(o, c) or lo > min(o, c):
            invalid += 1
            continue
        rec = {"time": t, "open": o, "high": h, "low": lo, "close": c}
        vol = row.get("volume")
        if vol is not None:
            try:
                vol = float(vol)
            except (TypeError, ValueError):
                vol = None
            if vol is not None and math.isfinite(vol) and vol >= 0:
                rec["volume"] = vol
        by_time[t] = rec
    duplicates = len(rows) - invalid - len(by_time)
    merged = [by_time[t] for t in sorted(by_time)]
    forming = [r for r in merged if r["time"] + step_seconds > now_ts]
    closed = [r for r in merged if r["time"] + step_seconds <= now_ts]
    return {"rows": closed, "duplicates": max(duplicates, 0),
            "invalid": invalid, "forming_dropped": len(forming)}


# ── network helpers ──────────────────────────────────────────────────────────

def _cached_get(session: requests.Session, url: str, cache_path: Path,
                *, retries: int = 10) -> bytes | None:
    """GET with on-disk cache and a 404 marker; returns None for 404."""
    marker = cache_path.with_suffix(cache_path.suffix + ".404")
    if cache_path.is_file():
        return cache_path.read_bytes()
    if marker.is_file():
        return None
    last_err = ""
    for attempt in range(retries):
        try:
            resp = session.get(url, timeout=(10, 30))
            if resp.status_code == 404:
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text("404", encoding="utf-8")
                return None
            if resp.status_code == 200 and resp.content:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = cache_path.with_suffix(cache_path.suffix + ".tmp")
                tmp.write_bytes(resp.content)
                tmp.replace(cache_path)
                return resp.content
            last_err = f"http {resp.status_code}"
            if resp.status_code >= 500:
                # Dukascopy answers 503 under load/rate limiting; back off.
                time.sleep(min(20.0, 2.0 * (attempt + 1)))
                continue
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}: {str(exc)[:80]}"
            session = _reset_session()
            session = _thread_local.session
        time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"download failed: {url} ({last_err})")


def _month_list(start_year: int, end_year: int, end_month: int) -> list[tuple[int, int]]:
    out = []
    for y in range(start_year, end_year + 1):
        last_m = end_month if y == end_year else 12
        for m in range(1, last_m + 1):
            out.append((y, m))
    return out


def last_complete_month(now: dt.datetime) -> tuple[int, int]:
    """(year, month) of the last fully closed month before ``now`` (UTC)."""
    first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    prev = first - dt.timedelta(days=1)
    return prev.year, prev.month


def _epoch(year: int, month: int, day: int = 1) -> int:
    return int(dt.datetime(year, month, day, tzinfo=dt.timezone.utc).timestamp())


_DEADLINE: float | None = None


def _run_parallel(tasks, fn, workers: int, label: str, heartbeat: float = 30.0):
    """Map ``fn`` over tasks in ``workers`` threads with progress heartbeat."""
    results = []
    done = 0
    total = len(tasks)
    started = time.time()
    last_beat = started
    with cf.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        for res in ex.map(fn, tasks):
            results.append(res)
            done += 1
            now = time.time()
            if _DEADLINE is not None and now > _DEADLINE:
                raise TimeoutError(f"cycle timeout while running {label} at {done}/{total}")
            if done == total or now - last_beat >= heartbeat:
                rate = done / max(now - started, 1e-6)
                eta = (total - done) / rate if rate > 0 else 0.0
                print(f"  {label}: {done}/{total} {rate:.1f} req/s "
                      f"elapsed {now - started:.0f}s ETA {eta:.0f}s", flush=True)
                last_beat = now
    return results


# ── Dukascopy ────────────────────────────────────────────────────────────────

def duka_month_url(instr: str, year: int, month: int, kind: str) -> str:
    return f"{DUKA_BASE}/{instr}/{year}/{month - 1:02d}/BID_candles_{kind}.bi5"


def duka_day_url(instr: str, year: int, month: int, day: int) -> str:
    return f"{DUKA_BASE}/{instr}/{year}/{month - 1:02d}/{day:02d}/BID_candles_min_1.bi5"


def download_duka_archive(symbol: str, tf: str, *, start_year: int,
                          end_ym: tuple[int, int], now_ts: float,
                          cache_dir: Path, workers: int, delay: float) -> dict:
    """Download Dukascopy monthly H1 or D1 candles for one symbol."""
    instr = DUKA_INSTRUMENT[symbol]
    digits = DUKA_DIGITS[symbol]
    kind = "hour_1" if tf == "1h" else "day_1"
    step = ba.INTERVAL_SECONDS[tf]
    months = _month_list(start_year, end_ym[0], end_ym[1])

    def task(ym):
        year, month = ym
        url = duka_month_url(instr, year, month, kind)
        cache_path = cache_dir / "duka" / instr / f"{year}" / f"{month:02d}" / f"{kind}.bi5"
        raw = _cached_get(_session(), url, cache_path)
        time.sleep(delay)
        if raw is None:
            return []
        return decode_duka_candles(raw, _epoch(year, month), digits)

    chunks = _run_parallel(months, task, workers, f"duka {symbol} {tf}")
    rows = [r for chunk in chunks for r in chunk]
    kept, no_trade = drop_no_trade(rows)
    sunday_dropped = 0
    if tf == "1d":
        # Dukascopy D1 bars are UTC calendar days; Sunday rows cover only the
        # 22:00-24:00 UTC session, so keep full Mon-Fri days only.
        before = len(kept)
        kept = [r for r in kept
                if dt.datetime.fromtimestamp(r["time"], dt.timezone.utc).weekday() != 6]
        sunday_dropped = before - len(kept)
    clean = sanitize_rows(kept, step, now_ts)
    return {"rows": clean["rows"], "no_trade_dropped": no_trade,
            "sunday_dropped": sunday_dropped,
            "duplicates": clean["duplicates"], "invalid": clean["invalid"],
            "forming_dropped": clean["forming_dropped"],
            "source": f"dukascopy:{instr}:BID_candles_{kind}"}


def _fetch_duka_15m_day(instr: str, digits: int, day: dt.date,
                        cache_dir: Path, delay: float) -> list[dict]:
    """Fetch one Dukascopy daily M1 file and resample it to 15m."""
    url = duka_day_url(instr, day.year, day.month, day.day)
    cache_path = (cache_dir / "duka" / instr / f"{day.year}" / f"{day.month:02d}"
                  / "min_1" / f"{day.day:02d}.bi5")
    try:
        raw = _cached_get(_session(), url, cache_path)
    except RuntimeError as exc:
        print(f"  WARN skip {instr} {day}: {exc}", flush=True)
        return []
    time.sleep(delay)
    if raw is None:
        return []
    anchor = int(dt.datetime(day.year, day.month, day.day,
                             tzinfo=dt.timezone.utc).timestamp())
    m1 = decode_duka_candles(raw, anchor, digits)
    # Resample per day to keep memory bounded (1440 M1 rows -> 96 bars).
    return resample_rows(m1, ba.INTERVAL_SECONDS["15m"])


def download_duka_15m(symbol: str, *, days: int, now: dt.datetime,
                      cache_dir: Path, workers: int, delay: float) -> dict:
    """Download Dukascopy daily M1 candles and resample them to 15m."""
    instr = DUKA_INSTRUMENT[symbol]
    digits = DUKA_DIGITS[symbol]
    end_day = now.date() - dt.timedelta(days=1)
    start_day = end_day - dt.timedelta(days=days - 1)
    day_list = []
    cur = start_day
    while cur <= end_day:
        day_list.append(cur)
        cur += dt.timedelta(days=1)

    def task(day):
        return _fetch_duka_15m_day(instr, digits, day, cache_dir, delay)

    chunks = _run_parallel(day_list, task, workers, f"duka {symbol} 15m(m1)")
    resampled = [r for chunk in chunks for r in chunk]
    kept, no_trade = drop_no_trade(resampled)
    clean = sanitize_rows(kept, ba.INTERVAL_SECONDS["15m"], now.timestamp())
    return {"rows": clean["rows"], "no_trade_dropped": no_trade,
            "duplicates": clean["duplicates"], "invalid": clean["invalid"],
            "forming_dropped": clean["forming_dropped"],
            "source": f"dukascopy:{instr}:BID_candles_min_1_resampled_15m"}


# ── FXCM ─────────────────────────────────────────────────────────────────────

def parse_fxcm_m1(text: str, *, with_spread: bool = False):
    """Parse FXCM M1 CSV (DateTime UTC, Bid OHLC, Ask OHLC).

    Returns ``(rows, spreads)`` when ``with_spread`` else ``rows``. Rows have
    no volume (the source does not publish it); spreads are tuples
    ``(time, bid_close, ask_close)``.
    """
    rows: list[dict] = []
    spreads: list[tuple[int, float, float]] = []
    lines = text.strip().splitlines()
    for line in lines[1:]:
        parts = line.split(",")
        if len(parts) < 9:
            continue
        try:
            stamp = dt.datetime.strptime(parts[0], "%m/%d/%Y %H:%M:%S.%f")
            ts = int(stamp.replace(tzinfo=dt.timezone.utc).timestamp())
            o, h, lo, c = (float(parts[1]), float(parts[2]),
                           float(parts[3]), float(parts[4]))
            ask_c = float(parts[8])
        except (ValueError, IndexError):
            continue
        rows.append({"time": ts, "open": o, "high": h, "low": lo, "close": c})
        if with_spread:
            spreads.append((ts, c, ask_c))
    return (rows, spreads) if with_spread else rows


def _iso_weeks(start: dt.date, end: dt.date) -> list[tuple[int, int]]:
    weeks = set()
    cur = start - dt.timedelta(days=2)
    while cur <= end + dt.timedelta(days=1):
        iso = cur.isocalendar()
        weeks.add((int(iso[0]), int(iso[1])))
        cur += dt.timedelta(days=1)
    return sorted(weeks)


def download_fxcm_15m(symbol: str, *, start: dt.date, end: dt.date,
                      cache_dir: Path, workers: int, delay: float) -> dict:
    """Download FXCM weekly M1 bid/ask files and resample to 15m bid bars."""
    weeks = _iso_weeks(start, end)
    lo_ts = int(dt.datetime(start.year, start.month, start.day,
                            tzinfo=dt.timezone.utc).timestamp())
    hi_ts = int(dt.datetime(end.year, end.month, end.day,
                            tzinfo=dt.timezone.utc).timestamp()) + 86400

    def task(yw):
        year, week = yw
        url = f"{FXCM_BASE}/{symbol}/{year}/{week}.csv.gz"
        cache_path = cache_dir / "fxcm" / "m1" / symbol / f"{year}" / f"{week}.csv.gz"
        raw = _cached_get(_session(), url, cache_path)
        time.sleep(delay)
        if raw is None:
            return [], []
        text = gzip.decompress(raw).decode("utf-8", errors="replace")
        rows, spreads = parse_fxcm_m1(text, with_spread=True)
        rows = [r for r in rows if lo_ts <= r["time"] < hi_ts]
        spreads = [s for s in spreads if lo_ts <= s[0] < hi_ts]
        return rows, spreads

    chunks = _run_parallel(weeks, task, workers, f"fxcm {symbol} m1")
    m1 = [r for rows, _ in chunks for r in rows]
    spreads = [s for _, sp in chunks for s in sp]
    resampled = resample_rows(m1, ba.INTERVAL_SECONDS["15m"])
    clean = sanitize_rows(resampled, ba.INTERVAL_SECONDS["15m"], time.time())
    return {"rows": clean["rows"], "duplicates": clean["duplicates"],
            "invalid": clean["invalid"], "forming_dropped": clean["forming_dropped"],
            "spreads": spreads,
            "source": f"fxcm:{symbol}:m1_bid_resampled_15m"}


def gapfill_fx_15m(symbol: str, *, out_dir: Path, cache_dir: Path,
                   workers: int, delay: float, now_ts: float) -> dict:
    """Fill FXCM 15m archive holes (missing weeks) with Dukascopy M1 bars.

    FXCM's free sample misses some weeks (HTTP 404). For every weekday with
    no 15m bar in the archive, Dukascopy daily M1 is fetched and resampled;
    only timestamps absent from the archive are added, so FXCM bars win.
    """
    path = ba.archive_path(symbol, "15m", root=out_dir)
    if not path.is_file():
        return {"symbol": symbol, "gapfill_days": 0, "gapfill_rows": 0}
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("rows") or []
    if not rows:
        return {"symbol": symbol, "gapfill_days": 0, "gapfill_rows": 0}
    have_days = {dt.datetime.fromtimestamp(r["time"], dt.timezone.utc).date()
                 for r in rows}
    first = dt.datetime.fromtimestamp(rows[0]["time"], dt.timezone.utc).date()
    last = dt.datetime.fromtimestamp(rows[-1]["time"], dt.timezone.utc).date()
    # Also cover the tail after the last FXCM bar (e.g. a missing final week).
    end_date = dt.datetime.fromtimestamp(now_ts, dt.timezone.utc).date() - dt.timedelta(days=1)
    last = max(last, end_date)
    missing = []
    cur = first
    while cur <= last:
        if cur.weekday() < 5 and cur not in have_days:
            missing.append(cur)
        cur += dt.timedelta(days=1)
    if not missing:
        return {"symbol": symbol, "gapfill_days": 0, "gapfill_rows": 0}
    instr = DUKA_INSTRUMENT[symbol]
    digits = DUKA_DIGITS[symbol]

    def task(day):
        return _fetch_duka_15m_day(instr, digits, day, cache_dir, delay)

    chunks = _run_parallel(missing, task, workers, f"gapfill {symbol} 15m")
    extra = [r for chunk in chunks for r in chunk]
    extra, _ = drop_no_trade(extra)
    extra = sanitize_rows(extra, ba.INTERVAL_SECONDS["15m"], now_ts)["rows"]
    existing = {r["time"] for r in rows}
    added = [r for r in extra if r["time"] not in existing]
    if not added:
        return {"symbol": symbol, "gapfill_days": len(missing), "gapfill_rows": 0}
    merged = sanitize_rows(rows + added, ba.INTERVAL_SECONDS["15m"], now_ts)["rows"]
    src = str(data.get("source") or f"fxcm:{symbol}")
    if "dukascopy" not in src:
        src = f"{src}+dukascopy:{instr}:min_1_gapfill"
    written = write_archive(symbol, "15m", merged, src, out_dir=out_dir)
    return {"symbol": symbol, "gapfill_days": len(missing),
            "gapfill_rows": len(added), "total": written["total"], "source": src}


def summarize_spreads(symbol: str, spreads: list[tuple[int, float, float]]) -> dict:
    """Spread statistics (ask_close - bid_close) overall and by UTC hour."""
    pip = PIP.get(symbol, 1e-4)
    vals = [a - b for _, b, a in spreads if a > 0 and b > 0]
    if not vals:
        return {"symbol": symbol, "n": 0}
    vals_sorted = sorted(vals)
    by_hour: dict[int, list[float]] = {}
    for ts, b, a in spreads:
        if a > 0 and b > 0:
            hour = dt.datetime.fromtimestamp(ts, dt.timezone.utc).hour
            by_hour.setdefault(hour, []).append((a - b) / pip)
    return {
        "symbol": symbol,
        "n": len(vals),
        "median_spread": round(vals_sorted[len(vals_sorted) // 2], 8),
        "mean_spread": round(sum(vals) / len(vals), 8),
        "p90_spread": round(vals_sorted[int(len(vals_sorted) * 0.9)], 8),
        "median_spread_pips": round(vals_sorted[len(vals_sorted) // 2] / pip, 4),
        "mean_spread_pips": round(sum(vals) / len(vals) / pip, 4),
        "p90_spread_pips": round(vals_sorted[int(len(vals_sorted) * 0.9)] / pip, 4),
        "median_by_hour_utc_pips": {
            str(h): round(sorted(v)[len(v) // 2], 4) for h, v in sorted(by_hour.items())
        },
    }


# ── Binance ──────────────────────────────────────────────────────────────────

def epoch_seconds_from_number(value) -> int | None:
    """Read an epoch number whose unit is implied by magnitude.

    Binance spot archives use milliseconds through 2024 and microseconds from
    2025-01-01; the magnitude tells them apart (10**14 vs 10**11).
    """
    try:
        t = int(float(value))
    except (TypeError, ValueError):
        return None
    if t >= 10 ** 14:
        return t // 1_000_000
    if t >= 10 ** 11:
        return t // 1_000
    if t >= 10 ** 9:
        return t
    return None


def parse_binance_klines_csv(text: str) -> list[dict]:
    """Parse Binance Vision klines CSV: open_time (ms or us), OHLC, base volume."""
    rows = []
    for line in text.strip().splitlines():
        parts = line.split(",")
        if len(parts) < 6:
            continue
        ts = epoch_seconds_from_number(parts[0])
        if ts is None:
            continue
        try:
            o, h, lo, c, vol = (float(parts[1]), float(parts[2]),
                                float(parts[3]), float(parts[4]), float(parts[5]))
        except ValueError:
            continue
        rows.append({"time": ts, "open": o, "high": h,
                     "low": lo, "close": c, "volume": vol})
    return rows


def fetch_binance_api_klines(pair: str, tf: str, start_ms: int, end_ms: int,
                             *, market: str = "spot") -> list[dict]:
    """Binance klines API fallback for months missing from Vision."""
    if market == "futures_um":
        base, limit = f"{BINANCE_FAPI}/fapi/v1/klines", 1500
    else:
        base, limit = "https://api.binance.com/api/v3/klines", 1000
    rows: list[dict] = []
    cur = start_ms
    while cur < end_ms:
        url = (f"{base}?symbol={pair}&interval={tf}"
               f"&startTime={cur}&endTime={end_ms}&limit={limit}")
        resp = _session().get(url, timeout=30)
        resp.raise_for_status()
        batch = resp.json()
        if not batch:
            break
        for k in batch:
            rows.append({"time": int(k[0]) // 1000, "open": float(k[1]),
                         "high": float(k[2]), "low": float(k[3]),
                         "close": float(k[4]), "volume": float(k[5])})
        nxt = int(batch[-1][0]) + 1
        if nxt <= cur:
            break
        cur = nxt
        time.sleep(0.15)
    return rows


def download_binance_archive(symbol: str, tf: str, *, start_ym: tuple[int, int],
                             end_ym: tuple[int, int], now_ts: float,
                             cache_dir: Path, workers: int, delay: float,
                             market: str = "spot") -> dict:
    """Download Binance Vision monthly klines for BTCUSDT (BTCUSD proxy)."""
    step = ba.INTERVAL_SECONDS[tf]
    months = _month_list(start_ym[0], end_ym[0], end_ym[1])
    months = [ym for ym in months if ym >= start_ym]
    if market == "futures_um":
        vision = "https://data.binance.vision/data/futures/um/monthly/klines/BTCUSDT"
    else:
        vision = f"{BINANCE_VISION}/BTCUSDT"

    def task(ym):
        year, month = ym
        url = f"{vision}/{tf}/BTCUSDT-{tf}-{year}-{month:02d}.zip"
        if market == "futures_um":
            cache_path = (cache_dir / "binance" / "futures_um" / "BTCUSDT" / tf
                          / f"{year}-{month:02d}.zip")
        else:
            cache_path = cache_dir / "binance" / "BTCUSDT" / tf / f"{year}-{month:02d}.zip"
        raw = _cached_get(_session(), url, cache_path)
        time.sleep(delay)
        if raw is None:
            # Monthly archive not published yet: fall back to the klines API.
            api_cache = cache_path.with_suffix(".api.json")
            if api_cache.is_file():
                return json.loads(api_cache.read_text(encoding="utf-8"))
            start_dt = dt.datetime(year, month, 1, tzinfo=dt.timezone.utc)
            end_dt = (start_dt.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
            rows = fetch_binance_api_klines(
                "BTCUSDT", tf, int(start_dt.timestamp() * 1000),
                int(end_dt.timestamp() * 1000) - 1, market=market)
            api_cache.parent.mkdir(parents=True, exist_ok=True)
            api_cache.write_text(json.dumps(rows), encoding="utf-8")
            return rows
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            name = zf.namelist()[0]
            text = zf.read(name).decode("utf-8")
        return parse_binance_klines_csv(text)

    chunks = _run_parallel(months, task, workers, f"binance {symbol} {tf} {market}")
    rows = [r for chunk in chunks for r in chunk]
    clean = sanitize_rows(rows, step, now_ts)
    return {"rows": clean["rows"], "duplicates": clean["duplicates"],
            "invalid": clean["invalid"], "forming_dropped": clean["forming_dropped"],
            "source": f"binance:BTCUSDT_{market}:{tf}"}


def download_btc_funding(*, cache_dir: Path, out_dir: Path) -> dict:
    """Fetch Binance USD-M BTCUSDT funding history + spot/perp basis.

    Funding settles at 00:00/08:00/16:00 UTC. Spot and perp closes are taken
    from the 1h bars that CLOSED at the funding instant (stamped
    funding_time - 3600), i.e. point-in-time known at settlement. Basis uses
    the API mark price where present (2023-08+) and the perp 1h close
    otherwise.
    """
    sess = _session()
    records: list[dict] = []
    # BTCUSDT USD-M perpetual started 2019-09; startTime=0 makes the API return
    # only the latest 500 settlements, so paginate from the listing month.
    start_ms = 1567296000000
    while True:
        url = (f"{BINANCE_FAPI}/fapi/v1/fundingRate?symbol=BTCUSDT"
               f"&limit=1000&startTime={start_ms}")
        resp = sess.get(url, timeout=30)
        resp.raise_for_status()
        batch = resp.json()
        if not batch:
            break
        records.extend(batch)
        nxt = int(batch[-1]["fundingTime"]) + 1
        if nxt <= start_ms or len(batch) < 1000:
            break
        start_ms = nxt
        time.sleep(0.2)
    now = dt.datetime.now(dt.timezone.utc)
    now_ts = now.timestamp()
    end_ym = last_complete_month(now)
    spot = download_binance_archive(
        "BTCUSD", "1h", start_ym=(2019, 9), end_ym=end_ym, now_ts=now_ts,
        cache_dir=cache_dir, workers=4, delay=0.02, market="spot")
    perp = download_binance_archive(
        "BTCUSD", "1h", start_ym=(2019, 9), end_ym=end_ym, now_ts=now_ts,
        cache_dir=cache_dir, workers=4, delay=0.02, market="futures_um")
    cur_start = (dt.datetime(end_ym[0], end_ym[1], 1, tzinfo=dt.timezone.utc)
                 + dt.timedelta(days=32)).replace(day=1)
    # The current month is partial; bars are only kept if already closed.
    extra_spot = sanitize_rows(fetch_binance_api_klines(
        "BTCUSDT", "1h", int(cur_start.timestamp() * 1000),
        int(now_ts * 1000), market="spot"), 3600, now_ts)["rows"]
    extra_perp = sanitize_rows(fetch_binance_api_klines(
        "BTCUSDT", "1h", int(cur_start.timestamp() * 1000),
        int(now_ts * 1000), market="futures_um"), 3600, now_ts)["rows"]
    spot_close = {r["time"]: r["close"] for r in spot["rows"]}
    spot_close.update({r["time"]: r["close"] for r in extra_spot})
    perp_close = {r["time"]: r["close"] for r in perp["rows"]}
    perp_close.update({r["time"]: r["close"] for r in extra_perp})
    rows = []
    for rec in records:
        t = int(rec["fundingTime"]) // 1000
        rate = float(rec["fundingRate"])
        mark = float(rec["markPrice"]) if rec.get("markPrice") else None
        bar_t = ((t - 3600) // 3600) * 3600
        sc = spot_close.get(bar_t)
        pc = perp_close.get(bar_t)
        if sc and mark:
            basis = round(mark / sc - 1.0, 8)
        elif sc and pc:
            basis = round(pc / sc - 1.0, 8)
        else:
            basis = None
        rows.append({"time": t, "funding_rate": rate, "mark_price": mark,
                     "spot_close": sc, "perp_close": pc, "basis": basis})
    rows.sort(key=lambda r: r["time"])
    payload = {
        "symbol": "BTCUSD", "kind": "funding", "timeframe": "8h",
        "source": "binance:BTCUSDT_um_fundingRate+spot_1h+perp_1h",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "rows": rows,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "BTCUSD_funding.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return {"path": str(path), "rows": len(rows),
            "first": rows[0]["time"] if rows else None,
            "last": rows[-1]["time"] if rows else None}


# ── archive writer ───────────────────────────────────────────────────────────

def write_archive(symbol: str, tf: str, rows: list[dict], source: str, *,
                  out_dir: Path, append: bool = False) -> dict:
    path = ba.archive_path(symbol, tf, root=out_dir)
    if not append and path.exists():
        path.unlink()
    return ba.archive_rows(symbol, tf, rows, root=out_dir, source=source)


# ── cross-checks ─────────────────────────────────────────────────────────────

def fetch_yahoo_chart(symbol: str, interval: str, period1: int, period2: int) -> list[dict]:
    url = (f"{YAHOO_BASE}/{urllib.parse.quote(symbol)}?interval={interval}"
           f"&period1={period1}&period2={period2}")
    resp = _session().get(url, timeout=30)
    resp.raise_for_status()
    res = (resp.json().get("chart") or {}).get("result") or []
    if not res:
        return []
    ts = res[0].get("timestamp") or []
    quote = (res[0].get("indicators") or {}).get("quote") or [{}]
    closes = quote[0].get("close") or []
    out = []
    for t, c in zip(ts, closes):
        if c is None:
            continue
        out.append({"time": int(t), "close": float(c)})
    return out


def _diff_stats(diffs: list[float], scale: float = 1.0) -> dict:
    if not diffs:
        return {"n": 0}
    absd = sorted(abs(d) for d in diffs)
    return {
        "n": len(diffs),
        "median_abs": round(absd[len(absd) // 2] * scale, 6),
        "p90_abs": round(absd[int(len(absd) * 0.9)] * scale, 6),
        "max_abs": round(absd[-1] * scale, 6),
        "mean_signed": round(sum(diffs) / len(diffs) * scale, 6),
    }


def run_crosschecks(*, out_dir: Path, cache_dir: Path) -> dict:
    """Compare archive sources against independent free feeds."""
    now = dt.datetime.now(dt.timezone.utc)
    now_ts = int(now.timestamp())
    report: dict = {"generated_at": now.isoformat(), "checks": {}}

    def guard(name, fn):
        try:
            report["checks"][name] = fn()
        except Exception as exc:  # noqa: BLE001
            report["checks"][name] = {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}

    def by_date(symbol):
        return {dt.datetime.fromtimestamp(r["time"], dt.timezone.utc).date(): r
                for r in ba.load_archive(symbol, "1d", root=out_dir)["rows"]}

    def check_eur_d1():
        d1 = by_date("EURUSD")
        yh = fetch_yahoo_chart("EURUSD=X", "1d", _epoch(2004, 1), now_ts)
        ymap = {dt.datetime.fromtimestamp(r["time"], dt.timezone.utc).date(): r["close"]
                for r in yh}
        diffs = [row["close"] - ymap[d] for d, row in d1.items() if d in ymap]
        return {"reference": "yahoo:EURUSD=X:1d", "unit": "pips (1e-4)",
                **_diff_stats(diffs, 1e4)}

    def check_eur_h1():
        h1 = {r["time"]: r for r in ba.load_archive("EURUSD", "1h", root=out_dir)["rows"]}
        yh = fetch_yahoo_chart("EURUSD=X", "1h", now_ts - 729 * 86400, now_ts)
        ymap = {r["time"]: r["close"] for r in yh}
        diffs = [row["close"] - ymap[t] for t, row in h1.items() if t in ymap]
        return {"reference": "yahoo:EURUSD=X:1h (729d)", "unit": "pips (1e-4)",
                **_diff_stats(diffs, 1e4)}

    def check_eur_fxcm():
        h1 = {r["time"]: r for r in ba.load_archive("EURUSD", "1h", root=out_dir)["rows"]}
        # FXCM rows carry no volume; Dukascopy gapfill rows do. Compare only
        # FXCM rows so the check stays an independent-source comparison.
        m15 = [r for r in ba.load_archive("EURUSD", "15m", root=out_dir)["rows"]
               if "volume" not in r]
        fxcm_h1 = resample_rows(m15, 3600)
        diffs = [row["close"] - h1[row["time"]]["close"]
                 for row in fxcm_h1 if row["time"] in h1]
        return {"reference": "fxcm EURUSD 15m archive resampled to 1h",
                "unit": "pips (1e-4)", **_diff_stats(diffs, 1e4)}

    def check_btc_kraken():
        d1 = by_date("BTCUSD")
        kraken = _session().get(
            f"{KRAKEN_OHLC}?pair=XBTUSD&interval=1440", timeout=30).json()
        k_rows = list((kraken.get("result") or {}).get("XXBTZUSD") or [])
        diffs = []
        for k in k_rows:
            day = dt.datetime.fromtimestamp(int(k[0]), dt.timezone.utc).date()
            row = d1.get(day)
            if row is not None:
                diffs.append(row["close"] / float(k[4]) - 1.0)
        return {"reference": "kraken:XBTUSD:1d (last 720 bars)",
                "unit": "relative close diff", **_diff_stats(diffs, 1.0)}

    def check_dax():
        d1 = by_date("DAX")
        yh = fetch_yahoo_chart("^GDAXI", "1d", _epoch(2014, 1), now_ts)
        ymap = {dt.datetime.fromtimestamp(r["time"], dt.timezone.utc).date(): r["close"]
                for r in yh}
        diffs = [row["close"] - ymap[d] for d, row in d1.items() if d in ymap]
        return {"reference": "yahoo:^GDAXI:1d (spot index)", "unit": "index points",
                **_diff_stats(diffs, 1.0)}

    def check_xau():
        d1 = by_date("XAUUSD")
        yh = fetch_yahoo_chart("GC=F", "1d", _epoch(2004, 1), now_ts)
        ymap = {dt.datetime.fromtimestamp(r["time"], dt.timezone.utc).date(): r["close"]
                for r in yh}
        diffs = [row["close"] - ymap[d] for d, row in d1.items() if d in ymap]
        return {"reference": "yahoo:GC=F:1d (COMEX futures, different instrument)",
                "unit": "USD/oz", **_diff_stats(diffs, 1.0)}

    guard("EURUSD_1d_dukascopy_vs_yahoo", check_eur_d1)
    guard("EURUSD_1h_dukascopy_vs_yahoo", check_eur_h1)
    guard("EURUSD_15m_fxcm_resampled_1h_vs_dukascopy_1h", check_eur_fxcm)
    guard("BTCUSD_1d_binance_vs_kraken", check_btc_kraken)
    guard("DAX_1d_dukascopy_vs_yahoo", check_dax)
    guard("XAUUSD_1d_dukascopy_vs_yahoo_GC=F", check_xau)
    return report


# ── coverage ─────────────────────────────────────────────────────────────────

def coverage_for_file(path: Path, symbol: str, tf: str) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    raw_rows = payload.get("rows") or []
    step = ba.INTERVAL_SECONDS[tf]
    cleaned = ba._clean(raw_rows)
    times = [r["time"] for r in cleaned]
    sorted_unique = times == sorted(set(times))
    gaps = []
    for a, b in zip(times, times[1:]):
        delta = b - a
        if delta > step:
            gaps.append(delta // step - 1)
    vol_rows = [r for r in raw_rows if r.get("volume") is not None]
    pos_vol = [r for r in vol_rows if float(r["volume"]) > 0]
    weekend = sum(1 for t in times
                  if dt.datetime.fromtimestamp(t, dt.timezone.utc).weekday() >= 5)
    grid_slots = ((times[-1] - times[0]) // step + 1) if times else 0
    src = str(payload.get("source") or "")
    src_key = src.split(":")[0]
    return {
        "symbol": symbol, "tf": tf, "rows": len(cleaned),
        "raw_rows": len(raw_rows),
        "first": times[0] if times else None,
        "last": times[-1] if times else None,
        "first_utc": (dt.datetime.fromtimestamp(times[0], dt.timezone.utc).isoformat()
                      if times else None),
        "last_utc": (dt.datetime.fromtimestamp(times[-1], dt.timezone.utc).isoformat()
                     if times else None),
        "sorted_unique": sorted_unique,
        "missing_vs_grid": max(grid_slots - len(times), 0),
        "gap_count": len(gaps),
        "max_gap_bars": max(gaps) if gaps else 0,
        "weekend_bars": weekend,
        "volume_rows": len(vol_rows),
        "volume_positive_share": (round(len(pos_vol) / len(cleaned), 4)
                                  if cleaned else None),
        "source": src,
        "license": LICENSES.get(src_key, "unknown"),
    }


def build_coverage(out_dir: Path, dest: Path) -> dict:
    archives = []
    for symbol in SYMBOLS:
        for tf in ("1d", "1h", "15m"):
            path = out_dir / f"{symbol}_{tf}.json"
            if path.is_file():
                archives.append(coverage_for_file(path, symbol, tf))
    payload = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
               "dir": str(out_dir), "archives": archives}
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return payload


# ── pipeline ─────────────────────────────────────────────────────────────────

def run(symbols=SYMBOLS, timeframes=("1d", "1h", "15m"), *, out_dir=DEFAULT_OUT,
        cache_dir=DEFAULT_CACHE, workers=6, delay=0.05, start_year=2004,
        years_15m=5, skip_download=False, append=False, verify=True,
        coverage_path=DEFAULT_COVERAGE, crosscheck_path=DEFAULT_CROSSCHECK,
        spreads_path=DEFAULT_SPREADS, duka_15m_all=False, max_minutes=90,
        gapfill_only=False) -> dict:
    global _DEADLINE
    _DEADLINE = time.time() + max_minutes * 60 if max_minutes else None
    now = dt.datetime.now(dt.timezone.utc)
    now_ts = now.timestamp()
    end_ym = last_complete_month(now)
    summary: dict = {"generated_at": now.isoformat(), "archives": [], "notes": []}
    out_dir = Path(out_dir)
    cache_dir = Path(cache_dir)
    spreads_out: dict = {}

    if not skip_download and not gapfill_only:
        for tf in timeframes:
            for symbol in symbols:
                started = time.time()
                if tf in ("1h", "1d") and symbol != "BTCUSD":
                    res = download_duka_archive(
                        symbol, tf, start_year=start_year, end_ym=end_ym,
                        now_ts=now_ts, cache_dir=cache_dir, workers=workers,
                        delay=delay)
                elif tf in ("1h", "1d") and symbol == "BTCUSD":
                    res = download_binance_archive(
                        "BTCUSD", tf, start_ym=(2017, 8), end_ym=end_ym,
                        now_ts=now_ts, cache_dir=cache_dir, workers=4, delay=0.02)
                elif tf == "15m" and symbol == "BTCUSD":
                    res = download_binance_archive(
                        "BTCUSD", "15m", start_ym=(2017, 8), end_ym=end_ym,
                        now_ts=now_ts, cache_dir=cache_dir, workers=4, delay=0.02)
                elif tf == "15m" and symbol in FX_SYMBOLS and not duka_15m_all:
                    start = (now.date() - dt.timedelta(days=365 * years_15m))
                    end = now.date() - dt.timedelta(days=1)
                    res = download_fxcm_15m(
                        symbol, start=start, end=end, cache_dir=cache_dir,
                        workers=min(workers, 4), delay=0.02)
                    if res.get("spreads"):
                        spreads_out[symbol] = summarize_spreads(symbol, res["spreads"])
                elif tf == "15m":
                    res = download_duka_15m(
                        symbol, days=365 * years_15m, now=now, cache_dir=cache_dir,
                        workers=workers, delay=delay)
                else:
                    continue
                if not res["rows"]:
                    summary["notes"].append(f"{symbol} {tf}: no rows")
                    continue
                written = write_archive(symbol, tf, res["rows"], res["source"],
                                        out_dir=out_dir, append=append)
                summary["archives"].append({
                    "symbol": symbol, "tf": tf, "rows": written["total"],
                    "source": res["source"],
                    "no_trade_dropped": res.get("no_trade_dropped", 0),
                    "sunday_dropped": res.get("sunday_dropped", 0),
                    "duplicates": res.get("duplicates", 0),
                    "invalid": res.get("invalid", 0),
                    "forming_dropped": res.get("forming_dropped", 0),
                    "seconds": round(time.time() - started, 1),
                })
                print(f"  wrote {symbol} {tf}: {written['total']} rows "
                      f"({res['source']}) in {time.time() - started:.0f}s", flush=True)
                if tf == "15m" and symbol in FX_SYMBOLS and str(res["source"]).startswith("fxcm"):
                    gap = gapfill_fx_15m(symbol, out_dir=out_dir, cache_dir=cache_dir,
                                         workers=min(workers, 6), delay=delay,
                                         now_ts=now_ts)
                    summary.setdefault("gapfill", []).append(gap)
                    if gap.get("gapfill_rows"):
                        print(f"  gapfilled {symbol} 15m: +{gap['gapfill_rows']} rows "
                              f"on {gap['gapfill_days']} missing weekdays", flush=True)

        if "BTCUSD" in symbols and ("15m" in timeframes or "1h" in timeframes or "1d" in timeframes):
            fund = download_btc_funding(cache_dir=cache_dir, out_dir=out_dir)
            summary["funding"] = fund
            print(f"  wrote BTCUSD_funding: {fund['rows']} rows", flush=True)

        if spreads_out:
            payload = {
                "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "source": "fxcm:candledata m1 bid/ask weekly files, ask_close - bid_close",
                "period": {"start": f"{now.year - years_15m}-01-01",
                           "end": (now.date() - dt.timedelta(days=1)).isoformat()},
                "symbols": spreads_out,
            }
            spreads_path = Path(spreads_path)
            spreads_path.parent.mkdir(parents=True, exist_ok=True)
            spreads_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                                    encoding="utf-8")
            summary["spreads"] = str(spreads_path)

    if gapfill_only:
        for symbol in symbols:
            if symbol in FX_SYMBOLS:
                gap = gapfill_fx_15m(symbol, out_dir=out_dir, cache_dir=cache_dir,
                                     workers=min(workers, 6), delay=delay,
                                     now_ts=now_ts)
                summary.setdefault("gapfill", []).append(gap)
                print(f"  gapfill {symbol}: days={gap.get('gapfill_days', 0)} "
                      f"rows=+{gap.get('gapfill_rows', 0)}", flush=True)

    if verify:
        cross = run_crosschecks(out_dir=out_dir, cache_dir=cache_dir)
        crosscheck_path = Path(crosscheck_path)
        crosscheck_path.parent.mkdir(parents=True, exist_ok=True)
        crosscheck_path.write_text(json.dumps(cross, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
        summary["crosscheck"] = str(crosscheck_path)
        coverage = build_coverage(out_dir, Path(coverage_path))
        summary["coverage"] = str(coverage_path)
        summary["archives_in_coverage"] = len(coverage["archives"])
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download free history into var/history")
    parser.add_argument("--symbols", default=",".join(SYMBOLS))
    parser.add_argument("--timeframes", default="1d,1h,15m")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--cache", default=str(DEFAULT_CACHE))
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--delay", type=float, default=0.05)
    parser.add_argument("--start-year", type=int, default=2004)
    parser.add_argument("--years-15m", type=int, default=5)
    parser.add_argument("--append", action="store_true")
    parser.add_argument("--skip-download", action="store_true")
    parser.add_argument("--no-verify", action="store_true")
    parser.add_argument("--duka-15m-all", action="store_true",
                        help="use Dukascopy M1 for FX 15m too (volume, slower)")
    parser.add_argument("--gapfill-only", action="store_true",
                        help="only fill FXCM 15m holes with Dukascopy M1, then verify")
    parser.add_argument("--max-minutes", type=float, default=90,
                        help="hard timeout for the download cycle (0 = none)")
    parser.add_argument("--coverage", default=str(DEFAULT_COVERAGE))
    parser.add_argument("--crosscheck", default=str(DEFAULT_CROSSCHECK))
    parser.add_argument("--spreads", default=str(DEFAULT_SPREADS))
    args = parser.parse_args(argv)
    symbols = tuple(s.strip().upper() for s in args.symbols.split(",") if s.strip())
    tfs = tuple(t.strip().lower() for t in args.timeframes.split(",") if t.strip())
    summary = run(symbols=symbols, timeframes=tfs, out_dir=Path(args.out),
                  cache_dir=Path(args.cache), workers=args.workers, delay=args.delay,
                  start_year=args.start_year, years_15m=args.years_15m,
                  skip_download=args.skip_download, append=args.append,
                  verify=not args.no_verify, coverage_path=Path(args.coverage),
                  crosscheck_path=Path(args.crosscheck), spreads_path=Path(args.spreads),
                  duka_15m_all=args.duka_15m_all, max_minutes=args.max_minutes,
                  gapfill_only=args.gapfill_only)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
