"""Эмпирическая плотность касаний цены по сохранённой истории H1 OHLCV.

Не стакан, не реальный объём, не прогноз: единственный источник — уже
существующие файлы ``var/cache/lock/{SYMBOL}_1h_2y.json`` (закрытые H1-бары,
полученные ранее из Yahoo Finance). Никаких новых провайдеров, сетевых
запросов или синтетических тиков/объёмов.

Метрики на каждом баре (H1):
- ``touches`` — число баров, чей диапазон [low, high] задел ценовой интервал;
- ``reject_up`` / ``reject_down`` — число баров, где верхний/нижний фитиль
  составил >= 50% диапазона бара и его экстремум попал в интервал.
Максимальное значение по интервалам принимается за 1.0 (heat).
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HISTORY_DIR = ROOT / "var" / "cache" / "lock"
SYMBOL_RE = re.compile(r"^[A-Z0-9_]{1,24}$")
WINDOWS = {"1mo": 730, "3mo": 2190, "6mo": 4380, "1y": 8760, "2y": None}
DEFAULT_RANGE_PCT = 8.0
DEFAULT_STEP_PCT = 0.25
DISCLAIMER = (
    "Эмпирическая плотность касаний по сохранённым закрытым H1-барам. "
    "Не стакан, не реальный объём, не прогноз и не сигнал."
)

_CACHE: dict[str, tuple[tuple[int, int], list[dict]]] = {}


def history_path(symbol: str) -> Path:
    if not SYMBOL_RE.match(symbol):
        raise ValueError("bad symbol")
    return HISTORY_DIR / f"{symbol}_1h_2y.json"


def _load_rows(symbol: str) -> list[dict]:
    path = history_path(symbol)
    if not path.is_file():
        return []
    st = path.stat()
    hit = _CACHE.get(symbol)
    if hit and hit[0] == (st.st_mtime_ns, st.st_size):
        return hit[1]
    import json

    data = json.loads(path.read_text(encoding="utf-8"))
    rows = [r for r in (data.get("rows") or []) if isinstance(r, dict)
            and all(isinstance(r.get(k), (int, float)) for k in ("time", "open", "high", "low", "close"))]
    rows.sort(key=lambda r: r["time"])
    _CACHE[symbol] = ((st.st_mtime_ns, st.st_size), rows)
    return rows


def available_symbols() -> list[dict]:
    """Символы с сохранённой историей H1 (без чтения всех файлов целиком)."""
    out = []
    for path in sorted(HISTORY_DIR.glob("*_1h_2y.json")):
        sym = path.name[: -len("_1h_2y.json")]
        if not SYMBOL_RE.match(sym):
            continue
        rows = _load_rows(sym)
        if rows:
            out.append({
                "symbol": sym,
                "bars": len(rows),
                "from": rows[0]["time"],
                "to": rows[-1]["time"],
                "price": rows[-1]["close"],
            })
    return out


def _pct(value: float, price: float) -> float:
    return (value / price - 1.0) * 100.0


MAGNET_DISCLAIMER = (
    "Эмпирическая частота касаний уровней предыдущего H1/дня по сохранённой "
    "истории H1. Это не вероятность прибыли, не направление и не сигнал: "
    "касание уровня не означает выгодный вход."
)


def compute_magnet_stats(
    symbol: str,
    window: str = "2y",
    current_candles: list | None = None,
    as_of: float | None = None,
) -> dict:
    """Base rates of price touching the previous H1/day levels.

    For every historical H1 bar i, checks whether bar i+1 (or any of i+1..i+3)
    touches bar i's close/high/low, and whether the next UTC day touches the
    previous day's high/low. Rates are descriptive base rates, not a winrate
    or a directional forecast.
    """
    if window not in WINDOWS:
        raise ValueError("bad window")
    rows = _load_rows(symbol)
    if not rows:
        return {"status": "no_data", "symbol": symbol, "disclaimer": MAGNET_DISCLAIMER}
    limit = WINDOWS[window]
    if limit is not None:
        rows = rows[-limit:]
    if len(rows) < 5:
        return {"status": "insufficient_data", "symbol": symbol,
                "bars": len(rows), "disclaimer": MAGNET_DISCLAIMER}

    close_touch: list[int] = []
    hl_touch1: list[int] = []
    hl_touch3: list[int] = []
    for i in range(1, len(rows) - 1):
        prev, nxt = rows[i], rows[i + 1]
        close_touch.append(1 if nxt["low"] <= prev["close"] <= nxt["high"] else 0)
        hl_touch1.append(
            1 if (nxt["high"] >= prev["high"] or nxt["low"] <= prev["low"]) else 0)
        if i + 3 < len(rows):
            w = rows[i + 1:i + 4]
            hl_touch3.append(
                1 if (max(x["high"] for x in w) >= prev["high"]
                      or min(x["low"] for x in w) <= prev["low"]) else 0)

    days: dict[int, list[dict]] = {}
    for r in rows:
        days.setdefault(int(r["time"] // 86400), []).append(r)
    keys = sorted(days)
    day_touch: list[int] = []
    for k in range(1, len(keys)):
        prev, cur = days[keys[k - 1]], days[keys[k]]
        ph = max(x["high"] for x in prev)
        pl = min(x["low"] for x in prev)
        day_touch.append(
            1 if any(x["high"] >= ph or x["low"] <= pl for x in cur) else 0)

    def pct(values: list[int]) -> float | None:
        return round(sum(values) / len(values) * 100.0, 1) if values else None

    levels_source = rows
    closed = []
    for bar in current_candles or []:
        if not isinstance(bar, dict):
            continue
        try:
            t = float(bar["time"])
            o, h, l, c = (float(bar[k]) for k in ("open", "high", "low", "close"))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if t > 0 and all(v > 0 and v == v for v in (o, h, l, c)) and h >= l:
            closed.append({"time": t, "open": o, "high": h, "low": l, "close": c})
    if closed:
        closed.sort(key=lambda r: r["time"])
        if as_of is not None:
            cutoff = float(as_of)
            closed = [r for r in closed if r["time"] + 3600 <= cutoff]
        if closed:
            levels_source = closed
    last = levels_source[-1]
    last_day = int(last["time"] // 86400)
    cur_days: dict[int, list[dict]] = {}
    for r in levels_source:
        cur_days.setdefault(int(r["time"] // 86400), []).append(r)
    prev_day_keys = [k for k in sorted(cur_days) if k < last_day]
    prev_day_high = prev_day_low = None
    if prev_day_keys:
        pr = cur_days[prev_day_keys[-1]]
        prev_day_high = max(x["high"] for x in pr)
        prev_day_low = min(x["low"] for x in pr)

    return {
        "status": "ok",
        "symbol": symbol,
        "window": window,
        "bars": len(rows),
        "rates": {
            "prev_h1_close_touch_1_pct": pct(close_touch),
            "prev_h1_hl_touch_1_pct": pct(hl_touch1),
            "prev_h1_hl_touch_3_pct": pct(hl_touch3),
            "prev_day_hl_touch_next_day_pct": pct(day_touch),
        },
        "samples": {
            "h1_bars": len(close_touch),
            "days": len(day_touch),
        },
        "levels": {
            "prev_h1_close": round(last["close"], 6),
            "prev_h1_high": round(last["high"], 6),
            "prev_h1_low": round(last["low"], 6),
            "prev_day_high": round(prev_day_high, 6) if prev_day_high is not None else None,
            "prev_day_low": round(prev_day_low, 6) if prev_day_low is not None else None,
        },
        "basis": "H1 OHLC: next bar / next 3 bars touch previous H1 close/high/low; next day touches previous day high/low",
        "disclaimer": MAGNET_DISCLAIMER,
    }


def compute_heat(
    symbol: str,
    window: str = "2y",
    range_pct: float = DEFAULT_RANGE_PCT,
    step_pct: float = DEFAULT_STEP_PCT,
    price: float | None = None,
    as_of: float | None = None,
) -> dict:
    """Плотность касаний и фитильных отказов по интервалам вокруг цены."""
    if window not in WINDOWS:
        raise ValueError("bad window")
    if not (1.0 <= range_pct <= 30.0) or not (0.05 <= step_pct <= 2.0):
        raise ValueError("bad grid")
    rows = _load_rows(symbol)
    if not rows:
        return {"status": "no_data", "symbol": symbol, "note": DISCLAIMER}
    limit = WINDOWS[window]
    if limit is not None:
        rows = rows[-limit:]
    center = price if isinstance(price, (int, float)) and price > 0 else rows[-1]["close"]
    n_bins = int(round(2.0 * range_pct / step_pct)) + 1
    touches = [0] * n_bins
    reject_up = [0] * n_bins
    reject_down = [0] * n_bins

    def idx(pct: float) -> int:
        return max(0, min(n_bins - 1, int((pct + range_pct) / step_pct)))

    for r in rows:
        hi, lo, op, cl = r["high"], r["low"], r["open"], r["close"]
        if hi < lo:
            continue
        i_lo = idx(_pct(lo, center))
        i_hi = idx(_pct(hi, center))
        for i in range(i_lo, i_hi + 1):
            touches[i] += 1
        span = hi - lo
        if span <= 0:
            continue
        if hi - max(op, cl) >= 0.5 * span:
            reject_up[idx(_pct(hi, center))] += 1
        if min(op, cl) - lo >= 0.5 * span:
            reject_down[idx(_pct(lo, center))] += 1

    peak = max(touches) or 1
    bins = []
    for i in range(n_bins):
        p = -range_pct + i * step_pct
        t = touches[i]
        u, d = reject_up[i], reject_down[i]
        bins.append({
            "pct": round(p, 3),
            "price": round(center * (1.0 + p / 100.0), 6),
            "touches": t,
            "reject_up": u,
            "reject_down": d,
            "rejections": u + d,
            "heat": round(t / peak, 4),
        })

    # Соседние интервалы с плотностью >= 60% пика объединяются в зону.
    hot_zones = []
    run: list[dict] = []
    for b in bins + [{"heat": 0, "touches": 0, "rejections": 0, "pct": 0, "price": 0}]:
        if b["heat"] >= 0.6 and b["touches"] >= 3:
            run.append(b)
        elif run:
            peak_bin = max(run, key=lambda x: x["touches"])
            hot_zones.append({
                "pct_low": run[0]["pct"],
                "pct_high": run[-1]["pct"],
                "price_low": run[0]["price"],
                "price_high": run[-1]["price"],
                "touches": peak_bin["touches"],
                "touches_total": sum(x["touches"] for x in run),
                "rejections": sum(x["rejections"] for x in run),
                "heat": peak_bin["heat"],
            })
            run = []
    hot_zones.sort(key=lambda z: (-z["heat"], -z["touches"], z["pct_low"]))
    import datetime

    def iso(ts: int) -> str:
        return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).isoformat(timespec="minutes")

    hist_last = rows[-1]["close"]
    return {
        "status": "ok",
        "symbol": symbol,
        "source": f"var/cache/lock/{symbol}_1h_2y.json",
        "basis": "H1 OHLCV · касания диапазоном и фитильные отказы >= 50% бара",
        "disclaimer": DISCLAIMER,
        "window": window,
        "bars": len(rows),
        "from": iso(rows[0]["time"]),
        "to": iso(rows[-1]["time"]),
        "price": center,
        "hist_last": hist_last,
        "hist_stale_hours": (round((as_of - rows[-1]["time"]) / 3600.0, 1)
                             if isinstance(as_of, (int, float)) and as_of > rows[-1]["time"] else 0.0),
        "range_pct": range_pct,
        "step_pct": step_pct,
        "peak_touches": peak,
        "max_rejections": max(r["rejections"] for r in bins),
        "bins": bins,
        "hot_zones": hot_zones[:12],
    }
