"""scenarios.py — сценарный слой деска: накопление → сценарии A/B/C → подтверждение → журнал.

Фокус — только цена: диапазоны, уровни входа/пробоя, SL, TP, R:R, вероятность
по историческим аналогам (n, 95% ДИ, «мало данных» при n<10), горизонт.
Без объёмов, лотов, плечей и размера позиции.

Сессии (UTC):
- вечерне-азиатское накопление 20:00–07:00 (23:00–10:00 МСК), крипта — вечер/ночь;
- утро Лондона 07:00–10:00 (10:00–13:00 МСК) — сценарии расширения;
- Нью-Йорк 13:00–17:00 — сценарии от лондонского диапазона 07:00–13:00.
ТФ: 15m, 1h (сессионные окна), 4h, 1d (диапазон последних N баров).

Сценарии:
- вечер/ночь (session=evening): A пробой вверх, B пробой вниз, C диапазон держится;
- утро (session=london): A продолжение пробоя, B ложный пробой и возврат, C без расширения;
- Нью-Йорк (session=new_york): A/B/C от диапазона 07:00–13:00;
- 4h/1d (session=swing): A пробой вверх, B вниз, C диапазон.

Жизненный цикл: waiting → confirmed (триггер по закрытию) → filled (лимит) →
tp / sl / expired / cancelled; C: waiting → confirmed (диапазон удержан) / cancelled.
Журнал var/desk_scenarios.jsonl — append-only: события только дописываются,
подтверждённые и провалившиеся сценарии хранятся как есть.

API: GET /api/desk/scenarios, POST /api/desk/scenarios/scan,
GET /api/desk/scenarios/history, GET /api/desk/scenarios/calibration.
CLI: python -m liquidity_desk.desk.scenarios --scan|--update|--show|--calibration.
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from liquidity_desk.desk import context as context_mod
from liquidity_desk.desk import models as models_mod
from liquidity_desk.desk import money as money_mod
from liquidity_desk.desk.models import (
    finite, iso_utc, parse_iso, symbol_precision, utc_now,
)

HERE = Path(__file__).resolve().parents[2]
DEFAULT_STATE = HERE / "var" / "desk_scenarios.json"
DEFAULT_JOURNAL = HERE / "var" / "desk_scenarios.jsonl"
DEFAULT_STATS = HERE / "var" / "desk_scenario_stats.json"
DEFAULT_RUNTIME = HERE / "var" / "desk_scenarios_state.json"

ENV_STATE = "LD_DESK_SCENARIOS_STATE"
ENV_JOURNAL = "LD_DESK_SCENARIOS_JOURNAL"
ENV_STATS = "LD_DESK_SCENARIOS_STATS"
ENV_RUNTIME = "LD_DESK_SCENARIOS_RUNTIME"
ENV_TTL = "LD_DESK_SCENARIOS_TTL"
ENV_STATS_TTL = "LD_DESK_SCENARIOS_STATS_TTL"
ENV_ALERTS = "LD_DESK_SCENARIOS_ALERTS"
ENV_ALERTS_PROBATION = "LD_DESK_SCENARIOS_ALERTS_PROBATION"
ENV_DIGEST = "LD_DESK_SCENARIOS_DIGEST"
ENV_NETWORK = "LD_DESK_SCENARIOS_NETWORK"

SCHEMA_VERSION = "scenarios_v1"
TF_LIST = ("15m", "1h", "4h", "1d")
TF_SEC = {"15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
MIN_SAMPLES = 10

# Параметры метода (объявлены заранее, не подгоняются под данные).
ACC_WINDOW_START_H = 20   # вечерне-азиатское накопление: 20:00 UTC
ACC_WINDOW_END_H = 7      # ... до 07:00 UTC (23:00–10:00 МСК)
LONDON_START_H = 7
LONDON_END_H = 10
LONDON_HORIZON_H = 12
NY_START_H = 13
NY_END_H = 17
DAY_START_H = 7
DAY_END_H = 17
RANGE_MIN_BARS = 12
RANGE_MIN_BARS_1H = 8
# Порог ширины диапазона в ATR зависит от ТФ: 11-часовое окно 15m в ATR(14)
# структурно шире (медиана ~6.4 ATR), чем окно 1h (~2.9) или свинг-диапазон 4h/1d.
# Порог = примерно нижний тертиль распределения (узкий диапазон), не подгонка под край.
WIDTH_ATR_MAX_15M = 5.5
WIDTH_ATR_MAX_1H = 2.5
ATR_PCTILE_MAX = 45
INSIDE_FRAC_MIN = 0.7
BREAKOUT_BUFFER_ATR = 0.25
TP_WIDTH_K = 1.5
SL_MID_OFFSET = 0.10
FALSE_SL_WIDTH = 0.50
POKE_ATR = 0.05
ATR_PERIOD = 14
ATR_PCTILE_LOOKBACK = 200
SWING_LOOKBACK = {"4h": 6, "1d": 5}
SWING_HORIZON_BARS = {"4h": 6, "1d": 3}
RANGE_MIN_BARS_4H = 5
RANGE_MIN_BARS_1D = 4
WIDTH_ATR_MAX_4H = 2.2
WIDTH_ATR_MAX_1D = 1.8
ATR_PCTILE_MAX_SWING = 50


def _width_max(tf: str) -> float:
    return {"15m": WIDTH_ATR_MAX_15M, "1h": WIDTH_ATR_MAX_1H,
            "4h": WIDTH_ATR_MAX_4H, "1d": WIDTH_ATR_MAX_1D}.get(tf, WIDTH_ATR_MAX_15M)

REGIME_RU = {
    "accumulation": "накопление",
    "breakout_up": "тренд вверх (пробой)",
    "breakout_down": "тренд вниз (пробой)",
    "range": "боковик",
}
SESSION_RU = {
    "evening_asia": "вечер · Азия",
    "evening": "вечер · ночь",
    "london": "Лондон · утро",
    "new_york": "Нью-Йорк",
    "swing": "свинг",
}
KIND_TITLE = {
    ("evening", "breakout_up"): "A · пробой вверх",
    ("evening", "breakout_down"): "B · пробой вниз",
    ("evening", "range_hold"): "C · диапазон держится",
    ("london", "continuation_up"): "A · продолжение пробоя вверх",
    ("london", "continuation_down"): "A · продолжение пробоя вниз",
    ("london", "false_break_up"): "B · ложный пробой вверх и возврат",
    ("london", "false_break_down"): "B · ложный пробой вниз и возврат",
    ("london", "no_expansion"): "C · без расширения",
    ("new_york", "breakout_up"): "A · пробой вверх",
    ("new_york", "breakout_down"): "B · пробой вниз",
    ("new_york", "range_hold"): "C · диапазон держится",
    ("swing", "breakout_up"): "A · пробой вверх",
    ("swing", "breakout_down"): "B · пробой вниз",
    ("swing", "range_hold"): "C · диапазон держится",
}
STATUS_RU = {
    "waiting": "ожидание",
    "confirmed": "подтверждён",
    "filled": "исполнен",
    "tp": "цель",
    "sl": "стоп",
    "expired": "истёк",
    "cancelled": "отменён",
}
TERMINAL = ("tp", "sl", "expired", "cancelled")
EVENT_ORDER = ("created", "confirmed", "filled", "tp", "sl", "expired", "cancelled")

router = APIRouter(prefix="/api/desk/scenarios", tags=["scenarios"])


# ── пути и env ───────────────────────────────────────────────────────────────

def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name, "").strip()
    return Path(raw) if raw else default


def state_path() -> Path:
    return _env_path(ENV_STATE, DEFAULT_STATE)


def journal_path() -> Path:
    return _env_path(ENV_JOURNAL, DEFAULT_JOURNAL)


def stats_path() -> Path:
    return _env_path(ENV_STATS, DEFAULT_STATS)


def runtime_path() -> Path:
    return _env_path(ENV_RUNTIME, DEFAULT_RUNTIME)


def _env_float(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, "") or default)
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


def ttl_seconds() -> float:
    return _env_float(ENV_TTL, 120.0)


def stats_ttl_seconds() -> float:
    return _env_float(ENV_STATS_TTL, 6 * 3600.0)


def _env_on(name: str, default: str = "1") -> bool:
    raw = os.environ.get(name, default).strip().lower()
    return raw not in ("0", "false", "off", "no")


def alerts_enabled() -> bool:
    return _env_on(ENV_ALERTS, "1")


def alerts_probation_allowed() -> bool:
    raw = os.environ.get(ENV_ALERTS_PROBATION, "0").strip().lower()
    return raw in ("1", "true", "yes", "on")


def digest_enabled() -> bool:
    return _env_on(ENV_DIGEST, "1")


# ── файловые хелперы ─────────────────────────────────────────────────────────

def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def _append_event(event: dict) -> None:
    path = journal_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, ensure_ascii=False, sort_keys=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass


def load_events() -> list[dict]:
    path = journal_path()
    if not path.is_file():
        return []
    out: list[dict] = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(ev, dict) and ev.get("event"):
                    out.append(ev)
    except OSError:
        return out
    return out


def fold_events(events: list[dict]) -> dict[str, dict]:
    """Свернуть append-only журнал в состояние сценариев (без переписывания)."""
    out: dict[str, dict] = {}
    for ev in events:
        sid = ev.get("scenario_id")
        if not sid:
            continue
        name = ev.get("event")
        sc = out.get(sid)
        if name == "created":
            if sc is None:
                sc = {k: v for k, v in ev.items() if k not in ("event", "ts_utc")}
                sc["scenario_id"] = sid
                sc["created_at_utc"] = ev.get("ts_utc")
                sc["status"] = "waiting"
                sc["events"] = []
                sc["confirmed_at_utc"] = None
                sc["filled_at_utc"] = None
                sc["outcome"] = None
                sc["further_analysis"] = None
                sc["alert"] = None
                out[sid] = sc
            sc["events"].append({"event": name, "ts_utc": ev.get("ts_utc")})
            continue
        if sc is None:
            continue
        sc["events"].append({"event": name, "ts_utc": ev.get("ts_utc"),
                             "bar_utc": ev.get("bar_utc")})
        if name == "confirmed":
            sc["status"] = "confirmed"
            sc["confirmed_at_utc"] = ev.get("ts_utc")
            sc["confirm_bar_utc"] = ev.get("bar_utc")
            sc["confirm_price"] = ev.get("price")
            if ev.get("further_analysis") is not None:
                sc["further_analysis"] = ev.get("further_analysis")
            if ev.get("alert") is not None:
                sc["alert"] = ev.get("alert")
            if sc.get("kind") == "C":
                sc["outcome"] = {
                    "reason": ev.get("reason") or "range_held",
                    "r": 0.0, "exit_price": ev.get("price"),
                    "exit_at_utc": ev.get("bar_utc"),
                }
        elif name == "filled":
            if sc["status"] == "confirmed":
                sc["status"] = "filled"
            sc["filled_at_utc"] = ev.get("ts_utc")
            sc["fill_bar_utc"] = ev.get("bar_utc")
            sc["fill_price"] = ev.get("price")
        elif name in ("tp", "sl", "expired", "cancelled"):
            sc["status"] = name
            sc["outcome"] = {
                "reason": ev.get("reason") or name,
                "r": ev.get("r"),
                "exit_price": ev.get("exit_price"),
                "exit_at_utc": ev.get("bar_utc") or ev.get("ts_utc"),
                "bar_utc": ev.get("bar_utc"),
            }
            if ev.get("alert") is not None:
                sc["alert"] = ev.get("alert")
    return out


# ── математика ───────────────────────────────────────────────────────────────

def wilson_ci(hits: int, n: int, z: float = 1.96) -> tuple[float | None, float | None]:
    if n <= 0:
        return (None, None)
    p = hits / n
    den = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def _pctile(values: list[float], value: float) -> float | None:
    if not values or not finite(value):
        return None
    below = 0
    n = 0
    for v in values:
        if v is None:
            continue
        n += 1
        if v <= value:
            below += 1
    if not n:
        return None
    return round(100.0 * below / n, 1)


def atr_series(bars: list[dict], period: int = ATR_PERIOD) -> list[float]:
    if not bars:
        return []
    trs: list[float] = []
    for i, b in enumerate(bars):
        hi = float(b["high"])
        lo = float(b["low"])
        if i == 0:
            tr = hi - lo
        else:
            pc = float(bars[i - 1]["close"])
            tr = max(hi - lo, abs(hi - pc), abs(lo - pc))
        trs.append(max(0.0, tr))
    out: list[float] = []
    atr: float | None = None
    for i, tr in enumerate(trs):
        if i < period:
            atr = sum(trs[: i + 1]) / (i + 1)
        else:
            atr = ((atr if atr is not None else tr) * (period - 1) + tr) / period
        out.append(float(atr))
    return out


def _r4(v: Any) -> float | None:
    return round(float(v), 4) if finite(v) else None


def _r2(v: Any) -> float | None:
    return round(float(v), 2) if finite(v) else None


def _fmt_price(symbol: str, value: Any) -> str:
    if not finite(value):
        return "—"
    prec = symbol_precision(symbol)
    return f"{float(value):.{prec}f}"


# ── бары ─────────────────────────────────────────────────────────────────────

def _closed_bars(rows: list[dict], tf: str, now_dt: datetime) -> list[dict]:
    sec = TF_SEC[tf]
    now_ts = now_dt.timestamp()
    out = []
    for b in rows or []:
        if not isinstance(b, dict):
            continue
        try:
            t = int(b["time"])
            o = float(b["open"])
            h = float(b["high"])
            lo = float(b["low"])
            c = float(b["close"])
        except (KeyError, TypeError, ValueError):
            continue
        if t + sec > now_ts + 1e-6:
            continue
        if not all(math.isfinite(v) for v in (o, h, lo, c)):
            continue
        if h <= 0 or lo <= 0 or c <= 0 or h < lo:
            continue
        out.append({"time": t, "open": o, "high": h, "low": lo, "close": c})
    out.sort(key=lambda x: x["time"])
    dedup: list[dict] = []
    for b in out:
        if dedup and dedup[-1]["time"] == b["time"]:
            dedup[-1] = b
        else:
            dedup.append(b)
    return dedup


_BARS_MEM: dict[tuple, tuple[float, list[dict]]] = {}
_BARS_MEM_TTL = 30.0


def default_bars_provider(symbol: str, tf: str, now_dt: datetime,
                          *, allow_network: bool = False,
                          cache_base: Any = None,
                          hyp_cache: Any = None) -> list[dict]:
    mem_key = (symbol, tf, str(cache_base), str(hyp_cache), int(now_dt.timestamp() // 60))
    hit = _BARS_MEM.get(mem_key)
    if hit and time.time() - hit[0] <= _BARS_MEM_TTL:
        return hit[1]
    rows: list[dict] = []
    try:
        meta = context_mod.load_bars(symbol, tf, allow_network=allow_network,
                                     now=now_dt, cache_base=cache_base)
        rows = _closed_bars(meta.get("bars") or [], tf, now_dt)
    except Exception:
        rows = []
    if not rows:
        try:
            from liquidity_desk.desk import hypothesis_data as hd
            raw = hd.load_bars(symbol, tf, allow_network=False, now=now_dt,
                               cache_dir=hyp_cache)
            rows = _closed_bars(raw, tf, now_dt)
        except Exception:
            rows = []
    if len(_BARS_MEM) > 200:
        _BARS_MEM.clear()
    _BARS_MEM[mem_key] = (time.time(), rows)
    return rows


# ── диапазон и режим ─────────────────────────────────────────────────────────

class _Series:
    """Бары одного (symbol, tf) с предпосчитанным ATR и быстрыми срезами."""

    def __init__(self, bars: list[dict], tf: str):
        self.bars = bars
        self.tf = tf
        self.sec = TF_SEC.get(tf, 900)
        self.times = [int(b["time"]) for b in bars]
        self.atr = atr_series(bars) if len(bars) >= 2 else []

    def slice(self, start_ts: float, end_ts: float) -> list[dict]:
        i = bisect.bisect_left(self.times, int(start_ts))
        j = bisect.bisect_left(self.times, int(end_ts))
        return self.bars[i:j]

    def atr_at(self, idx: int) -> tuple[float | None, float | None]:
        if not self.atr or idx < 0 or idx >= len(self.atr):
            return (None, None)
        a = self.atr[idx]
        lo = max(0, idx - ATR_PCTILE_LOOKBACK + 1)
        pct = _pctile(self.atr[lo:idx + 1], a)
        return (a, pct)

    def index_at(self, ts: float) -> int:
        return bisect.bisect_right(self.times, int(ts))


def _range_from_bars(bars_win: list[dict], series: _Series, end_idx: int, tf: str,
                     *, min_bars: int, width_atr_max: float,
                     atr_pctile_max: float, lookback_bars: int | None = None,
                     after_idx: int | None = None) -> dict:
    high = max(float(b["high"]) for b in bars_win)
    low = min(float(b["low"]) for b in bars_win)
    width = high - low
    mid = (high + low) / 2.0
    atr, atr_pct = series.atr_at(end_idx)
    sec = TF_SEC[tf]
    range_end_ts = int(bars_win[-1]["time"]) + sec
    j0 = bisect.bisect_left(series.times, range_end_ts)
    j1 = (after_idx + 1) if after_idx is not None else len(series.bars)
    bars_after = series.bars[j0:j1] if j1 > j0 else []
    inside_after = sum(1 for b in bars_after if low <= float(b["close"]) <= high)
    inside_frac = (inside_after / len(bars_after)) if bars_after else 1.0
    width_atr = (width / atr) if (atr and atr > 0) else None
    width_pct = (width / mid * 100.0) if mid > 0 else None
    low_vol = atr_pct is not None and atr_pct <= atr_pctile_max
    detected = bool(
        len(bars_win) >= min_bars
        and width_atr is not None and width_atr <= width_atr_max
        and low_vol
        and width > 0
    )
    return {
        "window_start_utc": iso_utc(int(bars_win[0]["time"])),
        "window_end_utc": iso_utc(range_end_ts),
        "window_end_ts": range_end_ts,
        "bars": len(bars_win),
        "lookback_bars": lookback_bars,
        "range_high": _r2(high) if high > 100 else round(high, 6),
        "range_low": _r2(low) if low > 100 else round(low, 6),
        "high_raw": high,
        "low_raw": low,
        "mid_raw": mid,
        "width": width,
        "width_atr": _r2(width_atr),
        "width_pct": _r2(width_pct),
        "atr": atr,
        "atr_pctile": atr_pct,
        "low_volatility": bool(low_vol),
        "bars_inside_after": inside_after,
        "bars_after": len(bars_after),
        "inside_frac": round(inside_frac, 3),
        "detected": detected,
        "as_of_utc": iso_utc(range_end_ts),
    }


def _public_range(rng: dict, symbol: str) -> dict:
    out = {k: v for k, v in rng.items() if not k.endswith("_raw")}
    prec = symbol_precision(symbol)
    out["range_high"] = round(float(rng["high_raw"]), prec)
    out["range_low"] = round(float(rng["low_raw"]), prec)
    out["range_high_text"] = _fmt_price(symbol, rng["high_raw"])
    out["range_low_text"] = _fmt_price(symbol, rng["low_raw"])
    return out


def _day_bounds_ts(now_dt: datetime, start_h: int, end_h: int, *,
                   offset_days: int = 0) -> tuple[float, float]:
    day = now_dt.date() + timedelta(days=offset_days)
    start = datetime(day.year, day.month, day.day, start_h, tzinfo=timezone.utc)
    end_day = day if end_h > start_h else day + timedelta(days=1)
    end = datetime(end_day.year, end_day.month, end_day.day, end_h, tzinfo=timezone.utc)
    return (start.timestamp(), end.timestamp())


def _find_window_range(series: _Series, now_dt: datetime, *,
                       start_h: int, end_h: int, min_bars: int,
                       width_atr_max: float, atr_pctile_max: float,
                       max_days_back: int = 14) -> dict | None:
    """Последнее завершённое окно [start_h; end_h) UTC с достаточным числом баров."""
    if not series.bars:
        return None
    tf = series.tf
    for back in range(0, max_days_back):
        start_ts, end_ts = _day_bounds_ts(now_dt, start_h, end_h, offset_days=-back)
        if end_ts > now_dt.timestamp() + 1e-6:
            continue
        win = series.slice(start_ts, end_ts)
        if len(win) < min_bars:
            continue
        end_idx = bisect.bisect_right(series.times, int(end_ts - series.sec))
        return _range_from_bars(win, series, end_idx - 1, tf, min_bars=min_bars,
                                width_atr_max=width_atr_max,
                                atr_pctile_max=atr_pctile_max)
    return None


def _lookback_range(series: _Series, *, lookback: int, min_bars: int,
                    width_atr_max: float, atr_pctile_max: float) -> dict | None:
    if len(series.bars) < max(min_bars, lookback + 1):
        return None
    win = series.bars[-lookback:]
    return _range_from_bars(win, series, len(series.bars) - 1, series.tf,
                            min_bars=min_bars, width_atr_max=width_atr_max,
                            atr_pctile_max=atr_pctile_max, lookback_bars=lookback)


def detect_regime(price: float, rng: dict | None, atr: float | None) -> str:
    if not rng or not finite(price):
        return "range"
    buf = (atr or 0.0) * BREAKOUT_BUFFER_ATR
    high = rng["high_raw"]
    low = rng["low_raw"]
    if price > high + buf:
        return "breakout_up"
    if price < low - buf:
        return "breakout_down"
    if rng.get("detected"):
        return "accumulation"
    return "range"


# ── геометрия сценариев ──────────────────────────────────────────────────────

def _breakout_geometry(high: float, low: float, direction: str) -> dict:
    width = high - low
    mid = (high + low) / 2.0
    if direction == "long":
        limit = high
        sl = mid - SL_MID_OFFSET * width
        tp = high + TP_WIDTH_K * width
    else:
        limit = low
        sl = mid + SL_MID_OFFSET * width
        tp = low - TP_WIDTH_K * width
    risk = abs(limit - sl)
    reward = abs(tp - limit)
    return {"limit_entry": limit, "sl": sl, "tp": tp,
            "rr": round(reward / risk, 2) if risk > 0 else None}


def _false_geometry(high: float, low: float, direction: str) -> dict:
    width = high - low
    if direction == "short":
        limit = high
        sl = high + FALSE_SL_WIDTH * width
        tp = low
    else:
        limit = low
        sl = low - FALSE_SL_WIDTH * width
        tp = high
    risk = abs(limit - sl)
    reward = abs(tp - limit)
    return {"limit_entry": limit, "sl": sl, "tp": tp,
            "rr": round(reward / risk, 2) if risk > 0 else None}


def _scenario_id(symbol: str, tf: str, session: str, kind: str, variant: str,
                 expires_at_utc: str | None) -> str:
    stamp = ""
    dt = parse_iso(expires_at_utc)
    if dt is not None:
        stamp = dt.strftime("%Y%m%dT%H%M")
    return f"scn_{symbol}_{tf}_{kind}_{variant}_{stamp}"


def _make_scenario(symbol: str, tf: str, session: str, kind: str,
                   variant: str, direction: str, condition: str, *,
                   geometry: dict | None = None, trigger_level: float | None = None,
                   invalidate_level: float | None = None,
                   expires_at_utc: str | None = None, horizon_utc: str | None = None,
                   probability: dict | None = None, mapped_rule: str | None = None,
                   rule_status: str | None = None, regime: str | None = None,
                   rng: dict | None = None, note: str | None = None,
                   session_label: str | None = None) -> dict:
    geo = geometry or {}
    prec = symbol_precision(symbol)

    def _rnd(v: Any) -> float | None:
        return round(float(v), prec) if finite(v) else None

    title = KIND_TITLE.get((session, variant)) or KIND_TITLE.get(("evening", variant)) or f"{kind} · {variant}"
    sc = {
        "scenario_id": _scenario_id(symbol, tf, session, kind, variant, expires_at_utc),
        "symbol": symbol,
        "tf": tf,
        "session": session,
        "session_label": session_label or SESSION_RU.get(session, session),
        "kind": kind,
        "variant": variant,
        "title": title,
        "direction": direction,
        "condition": condition,
        "trigger_level": _rnd(trigger_level),
        "limit_entry": _rnd(geo.get("limit_entry")),
        "sl": _rnd(geo.get("sl")),
        "tp": _rnd(geo.get("tp")),
        "rr": geo.get("rr"),
        "horizon_utc": horizon_utc,
        "expires_at_utc": expires_at_utc,
        "probability": probability,
        "mapped_rule": mapped_rule,
        "rule_status": rule_status,
        "regime": regime,
        "note": note,
    }
    if rng is not None:
        sc["range_high"] = _rnd(rng["high_raw"])
        sc["range_low"] = _rnd(rng["low_raw"])
        sc["range_width"] = _rnd(rng["width"])
    if invalidate_level is not None:
        sc["invalidate_level"] = _rnd(invalidate_level)
    return sc


def _fmt_num(symbol: str, value: Any) -> str:
    if not finite(value):
        return "—"
    prec = symbol_precision(symbol)
    if prec <= 3:
        return f"{float(value):.{prec}f}"
    return f"{float(value):.{prec}f}"


def _annotate_scenario(sc: dict, price: float | None, atr: float | None,
                       now_dt: datetime) -> dict:
    """Добавить расстояние до триггера/лимита в ATR/% и «сейчас: …»."""
    sym = sc["symbol"]
    prec = symbol_precision(sym)
    expires = parse_iso(sc.get("expires_at_utc"))
    expired_now = bool(expires is not None and now_dt.timestamp() >= expires.timestamp())
    out = dict(sc)
    out["expired_now"] = expired_now
    out["limit_text"] = _fmt_price(sym, sc.get("limit_entry"))
    out["sl_text"] = _fmt_price(sym, sc.get("sl"))
    out["tp_text"] = _fmt_price(sym, sc.get("tp"))
    out["trigger_text"] = _fmt_price(sym, sc.get("trigger_level"))
    prob = sc.get("probability") or {}
    p = prob.get("p")
    if price is None or atr is None or atr <= 0:
        out.update({"distance_limit_atr": None, "distance_limit_pct": None,
                    "distance_trigger_atr": None, "distance_trigger_pct": None,
                    "proximity_atr": None, "state": "no_data",
                    "now_text": "нет данных", "rank_priority": 9})
        return out
    limit = sc.get("limit_entry")
    trigger = sc.get("trigger_level")
    direction = sc.get("direction")
    sign = 1.0 if direction == "long" else -1.0
    d_limit = abs(price - limit) / atr if finite(limit) else None
    d_trigger = abs(price - trigger) / atr if finite(trigger) else None
    limit_pct = (abs(price - limit) / price * 100.0) if (finite(limit) and price) else None
    trigger_pct = (abs(price - trigger) / price * 100.0) if (finite(trigger) and price) else None
    state = "waiting"
    if sc["kind"] == "C":
        state = "watch"
        prox = d_trigger
    elif expired_now:
        state = "expired"
        prox = min([d for d in (d_limit, d_trigger) if d is not None] or [None]) if (d_limit is not None or d_trigger is not None) else None
    else:
        beyond = None
        if finite(trigger) and not str(sc.get("variant") or "").startswith("false_break"):
            beyond = (price - trigger) * sign / atr
        if beyond is not None and beyond >= 0:
            state = "triggered"
        elif d_limit is not None and d_limit <= 0.15:
            state = "at_limit"
        elif d_limit is not None and d_limit <= 1.0:
            state = "near"
        elif d_trigger is not None and d_trigger <= 0.5:
            state = "near"
        else:
            state = "waiting"
        prox = d_limit if d_limit is not None else d_trigger
    priority = {"triggered": 0, "at_limit": 1, "near": 2,
                "waiting": 4, "watch": 5, "expired": 8, "no_data": 9}.get(state, 6)
    if state == "triggered":
        now_text = f"сейчас: пробой {out['trigger_text']} (за триггером)"
    elif state == "at_limit":
        now_text = f"сейчас: лимит на {out['limit_text']} ({d_limit:.1f} ATR)"
    elif state == "near":
        parts = []
        if finite(limit):
            parts.append(f"лимит {out['limit_text']} ({d_limit:.1f} ATR)")
        if finite(trigger):
            parts.append(f"пробой {out['trigger_text']} ({d_trigger:.1f} ATR)")
        now_text = "близко: " + " · ".join(parts)
    elif state == "watch":
        now_text = f"диапазон {_fmt_price(sym, sc.get('range_low'))}–{_fmt_price(sym, sc.get('range_high'))}"
    elif state == "expired":
        now_text = "сценарий истёк"
    elif state == "no_data":
        now_text = "нет данных"
    else:
        parts = []
        if finite(limit):
            parts.append(f"ждать {out['limit_text']} ({d_limit:.1f} ATR)")
        if finite(trigger):
            parts.append(f"пробой {out['trigger_text']} ({d_trigger:.1f} ATR)")
        now_text = " / ".join(parts) if parts else "ждать уровень"
    out.update({
        "distance_limit_atr": _r2(d_limit),
        "distance_limit_pct": _r2(limit_pct),
        "distance_trigger_atr": _r2(d_trigger),
        "distance_trigger_pct": _r2(trigger_pct),
        "proximity_atr": _r2(prox),
        "state": state,
        "now_text": now_text,
        "rank_priority": priority,
        "rank_score": round(priority * 100.0 + (prox if prox is not None else 99.0) * 10.0 - (float(p) if finite(p) else 0.0), 2),
    })
    return out


# ── вероятность: исторические аналоги ────────────────────────────────────────

SETUP_SPECS = {
    "london": {
        "tf_list": ("15m", "1h"),
        "range": (20, 7), "range_prev": True,
        "outcome": (7, 12), "outcome_day": (7, 20),
        "min_bars": {"15m": RANGE_MIN_BARS, "1h": RANGE_MIN_BARS_1H},
        "use_false": True,
    },
    "evening": {
        "tf_list": ("15m", "1h"),
        "range": (7, 17), "range_prev": False,
        "outcome": (17, 7), "outcome_day": (17, 7),
        "min_bars": {"15m": RANGE_MIN_BARS, "1h": RANGE_MIN_BARS_1H},
        "use_false": False,
    },
    "new_york": {
        "tf_list": ("15m", "1h"),
        "range": (7, 13), "range_prev": False,
        "outcome": (13, 17), "outcome_day": (13, 17),
        "min_bars": {"15m": 10, "1h": 4},
        "use_false": False,
    },
    "swing": {
        "tf_list": ("4h", "1d"),
        "min_bars": {"4h": RANGE_MIN_BARS_4H, "1d": RANGE_MIN_BARS_1D},
        "use_false": False,
    },
}
SETUP_KEYS = ("A_up", "B_down", "C_hold", "A_tp", "B_tp", "false_up", "false_down")


def _false_breaks(bars_out: list[dict], high: float, low: float, atr: float,
                  buf: float, tf: str, half_end_ts: float,
                  expires_ts: float) -> tuple[bool, bool]:
    sec = TF_SEC[tf]
    fu = fd = False
    poked_u = poked_d = False
    broke_u = broke_d = False
    for b in bars_out:
        bt = int(b["time"]) + sec
        if bt > expires_ts:
            break
        if not broke_u and float(b["close"]) > high + buf:
            broke_u = True
        if not broke_d and float(b["close"]) < low - buf:
            broke_d = True
        if bt <= half_end_ts:
            if float(b["high"]) > high + POKE_ATR * atr:
                poked_u = True
            if float(b["low"]) < low - POKE_ATR * atr:
                poked_d = True
        if poked_u and not broke_u and float(b["close"]) < high:
            fu = True
        if poked_d and not broke_d and float(b["close"]) > low:
            fd = True
    return (fu, fd)


def _simulate_synthetic(kind: str, direction: str, high: float, low: float,
                        atr: float, tf: str, bars_out: list[dict],
                        created_last_bar_ts: float, expires_ts: float) -> dict:
    width = high - low
    buf = atr * BREAKOUT_BUFFER_ATR
    geo = _breakout_geometry(high, low, direction)
    if direction == "long":
        trigger = high + buf
        invalidate = low - buf
    else:
        trigger = low - buf
        invalidate = high + buf
    sc = {
        "kind": kind, "variant": "breakout_up" if direction == "long" else "breakout_down",
        "direction": direction, "tf": tf,
        "range_high": high, "range_low": low, "buffer": buf, "atr": atr,
        "trigger_level": trigger, "limit_entry": geo["limit_entry"],
        "sl": geo["sl"], "tp": geo["tp"], "rr": geo["rr"],
        "invalidate_level": invalidate,
        "created_last_bar_ts": created_last_bar_ts,
        "expires_at_ts": expires_ts,
    }
    evs = simulate_scenario(sc, bars_out, now_ts=expires_ts + TF_SEC[tf])
    names = [e["event"] for e in evs]
    terminal = next((e for e in reversed(evs) if e["event"] in TERMINAL), None)
    return {"events": evs, "names": names, "terminal": terminal,
            "confirmed": "confirmed" in names, "filled": "filled" in names}


def _count_record(counts: dict, key: str, hit: bool) -> None:
    rec = counts.setdefault(key, {"hits": 0, "n": 0})
    rec["n"] += 1
    if hit:
        rec["hits"] += 1


def _scan_setup_windows(series: _Series, symbol: str, tf: str, setup: str,
                        now_dt: datetime, counts: dict) -> int:
    """Просканировать исторические окна setup и накопить counts[regime][key]."""
    spec = SETUP_SPECS[setup]
    bars = series.bars
    if not bars:
        return 0
    sec = series.sec
    now_ts = now_dt.timestamp()
    scanned = 0
    if setup == "swing":
        lookback = SWING_LOOKBACK[tf]
        horizon = SWING_HORIZON_BARS[tf]
        min_bars = spec["min_bars"][tf]
        width_max = WIDTH_ATR_MAX_4H if tf == "4h" else WIDTH_ATR_MAX_1D
        step = horizon
        i = 0
        n = len(bars)
        while i + lookback + 1 <= n:
            end_idx = i + lookback - 1
            end_ts = int(bars[end_idx]["time"]) + sec
            out_end = end_ts + horizon * sec
            if out_end > now_ts + 1e-6:
                break
            win = bars[i:i + lookback]
            rng = _range_from_bars(win, series, end_idx, tf, min_bars=min_bars,
                                   width_atr_max=width_max,
                                   atr_pctile_max=ATR_PCTILE_MAX_SWING,
                                   lookback_bars=lookback, after_idx=end_idx)
            bars_out = series.slice(end_ts, out_end)
            if len(bars_out) >= 2 and rng["atr"] and rng["atr"] > 0:
                regime = "accumulation" if rng["detected"] else "normal"
                _record_window_outcome(counts, regime, rng, bars_out, tf,
                                       end_ts - sec, out_end, use_false=False)
                scanned += 1
            i += step
        return scanned
    min_bars = spec["min_bars"][tf]
    days = sorted({datetime.fromtimestamp(t, timezone.utc).date()
                   for t in series.times})
    for day in days:
        d0 = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        if setup == "london":
            r_start = d0 - timedelta(days=1) + timedelta(hours=ACC_WINDOW_START_H)
            r_end = d0 + timedelta(hours=ACC_WINDOW_END_H)
            o_start = r_end
            o_end = d0 + timedelta(hours=LONDON_HORIZON_H)
            day_end = d0 + timedelta(hours=DAY_END_H)
        elif setup == "evening":
            r_start = d0 + timedelta(hours=DAY_START_H)
            r_end = d0 + timedelta(hours=DAY_END_H)
            o_start = r_end
            o_end = d0 + timedelta(days=1, hours=ACC_WINDOW_END_H)
            day_end = o_end
        elif setup == "new_york":
            r_start = d0 + timedelta(hours=DAY_START_H)
            r_end = d0 + timedelta(hours=NY_START_H)
            o_start = r_end
            o_end = d0 + timedelta(hours=NY_END_H)
            day_end = o_end
        else:
            continue
        r_start_ts, r_end_ts = r_start.timestamp(), r_end.timestamp()
        o_start_ts, o_end_ts = o_start.timestamp(), o_end.timestamp()
        if o_end_ts > now_ts + 1e-6:
            continue
        win = series.slice(r_start_ts, r_end_ts)
        if len(win) < min_bars:
            continue
        end_idx = bisect.bisect_right(series.times, int(r_end_ts - sec)) - 1
        rng = _range_from_bars(win, series, end_idx, tf, min_bars=min_bars,
                               width_atr_max=_width_max(tf),
                               atr_pctile_max=ATR_PCTILE_MAX, after_idx=end_idx)
        if not rng["atr"] or rng["atr"] <= 0:
            continue
        bars_out = series.slice(o_start_ts, o_end_ts)
        if len(bars_out) < 2:
            continue
        day_end_ts = day_end.timestamp()
        if day_end_ts > o_end_ts:
            bars_day = series.slice(o_start_ts, day_end_ts)
        else:
            bars_day = None
            day_end_ts = o_end_ts
        regime = "accumulation" if rng["detected"] else "normal"
        _record_window_outcome(counts, regime, rng, bars_out, tf,
                               r_end_ts - sec, o_end_ts,
                               use_false=bool(spec["use_false"]),
                               bars_day=bars_day,
                               o_day_end=day_end_ts if bars_day else None)
        scanned += 1
    return scanned


def _record_window_outcome(counts: dict, regime: str, rng: dict,
                           bars_out: list[dict], tf: str,
                           created_last_bar_ts: float, expires_ts: float,
                           *, use_false: bool = False,
                           bars_day: list[dict] | None = None,
                           o_day_end: float | None = None) -> None:
    high = rng["high_raw"]
    low = rng["low_raw"]
    atr = rng["atr"]
    buf = atr * BREAKOUT_BUFFER_ATR
    reg = counts.setdefault(regime, {})
    sim_up = _simulate_synthetic("A", "long", high, low, atr, tf, bars_out,
                                 created_last_bar_ts, expires_ts)
    sim_dn = _simulate_synthetic("B", "short", high, low, atr, tf, bars_out,
                                 created_last_bar_ts, expires_ts)
    up_conf = bool(sim_up["confirmed"])
    dn_conf = bool(sim_dn["confirmed"])
    first = "up" if up_conf and not dn_conf else "down" if dn_conf and not up_conf \
        else "up" if up_conf else "none"
    _count_record(reg, "A_up", first == "up")
    _count_record(reg, "B_down", first == "down")
    _count_record(reg, "C_hold", first == "none")
    if use_false:
        half_end = created_last_bar_ts + (expires_ts - created_last_bar_ts) / 2.0
        fu, fd = _false_breaks(bars_out, high, low, atr, buf, tf, half_end, expires_ts)
        _count_record(reg, "false_up", fu)
        _count_record(reg, "false_down", fd)
    if bars_day and o_day_end and o_day_end > expires_ts:
        sim_up_d = _simulate_synthetic("A", "long", high, low, atr, tf, bars_day,
                                       created_last_bar_ts, o_day_end)
        sim_dn_d = _simulate_synthetic("B", "short", high, low, atr, tf, bars_day,
                                       created_last_bar_ts, o_day_end)
        if sim_up_d["confirmed"]:
            _count_record(reg, "A_tp", bool(sim_up_d["terminal"] and sim_up_d["terminal"]["event"] == "tp"))
        if sim_dn_d["confirmed"]:
            _count_record(reg, "B_tp", bool(sim_dn_d["terminal"] and sim_dn_d["terminal"]["event"] == "tp"))
    else:
        if sim_up["confirmed"]:
            _count_record(reg, "A_tp", bool(sim_up["terminal"] and sim_up["terminal"]["event"] == "tp"))
        if sim_dn["confirmed"]:
            _count_record(reg, "B_tp", bool(sim_dn["terminal"] and sim_dn["terminal"]["event"] == "tp"))


def _finish_record(rec: dict) -> dict:
    n = int(rec.get("n") or 0)
    hits = int(rec.get("hits") or 0)
    if n <= 0:
        return {"p": None, "n": 0, "hits": 0, "ci_low": None, "ci_high": None,
                "label": "мало данных"}
    p = hits / n
    ci_low, ci_high = wilson_ci(hits, n)
    ok = n >= MIN_SAMPLES
    return {
        "p": round(p, 4) if ok else None,
        "raw_p": round(p, 4),
        "n": n,
        "hits": hits,
        "ci_low": round(ci_low, 4) if (ci_low is not None and ok) else None,
        "ci_high": round(ci_high, 4) if (ci_high is not None and ok) else None,
        "label": None if ok else "мало данных",
    }


def _finalize_counts(counts_by_symbol: dict, n_windows: int) -> dict:
    """counts_by_symbol[setup][tf][symbol][regime][key] -> stats."""
    by_setup: dict[str, dict] = {}
    for setup, tfs in counts_by_symbol.items():
        by_setup[setup] = {}
        for tf, symbols in tfs.items():
            pooled: dict[str, dict] = {}
            per_symbol: dict[str, dict] = {}
            for sym, regimes in symbols.items():
                per_symbol[sym] = {}
                for regime, keys in regimes.items():
                    pooled.setdefault(regime, {})
                    per_symbol[sym].setdefault(regime, {})
                    for key in SETUP_KEYS:
                        rec = keys.get(key) or {"hits": 0, "n": 0}
                        pool = pooled[regime].setdefault(key, {"hits": 0, "n": 0})
                        pool["hits"] += rec["hits"]
                        pool["n"] += rec["n"]
                        per_symbol[sym][regime][key] = _finish_record(rec)
            by_setup[setup][tf] = {
                "pooled": {reg: {k: _finish_record(v) for k, v in keys.items()}
                           for reg, keys in pooled.items()},
                "per_symbol": per_symbol,
            }
    return {
        "generated_at_utc": iso_utc(utc_now()),
        "min_samples": MIN_SAMPLES,
        "n_windows": n_windows,
        "method": ("Условные частоты по историческим аналогам: то же окно "
                   "накопления/диапазон, исход по закрытым барам после окна; "
                   "n<10 — мало данных, p=null."),
        "by_setup": by_setup,
    }


def compute_stats(bars_provider: Callable[[str, str], list[dict]],
                  symbols: list[str], now_dt: datetime) -> dict:
    counts: dict[str, dict] = {}
    series_cache: dict[tuple[str, str], _Series] = {}
    for setup, spec in SETUP_SPECS.items():
        counts[setup] = {}
        for tf in spec["tf_list"]:
            counts[setup][tf] = {}
            for sym in symbols:
                key = (sym, tf)
                if key not in series_cache:
                    series_cache[key] = _Series(bars_provider(sym, tf) or [], tf)
                counts[setup][tf][sym] = {}
                _scan_setup_windows(series_cache[key], sym, tf, setup, now_dt,
                                    counts[setup][tf][sym])
    total_windows = 0
    for setup_data in counts.values():
        for symbols_data in setup_data.values():
            for regimes in symbols_data.values():
                for keys in regimes.values():
                    total_windows += int((keys.get("A_up") or {}).get("n") or 0)
    stats = _finalize_counts(counts, total_windows)
    stats["generated_at_utc"] = iso_utc(now_dt)
    return stats


def _compact_stats(stats: dict) -> dict:
    by_setup = {}
    for setup, tfs in (stats.get("by_setup") or {}).items():
        by_setup[setup] = {}
        for tf, data in (tfs or {}).items():
            by_setup[setup][tf] = data.get("pooled") or {}
    return {
        "generated_at_utc": stats.get("generated_at_utc"),
        "min_samples": stats.get("min_samples", MIN_SAMPLES),
        "n_windows": stats.get("n_windows", 0),
        "method": stats.get("method"),
        "by_setup": by_setup,
    }


def _load_stats(now_dt: datetime, *, bars_provider: Callable, symbols: list[str],
                force: bool = False) -> dict:
    path = stats_path()
    blob = _load_json(path, None)
    if not force and isinstance(blob, dict) and isinstance(blob.get("by_setup"), dict):
        ts = parse_iso(blob.get("generated_at_utc"))
        if ts is not None and 0 <= now_dt.timestamp() - ts.timestamp() <= stats_ttl_seconds():
            return blob
    stats = compute_stats(bars_provider, symbols, now_dt)
    if stats.get("n_windows"):
        try:
            _save_json(path, stats)
        except Exception:
            pass
    return stats


def _pick_prob(stats: dict, setup: str, tf: str, symbol: str, regime: str,
               key: str) -> dict:
    base = {"key": key, "setup": setup, "tf": tf, "regime": regime,
            "source": "historical_analogues"}
    setup_stats = ((stats.get("by_setup") or {}).get(setup) or {}).get(tf) or {}
    per = ((setup_stats.get("per_symbol") or {}).get(symbol) or {}).get(regime) or {}
    rec = per.get(key)
    scope = "symbol"
    if not rec or int(rec.get("n") or 0) < MIN_SAMPLES:
        rec = (setup_stats.get("pooled") or {}).get(regime, {}).get(key) or {}
        scope = "pooled"
    n = int(rec.get("n") or 0)
    p = rec.get("p")
    if n < MIN_SAMPLES or p is None:
        return {**base, "p": None, "n": n, "hits": rec.get("hits", 0),
                "ci_low": None, "ci_high": None, "scope": scope,
                "label": "мало данных"}
    return {**base, "p": p, "n": n, "hits": rec.get("hits"),
            "ci_low": rec.get("ci_low"), "ci_high": rec.get("ci_high"),
            "scope": scope, "label": None}


def _prob_with_tp(stats: dict, setup: str, tf: str, symbol: str, regime: str,
                  key: str, tp_key: str | None) -> dict:
    prob = _pick_prob(stats, setup, tf, symbol, regime, key)
    if tp_key:
        tp = _pick_prob(stats, setup, tf, symbol, regime, tp_key)
        prob["tp_given_confirm"] = {
            "p": tp.get("p"), "n": tp.get("n"), "ci_low": tp.get("ci_low"),
            "ci_high": tp.get("ci_high"), "label": tp.get("label"),
        }
    return prob


# ── симуляция жизненного цикла ───────────────────────────────────────────────

def simulate_scenario(sc: dict, bars: list[dict], *, now_ts: float | None = None) -> list[dict]:
    """События сценария по закрытым барам после created_last_bar_ts (идемпотентно)."""
    tf = sc.get("tf") or "15m"
    sec = TF_SEC.get(tf, 900)
    start_ts = float(sc.get("created_last_bar_ts") or 0.0)
    expires = float(sc.get("expires_at_ts") or 0.0)
    events: list[dict] = []
    rows = [b for b in bars
            if float(b["time"]) > start_ts + 1e-6
            and (now_ts is None or float(b["time"]) + sec <= now_ts + 1e-6)]
    if not rows:
        if now_ts is not None and expires and now_ts >= expires:
            events.append({"event": "expired", "bar_utc": iso_utc(expires),
                           "reason": "no_bars", "r": 0.0})
        return events
    kind = sc.get("kind")
    variant = str(sc.get("variant") or "")
    high = sc.get("range_high")
    low = sc.get("range_low")
    buf = float(sc.get("buffer") or 0.0)
    atr = float(sc.get("atr") or 0.0)
    if kind == "C":
        for b in rows:
            bt = float(b["time"]) + sec
            if expires and bt > expires:
                break
            if finite(high) and float(b["close"]) > float(high) + buf:
                return [{"event": "cancelled", "bar_utc": iso_utc(bt - sec),
                         "reason": "breakout_up", "r": 0.0}]
            if finite(low) and float(b["close"]) < float(low) - buf:
                return [{"event": "cancelled", "bar_utc": iso_utc(bt - sec),
                         "reason": "breakout_down", "r": 0.0}]
        if now_ts is not None and expires and now_ts >= expires:
            events.append({"event": "confirmed", "bar_utc": iso_utc(expires),
                           "price": None, "reason": "range_held"})
        return events
    direction = sc.get("direction")
    side = 1 if direction == "long" else -1
    trigger = sc.get("trigger_level")
    limit = sc.get("limit_entry")
    sl = sc.get("sl")
    tp = sc.get("tp")
    rr = sc.get("rr")
    inval = sc.get("invalidate_level")
    is_false = variant.startswith("false_break")
    confirmed = False
    filled = False
    poked = False
    last_close = None
    for b in rows:
        bt = float(b["time"]) + sec
        last_close = float(b["close"])
        if expires and bt > expires:
            break
        if not confirmed:
            if is_false:
                if variant == "false_break_up":
                    if float(b["high"]) > float(high) + POKE_ATR * atr:
                        poked = True
                    if poked and float(b["close"]) < float(high):
                        confirmed = True
                        events.append({"event": "confirmed",
                                       "bar_utc": iso_utc(bt - sec),
                                       "price": float(b["close"]),
                                       "reason": "return_inside"})
                else:
                    if float(b["low"]) < float(low) - POKE_ATR * atr:
                        poked = True
                    if poked and float(b["close"]) > float(low):
                        confirmed = True
                        events.append({"event": "confirmed",
                                       "bar_utc": iso_utc(bt - sec),
                                       "price": float(b["close"]),
                                       "reason": "return_inside"})
            else:
                if side == 1 and float(b["close"]) > float(trigger):
                    confirmed = True
                    events.append({"event": "confirmed",
                                   "bar_utc": iso_utc(bt - sec),
                                   "price": float(b["close"]),
                                   "reason": "breakout"})
                elif side == -1 and float(b["close"]) < float(trigger):
                    confirmed = True
                    events.append({"event": "confirmed",
                                   "bar_utc": iso_utc(bt - sec),
                                   "price": float(b["close"]),
                                   "reason": "breakout"})
                elif finite(inval):
                    if side == 1 and float(b["close"]) < float(inval):
                        events.append({"event": "cancelled",
                                       "bar_utc": iso_utc(bt - sec),
                                       "reason": "opposite_break", "r": 0.0})
                        return events
                    if side == -1 and float(b["close"]) > float(inval):
                        events.append({"event": "cancelled",
                                       "bar_utc": iso_utc(bt - sec),
                                       "reason": "opposite_break", "r": 0.0})
                        return events
            if not confirmed:
                continue
        if not filled:
            if side == 1 and float(b["low"]) <= float(limit):
                filled = True
                events.append({"event": "filled", "bar_utc": iso_utc(bt - sec),
                               "price": float(limit)})
            elif side == -1 and float(b["high"]) >= float(limit):
                filled = True
                events.append({"event": "filled", "bar_utc": iso_utc(bt - sec),
                               "price": float(limit)})
            if not filled:
                continue
        if side == 1:
            if float(b["low"]) <= float(sl):
                events.append({"event": "sl", "bar_utc": iso_utc(bt - sec),
                               "exit_price": float(sl), "r": -1.0, "reason": "sl"})
                return events
            if float(b["high"]) >= float(tp):
                events.append({"event": "tp", "bar_utc": iso_utc(bt - sec),
                               "exit_price": float(tp), "r": rr, "reason": "tp"})
                return events
        else:
            if float(b["high"]) >= float(sl):
                events.append({"event": "sl", "bar_utc": iso_utc(bt - sec),
                               "exit_price": float(sl), "r": -1.0, "reason": "sl"})
                return events
            if float(b["low"]) <= float(tp):
                events.append({"event": "tp", "bar_utc": iso_utc(bt - sec),
                               "exit_price": float(tp), "r": rr, "reason": "tp"})
                return events
    if now_ts is not None and expires and now_ts >= expires:
        if confirmed and filled and last_close is not None and finite(limit) and finite(sl):
            risk = abs(float(limit) - float(sl))
            r = side * (last_close - float(limit)) / risk if risk > 0 else 0.0
            events.append({"event": "expired", "bar_utc": iso_utc(expires),
                           "exit_price": last_close, "r": round(r, 4),
                           "reason": "horizon_mtm"})
        elif confirmed:
            events.append({"event": "expired", "bar_utc": iso_utc(expires),
                           "reason": "not_filled", "r": 0.0})
        else:
            events.append({"event": "expired", "bar_utc": iso_utc(expires),
                           "reason": "not_confirmed", "r": 0.0})
    return events


# ── построение сценариев по инструменту ──────────────────────────────────────

def _rulebook_map(rule_statuses: dict | None) -> dict:
    if isinstance(rule_statuses, dict):
        return dict(rule_statuses)
    try:
        from liquidity_desk.desk import analytics_cache as ac
        book = ac.rulebook_payload()
        return {str(r.get("id")): str(r.get("status")) for r in (book.get("rules") or [])
                if isinstance(r, dict) and r.get("id")}
    except Exception:
        pass
    try:
        from liquidity_desk.desk import journal as jr
        from liquidity_desk.desk import rulebook as rb
        book = rb.get_rulebook(jr.load_signals())
        return {str(r.get("id")): str(r.get("status")) for r in (book.get("rules") or [])
                if isinstance(r, dict) and r.get("id")}
    except Exception:
        return {}


def _session_rules(session: str) -> str:
    if session == "london":
        return "orb_m15"
    if session in ("evening", "evening_asia", "new_york"):
        return "orb_m15"
    return "d1_breakout"


def _build_tf_scenarios(symbol: str, tf: str, bars: list[dict], now_dt: datetime,
                        stats: dict, rule_statuses: dict) -> dict:
    price = float(bars[-1]["close"]) if bars else None
    price_time = iso_utc(int(bars[-1]["time"]) + TF_SEC[tf]) if bars else None
    series = _Series(bars, tf)
    atr, atr_pct = series.atr_at(len(bars) - 1) if bars else (None, None)
    out: dict[str, Any] = {
        "tf": tf, "price": price, "price_time_utc": price_time,
        "atr": _r4(atr) if atr else None,
        "atr_pctile": atr_pct,
        "bars": len(bars),
        "ranges": {},
        "scenarios": [],
        "now": None,
        "wait": None,
        "best": None,
        "in_game": False,
    }
    if not bars or len(bars) < 4:
        out["regime"] = "no_data"
        out["regime_label"] = "нет данных"
        out["now"] = {"kind": "out", "text": "нет данных", "level": None,
                      "distance_atr": None, "distance_pct": None,
                      "condition": "нет закрытых баров"}
        return out
    now_ts = now_dt.timestamp()
    scenarios: list[dict] = []
    ranges_pub: dict[str, dict] = {}

    if tf in ("15m", "1h"):
        min_bars = RANGE_MIN_BARS if tf == "15m" else RANGE_MIN_BARS_1H
        # Ночное накопление 20:00–07:00 UTC
        night = _find_window_range(series, now_dt, start_h=ACC_WINDOW_START_H,
                                   end_h=ACC_WINDOW_END_H, min_bars=min_bars,
                                   width_atr_max=_width_max(tf),
                                   atr_pctile_max=ATR_PCTILE_MAX)
        # Дневной диапазон 07:00–17:00 UTC (последний завершённый)
        day_rng = _find_window_range(series, now_dt, start_h=DAY_START_H,
                                     end_h=DAY_END_H, min_bars=min_bars,
                                     width_atr_max=_width_max(tf),
                                     atr_pctile_max=ATR_PCTILE_MAX)
        # Лондонский диапазон 07:00–13:00 UTC
        lon_rng = _find_window_range(series, now_dt, start_h=LONDON_START_H,
                                     end_h=NY_START_H, min_bars=max(4, min_bars // 2),
                                     width_atr_max=_width_max(tf) * 1.3,
                                     atr_pctile_max=ATR_PCTILE_MAX + 15)
        if night:
            ranges_pub["night"] = _public_range(night, symbol)
        if day_rng:
            ranges_pub["day"] = _public_range(day_rng, symbol)
        if lon_rng:
            ranges_pub["london"] = _public_range(lon_rng, symbol)
        out["ranges"] = ranges_pub

        # ── Утренние сценарии Лондона (от ночного диапазона) ──
        if night and atr and atr > 0:
            reg_key = "accumulation" if night["detected"] else "normal"
            high, low, width = night["high_raw"], night["low_raw"], night["width"]
            buf = atr * BREAKOUT_BUFFER_ATR
            end_dt = parse_iso(night["window_end_utc"])
            exp_dt = end_dt + timedelta(hours=LONDON_HORIZON_H - LONDON_START_H)
            exp_iso = iso_utc(exp_dt)
            rule_id = _session_rules("london")
            rule_st = rule_statuses.get(rule_id, "probation")
            morning_active = end_dt <= now_dt < exp_dt
            if morning_active:
                high_txt = _fmt_num(symbol, high + buf)
                low_txt = _fmt_num(symbol, low - buf)
                broken_up = price > high + buf
                broken_dn = price < low - buf
                sides = []
                if broken_up:
                    sides = ["up"]
                elif broken_dn:
                    sides = ["down"]
                else:
                    sides = ["up", "down"]
                for side in sides:
                    direction = "long" if side == "up" else "short"
                    geo = _breakout_geometry(high, low, direction)
                    trig = high + buf if side == "up" else low - buf
                    inval = low - buf if side == "up" else high + buf
                    cond = (f"закрытие {tf} выше {high_txt}" if side == "up"
                            else f"закрытие {tf} ниже {low_txt}")
                    prob = _prob_with_tp(stats, "london", tf, symbol, reg_key,
                                         "A_up" if side == "up" else "B_down",
                                         "A_tp" if side == "up" else "B_tp")
                    sc = _make_scenario(
                        symbol, tf, "london", "A",
                        f"continuation_{side}", direction, cond,
                        geometry=geo, trigger_level=trig,
                        invalidate_level=inval, expires_at_utc=exp_iso,
                        horizon_utc=iso_utc(exp_dt), probability=prob,
                        mapped_rule=rule_id, rule_status=rule_st,
                        regime=reg_key, rng=night,
                        note="продолжение пробоя ночного диапазона")
                    scenarios.append(sc)
                for side in sides:
                    variant = "false_break_up" if side == "up" else "false_break_down"
                    direction = "short" if side == "up" else "long"
                    geo = _false_geometry(high, low, direction)
                    lvl = high if side == "up" else low
                    cond = (f"прокол выше {_fmt_num(symbol, high)} и возврат закрытием ниже"
                            if side == "up"
                            else f"прокол ниже {_fmt_num(symbol, low)} и возврат закрытием выше")
                    prob = _pick_prob(stats, "london", tf, symbol, reg_key,
                                      "false_up" if side == "up" else "false_down")
                    sc = _make_scenario(
                        symbol, tf, "london", "B", variant, direction, cond,
                        geometry=geo, trigger_level=lvl,
                        expires_at_utc=exp_iso, horizon_utc=iso_utc(exp_dt),
                        probability=prob, mapped_rule="session_extreme_raid",
                        rule_status=rule_statuses.get("session_extreme_raid", "probation"),
                        regime=reg_key, rng=night,
                        note="ложный пробой и возврат в диапазон")
                    scenarios.append(sc)
                prob_c = _pick_prob(stats, "london", tf, symbol, reg_key, "C_hold")
                sc_c = _make_scenario(
                    symbol, tf, "london", "C", "no_expansion", "none",
                    f"цена остаётся внутри {_fmt_num(symbol, low)}–{_fmt_num(symbol, high)} до {iso_utc(exp_dt)}",
                    trigger_level=high + buf,
                    expires_at_utc=exp_iso, horizon_utc=iso_utc(exp_dt),
                    probability=prob_c, mapped_rule=None, rule_status=None,
                    regime=reg_key, rng=night,
                    note="без расширения: вне рынка, ждать границы диапазона")
                scenarios.append(sc_c)

        # ── Вечерние сценарии (от дневного диапазона 07:00–17:00) ──
        if day_rng and atr and atr > 0:
            reg_key = "accumulation" if day_rng["detected"] else "normal"
            high, low = day_rng["high_raw"], day_rng["low_raw"]
            buf = atr * BREAKOUT_BUFFER_ATR
            end_dt = parse_iso(day_rng["window_end_utc"])
            exp_dt = end_dt + timedelta(hours=14)  # 17:00 → 07:00 следующего дня
            exp_iso = iso_utc(exp_dt)
            evening_active = end_dt <= now_dt < exp_dt
            if evening_active:
                for side in ("up", "down"):
                    kind = "A" if side == "up" else "B"
                    direction = "long" if side == "up" else "short"
                    geo = _breakout_geometry(high, low, direction)
                    trig = high + buf if side == "up" else low - buf
                    inval = low - buf if side == "up" else high + buf
                    cond = (f"закрытие {tf} выше {_fmt_num(symbol, high + buf)}"
                            if side == "up"
                            else f"закрытие {tf} ниже {_fmt_num(symbol, low - buf)}")
                    prob = _prob_with_tp(stats, "evening", tf, symbol, reg_key,
                                         "A_up" if side == "up" else "B_down",
                                         "A_tp" if side == "up" else "B_tp")
                    sc = _make_scenario(
                        symbol, tf, "evening", kind, f"breakout_{side}",
                        direction, cond, geometry=geo, trigger_level=trig,
                        invalidate_level=inval, expires_at_utc=exp_iso,
                        horizon_utc=iso_utc(exp_dt), probability=prob,
                        mapped_rule=_session_rules("evening"),
                        rule_status=rule_statuses.get(_session_rules("evening"), "probation"),
                        regime=reg_key, rng=day_rng,
                        note="пробой дневного диапазона на вечерней сессии")
                    scenarios.append(sc)
                prob_c = _pick_prob(stats, "evening", tf, symbol, reg_key, "C_hold")
                sc_c = _make_scenario(
                    symbol, tf, "evening", "C", "range_hold", "none",
                    f"цена остаётся внутри {_fmt_num(symbol, low)}–{_fmt_num(symbol, high)} до {iso_utc(exp_dt)}",
                    trigger_level=high + buf, expires_at_utc=exp_iso,
                    horizon_utc=iso_utc(exp_dt), probability=prob_c,
                    regime=reg_key, rng=day_rng,
                    note="диапазон сохраняется: вне рынка, ждать границы")
                scenarios.append(sc_c)

        # ── Нью-Йорк (от лондонского диапазона 07:00–13:00) ──
        if lon_rng and atr and atr > 0:
            reg_key = "accumulation" if lon_rng["detected"] else "normal"
            high, low = lon_rng["high_raw"], lon_rng["low_raw"]
            buf = atr * BREAKOUT_BUFFER_ATR
            end_dt = parse_iso(lon_rng["window_end_utc"])
            exp_dt = end_dt.replace(hour=NY_END_H, minute=0, second=0)
            if exp_dt <= end_dt:
                exp_dt = end_dt + timedelta(hours=4)
            exp_iso = iso_utc(exp_dt)
            ny_active = end_dt <= now_dt < exp_dt
            if ny_active:
                for side in ("up", "down"):
                    kind = "A" if side == "up" else "B"
                    direction = "long" if side == "up" else "short"
                    geo = _breakout_geometry(high, low, direction)
                    trig = high + buf if side == "up" else low - buf
                    inval = low - buf if side == "up" else high + buf
                    cond = (f"закрытие {tf} выше {_fmt_num(symbol, high + buf)}"
                            if side == "up"
                            else f"закрытие {tf} ниже {_fmt_num(symbol, low - buf)}")
                    prob = _prob_with_tp(stats, "new_york", tf, symbol, reg_key,
                                         "A_up" if side == "up" else "B_down",
                                         "A_tp" if side == "up" else "B_tp")
                    sc = _make_scenario(
                        symbol, tf, "new_york", kind, f"breakout_{side}",
                        direction, cond, geometry=geo, trigger_level=trig,
                        invalidate_level=inval, expires_at_utc=exp_iso,
                        horizon_utc=iso_utc(exp_dt), probability=prob,
                        mapped_rule="orb_m15",
                        rule_status=rule_statuses.get("orb_m15", "probation"),
                        regime=reg_key, rng=lon_rng,
                        note="пробой лондонского диапазона в Нью-Йорке")
                    scenarios.append(sc)
                prob_c = _pick_prob(stats, "new_york", tf, symbol, reg_key, "C_hold")
                sc_c = _make_scenario(
                    symbol, tf, "new_york", "C", "range_hold", "none",
                    f"цена остаётся внутри {_fmt_num(symbol, low)}–{_fmt_num(symbol, high)} до {iso_utc(exp_dt)}",
                    trigger_level=high + buf, expires_at_utc=exp_iso,
                    horizon_utc=iso_utc(exp_dt), probability=prob_c,
                    regime=reg_key, rng=lon_rng, note="диапазон сохраняется")
                scenarios.append(sc_c)
        primary_rng = night or day_rng or lon_rng
    else:
        lookback = SWING_LOOKBACK[tf]
        min_bars = RANGE_MIN_BARS_4H if tf == "4h" else RANGE_MIN_BARS_1D
        width_max = WIDTH_ATR_MAX_4H if tf == "4h" else WIDTH_ATR_MAX_1D
        rng = _lookback_range(series, lookback=lookback, min_bars=min_bars,
                              width_atr_max=width_max,
                              atr_pctile_max=ATR_PCTILE_MAX_SWING)
        if rng:
            ranges_pub["swing"] = _public_range(rng, symbol)
        out["ranges"] = ranges_pub
        primary_rng = rng
        if rng and atr and atr > 0:
            reg_key = "accumulation" if rng["detected"] else "normal"
            high, low = rng["high_raw"], rng["low_raw"]
            buf = atr * BREAKOUT_BUFFER_ATR
            horizon_bars = SWING_HORIZON_BARS[tf]
            last_close_ts = int(bars[-1]["time"]) + TF_SEC[tf]
            exp_dt = datetime.fromtimestamp(last_close_ts + TF_SEC[tf] * horizon_bars,
                                            timezone.utc)
            exp_iso = iso_utc(exp_dt)
            for side in ("up", "down"):
                kind = "A" if side == "up" else "B"
                direction = "long" if side == "up" else "short"
                geo = _breakout_geometry(high, low, direction)
                trig = high + buf if side == "up" else low - buf
                inval = low - buf if side == "up" else high + buf
                cond = (f"закрытие {tf} выше {_fmt_num(symbol, high + buf)}"
                        if side == "up"
                        else f"закрытие {tf} ниже {_fmt_num(symbol, low - buf)}")
                prob = _prob_with_tp(stats, "swing", tf, symbol, reg_key,
                                     "A_up" if side == "up" else "B_down",
                                     "A_tp" if side == "up" else "B_tp")
                sc = _make_scenario(
                    symbol, tf, "swing", kind, f"breakout_{side}", direction,
                    cond, geometry=geo, trigger_level=trig,
                    invalidate_level=inval, expires_at_utc=exp_iso,
                    horizon_utc=iso_utc(exp_dt), probability=prob,
                    mapped_rule="d1_breakout",
                    rule_status=rule_statuses.get("d1_breakout", "probation"),
                    regime=reg_key, rng=rng,
                    note=f"диапазон последних {lookback} баров {tf}")
                scenarios.append(sc)
            prob_c = _pick_prob(stats, "swing", tf, symbol, reg_key, "C_hold")
            sc_c = _make_scenario(
                symbol, tf, "swing", "C", "range_hold", "none",
                f"цена остаётся внутри {_fmt_num(symbol, low)}–{_fmt_num(symbol, high)} до {iso_utc(exp_dt)}",
                trigger_level=high + buf, expires_at_utc=exp_iso,
                horizon_utc=iso_utc(exp_dt), probability=prob_c,
                regime=reg_key, rng=rng, note="диапазон сохраняется")
            scenarios.append(sc_c)

    regime = detect_regime(price, primary_rng, atr) if price is not None else "range"
    out["regime"] = regime
    out["regime_label"] = REGIME_RU.get(regime, regime)
    if primary_rng:
        out["range_primary"] = _public_range(primary_rng, symbol)
        out["range_detected"] = bool(primary_rng["detected"])

    annotated = [_annotate_scenario(sc, price, atr, now_dt) for sc in scenarios]
    annotated.sort(key=lambda s: s.get("rank_score", 9999))
    out["scenarios"] = annotated
    out["best"] = annotated[0] if annotated else None
    out["in_game"] = bool(annotated and annotated[0]["state"] in ("triggered", "at_limit", "near"))
    out["now"] = _now_action(annotated, price, primary_rng, atr, symbol, now_dt)
    out["wait"] = _wait_info(primary_rng, price, atr, symbol, tf)
    return out


def _now_action(scenarios: list[dict], price: float | None, rng: dict | None,
                atr: float | None, symbol: str, now_dt: datetime) -> dict:
    actionable = [s for s in scenarios if s["kind"] in ("A", "B")
                  and s.get("state") in ("triggered", "at_limit", "near")]
    if actionable:
        best = actionable[0]
        st = best["state"]
        if st == "triggered":
            text = f"сейчас: пробой {best['trigger_text']} · лимит {best['limit_text']}"
            return {"kind": "breakout", "text": text,
                    "level": best.get("trigger_level"),
                    "limit": best.get("limit_entry"),
                    "distance_atr": best.get("distance_limit_atr"),
                    "distance_pct": best.get("distance_limit_pct"),
                    "condition": best.get("condition"),
                    "scenario_id": best["scenario_id"], "tf": best["tf"]}
        if st == "at_limit":
            text = f"сейчас: лимит на {best['limit_text']} · пробой {best['trigger_text']}"
            return {"kind": "limit", "text": text,
                    "level": best.get("limit_entry"),
                    "limit": best.get("limit_entry"),
                    "trigger": best.get("trigger_level"),
                    "distance_atr": best.get("distance_limit_atr"),
                    "distance_pct": best.get("distance_limit_pct"),
                    "condition": best.get("condition"),
                    "scenario_id": best["scenario_id"], "tf": best["tf"]}
        text = (f"сейчас: близко — лимит на {best['limit_text']} "
                f"({best.get('distance_limit_atr')} ATR)")
        return {"kind": "near", "text": text,
                "level": best.get("limit_entry"),
                "limit": best.get("limit_entry"),
                "trigger": best.get("trigger_level"),
                "distance_atr": best.get("distance_limit_atr"),
                "distance_pct": best.get("distance_limit_pct"),
                "condition": best.get("condition"),
                "scenario_id": best["scenario_id"], "tf": best["tf"]}
    if rng and atr and atr > 0 and price is not None:
        high, low = rng["high_raw"], rng["low_raw"]
        buf = atr * BREAKOUT_BUFFER_ATR
        buy = high
        sell = low
        d_buy = (buy - price) / atr
        d_sell = (price - sell) / atr
        text = (f"ждать: покупка от {_fmt_price(symbol, buy)} ({d_buy:.1f} ATR) / "
                f"продажа от {_fmt_price(symbol, sell)} ({d_sell:.1f} ATR)")
        return {"kind": "wait", "text": text, "level": buy,
                "buy_level": buy, "sell_level": sell,
                "distance_atr": _r2(min(abs(d_buy), abs(d_sell))),
                "distance_pct": None,
                "condition": (f"пересчитать при касании {_fmt_price(symbol, buy)} / "
                              f"{_fmt_price(symbol, sell)} или закрытии 15m "
                              f"выше {_fmt_price(symbol, high + buf)} / ниже {_fmt_price(symbol, low - buf)}")}
    return {"kind": "out", "text": "вне игры: нет данных для уровня",
            "level": None, "distance_atr": None, "distance_pct": None,
            "condition": "нет закрытых баров"}


def _wait_info(rng: dict | None, price: float | None, atr: float | None,
               symbol: str, tf: str) -> dict | None:
    if not rng or not atr or atr <= 0 or price is None:
        return None
    high, low = rng["high_raw"], rng["low_raw"]
    buf = atr * BREAKOUT_BUFFER_ATR
    buy = high
    sell = low
    d_buy = (buy - price) / atr
    d_sell = (price - sell) / atr
    return {
        "buy_level": buy, "buy_level_text": _fmt_price(symbol, buy),
        "sell_level": sell, "sell_level_text": _fmt_price(symbol, sell),
        "buy_distance_atr": _r2(abs(d_buy)),
        "buy_distance_pct": _r2(abs(buy - price) / price * 100.0),
        "sell_distance_atr": _r2(abs(d_sell)),
        "sell_distance_pct": _r2(abs(sell - price) / price * 100.0),
        "rescan_condition": (
            f"пересчитать при касании {_fmt_price(symbol, buy)} (покупка) или "
            f"{_fmt_price(symbol, sell)} (продажа) либо закрытии {tf} выше "
            f"{_fmt_price(symbol, high + buf)} / ниже {_fmt_price(symbol, low - buf)}"
        ),
        "text": (
            f"ждать: покупка от {_fmt_price(symbol, buy)} ({abs(d_buy):.1f} ATR / "
            f"{abs(buy - price) / price * 100.0:.2f}%) / продажа от "
            f"{_fmt_price(symbol, sell)} ({abs(d_sell):.1f} ATR / "
            f"{abs(sell - price) / price * 100.0:.2f}%); пересчитать при касании "
            f"{_fmt_price(symbol, buy)} или {_fmt_price(symbol, sell)}"
        ),
    }


def _scenario_public(sc: dict) -> dict:
    keep = (
        "scenario_id", "symbol", "tf", "session", "session_label", "kind",
        "variant", "title", "direction", "condition", "trigger_level",
        "trigger_text", "limit_entry", "limit_text", "sl", "sl_text", "tp",
        "tp_text", "rr", "horizon_utc", "expires_at_utc", "expired_now",
        "probability", "mapped_rule", "rule_status", "regime", "note",
        "distance_limit_atr", "distance_limit_pct", "distance_trigger_atr",
        "distance_trigger_pct", "proximity_atr", "state", "now_text",
        "rank_priority", "rank_score", "range_high", "range_low",
        "dollar_lots",
    )
    out = {k: sc.get(k) for k in keep if k in sc}
    prec = symbol_precision(str(sc.get("symbol") or ""))
    for k in ("range_high", "range_low"):
        if finite(sc.get(k)):
            out[k] = round(float(sc[k]), prec)
    return out


def _build_instrument(symbol: str, bars_by_tf: dict[str, list[dict]],
                      now_dt: datetime, stats: dict, rule_statuses: dict,
                      *, market_closed: bool = False) -> dict:
    name = models_mod.symbol_name(symbol)
    prec = symbol_precision(symbol)
    tfs: dict[str, dict] = {}
    all_scenarios: list[dict] = []
    for tf in TF_LIST:
        bars = bars_by_tf.get(tf) or []
        entry = _build_tf_scenarios(symbol, tf, bars, now_dt, stats, rule_statuses)
        tfs[tf] = entry
        for sc in entry.get("scenarios") or []:
            all_scenarios.append(_scenario_public(sc))
    primary = tfs.get("15m") or {}
    price = primary.get("price")
    if price is None:
        for tf in TF_LIST:
            if tfs[tf].get("price") is not None:
                price = tfs[tf]["price"]
                break
    all_scenarios.sort(key=lambda s: s.get("rank_score", 9999))
    best = all_scenarios[0] if all_scenarios else None
    night_rng = (primary.get("ranges") or {}).get("night")
    day_rng = (primary.get("ranges") or {}).get("day")
    accum = None
    if night_rng:
        accum = dict(night_rng)
        accum["detected"] = bool(night_rng.get("detected"))
        accum["basis"] = "night"
    elif day_rng:
        accum = dict(day_rng)
        accum["detected"] = bool(day_rng.get("detected"))
        accum["basis"] = "day"
    atr15 = primary.get("atr")
    wait = primary.get("wait")
    if wait is None and day_rng:
        wait = _wait_info({**day_rng, "high_raw": day_rng["range_high"],
                           "low_raw": day_rng["range_low"]}, price, atr15, symbol, "15m")
    # если сессионный диапазон далеко от цены (>3 ATR) — уровни ожидания по 24ч диапазону
    bars15 = bars_by_tf.get("15m") or []
    if bars15 and atr15 and price is not None and len(bars15) >= 16:
        far = True
        if night_rng:
            hi = float(night_rng["range_high"])
            lo = float(night_rng["range_low"])
            far = price > hi + 3 * atr15 or price < lo - 3 * atr15
        if far:
            recent = bars15[-96:]
            r_high = max(float(b["high"]) for b in recent)
            r_low = min(float(b["low"]) for b in recent)
            if r_high > r_low:
                recent_rng = {"high_raw": r_high, "low_raw": r_low,
                              "range_high": round(r_high, prec),
                              "range_low": round(r_low, prec)}
                w2 = _wait_info(recent_rng, price, atr15, symbol, "15m")
                if w2:
                    w2["basis"] = "24h_range"
                    wait = w2
    # «сейчас» по инструменту: лучший сценарий по всем ТФ
    now_action = primary.get("now")
    if best and best.get("state") in ("triggered", "at_limit", "near"):
        now_action = {
            "kind": "breakout" if best["state"] == "triggered" else "limit" if best["state"] == "at_limit" else "near",
            "text": f"{best['now_text']} ({best['tf']})",
            "level": best.get("trigger_level") if best["state"] == "triggered" else best.get("limit_entry"),
            "limit": best.get("limit_entry"),
            "trigger": best.get("trigger_level"),
            "distance_atr": best.get("distance_limit_atr"),
            "distance_pct": best.get("distance_limit_pct"),
            "condition": best.get("condition"),
            "scenario_id": best["scenario_id"], "tf": best["tf"],
        }
    elif wait:
        now_action = {"kind": "wait", "text": wait["text"],
                      "level": wait["buy_level"],
                      "buy_level": wait["buy_level"],
                      "sell_level": wait["sell_level"],
                      "distance_atr": min([d for d in (wait["buy_distance_atr"], wait["sell_distance_atr"]) if d is not None] or [None]),
                      "distance_pct": None,
                      "condition": wait["rescan_condition"]}
    regime = primary.get("regime") or "no_data"
    if market_closed:
        recommendation = "рынок закрыт — сценарии справочно; пересчитать после открытия"
    elif now_action and now_action.get("kind") in ("triggered", "limit", "near"):
        txt = str(now_action.get("text") or "")
        recommendation = txt if txt.lower().startswith("сейчас") else "сейчас: " + txt
    elif now_action and now_action.get("kind") == "wait":
        recommendation = now_action["text"]
    else:
        recommendation = "вне игры: ждать уровень и пересчитать анализ"
    in_game = bool(not market_closed and best and best.get("state") in ("triggered", "at_limit", "near"))
    inst = {
        "symbol": symbol,
        "name": name,
        "precision": prec,
        "price": price,
        "price_text": _fmt_price(symbol, price),
        "price_time_utc": primary.get("price_time_utc"),
        "stale": False,
        "market_closed": bool(market_closed),
        "asset_class": context_mod.asset_class_for(symbol),
        "session_label": context_mod.session_label(now_dt, symbol),
        "session_short": context_mod.session_short(None, symbol),
        "regime": regime,
        "regime_label": REGIME_RU.get(regime, regime),
        "accumulation": accum,
        "day_range": day_rng,
        "atr": atr15,
        "atr_pctile": primary.get("atr_pctile"),
        "tfs": tfs,
        "scenarios": all_scenarios,
        "best": best,
        "now": now_action,
        "wait": wait,
        "in_game": in_game,
        "recommendation": recommendation,
        "signals": [],
        "rank_score": (0 if in_game else 50) + (best.get("rank_score", 9999) if best else 9999) / 1000.0,
    }
    return inst


def _map_signals(instruments: list[dict], signals: list[dict]) -> list[dict]:
    """Сценарный контекст для каждого сигнала/правила: какой сценарий A/B подтверждает."""
    by_sym = {i["symbol"]: i for i in instruments}
    out: list[dict] = []
    for sig in signals or []:
        if not isinstance(sig, dict):
            continue
        sym = str(sig.get("symbol") or "").upper()
        inst = by_sym.get(sym)
        if not inst:
            continue
        direction = str(sig.get("direction") or "").lower()
        if direction in ("buy", "long"):
            direction = "long"
        elif direction in ("sell", "short"):
            direction = "short"
        else:
            direction = "none"
        want_kind = "A" if direction == "long" else "B" if direction == "short" else "C"
        cands = [s for s in inst["scenarios"]
                 if s.get("kind") == want_kind and s.get("direction") in (direction, "none")
                 and not s.get("expired_now")]
        cands.sort(key=lambda s: s.get("rank_score", 9999))
        sc = cands[0] if cands else None
        entry = {
            "signal_id": sig.get("id"),
            "symbol": sym,
            "rule_id": sig.get("rule_id"),
            "rule_status": sig.get("rulebook_status") or sig.get("rule_status"),
            "direction": direction,
            "status": sig.get("status"),
            "source": sig.get("source"),
            "scenario_id": sc["scenario_id"] if sc else None,
            "scenario_kind": sc["kind"] if sc else None,
            "scenario_title": sc["title"] if sc else None,
            "tf": sc["tf"] if sc else None,
            "confirms": bool(sc and sc.get("state") in ("triggered", "at_limit", "near")),
            "regime": inst["regime"],
            "probability": sc.get("probability") if sc else None,
            "limit": sc.get("limit_entry") if sc else None,
            "limit_text": sc.get("limit_text") if sc else None,
            "sl": sc.get("sl") if sc else None,
            "sl_text": sc.get("sl_text") if sc else None,
            "tp": sc.get("tp") if sc else None,
            "tp_text": sc.get("tp_text") if sc else None,
            "rr": sc.get("rr") if sc else None,
            "dollar_lots": sc.get("dollar_lots") if sc else None,
            "now_text": sc.get("now_text") if sc else None,
            "context_text": (
                f"сценарий {sc['kind']} ({sc['title']}) · {sc.get('now_text')} · "
                f"лимит {sc.get('limit_text')} · SL {sc.get('sl_text')} · TP {sc.get('tp_text')} · "
                f"R:R {sc.get('rr')}"
                if sc else "сценарий не определён"
            ),
        }
        inst["signals"].append(entry)
        out.append(entry)
    return out


def signal_context(sig: dict, snapshot: dict | None = None) -> dict | None:
    """Сценарный контекст для сигнала: какой сценарий A/B подтверждает."""
    if not isinstance(sig, dict):
        return None
    snap = snapshot
    if snap is None:
        blob = _load_json(state_path(), None)
        snap = blob if isinstance(blob, dict) else None
    if not isinstance(snap, dict):
        return None
    sid = sig.get("id")
    for item in snap.get("signals") or []:
        if isinstance(item, dict) and sid and item.get("signal_id") == sid:
            return item
    sym = str(sig.get("symbol") or "").upper()
    inst = next((i for i in snap.get("instruments") or []
                 if i.get("symbol") == sym), None)
    if not inst:
        return None
    direction = str(sig.get("direction") or "").lower()
    if direction in ("buy", "long"):
        direction = "long"
    elif direction in ("sell", "short"):
        direction = "short"
    else:
        direction = "none"
    want = "A" if direction == "long" else "B" if direction == "short" else "C"
    cands = [x for x in inst.get("scenarios") or []
             if x.get("kind") == want and x.get("direction") in (direction, "none")
             and not x.get("expired_now")]
    cands.sort(key=lambda x: x.get("rank_score", 9999))
    sc = cands[0] if cands else None
    if not sc:
        return None
    return {
        "signal_id": sid, "symbol": sym,
        "rule_id": sig.get("rule_id"), "direction": direction,
        "scenario_id": sc.get("scenario_id"), "scenario_kind": sc.get("kind"),
        "scenario_title": sc.get("title"), "tf": sc.get("tf"),
        "confirms": sc.get("state") in ("triggered", "at_limit", "near"),
        "regime": inst.get("regime"),
        "probability": sc.get("probability"),
        "limit": sc.get("limit_entry"), "limit_text": sc.get("limit_text"),
        "sl": sc.get("sl"), "sl_text": sc.get("sl_text"),
        "tp": sc.get("tp"), "tp_text": sc.get("tp_text"), "rr": sc.get("rr"),
        "dollar_lots": sc.get("dollar_lots"),
        "now_text": sc.get("now_text"),
        "context_text": (
            f"сценарий {sc.get('kind')} ({sc.get('title')}) · {sc.get('now_text')} · "
            f"лимит {sc.get('limit_text')} · SL {sc.get('sl_text')} · "
            f"TP {sc.get('tp_text')} · R:R {sc.get('rr')}"),
    }


def _default_signals() -> list[dict]:
    try:
        from liquidity_desk.desk import journal as jr
        sigs = jr.load_signals()
    except Exception:
        sigs = []
    out = []
    for s in sigs or []:
        if not isinstance(s, dict):
            continue
        if str(s.get("source") or "backtest") == "backtest":
            continue
        if s.get("status") in ("closed_tp", "closed_sl", "closed_timeout", "closed_invalidated"):
            continue
        out.append(s)
    return out


def _market_closed(symbol: str, now_dt: datetime) -> bool:
    try:
        return bool(context_mod.market_closed(symbol, now_dt))
    except Exception:
        return False


def build_snapshot(now: Any = None, *,
                   bars_provider: Callable[[str, str], list[dict]] | None = None,
                   symbols: list[str] | None = None,
                   rule_statuses: dict | None = None,
                   signals: list[dict] | None = None,
                   stats: dict | None = None,
                   events: list[dict] | None = None,
                   allow_network: bool = False,
                   cache_base: Any = None,
                   hyp_cache: Any = None,
                   refresh_stats: bool = False) -> dict:
    now_dt = utc_now(now)
    syms = [str(s).upper() for s in (symbols or [m["symbol"] for m in models_mod.all_symbols()])]
    if bars_provider is None:
        def bars_provider(sym: str, tf: str) -> list[dict]:
            return default_bars_provider(sym, tf, now_dt, allow_network=allow_network,
                                         cache_base=cache_base, hyp_cache=hyp_cache)
    bars_cache: dict[tuple[str, str], list[dict]] = {}

    def cached_provider(sym: str, tf: str) -> list[dict]:
        key = (sym, tf)
        if key not in bars_cache:
            try:
                bars_cache[key] = bars_provider(sym, tf) or []
            except Exception:
                bars_cache[key] = []
        return bars_cache[key]

    if stats is None:
        stats = _load_stats(now_dt, bars_provider=cached_provider, symbols=syms,
                            force=refresh_stats)
    rb = _rulebook_map(rule_statuses)
    instruments = []
    for sym in syms:
        bars_by_tf = {tf: cached_provider(sym, tf) for tf in TF_LIST}
        inst = _build_instrument(sym, bars_by_tf, now_dt, stats, rb,
                                 market_closed=_market_closed(sym, now_dt))
        if not any(bars_by_tf[tf] for tf in TF_LIST):
            inst["now"] = {"kind": "out", "text": "нет данных", "level": None,
                           "distance_atr": None, "distance_pct": None,
                           "condition": "нет закрытых баров"}
            inst["recommendation"] = "нет данных: ждать появления баров"
        instruments.append(inst)
    sigs = _default_signals() if signals is None else list(signals)
    sig_ctx = _map_signals(instruments, sigs)
    instruments.sort(key=lambda i: (i.get("rank_score", 9999), i["symbol"]))
    for idx, inst in enumerate(instruments):
        inst["rank"] = idx + 1

    evs = load_events() if events is None else events
    folded = fold_events(evs)
    today = now_dt.date().isoformat()
    hist = sorted(folded.values(), key=lambda s: str(s.get("created_at_utc") or ""), reverse=True)
    history_today = []
    for sc in hist:
        created = str(sc.get("created_at_utc") or "")
        terminal = (sc.get("outcome") or {}).get("exit_at_utc") if isinstance(sc.get("outcome"), dict) else None
        if created.startswith(today) or (terminal and str(terminal).startswith(today)) \
                or (sc.get("confirmed_at_utc") and str(sc.get("confirmed_at_utc")).startswith(today)):
            history_today.append(_history_item(sc))
    price_map = {inst["symbol"]: inst.get("price") for inst in instruments
                 if finite(inst.get("price"))}
    conv_prices = money_mod.conversion_prices(price_map, now=now_dt)
    for inst in instruments:
        for sc in inst.get("scenarios") or []:
            dm = money_mod.scenario_money(sc, conv_prices)
            if dm is not None:
                sc["dollar_lots"] = dm
        for tf_entry in (inst.get("tfs") or {}).values():
            if not isinstance(tf_entry, dict):
                continue
            for sc in tf_entry.get("scenarios") or []:
                dm = money_mod.scenario_money(sc, conv_prices)
                if dm is not None:
                    sc["dollar_lots"] = dm
    for item in history_today:
        dm = money_mod.history_money(item, conv_prices)
        if dm is not None:
            item["dollar_lots"] = dm
    waiting = sum(1 for inst in instruments for s in inst["scenarios"]
                  if s.get("kind") in ("A", "B") and not s.get("expired_now")
                  and s.get("state") in ("triggered", "at_limit", "near", "waiting"))
    snapshot = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": iso_utc(now_dt),
        "now_utc": iso_utc(now_dt),
        "session_now": {
            "label": context_mod.session_label(now_dt),
            "hour_utc": now_dt.hour,
            "phase": _phase(now_dt),
        },
        "windows": {
            "accumulation": {"start_utc": f"{ACC_WINDOW_START_H:02d}:00", "end_utc": f"{ACC_WINDOW_END_H:02d}:00",
                             "label": "вечер · Азия (20:00–07:00 UTC / 23:00–10:00 МСК)"},
            "london": {"start_utc": f"{LONDON_START_H:02d}:00", "end_utc": f"{LONDON_END_H:02d}:00",
                       "label": "Лондон (07:00–10:00 UTC / 10:00–13:00 МСК)"},
            "new_york": {"start_utc": f"{NY_START_H:02d}:00", "end_utc": f"{NY_END_H:02d}:00",
                         "label": "Нью-Йорк (13:00–17:00 UTC)"},
        },
        "stats": _compact_stats(stats),
        "instruments": instruments,
        "signals": sig_ctx,
        "history": [_history_item(sc) for sc in hist[:200]],
        "history_today": history_today,
        "summary": {
            "instruments": len(instruments),
            "with_data": sum(1 for i in instruments if i.get("price") is not None),
            "accumulation": sum(1 for i in instruments if (i.get("accumulation") or {}).get("detected")),
            "in_game": sum(1 for i in instruments if i.get("in_game")),
            "waiting_orders": waiting,
            "signals": len(sig_ctx),
            "confirmed_today": sum(1 for sc in folded.values()
                                   if str(sc.get("confirmed_at_utc") or "").startswith(today)),
        },
        "cache": {"hit": False, "age_sec": 0.0, "ttl_sec": ttl_seconds()},
    }
    return snapshot


def _phase(now_dt: datetime) -> str:
    h = now_dt.hour
    if h >= ACC_WINDOW_START_H or h < ACC_WINDOW_END_H:
        return "evening_asia"
    if LONDON_START_H <= h < LONDON_END_H:
        return "london"
    if LONDON_END_H <= h < NY_START_H:
        return "london_after"
    if NY_START_H <= h < NY_END_H:
        return "new_york"
    return "late"


def _history_item(sc: dict) -> dict:
    prob = sc.get("probability") if isinstance(sc.get("probability"), dict) else {}
    outcome = sc.get("outcome") if isinstance(sc.get("outcome"), dict) else None
    return {
        "scenario_id": sc.get("scenario_id"),
        "symbol": sc.get("symbol"),
        "tf": sc.get("tf"),
        "session": sc.get("session"),
        "session_label": sc.get("session_label") or SESSION_RU.get(str(sc.get("session")), sc.get("session")),
        "kind": sc.get("kind"),
        "variant": sc.get("variant"),
        "title": sc.get("title"),
        "direction": sc.get("direction"),
        "status": sc.get("status"),
        "status_label": STATUS_RU.get(str(sc.get("status")), sc.get("status")),
        "limit": sc.get("limit_entry"),
        "limit_text": _fmt_price(str(sc.get("symbol") or ""), sc.get("limit_entry")),
        "sl": sc.get("sl"),
        "sl_text": _fmt_price(str(sc.get("symbol") or ""), sc.get("sl")),
        "tp": sc.get("tp"),
        "tp_text": _fmt_price(str(sc.get("symbol") or ""), sc.get("tp")),
        "rr": sc.get("rr"),
        "p": prob.get("p"),
        "n": prob.get("n"),
        "ci_low": prob.get("ci_low"),
        "ci_high": prob.get("ci_high"),
        "prob_label": prob.get("label"),
        "mapped_rule": sc.get("mapped_rule"),
        "rule_status": sc.get("rule_status"),
        "regime": sc.get("regime"),
        "created_at_utc": sc.get("created_at_utc"),
        "confirmed_at_utc": sc.get("confirmed_at_utc"),
        "confirm_bar_utc": sc.get("confirm_bar_utc"),
        "filled_at_utc": sc.get("filled_at_utc"),
        "outcome": outcome,
        "r": outcome.get("r") if outcome else None,
        "further_analysis": sc.get("further_analysis"),
        "alert": sc.get("alert"),
    }


# ── дальнейший анализ при подтверждении ──────────────────────────────────────

def build_further_analysis(sc: dict, now_dt: datetime, *,
                           rulebook: dict | None = None,
                           accuracy: dict | None = None,
                           signals: list[dict] | None = None) -> dict:
    """Дальнейший анализ по подтверждённому сценарию: правило, срезы, форвард, издержки, план."""
    sym = str(sc.get("symbol") or "").upper()
    tf = str(sc.get("tf") or "15m")
    rule_id = sc.get("mapped_rule")
    status = None
    try:
        book = rulebook
        if book is None:
            from liquidity_desk.desk import analytics_cache as ac
            book = ac.rulebook_payload()
        for r in (book or {}).get("rules") or []:
            if isinstance(r, dict) and r.get("id") == rule_id:
                status = r.get("status")
                break
    except Exception:
        status = None
    if status is None:
        status = sc.get("rule_status")
    group = None
    try:
        acc = accuracy
        if acc is None:
            from liquidity_desk.desk import analytics_cache as ac
            acc = ac.accuracy_base()
        for g in (acc or {}).get("groups") or []:
            if not isinstance(g, dict):
                continue
            if str(g.get("rule_id")) == str(rule_id) and \
                    str(g.get("symbol") or "").upper() == sym and \
                    str(g.get("tf") or "").lower() == tf:
                group = {
                    "n": g.get("n"), "hit_rate": g.get("hit_rate"),
                    "avg_r": g.get("avg_r"), "oos_n": g.get("oos_n"),
                    "oos_hit_rate": g.get("oos_hit_rate"),
                    "oos_avg_r": g.get("oos_avg_r"),
                    "verdict": g.get("verdict"), "caveat": g.get("caveat"),
                    "slices": g.get("slices"),
                }
                break
    except Exception:
        group = None
    fwd = {"n_open": 0, "n_closed": 0, "net_r": 0.0, "hit": None}
    try:
        sigs = signals
        if sigs is None:
            from liquidity_desk.desk import journal as jr
            sigs = jr.load_signals()
        closed = []
        opened = 0
        for s in sigs or []:
            if not isinstance(s, dict) or str(s.get("source") or "backtest") == "backtest":
                continue
            if str(s.get("rule_id") or "") != str(rule_id) or \
                    str(s.get("symbol") or "").upper() != sym or \
                    str(s.get("tf") or "").lower() != tf:
                continue
            if s.get("status") in ("closed_tp", "closed_sl", "closed_timeout", "closed_invalidated"):
                closed.append(s)
            else:
                opened += 1
        rs = [float((s.get("outcome") or {}).get("r")) for s in closed
              if finite((s.get("outcome") or {}).get("r"))]
        fwd = {
            "n_open": opened,
            "n_closed": len(closed),
            "net_r": round(sum(rs), 4) if rs else 0.0,
            "hit": round(sum(1 for r in rs if r > 0) / len(rs), 4) if rs else None,
        }
    except Exception:
        pass
    cost = None
    limit, sl, tp, rr = sc.get("limit_entry"), sc.get("sl"), sc.get("tp"), sc.get("rr")
    try:
        from liquidity_desk.desk import hypothesis_data as hd
        exp = parse_iso(sc.get("expires_at_utc"))
        days = max(0.0, (exp.timestamp() - now_dt.timestamp()) / 86400.0) if exp else 0.0
        if finite(limit) and finite(sl):
            c = hd.hypothesis_cost_r(sym, float(limit), float(sl), days=days)
            cost = {"cost_r": _r4(c.get("cost_r")), "total_pct": _r4(c.get("total_pct")),
                    "measured": bool(c.get("measured")), "source": c.get("source")}
    except Exception:
        cost = None
    cost_r = cost.get("cost_r") if cost else None
    breakeven = None
    if finite(rr) and rr > 0:
        breakeven = round(1.0 / (1.0 + float(rr)), 4)
    breakeven_net = None
    if finite(rr) and rr > 0 and finite(cost_r):
        breakeven_net = round((1.0 + float(cost_r)) / (1.0 + float(rr)), 4)
    verdict = {
        "active": "правило active: сценарий можно рассматривать по плану",
        "probation": "правило probation: только наблюдение, статистика предварительная",
        "retired": "правило retired: сценарий не торгуется, только наблюдение",
    }.get(str(status), "статус правила не определён: только наблюдение")
    return {
        "analyzed_at_utc": iso_utc(now_dt),
        "rule": {"id": rule_id, "status": status, "verdict": verdict},
        "slices": group,
        "forward": fwd,
        "cost": cost,
        "plan": {
            "limit": limit, "limit_text": _fmt_price(sym, limit),
            "sl": sl, "sl_text": _fmt_price(sym, sl),
            "tp": tp, "tp_text": _fmt_price(sym, tp),
            "rr": rr, "breakeven_winrate": breakeven,
            "breakeven_winrate_net": breakeven_net,
            "horizon_utc": sc.get("horizon_utc"),
            "note": "только цена: лимит/SL/TP; размер позиции — в плане сделки",
        },
        "caveats": [
            "вероятность — исторические аналоги, не гарантия",
            "n<10 — мало данных" if (group or {}).get("n", 0) < MIN_SAMPLES else None,
        ],
    }


# ── алерты ───────────────────────────────────────────────────────────────────

def _alert_gate(sc: dict) -> bool:
    if not alerts_enabled():
        return False
    status = str(sc.get("rule_status") or "probation")
    if status == "active":
        return True
    if status in ("probation", "unknown", "none", ""):
        return alerts_probation_allowed()
    return False


def _fmt_prob_text(prob: dict | None) -> str:
    prob = prob or {}
    if prob.get("p") is None or int(prob.get("n") or 0) < MIN_SAMPLES:
        return f"мало данных (n={prob.get('n') or 0})"
    ci = ""
    if finite(prob.get("ci_low")) and finite(prob.get("ci_high")):
        ci = f", ДИ {round(float(prob['ci_low']) * 100)}–{round(float(prob['ci_high']) * 100)}%"
    return f"p={round(float(prob['p']) * 100)}% (n={prob.get('n')}{ci})"


def format_confirmation_alert(sc: dict, analysis: dict | None = None) -> str:
    sym = str(sc.get("symbol") or "")
    title = sc.get("title") or f"{sc.get('kind')} · {sc.get('variant')}"
    lines = [
        f"<b>Сценарий подтверждён · {sym} {sc.get('tf')}</b>",
        f"{title} · {sc.get('session_label') or SESSION_RU.get(str(sc.get('session')), sc.get('session'))}",
        f"Условие: {sc.get('condition') or '—'}",
    ]
    if finite(sc.get("limit_entry")):
        lines.append(
            f"Лимит {_fmt_price(sym, sc.get('limit_entry'))} · SL {_fmt_price(sym, sc.get('sl'))} · "
            f"TP {_fmt_price(sym, sc.get('tp'))} · R:R {sc.get('rr')}")
    lines.append(f"Вероятность: {_fmt_prob_text(sc.get('probability'))}")
    if sc.get("mapped_rule"):
        lines.append(f"Правило {sc.get('mapped_rule')}: {sc.get('rule_status') or '—'}")
    if analysis:
        rule = (analysis.get("rule") or {})
        if rule.get("verdict"):
            lines.append(rule["verdict"])
        sl = analysis.get("slices") or {}
        if sl.get("n"):
            lines.append(f"Срез: n={sl.get('n')} · hit={round(float(sl.get('hit_rate') or 0) * 100)}% · avg R={sl.get('avg_r')}")
    lines.append("Наблюдение по цене; не инвестиционная рекомендация.")
    return "\n".join(lines)


def format_outcome_alert(sc: dict) -> str:
    sym = str(sc.get("symbol") or "")
    out = sc.get("outcome") or {}
    st = str(sc.get("status") or "")
    label = STATUS_RU.get(st, st)
    r = out.get("r")
    r_txt = f"{float(r):+.2f}R" if finite(r) else "—"
    lines = [
        f"<b>Сценарий: {label} · {sym} {sc.get('tf')}</b>",
        f"{sc.get('title') or ''} · {sc.get('session_label') or ''}".strip(" ·"),
        f"Исход: {out.get('reason') or st} · R {r_txt}",
    ]
    if finite(out.get("exit_price")):
        lines.append(f"Цена выхода: {_fmt_price(sym, out.get('exit_price'))}")
    return "\n".join(lines)


def _deliver_alert(text: str, key: str, runtime: dict) -> dict:
    alerts = runtime.setdefault("alerts", {})
    if key in alerts:
        return {"sent": False, "duplicate": True, "key": key}
    mode, mid = "failed", None
    try:
        from liquidity_desk.desk import notify as notify_mod
        mode, mid = notify_mod._deliver(text)
    except Exception as exc:
        mode, mid = "failed", None
        runtime["last_error"] = f"{type(exc).__name__}: {exc}"
    alerts[key] = {"at_utc": iso_utc(utc_now()), "mode": mode, "message_id": mid}
    return {"sent": mode == "sent", "mode": mode, "message_id": mid, "key": key}


def load_runtime() -> dict:
    blob = _load_json(runtime_path(), {})
    if not isinstance(blob, dict):
        blob = {}
    blob.setdefault("alerts", {})
    blob.setdefault("last_tick_utc", None)
    blob.setdefault("last_scan_utc", None)
    blob.setdefault("last_error", None)
    return blob


def save_runtime(rt: dict) -> None:
    try:
        _save_json(runtime_path(), rt)
    except Exception:
        pass


# ── тик: создание сценариев и фиксация событий ───────────────────────────────

_TICK_LOCK = threading.Lock()


def _session_window_active(session: str, now_dt: datetime, sc: dict) -> bool:
    exp = parse_iso(sc.get("expires_at_utc"))
    if exp is not None and now_dt.timestamp() >= exp.timestamp():
        return False
    h = now_dt.hour
    if session == "london":
        return h >= LONDON_START_H
    if session == "new_york":
        return h >= NY_START_H
    if session in ("evening", "evening_asia"):
        return True
    return True


def _last_closed_bar_ts(bars: list[dict], tf: str, now_dt: datetime) -> int | None:
    if not bars:
        return None
    return int(bars[-1]["time"])


def tick(now: Any = None, *, allow_network: bool = False,
         bars_provider: Callable[[str, str], list[dict]] | None = None,
         symbols: list[str] | None = None,
         rule_statuses: dict | None = None,
         signals: list[dict] | None = None,
         stats: dict | None = None,
         deliver: Callable[[str, str, dict], dict] | None = None,
         cache_base: Any = None, hyp_cache: Any = None,
         out_snapshot: dict | None = None) -> dict:
    """Один проход: обновить открытые сценарии, создать новые, зафиксировать события."""
    if not _TICK_LOCK.acquire(blocking=False):
        return {"skipped": "locked", "created": 0, "confirmed": 0, "terminal": 0, "alerts": 0}
    try:
        now_dt = utc_now(now)
        now_iso = iso_utc(now_dt)
        now_ts = now_dt.timestamp()
        if bars_provider is None:
            def bars_provider(sym: str, tf: str) -> list[dict]:
                return default_bars_provider(sym, tf, now_dt, allow_network=allow_network,
                                             cache_base=cache_base, hyp_cache=hyp_cache)
        bars_cache: dict[tuple[str, str], list[dict]] = {}

        def cached_provider(sym: str, tf: str) -> list[dict]:
            key = (sym, tf)
            if key not in bars_cache:
                try:
                    bars_cache[key] = bars_provider(sym, tf) or []
                except Exception:
                    bars_cache[key] = []
            return bars_cache[key]

        runtime = load_runtime()
        snap = build_snapshot(now_dt, bars_provider=cached_provider, symbols=symbols,
                              rule_statuses=rule_statuses, signals=signals,
                              stats=stats, allow_network=allow_network,
                              cache_base=cache_base, hyp_cache=hyp_cache)
        events = load_events()
        folded = fold_events(events)
        emitted: dict[str, set[str]] = {}
        for ev in events:
            sid = ev.get("scenario_id")
            if sid:
                emitted.setdefault(sid, set()).add(str(ev.get("event")))
        res = {"created": 0, "confirmed": 0, "terminal": 0, "alerts": 0,
               "filled": 0, "events": 0, "ran_at_utc": now_iso}

        def emit(ev: dict) -> None:
            _append_event(ev)
            res["events"] += 1

        # 1) обновление открытых сценариев
        for sid, sc in folded.items():
            status = sc.get("status")
            if status not in ("waiting", "confirmed", "filled"):
                continue
            sym = str(sc.get("symbol") or "")
            tf = str(sc.get("tf") or "15m")
            bars = cached_provider(sym, tf)
            sim = simulate_scenario(sc, bars, now_ts=now_ts)
            have = emitted.setdefault(sid, set())
            for ev in sim:
                name = ev["event"]
                if name in have:
                    continue
                base = {
                    "event": name, "ts_utc": now_iso, "scenario_id": sid,
                    "symbol": sym, "tf": tf, "kind": sc.get("kind"),
                    "bar_utc": ev.get("bar_utc"),
                }
                for k in ("price", "exit_price", "r", "reason"):
                    if k in ev:
                        base[k] = ev[k]
                if name == "confirmed":
                    analysis = None
                    if sc.get("kind") != "C":
                        try:
                            analysis = build_further_analysis(
                                sc, now_dt, rulebook=None, accuracy=None, signals=signals)
                        except Exception:
                            analysis = None
                        base["further_analysis"] = analysis
                    if sc.get("kind") == "C":
                        base["r"] = 0.0
                    if _alert_gate(sc):
                        text = format_confirmation_alert(sc, analysis)
                        key = f"{sid}:confirmed"
                        out = _deliver_alert(text, key, runtime) if deliver is None \
                            else deliver(text, key, runtime)
                        if isinstance(out, dict) and out.get("mode") != "duplicate":
                            res["alerts"] += 1
                        base["alert"] = {"key": key, "mode": (out or {}).get("mode"),
                                         "message_id": (out or {}).get("message_id")}
                    have.add(name)
                    emit(base)
                    res["confirmed"] += 1
                    if sc.get("kind") == "C":
                        res["terminal"] += 1
                elif name == "filled":
                    have.add(name)
                    emit(base)
                    res["filled"] += 1
                elif name in ("tp", "sl", "expired", "cancelled"):
                    if _alert_gate(sc):
                        text = format_outcome_alert({**sc, "status": name,
                                                     "outcome": {"reason": ev.get("reason") or name,
                                                                 "r": ev.get("r"),
                                                                 "exit_price": ev.get("exit_price")}})
                        key = f"{sid}:{name}"
                        out = _deliver_alert(text, key, runtime) if deliver is None \
                            else deliver(text, key, runtime)
                        if isinstance(out, dict) and out.get("mode") != "duplicate":
                            res["alerts"] += 1
                        base["alert"] = {"key": key, "mode": (out or {}).get("mode"),
                                         "message_id": (out or {}).get("message_id")}
                    have.add(name)
                    emit(base)
                    res["terminal"] += 1
            if not sim and status == "waiting":
                exp = parse_iso(sc.get("expires_at_utc"))
                if exp is not None and now_ts >= exp.timestamp() and "expired" not in have:
                    emit({"event": "expired", "ts_utc": now_iso, "scenario_id": sid,
                          "symbol": sym, "tf": tf, "kind": sc.get("kind"),
                          "bar_utc": iso_utc(exp), "reason": "horizon",
                          "r": 0.0})
                    have.add("expired")
                    res["terminal"] += 1

        # 2) создание новых сценариев по текущему снимку
        for inst in snap["instruments"]:
            sym = inst["symbol"]
            if inst.get("market_closed"):
                continue
            if not any((inst["tfs"].get(tf) or {}).get("bars") for tf in TF_LIST):
                continue
            for sc in inst["scenarios"]:
                if sc.get("expired_now"):
                    continue
                session = str(sc.get("session") or "")
                if not _session_window_active(session, now_dt, sc):
                    continue
                sid = sc["scenario_id"]
                if sid in folded:
                    continue
                tf = sc["tf"]
                bars = cached_provider(sym, tf)
                last_ts = _last_closed_bar_ts(bars, tf, now_dt)
                if last_ts is None:
                    continue
                exp = parse_iso(sc.get("expires_at_utc"))
                if exp is None:
                    continue
                atr = (inst["tfs"].get(tf) or {}).get("atr")
                rng_high = sc.get("range_high")
                rng_low = sc.get("range_low")
                buf = (float(atr) * BREAKOUT_BUFFER_ATR) if finite(atr) else 0.0
                created = {
                    "event": "created", "ts_utc": now_iso,
                    "scenario_id": sid,
                    "symbol": sym, "tf": tf, "session": session,
                    "session_label": sc.get("session_label"),
                    "kind": sc.get("kind"), "variant": sc.get("variant"),
                    "title": sc.get("title"), "direction": sc.get("direction"),
                    "condition": sc.get("condition"),
                    "trigger_level": sc.get("trigger_level"),
                    "limit_entry": sc.get("limit_entry"),
                    "sl": sc.get("sl"), "tp": sc.get("tp"), "rr": sc.get("rr"),
                    "horizon_utc": sc.get("horizon_utc"),
                    "expires_at_utc": sc.get("expires_at_utc"),
                    "probability": sc.get("probability"),
                    "mapped_rule": sc.get("mapped_rule"),
                    "rule_status": sc.get("rule_status"),
                    "regime": sc.get("regime"),
                    "range_high": rng_high, "range_low": rng_low,
                    "range_width": (float(rng_high) - float(rng_low)) if finite(rng_high) and finite(rng_low) else None,
                    "atr": atr, "buffer": buf,
                    "price_at_creation": inst.get("price"),
                    "created_last_bar_ts": last_ts,
                    "expires_at_ts": exp.timestamp(),
                    "source": "scan",
                }
                emit(created)
                folded[sid] = {**{k: v for k, v in created.items() if k not in ("event", "ts_utc")},
                               "scenario_id": sid, "created_at_utc": now_iso,
                               "status": "waiting", "events": [], "outcome": None,
                               "further_analysis": None, "alert": None,
                               "confirmed_at_utc": None, "filled_at_utc": None}
                res["created"] += 1

        runtime["last_tick_utc"] = now_iso
        runtime["last_error"] = None
        save_runtime(runtime)
        # обновить снимок с учётом журнала
        snap = build_snapshot(now_dt, bars_provider=cached_provider, symbols=symbols,
                              rule_statuses=rule_statuses, signals=signals,
                              stats=stats, allow_network=allow_network,
                              cache_base=cache_base, hyp_cache=hyp_cache)
        snap["cache"] = {"hit": False, "age_sec": 0.0, "ttl_sec": ttl_seconds()}
        snap["last_tick"] = {"created": res["created"], "confirmed": res["confirmed"],
                             "terminal": res["terminal"], "alerts": res["alerts"],
                             "filled": res["filled"], "ran_at_utc": now_iso}
        _save_json(state_path(), snap)
        if isinstance(out_snapshot, dict):
            out_snapshot["snap"] = snap
        res["summary"] = snap.get("summary")
        return res
    finally:
        _TICK_LOCK.release()


# ── снимок с TTL ─────────────────────────────────────────────────────────────

def _snapshot_age(blob: dict, now_dt: datetime) -> float | None:
    ts = parse_iso(blob.get("generated_at_utc"))
    if ts is None:
        return None
    return max(0.0, now_dt.timestamp() - ts.timestamp())


def get_snapshot(now: Any = None, *, force: bool = False,
                 allow_network: bool | None = None, save: bool = True,
                 bars_provider: Callable[[str, str], list[dict]] | None = None,
                 symbols: list[str] | None = None,
                 rule_statuses: dict | None = None,
                 signals: list[dict] | None = None,
                 stats: dict | None = None,
                 refresh_stats: bool = False) -> dict:
    now_dt = utc_now(now)
    if allow_network is None:
        allow_network = _env_on(ENV_NETWORK, "0")
    if not force:
        blob = _load_json(state_path(), None)
        if isinstance(blob, dict) and isinstance(blob.get("instruments"), list):
            age = _snapshot_age(blob, now_dt)
            ttl = ttl_seconds()
            if age is not None and age <= ttl:
                out = dict(blob)
                out["cache"] = {"hit": True, "age_sec": round(age, 1), "ttl_sec": ttl}
                return out
    snap = build_snapshot(now_dt, bars_provider=bars_provider, symbols=symbols,
                          rule_statuses=rule_statuses, signals=signals, stats=stats,
                          allow_network=allow_network,
                          refresh_stats=refresh_stats)
    snap["cache"] = {"hit": False, "age_sec": 0.0, "ttl_sec": ttl_seconds()}
    if save:
        try:
            _save_json(state_path(), snap)
        except Exception:
            pass
    return snap


def scan(now: Any = None, *, allow_network: bool | None = None,
         bars_provider: Callable[[str, str], list[dict]] | None = None,
         symbols: list[str] | None = None,
         rule_statuses: dict | None = None,
         signals: list[dict] | None = None,
         stats: dict | None = None,
         tick_after: bool = True,
         refresh_stats: bool = False) -> dict:
    """Принудительный пересчёт: обновить сценарии/журнал и вернуть свежий снимок."""
    now_dt = utc_now(now)
    if allow_network is None:
        allow_network = _env_on(ENV_NETWORK, "0")
    t0 = time.time()
    tick_res = None
    holder: dict = {}
    if tick_after:
        try:
            if refresh_stats and stats is None:
                provider = bars_provider or (lambda sym, tf: default_bars_provider(
                    sym, tf, now_dt, allow_network=allow_network))
                syms = [str(x).upper() for x in (symbols or [m["symbol"] for m in models_mod.all_symbols()])]
                stats = _load_stats(now_dt, bars_provider=provider, symbols=syms, force=True)
            tick_res = tick(now_dt, allow_network=allow_network,
                            bars_provider=bars_provider, symbols=symbols,
                            rule_statuses=rule_statuses, signals=signals,
                            stats=stats, out_snapshot=holder)
        except Exception as exc:
            tick_res = {"error": f"{type(exc).__name__}: {exc}"}
    snap = holder.get("snap")
    if not isinstance(snap, dict):
        snap = get_snapshot(now_dt, force=True, allow_network=allow_network,
                            bars_provider=bars_provider, symbols=symbols,
                            rule_statuses=rule_statuses, signals=signals, stats=stats)
    snap["cache"] = {"hit": False, "age_sec": 0.0, "ttl_sec": ttl_seconds()}
    snap["scan"] = {
        "ran_at_utc": iso_utc(now_dt),
        "duration_ms": int((time.time() - t0) * 1000),
        "tick": tick_res,
    }
    try:
        _save_json(state_path(), snap)
    except Exception:
        pass
    rt = load_runtime()
    rt["last_scan_utc"] = iso_utc(now_dt)
    save_runtime(rt)
    return snap


# ── история и калибровка ─────────────────────────────────────────────────────

def history(*, limit: int = 100, symbol: str | None = None,
            kind: str | None = None, status: str | None = None,
            session: str | None = None) -> dict:
    events = load_events()
    folded = fold_events(events)
    items = [_history_item(sc) for sc in folded.values()]
    conv_prices = money_mod.conversion_prices()
    for item in items:
        dm = money_mod.history_money(item, conv_prices)
        if dm is not None:
            item["dollar_lots"] = dm
    if symbol:
        items = [i for i in items if str(i.get("symbol") or "").upper() == symbol.upper()]
    if kind:
        items = [i for i in items if str(i.get("kind") or "").upper() == kind.upper()]
    if status:
        items = [i for i in items if str(i.get("status") or "").lower() == status.lower()]
    if session:
        items = [i for i in items if str(i.get("session") or "").lower() == session.lower()]
    items.sort(key=lambda i: str(i.get("created_at_utc") or ""), reverse=True)
    total = len(items)
    lim = max(1, min(500, int(limit)))
    return {
        "server_time_utc": iso_utc(utc_now()),
        "total": total,
        "events_total": len(events),
        "items": items[:lim],
    }


def calibration(now: Any = None, *, events: list[dict] | None = None) -> dict:
    now_dt = utc_now(now)
    evs = load_events() if events is None else events
    folded = fold_events(evs)
    scenarios = list(folded.values())
    closed = [s for s in scenarios if s.get("status") in TERMINAL or
              (s.get("kind") == "C" and s.get("status") == "confirmed")]
    by_kind: dict[str, dict] = {}
    by_session: dict[str, dict] = {}
    by_symbol: dict[str, dict] = {}
    by_tf: dict[str, dict] = {}

    def bucket(d: dict, key: str) -> dict:
        return d.setdefault(key, {"n": 0, "confirmed": 0, "tp": 0, "sl": 0,
                                  "expired": 0, "cancelled": 0, "filled": 0,
                                  "total_r": 0.0, "closed": 0})

    for s in scenarios:
        st = s.get("status")
        for d, key in ((by_kind, str(s.get("kind") or "?")),
                       (by_session, str(s.get("session") or "?")),
                       (by_symbol, str(s.get("symbol") or "?")),
                       (by_tf, str(s.get("tf") or "?"))):
            b = bucket(d, key)
            b["n"] += 1
            if s.get("confirmed_at_utc"):
                b["confirmed"] += 1
            if s.get("filled_at_utc"):
                b["filled"] += 1
            if st in ("tp", "sl", "expired", "cancelled"):
                b[st] = b.get(st, 0) + 1
            out = s.get("outcome") if isinstance(s.get("outcome"), dict) else None
            if out and st in ("tp", "sl", "expired", "cancelled"):
                r = out.get("r")
                if finite(r):
                    b["total_r"] += float(r)
                    b["closed"] += 1
            elif s.get("kind") == "C" and st == "confirmed":
                b["closed"] += 1
    for d in (by_kind, by_session, by_symbol, by_tf):
        for b in d.values():
            b["total_r"] = round(b["total_r"], 4)
            b["avg_r"] = round(b["total_r"] / b["closed"], 4) if b["closed"] else None
            b["tp_rate"] = round(b["tp"] / b["closed"], 4) if b["closed"] else None
            b["confirm_rate"] = round(b["confirmed"] / b["n"], 4) if b["n"] else None

    # Калибровка предсказанной вероятности: подтвердился ли сценарий.
    pairs = []
    for s in scenarios:
        prob = s.get("probability") if isinstance(s.get("probability"), dict) else {}
        p = prob.get("p")
        if p is None or int(prob.get("n") or 0) < MIN_SAMPLES:
            continue
        if s.get("status") == "waiting":
            continue
        actual = 1.0 if s.get("confirmed_at_utc") else 0.0
        pairs.append((float(p), actual, s))
    brier = None
    buckets = []
    if pairs:
        brier = round(sum((p - a) ** 2 for p, a, _ in pairs) / len(pairs), 4)
        edges = [(0.0, 0.35), (0.35, 0.5), (0.5, 0.65), (0.65, 1.01)]
        for lo, hi in edges:
            sub = [(p, a) for p, a, _ in pairs if lo <= p < hi]
            if not sub:
                continue
            buckets.append({
                "range": f"{round(lo * 100)}–{round(min(hi, 1.0) * 100)}%",
                "n": len(sub),
                "predicted": round(sum(p for p, _ in sub) / len(sub), 4),
                "actual": round(sum(a for _, a in sub) / len(sub), 4),
            })
    n_cal = len(pairs)
    label = None if n_cal >= MIN_SAMPLES else "мало данных"
    total_r = round(sum(float((s.get("outcome") or {}).get("r"))
                        for s in closed
                        if isinstance(s.get("outcome"), dict)
                        and finite((s.get("outcome") or {}).get("r"))), 4)
    closed_r = [float((s.get("outcome") or {}).get("r")) for s in closed
                if isinstance(s.get("outcome"), dict)
                and finite((s.get("outcome") or {}).get("r"))]
    return {
        "server_time_utc": iso_utc(now_dt),
        "generated_at_utc": iso_utc(now_dt),
        "method": ("Калибровка по журналу сценариев (append-only): предсказанная "
                   "вероятность подтверждения против факта; n<10 — мало данных."),
        "min_samples": MIN_SAMPLES,
        "n_scenarios": len(scenarios),
        "n_closed": len(closed),
        "n_confirmed": sum(1 for s in scenarios if s.get("confirmed_at_utc")),
        "n_filled": sum(1 for s in scenarios if s.get("filled_at_utc")),
        "tp": sum(1 for s in scenarios if s.get("status") == "tp"),
        "sl": sum(1 for s in scenarios if s.get("status") == "sl"),
        "expired": sum(1 for s in scenarios if s.get("status") == "expired"),
        "cancelled": sum(1 for s in scenarios if s.get("status") == "cancelled"),
        "total_r": total_r,
        "avg_r": round(total_r / len(closed_r), 4) if closed_r else None,
        "by_kind": by_kind,
        "by_session": by_session,
        "by_symbol": by_symbol,
        "by_tf": by_tf,
        "predicted_vs_actual": {
            "n": n_cal,
            "brier": brier,
            "label": label,
            "buckets": buckets,
            "note": "Brier = средний квадрат ошибки вероятности подтверждения (0 — идеально).",
        },
        "calibration": {
            "n": n_cal, "brier": brier, "label": label, "buckets": buckets,
        },
    }


# ── дайджест: метод утром и вечером ──────────────────────────────────────────

def _fmt_pct_prob(prob: dict | None) -> str:
    prob = prob or {}
    if prob.get("p") is None or int(prob.get("n") or 0) < MIN_SAMPLES:
        return f"мало данных (n={prob.get('n') or 0})"
    ci = ""
    if finite(prob.get("ci_low")) and finite(prob.get("ci_high")):
        ci = f", ДИ {round(float(prob['ci_low']) * 100)}–{round(float(prob['ci_high']) * 100)}%"
    return f"{round(float(prob['p']) * 100)}% (n={prob.get('n')}{ci})"


def _fmt_scenario_line(sc: dict) -> str:
    sym = str(sc.get("symbol") or "")
    prob = sc.get("probability") or {}
    if sc.get("kind") == "C":
        return (f"{sym} {sc.get('tf')} · {sc.get('title')}: без входа · "
                f"p {_fmt_pct_prob(prob)}")
    rule = f" · {sc.get('mapped_rule')}: {sc.get('rule_status') or '—'}" if sc.get("mapped_rule") else ""
    return (f"{sym} {sc.get('tf')} · {sc.get('title')}: лимит {sc.get('limit_text')} · "
            f"SL {sc.get('sl_text')} · TP {sc.get('tp_text')} · R:R {sc.get('rr')} · "
            f"p {_fmt_pct_prob(prob)}{rule}")


def _accum_line(inst: dict) -> str | None:
    acc = inst.get("accumulation")
    if not acc:
        return None
    sym = inst["symbol"]
    if acc.get("detected"):
        if int(acc.get("bars_after") or 0) > 0:
            inside = f"внутри {acc.get('bars_inside_after')}/{acc.get('bars_after')} баров"
        else:
            inside = "баров после окна нет (рынок закрыт)"
        return (f"{sym} · {acc.get('range_low_text')}–{acc.get('range_high_text')} · "
                f"{acc.get('width_atr')} ATR ({acc.get('width_pct')}%) · "
                f"ATR-перцентиль {acc.get('atr_pctile')} · {inside}")
    return None


def digest_context(kind: str, now: Any = None, *, snapshot: dict | None = None,
                   events: list[dict] | None = None,
                   since: Any = None, compute: bool = True) -> dict | None:
    if not digest_enabled():
        return None
    now_dt = utc_now(now)
    snap = snapshot
    if snap is None:
        blob = _load_json(state_path(), None)
        if isinstance(blob, dict) and isinstance(blob.get("instruments"), list):
            snap = blob
        elif compute:
            try:
                snap = build_snapshot(now_dt, allow_network=False)
            except Exception:
                snap = None
    if not isinstance(snap, dict):
        return None
    instruments = snap.get("instruments") or []
    if not any(i.get("price") is not None for i in instruments):
        return None
    evs = load_events() if events is None else events
    folded = fold_events(evs)
    since_dt = parse_iso(since) if since is not None else None
    since_ts = since_dt.timestamp() if since_dt else (now_dt.timestamp() - 24 * 3600)
    recent: list[dict] = []
    for sid, sc in folded.items():
        for ev in sc.get("events") or []:
            if ev.get("event") == "created":
                continue
            ts = parse_iso(ev.get("ts_utc"))
            if ts is None or ts.timestamp() < since_ts:
                continue
            recent.append({"event": ev.get("event"), "ts_utc": ev.get("ts_utc"),
                           "scenario": _history_item(sc)})
    recent.sort(key=lambda r: str(r.get("ts_utc") or ""), reverse=True)
    confirmed_recent = [r for r in recent if r["event"] == "confirmed"]
    terminal_recent = [r for r in recent if r["event"] in TERMINAL]
    return {
        "generated_at_utc": snap.get("generated_at_utc"),
        "kind": kind,
        "since_utc": iso_utc(since_dt) if since_dt else iso_utc(since_ts),
        "instruments": instruments,
        "accumulation": [line for line in (_accum_line(i) for i in instruments) if line],
        "accumulation_count": sum(1 for i in instruments if (i.get("accumulation") or {}).get("detected")),
        "scenarios": [s for i in instruments for s in (i.get("scenarios") or [])
                      if not s.get("expired_now") and s.get("state") != "expired"],
        "recent": recent,
        "confirmed_recent": confirmed_recent,
        "terminal_recent": terminal_recent,
        "signals": snap.get("signals") or [],
        "summary": snap.get("summary") or {},
        "calibration": calibration(now_dt, events=evs),
    }


def digest_lines(ctx: dict | None, kind: str, now: Any = None,
                 since: Any = None) -> list[str]:
    if not ctx:
        return []
    now_dt = utc_now(now)
    lines: list[str] = []
    instrs = ctx.get("instruments") or []
    by_sym = {i["symbol"]: i for i in instrs}
    scenarios = ctx.get("scenarios") or []

    if kind == "morning":
        lines.append("")
        lines.append("<b>Что накопилось за ночь</b>")
        acc_lines = ctx.get("accumulation") or []
        if acc_lines:
            for line in acc_lines[:6]:
                lines.append(_esc(line))
            if len(acc_lines) > 6:
                lines.append(f"… ещё {len(acc_lines) - 6}")
        else:
            lines.append("накопление не выделено (нет данных или волатильность выше порога)")
        lines.append("")
        lines.append("<b>Сценарии на открытие/день</b>")
        morning = [s for s in scenarios if s.get("session") in ("london", "evening")
                   and s.get("kind") in ("A", "B", "C")]
        morning.sort(key=lambda s: (0 if s.get("session") == "london" else 1,
                                    s.get("rank_score", 9999)))
        if morning:
            for sc in morning[:8]:
                lines.append(_esc(_fmt_scenario_line(sc)))
            if len(morning) > 8:
                lines.append(f"… ещё {len(morning) - 8} сценариев")
        else:
            lines.append("активных сценариев нет — ждать уровни и пересчитать")
    else:
        lines.append("")
        lines.append("<b>Сценарии: итог дня</b>")
        term = ctx.get("terminal_recent") or []
        conf = ctx.get("confirmed_recent") or []
        if term:
            for r in term[:6]:
                sc = r["scenario"]
                out = sc.get("outcome") or {}
                rtxt = f"{float(out.get('r')):+.2f}R" if finite(out.get("r")) else "—"
                lines.append(_esc(
                    f"{sc.get('kind')} {sc.get('symbol')} {sc.get('tf')} · "
                    f"{STATUS_RU.get(str(sc.get('status')), sc.get('status'))} "
                    f"({out.get('reason') or '—'}) · R {rtxt}"))
        else:
            lines.append("подтверждений и исходов с прошлого дайджеста не было")
        if conf:
            seen: list[str] = []
            for r in conf:
                sc = r["scenario"]
                label = f"{sc.get('kind')} {sc.get('symbol')} {sc.get('tf')}"
                if label not in seen:
                    seen.append(label)
            lines.append(_esc(f"Подтвердились: {', '.join(seen[:6])}"))
        lines.append("")
        lines.append("<b>Сценарии на вечер/ночь</b>")
        evening = [s for s in scenarios if s.get("session") == "evening"]
        evening.sort(key=lambda s: s.get("rank_score", 9999))
        if evening:
            for sc in evening[:8]:
                lines.append(_esc(_fmt_scenario_line(sc)))
            if len(evening) > 8:
                lines.append(f"… ещё {len(evening) - 8} сценариев")
        else:
            lines.append("активных сценариев нет — ждать уровни и пересчитать")

    conf = ctx.get("confirmed_recent") or []
    lines.append("")
    lines.append("<b>Зафиксировано с прошлого дайджеста</b>")
    if conf:
        for r in conf[:6]:
            sc = r["scenario"]
            ts = parse_iso(r.get("ts_utc"))
            when = ts.strftime("%d.%m %H:%M") + " UTC" if ts else "—"
            rtxt = f" · R {float(sc.get('r')):+.2f}" if finite(sc.get("r")) else ""
            lines.append(_esc(
                f"{when} · {sc.get('kind')} {sc.get('symbol')} {sc.get('tf')} · "
                f"подтверждён{rtxt}"))
        if len(conf) > 6:
            lines.append(f"… ещё {len(conf) - 6}")
    else:
        lines.append("новых подтверждений нет")

    lines.append("")
    lines.append("<b>Дальнейший анализ по подтверждённым</b>")
    shown = 0
    for r in conf:
        sc = r["scenario"]
        fa = sc.get("further_analysis")
        if not fa:
            continue
        rule = fa.get("rule") or {}
        sl = fa.get("slices") or {}
        fwd = fa.get("forward") or {}
        cost = fa.get("cost") or {}
        plan = fa.get("plan") or {}
        parts = [f"{sc.get('kind')} {sc.get('symbol')} {sc.get('tf')}",
                 f"правило {rule.get('id')}: {rule.get('status')}"]
        if sl.get("n"):
            parts.append(f"срез n={sl.get('n')} hit={round(float(sl.get('hit_rate') or 0) * 100)}% avg R={sl.get('avg_r')}")
        else:
            parts.append("срез: мало данных")
        parts.append(f"форвард n={fwd.get('n_closed', 0)}")
        if finite(cost.get("cost_r")):
            parts.append(f"cost_r {cost.get('cost_r')}R")
        if finite(plan.get("limit")):
            parts.append(f"план: лимит {plan.get('limit_text')} · SL {plan.get('sl_text')} · TP {plan.get('tp_text')}")
        lines.append(_esc(" · ".join(parts)))
        shown += 1
        if shown >= 4:
            break
    if shown == 0:
        lines.append("подтверждённых сценариев с анализом пока нет")

    cal = ctx.get("calibration") or {}
    pva = cal.get("predicted_vs_actual") or {}
    lines.append("")
    lines.append("<b>Калибровка сценариев</b>")
    cal_parts = [
        f"сценариев {cal.get('n_scenarios', 0)}",
        f"подтверждено {cal.get('n_confirmed', 0)}",
        f"TP {cal.get('tp', 0)} · SL {cal.get('sl', 0)} · истёк {cal.get('expired', 0)}",
        f"итог {cal.get('total_r', 0):+.2f}R",
    ]
    if pva.get("brier") is not None and not pva.get("label"):
        cal_parts.append(f"Brier {pva.get('brier')} (n={pva.get('n')})")
    else:
        cal_parts.append(f"Brier: мало данных (n={pva.get('n', 0)})")
    lines.append(_esc(" · ".join(cal_parts)))
    return lines


def _esc(value: Any) -> str:
    try:
        from liquidity_desk.trading import telegram_alert
        return telegram_alert._esc(value)
    except Exception:
        return str(value)


# ── API ──────────────────────────────────────────────────────────────────────

def _err(code: str, message: str, status_code: int) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}},
                        status_code=status_code)


def _parse_int(raw: Any, default: int, lo: int, hi: int) -> int | None:
    if raw is None or str(raw).strip() == "":
        return default
    try:
        v = int(str(raw).strip())
    except ValueError:
        return None
    if v < lo or v > hi:
        return None
    return v


@router.get("")
def api_scenarios(symbol: str | None = None, refresh: str | None = None):
    force = str(refresh or "").strip().lower() in ("1", "true", "yes")
    snap = get_snapshot(force=force)
    if symbol:
        sym = symbol.strip().upper()
        if not models_mod.is_known_symbol(sym):
            return _err("bad_request", f"неизвестный символ: {symbol}", 400)
        insts = [i for i in snap.get("instruments") or [] if i.get("symbol") == sym]
        out = dict(snap)
        out["instruments"] = insts
        return out
    return snap


@router.post("/scan")
async def api_scenarios_scan(request: Request):
    body: dict = {}
    try:
        raw = await request.body()
        if raw:
            parsed = json.loads(raw.decode("utf-8"))
            if isinstance(parsed, dict):
                body = parsed
    except Exception:
        return _err("bad_request", "тело запроса должно быть JSON-объектом", 400)
    allow_net = body.get("network")
    if allow_net is not None and not isinstance(allow_net, bool):
        return _err("bad_request", "network должен быть true|false", 400)
    refresh_stats = body.get("stats")
    if refresh_stats is not None and not isinstance(refresh_stats, bool):
        return _err("bad_request", "stats должен быть true|false", 400)
    snap = scan(allow_network=allow_net, refresh_stats=bool(refresh_stats))
    return snap


@router.get("/history")
def api_scenarios_history(limit: str = "100", symbol: str | None = None,
                          kind: str | None = None, status: str | None = None,
                          session: str | None = None):
    lim = _parse_int(limit, 100, 1, 500)
    if lim is None:
        return _err("bad_request", "limit должен быть от 1 до 500", 400)
    if symbol and not models_mod.is_known_symbol(symbol.strip().upper()):
        return _err("bad_request", f"неизвестный символ: {symbol}", 400)
    if kind and kind.strip().upper() not in ("A", "B", "C"):
        return _err("bad_request", "kind должен быть A|B|C", 400)
    return history(limit=lim, symbol=symbol, kind=kind, status=status,
                   session=session)


@router.get("/calibration")
def api_scenarios_calibration():
    return calibration()


# ── CLI ──────────────────────────────────────────────────────────────────────

def _cli_show(snap: dict) -> str:
    lines = [f"Снимок сценариев · {snap.get('generated_at_utc')} · "
             f"сессия: {(snap.get('session_now') or {}).get('label')}"]
    for inst in snap.get("instruments") or []:
        lines.append("")
        lines.append(f"{inst['symbol']} · {inst.get('price_text')} · "
                     f"{inst.get('regime_label')} · {inst.get('session_short')}"
                     + (" · рынок закрыт" if inst.get("market_closed") else ""))
        if inst.get("accumulation"):
            a = inst["accumulation"]
            lines.append(f"  накопление 20:00–07:00: {a.get('range_low_text')}–{a.get('range_high_text')} · "
                         f"{a.get('width_atr')} ATR ({a.get('width_pct')}%) · "
                         f"ATR-pct {a.get('atr_pctile')} · внутри {a.get('bars_inside_after')}/{a.get('bars_after')}")
        for sc in (inst.get("scenarios") or [])[:8]:
            prob = sc.get("probability") or {}
            p = "—" if prob.get("p") is None else f"{round(float(prob['p']) * 100)}%"
            lines.append(f"  [{sc.get('tf')}/{sc.get('session')}] {sc.get('title')} · "
                         f"лимит {sc.get('limit_text')} · SL {sc.get('sl_text')} · TP {sc.get('tp_text')} · "
                         f"R:R {sc.get('rr')} · p {p} (n={prob.get('n')}) · {sc.get('state')}")
        now = inst.get("now") or {}
        lines.append(f"  {now.get('text')}")
        if inst.get("wait"):
            lines.append(f"  {inst['wait'].get('text')}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Desk scenarios engine")
    parser.add_argument("--scan", action="store_true", help="пересчитать сценарии и журнал")
    parser.add_argument("--update", action="store_true", help="тик: подтверждения/исходы")
    parser.add_argument("--show", action="store_true", help="показать текущий снимок")
    parser.add_argument("--calibration", action="store_true", help="калибровка по журналу")
    parser.add_argument("--history", action="store_true", help="история сценариев")
    parser.add_argument("--json", action="store_true", help="вывод в JSON")
    parser.add_argument("--network", action="store_true", help="разрешить сеть при загрузке баров")
    args = parser.parse_args(argv)
    now_dt = utc_now()
    if args.scan:
        snap = scan(now_dt, allow_network=args.network)
        if args.json:
            print(json.dumps({"summary": snap.get("summary"),
                              "scan": snap.get("scan"),
                              "generated_at_utc": snap.get("generated_at_utc")},
                             ensure_ascii=False, indent=2))
        else:
            print(_cli_show(snap))
        return 0
    if args.update:
        res = tick(now_dt, allow_network=args.network)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    if args.show:
        snap = get_snapshot(now_dt, force=False, allow_network=args.network)
        if args.json:
            print(json.dumps(snap, ensure_ascii=False, indent=2))
        else:
            print(_cli_show(snap))
        return 0
    if args.calibration:
        print(json.dumps(calibration(now_dt), ensure_ascii=False, indent=2))
        return 0
    if args.history:
        print(json.dumps(history(limit=50), ensure_ascii=False, indent=2))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
