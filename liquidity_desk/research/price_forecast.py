"""price_forecast.py — карта цены: вероятностные коридоры, вероятности касания
уровней, исторические аналоги (nearest neighbor) и walk-forward калибровка.

Только исследование: модуль ничего не торгует, не меняет журнал и не даёт
гарантий направления. Он отвечает на три измеримых вопроса.

1. **Коридор.** Где может оказаться цена через H баров: квантили будущей
   доходности (5/20/25/50/75/80/95%) и экстремумов пути (максимум/минимум за H
   баров), отдельно по историческим аналогам и по безусловной базе (все прошлые
   неперекрывающиеся окна).
2. **Касания уровней.** Для уровней вокруг текущей цены — ATR-полосы ±0.5/1/
   1.5/2/3, экстремумы 20/50 баров, подтверждённые свинг-пивоты (left=2,
   right=2), экстремумы прошлых завершённых UTC-дней, диапазон завершённой
   азиатской сессии (00:00–07:00 UTC, интрадей), ближайшие круглые уровни
   (шаг 10^(floor(log10(price))-2)) — вероятность касания за H баров и
   вероятность закрытия за уровнем, с 95% интервалом Уилсона, сравнением с
   наивной базой и условной вероятностью «закрытие за уровнем при касании».
   Только цена, без объёмов. Уровни и вероятности point-in-time: только
   закрытые бары на момент `asof`.
3. **Аналоги.** Вектор признаков бара i только из баров <= i: форма последних
   20 баров в ATR (close[i-m]-close[i])/atr[i] для m=1,2,3,5,8,10,13,16,20;
   отношение волатильности 5/20; положение в 20-барном диапазоне; ширина
   диапазона в ATR; для интрадей-ТФ — sin/cos часа UTC. k=20 ближайших
   исторических баров j, у которых будущее окно H баров уже полностью закрыто
   к моменту `asof` (j + H <= i, без перекрытия с прогнозным горизонтом).
   Расстояние — RMS по признакам, нормированным на хвостовое окно 500 баров
   до `asof` включительно. Что было дальше: доля вверх/вниз с ДИ, медиана и
   квартили хода в ATR/% за H баров, время (в барах) до касания ±1 ATR,
   медианный бар максимума/минимума и время до разворота (первый close,
   откатившийся на >= 0.5 ATR от экстремума, установленного до этого бара).
   Параметры (k=20, лаги формы, 0.5 ATR разворота) зафиксированы до прогона.
4. **Калибровка walk-forward.** На каждом шаге оценки (шаг = H баров, чтобы
   реализации не перекрывались) прогноз вероятности события строится только
   по прошлому: аналоги против наивной базы (частота события в прошлых
   неперекрывающихся окнах). События объявлены заранее: касание ±1 ATR,
   закрытие за ±1 ATR и направление (close выше/ниже) за H баров. Метрики:
   Brier, BSS = 1 − Brier_аналог /
   Brier_база, bootstrap 95% ДИ для BSS, p-value (доля ресэмплов с BSS<=0),
   reliability-таблица и ECE, log-loss, покрытие коридоров p05–p95 (номинал
   90%) и p25–p75 (номинал 50%). OOS — последние 30% точек оценки по времени;
   множественные сравнения — Benjamini–Hochberg по ячейкам symbol×event.

Честные ограничения, которые модуль пишет в `caveats`:
  * аналогов k=20 — маленькая выборка, ДИ широкий; «мало данных» при n<10;
  * «касание» — по high/low внутри окна, без порядка касаний внутри бара;
  * база — эмпирическая частота прошлого, а не теоретическая модель;
  * календарь: H баров на FX/DAX — торговые бары, а не календарные часы;
    праздничные/выходные бары провайдера из кэша не фильтруются;
  * калибровка проверяет вероятности, а не прибыльность и не край.

CLI:
    python -m liquidity_desk.research.price_forecast --symbol EURUSD --tf 15m --horizon 16
    python -m liquidity_desk.research.price_forecast --all --tf 1d --out map.json
    python -m liquidity_desk.research.price_forecast --calibrate --tf 1d --out calib.json
    python -m liquidity_desk.research.price_forecast --calibrate --all-tf --out calib_all.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import time
from pathlib import Path
from typing import Any

import numpy as np

from liquidity_desk.desk import hypothesis_data as hd

SCHEMA_VERSION = "price_forecast_v1"
CALIB_SCHEMA = "price_forecast_calibration_v1"
CALIB_ALL_SCHEMA = "price_forecast_calibration_all_v1"

SYMBOLS = (
    "EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD",
    "EURJPY", "GBPJPY", "XAUUSD", "DAX", "BTCUSD",
)
TIMEFRAMES = ("15m", "1h", "4h", "1d")
TF_SECONDS = {"15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
DEFAULT_HORIZON = {"15m": 16, "1h": 24, "4h": 12, "1d": 5}

ATR_PERIOD = 14
SHAPE_LAGS = (1, 2, 3, 5, 8, 10, 13, 16, 20)
BASE_FEATURES = tuple([f"shape_{m}" for m in SHAPE_LAGS] + ["vol_ratio", "pos20", "range20"])
INTRADAY_FEATURES = ("hour_sin", "hour_cos")
K_ANALOGS = 20
MIN_HISTORY = 60          # баров до первого валидного бара с признаками (20) + запас
SCALE_WINDOW = 500        # хвостовое окно нормировки признаков
MIN_ANALOG_N = 10         # меньше — «мало данных» для вероятности по аналогам
MIN_BASE_N = 30           # меньше — «мало данных» для наивной базы
MIN_OOS_N = 30            # меньше — «мало данных» для OOS-калибровки
Z95 = 1.959963984540054
QUANTILES = (0.05, 0.20, 0.25, 0.50, 0.75, 0.80, 0.95)
QUANTILE_KEYS = ("p05", "p20", "p25", "p50", "p75", "p80", "p95")
REVERSAL_ATR = 0.5
ROUND_LEVELS_SIDE = 3
ASIA_HOURS = (0, 7)

EVENTS = ("touch_up_1atr", "touch_dn_1atr", "close_up_1atr", "close_dn_1atr",
          "dir_up", "dir_down")
EVENT_LABELS = {
    "touch_up_1atr": "касание +1 ATR",
    "touch_dn_1atr": "касание −1 ATR",
    "close_up_1atr": "закрытие выше +1 ATR",
    "close_dn_1atr": "закрытие ниже −1 ATR",
    "dir_up": "рост за H баров (close выше)",
    "dir_down": "падение за H баров (close ниже)",
}
DEFAULT_BOOTSTRAP = 500
DEFAULT_SEED = 20270101
OOS_FRACTION = 0.7
RELIABILITY_BINS = (0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)
FDR_Q = 0.05


# ── базовые математические хелперы ─────────────────────────────────────────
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


def _finite(x: Any) -> float | None:
    try:
        val = float(x)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def wilson_interval(successes: int, n: int, z: float = Z95) -> list[float] | None:
    """95% интервал Уилсона для доли; None при n<=0."""
    if n <= 0:
        return None
    p = successes / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(max(0.0, p * (1.0 - p) / n + z * z / (4.0 * n * n))) / denom
    return [max(0.0, centre - half), min(1.0, centre + half)]


def _safe_quantile(values: np.ndarray, qs: tuple[float, ...]) -> list[float] | None:
    vals = np.asarray(values, dtype=np.float64)
    vals = vals[np.isfinite(vals)]
    if vals.size == 0:
        return None
    return [float(x) for x in np.quantile(vals, qs)]


def _dist_stats(values: list[int] | list[float]) -> dict | None:
    if not values:
        return None
    arr = np.asarray(values, dtype=np.float64)
    q25, med, q75 = np.quantile(arr, [0.25, 0.5, 0.75])
    return {"n": int(arr.size), "median": float(med),
            "q25": float(q25), "q75": float(q75)}


def bh_fdr(pvals: list[float | None], q: float = FDR_Q) -> list[float | None]:
    """Benjamini–Hochberg q-values; None остаётся None и не участвует в счёте."""
    indexed = [(i, float(p)) for i, p in enumerate(pvals) if p is not None and math.isfinite(p)]
    out: list[float | None] = [None] * len(pvals)
    if not indexed:
        return out
    indexed.sort(key=lambda item: item[1])
    m = len(indexed)
    running = 1.0
    for rank in range(m, 0, -1):
        i, p = indexed[rank - 1]
        running = min(running, p * m / rank)
        out[i] = min(1.0, max(0.0, running))
    return out


# ── массивы баров, ATR, признаки, будущие траектории ────────────────────────
def feature_names(tf: str) -> tuple[str, ...]:
    tf_norm = str(tf).lower()
    if TF_SECONDS.get(tf_norm, 86400) < 86400:
        return BASE_FEATURES + INTRADAY_FEATURES
    return BASE_FEATURES


def _arrays(bars: list[dict]) -> dict[str, np.ndarray]:
    rows = sorted(bars, key=lambda b: float(b["time"]))
    times = np.array([float(b["time"]) for b in rows], dtype=np.float64)
    high = np.array([float(b["high"]) for b in rows], dtype=np.float64)
    low = np.array([float(b["low"]) for b in rows], dtype=np.float64)
    close = np.array([float(b["close"]) for b in rows], dtype=np.float64)
    return {"time": times, "high": high, "low": low, "close": close}


def atr_series(high: np.ndarray, low: np.ndarray, close: np.ndarray,
               period: int = ATR_PERIOD) -> np.ndarray:
    """ATR (SMA истинного диапазона) по закрытым барам; NaN до period-1."""
    n = len(close)
    out = np.full(n, np.nan)
    if n == 0:
        return out
    tr = np.empty(n, dtype=np.float64)
    tr[0] = high[0] - low[0]
    if n > 1:
        prev_c = close[:-1]
        tr[1:] = np.maximum.reduce([
            high[1:] - low[1:],
            np.abs(high[1:] - prev_c),
            np.abs(low[1:] - prev_c),
        ])
    if n < period:
        return out
    csum = np.cumsum(np.insert(tr, 0, 0.0))
    out[period - 1:] = (csum[period:] - csum[:-period]) / float(period)
    return out


def feature_matrix(high: np.ndarray, low: np.ndarray, close: np.ndarray,
                   atr: np.ndarray, times: np.ndarray | None = None,
                   tf_seconds: int = 86400) -> np.ndarray:
    """Признаки бара i только из баров <= i; строки до 20 — NaN."""
    n = len(close)
    intraday = tf_seconds < 86400 and times is not None
    width = len(BASE_FEATURES) + (len(INTRADAY_FEATURES) if intraday else 0)
    feat = np.full((n, width), np.nan, dtype=np.float64)
    if n <= 20:
        return feat
    lr = np.diff(np.log(np.maximum(close, 1e-12)))
    for i in range(20, n):
        a = atr[i]
        if not math.isfinite(a) or a <= 0:
            continue
        c = close[i]
        shape = [(close[i - m] - c) / a for m in SHAPE_LAGS]
        w5 = lr[i - 5:i]
        w20 = lr[i - 20:i]
        s20 = float(np.std(w20))
        vol_ratio = float(np.std(w5)) / s20 if s20 > 1e-12 else 1.0
        lo20 = float(np.min(low[i - 19:i + 1]))
        hi20 = float(np.max(high[i - 19:i + 1]))
        rng = hi20 - lo20
        pos20 = (c - lo20) / rng if rng > 1e-12 else 0.5
        range20 = rng / a
        row = shape + [vol_ratio, pos20, range20]
        if intraday:
            hour = (times[i] % 86400.0) / 3600.0
            angle = 2.0 * math.pi * hour / 24.0
            row += [math.sin(angle), math.cos(angle)]
        feat[i] = row
    return feat


def forward_stats(high: np.ndarray, low: np.ndarray, close: np.ndarray,
                  horizon: int) -> dict[str, np.ndarray]:
    """Будущее окно H баров для каждого j (0..n-1-H): доходность закрытия,
    максимальный рост high и максимальная просадка low относительно close[j]."""
    n = len(close)
    m = n - horizon
    if horizon <= 0 or m <= 0:
        empty = np.zeros(0, dtype=np.float64)
        return {"fwd_ret": empty, "up_max": empty, "dn_min": empty}
    fwd = close[horizon:] / close[:m] - 1.0
    windows_high = np.lib.stride_tricks.sliding_window_view(high, horizon)
    windows_low = np.lib.stride_tricks.sliding_window_view(low, horizon)
    up = windows_high[1:m + 1].max(axis=1) / close[:m] - 1.0
    dn = windows_low[1:m + 1].min(axis=1) / close[:m] - 1.0
    return {"fwd_ret": fwd, "up_max": up, "dn_min": dn}


def _nearest_analogs(feat: np.ndarray, i: int, horizon: int, k: int,
                     warmup: int = MIN_HISTORY, scale_window: int = SCALE_WINDOW
                     ) -> tuple[np.ndarray, np.ndarray]:
    """k ближайших баров j из [warmup, i-H] с полностью закрытым будущим."""
    hi_j = i - horizon
    if hi_j < warmup or not np.all(np.isfinite(feat[i])):
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.float64)
    cand = np.arange(warmup, hi_j + 1, dtype=np.int64)
    fc = feat[cand]
    valid = np.all(np.isfinite(fc), axis=1)
    cand = cand[valid]
    fc = fc[valid]
    if cand.size == 0:
        return cand, np.zeros(0, dtype=np.float64)
    hist_lo = max(warmup, i - scale_window)
    window = feat[hist_lo:i + 1]
    window = window[np.all(np.isfinite(window), axis=1)]
    scale = np.std(window, axis=0) if window.size else np.ones(feat.shape[1])
    scale = np.where(scale > 1e-12, scale, 1.0)
    diff = (fc - feat[i]) / scale
    dist = np.sqrt(np.mean(diff * diff, axis=1))
    order = np.lexsort((cand, dist))[:k]
    return cand[order], dist[order]


def _base_indices(i: int, horizon: int, warmup: int = MIN_HISTORY) -> np.ndarray:
    """Неперекрывающиеся прошлые окна: warmup, warmup+H, ... <= i-H."""
    hi_j = i - horizon
    if hi_j < warmup:
        return np.zeros(0, dtype=np.int64)
    return np.arange(warmup, hi_j + 1, horizon, dtype=np.int64)


# ── коридор, исходы аналогов, уровни ───────────────────────────────────────
def _corridor(fwd: np.ndarray, up: np.ndarray, dn: np.ndarray,
              close_i: float, atr_i: float | None) -> dict | None:
    if len(fwd) == 0:
        return None
    ret_q = _safe_quantile(fwd, QUANTILES)
    up_q = _safe_quantile(up, (0.5, 0.75, 0.9, 0.95))
    dn_q = _safe_quantile(dn, (0.05, 0.1, 0.25, 0.5))
    if ret_q is None or up_q is None or dn_q is None:
        return None
    price_q = [close_i * (1.0 + q) for q in ret_q]
    return {
        "n": int(len(fwd)),
        "final_return_quantiles": dict(zip(QUANTILE_KEYS, ret_q)),
        "price_quantiles": dict(zip(QUANTILE_KEYS, price_q)),
        "max_up_quantiles": {"p50": up_q[0], "p75": up_q[1], "p90": up_q[2], "p95": up_q[3]},
        "max_dn_quantiles": {"p05": dn_q[0], "p10": dn_q[1], "p25": dn_q[2], "p50": dn_q[3]},
        "mean_abs_move_atr": (
            float(np.mean(np.abs(fwd)) / atr_i) if atr_i and atr_i > 0 else None
        ),
    }


def _analog_outcomes(high: np.ndarray, low: np.ndarray, close: np.ndarray,
                     atr: np.ndarray, fwd: np.ndarray, analog_idx: np.ndarray,
                     horizon: int, close_i: float, atr_i: float) -> dict | None:
    """Что было дальше после k аналогов: доли вверх/вниз, ход в ATR/%,
    время до ±1 ATR, медианный бар экстремума и разворота (>=0.5 ATR)."""
    k = int(len(analog_idx))
    if k == 0:
        return None
    moves = np.asarray(fwd[analog_idx], dtype=np.float64)
    moves = moves[np.isfinite(moves)]
    if moves.size == 0:
        return None
    n = int(moves.size)
    up = int(np.sum(moves > 1e-12))
    down = int(np.sum(moves < -1e-12))
    flat = n - up - down
    moves_atr = moves * close_i / atr_i if atr_i > 0 else moves * 0.0
    move_pct = moves * 100.0
    bars_up: list[int] = []
    bars_dn: list[int] = []
    peaks: list[int] = []
    troughs: list[int] = []
    reversals: list[int] = []
    for j_raw in analog_idx:
        j = int(j_raw)
        if j + horizon >= len(close):
            continue
        a = float(atr[j])
        c0 = float(close[j])
        if not math.isfinite(a) or a <= 0 or not math.isfinite(c0) or c0 <= 0:
            continue
        h = high[j + 1:j + horizon + 1]
        l = low[j + 1:j + horizon + 1]
        c = close[j + 1:j + horizon + 1]
        tu = np.nonzero(h >= c0 + a)[0]
        td = np.nonzero(l <= c0 - a)[0]
        if tu.size:
            bars_up.append(int(tu[0]) + 1)
        if td.size:
            bars_dn.append(int(td[0]) + 1)
        peaks.append(int(np.argmax(h)) + 1)
        troughs.append(int(np.argmin(l)) + 1)
        rev = None
        for t in range(2, horizon + 1):
            run_max = float(np.max(h[:t - 1]))
            run_min = float(np.min(l[:t - 1]))
            up_leg = (run_max >= c0 + REVERSAL_ATR * a
                      and c[t - 1] <= run_max - REVERSAL_ATR * a)
            dn_leg = (run_min <= c0 - REVERSAL_ATR * a
                      and c[t - 1] >= run_min + REVERSAL_ATR * a)
            if up_leg or dn_leg:
                rev = t
                break
        if rev is not None:
            reversals.append(rev)
    q = np.quantile(moves_atr, [0.25, 0.5, 0.75]) if n else [None, None, None]
    qp = np.quantile(move_pct, [0.25, 0.5, 0.75]) if n else [None, None, None]
    p_up = up / n
    p_down = down / n
    summary = (
        f"похожих ситуаций {n}: вверх {up} ({p_up:.0%}), вниз {down} ({p_down:.0%}), "
        f"медиана {float(q[1]):+.2f} ATR ({float(qp[1]):+.2f}%) за {horizon} баров"
        if n >= MIN_ANALOG_N
        else f"мало данных: похожих ситуаций {n} (<{MIN_ANALOG_N})"
    )
    return {
        "n": n,
        "horizon_bars": horizon,
        "up": up,
        "down": down,
        "flat": flat,
        "p_up": p_up,
        "p_up_ci95": wilson_interval(up, n),
        "p_down": p_down,
        "p_down_ci95": wilson_interval(down, n),
        "median_move_atr": float(q[1]),
        "q25_move_atr": float(q[0]),
        "q75_move_atr": float(q[2]),
        "median_move_pct": float(qp[1]),
        "q25_move_pct": float(qp[0]),
        "q75_move_pct": float(qp[2]),
        "bars_to_up_1atr": {
            "hit": len(bars_up),
            "p_hit": len(bars_up) / n,
            "p_hit_ci95": wilson_interval(len(bars_up), n),
            "bars": _dist_stats(bars_up),
        },
        "bars_to_dn_1atr": {
            "hit": len(bars_dn),
            "p_hit": len(bars_dn) / n,
            "p_hit_ci95": wilson_interval(len(bars_dn), n),
            "bars": _dist_stats(bars_dn),
        },
        "peak_high_bar": _dist_stats(peaks),
        "trough_low_bar": _dist_stats(troughs),
        "reversal": {
            "rule": (f"первый close, откатившийся на >= {REVERSAL_ATR} ATR от экстремума, "
                     f"который сам был >= {REVERSAL_ATR} ATR от старта окна"),
            "count": len(reversals),
            "share": len(reversals) / n,
            "bars": _dist_stats(reversals),
        },
        "summary": summary,
    }


def _build_levels(high: np.ndarray, low: np.ndarray, close: np.ndarray,
                  times: np.ndarray, tf_seconds: int, i: int,
                  close_i: float, atr_i: float) -> list[dict]:
    """Уровни вокруг цены на момент i: структура (прошлые дни, Азия, 20/50
    баров, подтверждённые свинг-пивоты, круглые уровни) и ATR-полосы.
    Дубликаты в пределах 0.2 ATR схлопываются, приоритет у структуры."""
    raw: list[tuple[float, str, str]] = []

    def add(price: float, kind: str, source: str) -> None:
        if math.isfinite(price) and price > 0:
            raw.append((float(price), kind, source))

    # прошлые завершённые UTC-дни и диапазон Азии (только интрадей)
    if tf_seconds < 86400 and i >= 1:
        asof_time = times[i] + tf_seconds
        cur_day = int(times[i] // 86400)
        day_ids = (times[:i + 1] // 86400).astype(np.int64)
        hours = ((times[:i + 1] % 86400) // 3600).astype(np.int64)
        days = np.unique(day_ids)
        prev = [int(d) for d in days if int(d) < cur_day][-2:][::-1]
        for rank, d in enumerate(prev, 1):
            mask = day_ids == d
            if np.any(mask):
                add(float(np.max(high[:i + 1][mask])), f"prev_day{rank}_high", "day")
                add(float(np.min(low[:i + 1][mask])), f"prev_day{rank}_low", "day")
        asia_days = [
            int(d) for d in days
            if int(d) * 86400 + ASIA_HOURS[1] * 3600 <= asof_time
            and np.any((day_ids == int(d)) & (hours >= ASIA_HOURS[0]) & (hours < ASIA_HOURS[1]))
        ]
        if asia_days:
            d = max(asia_days)
            mask = (day_ids == d) & (hours >= ASIA_HOURS[0]) & (hours < ASIA_HOURS[1])
            add(float(np.max(high[:i + 1][mask])), "asia_high", "asia")
            add(float(np.min(low[:i + 1][mask])), "asia_low", "asia")

    # экстремумы 20 и 50 баров (включая текущий закрытый бар)
    for w in (20, 50):
        if i + 1 >= w:
            add(float(np.max(high[i - w + 1:i + 1])), f"range{w}_high", "range")
            add(float(np.min(low[i - w + 1:i + 1])), f"range{w}_low", "range")

    # подтверждённые свинг-пивоты (left=2, right=2; правые бары уже закрыты)
    lo_p = max(2, i - 60)
    last_hi: list[float] = []
    last_lo: list[float] = []
    for p in range(lo_p, i - 1):
        if high[p] >= float(np.max(high[p - 2:p])) and high[p] > float(np.max(high[p + 1:p + 3])):
            last_hi.append(float(high[p]))
        if low[p] <= float(np.min(low[p - 2:p])) and low[p] < float(np.min(low[p + 1:p + 3])):
            last_lo.append(float(low[p]))
    for price in last_hi[-2:]:
        add(price, "swing_high", "swing")
    for price in last_lo[-2:]:
        add(price, "swing_low", "swing")

    # ближайшие круглые уровни: шаг 10^(floor(log10(price))-2)
    step = 10.0 ** (math.floor(math.log10(close_i)) - 2)
    if step > 0 and math.isfinite(step):
        base_k = int(math.floor(close_i / step))
        above = [k * step for k in range(base_k + 1, base_k + ROUND_LEVELS_SIDE + 2)
                 if k * step - close_i <= 3.0 * atr_i]
        below = [k * step for k in range(base_k, base_k - ROUND_LEVELS_SIDE - 1, -1)
                 if close_i - k * step <= 3.0 * atr_i]
        for price in above[:ROUND_LEVELS_SIDE]:
            add(price, f"round_{step:g}", "round")
        for price in below[:ROUND_LEVELS_SIDE]:
            add(price, f"round_{step:g}", "round")

    # ATR-полосы
    for mult in (0.5, 1.0, 1.5, 2.0, 3.0):
        add(close_i + mult * atr_i, f"atr_up_{mult:g}", "atr")
        add(close_i - mult * atr_i, f"atr_dn_{mult:g}", "atr")

    tol = 0.2 * atr_i
    kept: list[tuple[float, str, str]] = []
    for price, kind, source in raw:
        if abs(price - close_i) < 1e-12:
            continue
        if any(abs(price - kp) <= tol for kp, _, _ in kept):
            continue
        kept.append((price, kind, source))
    kept.sort(key=lambda item: item[0])
    return [{"price": price, "kind": kind, "source": source} for price, kind, source in kept]


def _level_probabilities(level: dict, close_i: float, atr_i: float,
                         fwd: np.ndarray, up: np.ndarray, dn: np.ndarray,
                         analog_idx: np.ndarray, base_idx: np.ndarray) -> dict:
    price = float(level["price"])
    side = "above" if price > close_i else "below"
    ratio = (price - close_i) / close_i

    def _stats(idx: np.ndarray) -> dict:
        n = int(len(idx))
        if n == 0:
            return {"n": 0, "touched": 0, "p_touch": None, "p_touch_ci95": None,
                    "closed_beyond": 0, "p_close_beyond": None,
                    "p_close_beyond_ci95": None, "p_close_beyond_given_touch": None}
        if side == "above":
            touched = up[idx] >= ratio - 1e-12
            beyond = fwd[idx] >= ratio - 1e-12
        else:
            touched = dn[idx] <= ratio + 1e-12
            beyond = fwd[idx] <= ratio + 1e-12
        t_cnt = int(np.sum(touched))
        b_cnt = int(np.sum(beyond))
        return {
            "n": n,
            "touched": t_cnt,
            "p_touch": t_cnt / n,
            "p_touch_ci95": wilson_interval(t_cnt, n),
            "closed_beyond": b_cnt,
            "p_close_beyond": b_cnt / n,
            "p_close_beyond_ci95": wilson_interval(b_cnt, n),
            "p_close_beyond_given_touch": (b_cnt / t_cnt) if t_cnt > 0 else None,
        }

    analog = _stats(analog_idx)
    base = _stats(base_idx)
    lift = None
    if analog["p_touch"] is not None and base["p_touch"] is not None:
        lift = analog["p_touch"] - base["p_touch"]
    notes: list[str] = []
    if analog["n"] < MIN_ANALOG_N:
        notes.append("мало данных (аналогов n<10)")
    if base["n"] < MIN_BASE_N:
        notes.append("мало данных (база n<30)")
    return {
        "price": price,
        "kind": level["kind"],
        "source": level["source"],
        "side": side,
        "distance_atr": (price - close_i) / atr_i if atr_i > 0 else None,
        "analog": analog,
        "base": base,
        "lift_touch": lift,
        "reliable": not notes,
        "note": "; ".join(notes) if notes else None,
    }


# ── карта цены на момент asof ──────────────────────────────────────────────
def build_map(symbol: str, tf: str, bars: list[dict], *, horizon: int | None = None,
              asof_index: int | None = None, k: int = K_ANALOGS,
              source: str | None = None, origin: str | None = None) -> dict:
    """Карта цены по барам (последний бар — asof, если asof_index не задан).

    Внутри обрезает бары до asof_index включительно, поэтому результат
    совпадает с прогоном на усечённых данных (point-in-time).
    """
    tf_norm = str(tf).lower()
    if tf_norm not in TF_SECONDS:
        raise ValueError(f"unsupported tf: {tf}")
    horizon = int(horizon or DEFAULT_HORIZON[tf_norm])
    tf_sec = TF_SECONDS[tf_norm]
    names = feature_names(tf_norm)
    bars = list(bars or [])
    if asof_index is not None:
        bars = bars[:int(asof_index) + 1]
    base_out: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "symbol": symbol,
        "tf": tf_norm,
        "horizon_bars": horizon,
        "horizon_hours": round(horizon * tf_sec / 3600.0, 2),
        "settings": {
            "k_analogs": k, "atr_period": ATR_PERIOD, "features": list(names),
            "min_history": MIN_HISTORY, "scale_window": SCALE_WINDOW,
            "quantiles": list(QUANTILES), "reversal_atr": REVERSAL_ATR,
        },
    }
    min_needed = MIN_HISTORY + horizon + k + 1
    if len(bars) < min_needed:
        return {
            **base_out,
            "status": "insufficient",
            "sufficient": False,
            "n_bars": len(bars),
            "n_bars_needed": min_needed,
            "note": f"мало данных: {len(bars)} баров, нужно >= {min_needed}",
        }
    arr = _arrays(bars)
    high, low, close, times = arr["high"], arr["low"], arr["close"], arr["time"]
    n = len(close)
    i = n - 1
    atr = atr_series(high, low, close)
    atr_i = float(atr[i])
    close_i = float(close[i])
    if not math.isfinite(atr_i) or atr_i <= 0 or not math.isfinite(close_i) or close_i <= 0:
        return {
            **base_out,
            "status": "insufficient",
            "sufficient": False,
            "n_bars": n,
            "note": "мало данных: ATR/цена не определены на последнем баре",
        }
    feat = feature_matrix(high, low, close, atr, times=times, tf_seconds=tf_sec)
    fstats = forward_stats(high, low, close, horizon)
    fwd, up, dn = fstats["fwd_ret"], fstats["up_max"], fstats["dn_min"]
    analog_idx, dist = _nearest_analogs(feat, i, horizon, k)
    base_idx = _base_indices(i, horizon)
    n_candidates = max(0, i - horizon - MIN_HISTORY + 1)
    analog_corr = _corridor(fwd[analog_idx], up[analog_idx], dn[analog_idx], close_i, atr_i) \
        if len(analog_idx) else None
    base_corr = _corridor(fwd[base_idx], up[base_idx], dn[base_idx], close_i, atr_i) \
        if len(base_idx) else None
    outcomes = _analog_outcomes(high, low, close, atr, fwd, analog_idx, horizon,
                                close_i, atr_i) if len(analog_idx) else None

    levels = _build_levels(high, low, close, times, tf_sec, i, close_i, atr_i)
    level_map = [
        _level_probabilities(lv, close_i, atr_i, fwd, up, dn, analog_idx, base_idx)
        for lv in levels
    ]

    features_out = None
    if np.all(np.isfinite(feat[i])):
        features_out = {name: float(val) for name, val in zip(names, feat[i])}
    analog_dates = [_iso(times[j]) for j in analog_idx]
    caveats = [
        f"аналоги: k={k} из {n_candidates} прошлых баров; выборка маленькая, ДИ широкий",
        "касание считается по high/low окна H баров; порядок касаний внутри окна не моделируется",
        "база — эмпирическая частота прошлых неперекрывающихся окон, не теоретическая модель",
        f"горизонт {horizon} баров = {round(horizon * tf_sec / 3600.0, 2)} ч торгового времени",
        "вероятности описывают частоты в прошлом, не гарантию и не торговый край",
        "календарь торгов не фильтруется: бары провайдера на праздники/выходные из кэша участвуют",
    ]
    if len(analog_idx) < MIN_ANALOG_N:
        caveats.append("мало данных по аналогам (n<10): вероятности условны и ненадёжны")
    return {
        **base_out,
        "status": "ok",
        "sufficient": True,
        "source": source,
        "origin": origin,
        "asof_bar_time": _iso(times[i]),
        "asof": _iso(times[i] + tf_sec),
        "n_bars": n,
        "last_close": close_i,
        "atr": atr_i,
        "atr_pct": atr_i / close_i,
        "features": features_out,
        "analogs": {
            "n": int(len(analog_idx)),
            "n_candidates": int(n_candidates),
            "k": k,
            "dates": analog_dates,
            "mean_distance": float(np.mean(dist)) if len(dist) else None,
            "min_date": min(analog_dates) if analog_dates else None,
            "max_date": max(analog_dates) if analog_dates else None,
        },
        "analog_outcomes": outcomes,
        "corridor": {"analog": analog_corr, "base": base_corr},
        "levels": level_map,
        "caveats": caveats,
    }


def map_symbol(symbol: str, tf: str, *, horizon: int | None = None,
               allow_network: bool = False, refresh: bool = False,
               cache_dir: str | Path | None = None, now: Any = None,
               k: int = K_ANALOGS) -> dict:
    """Загрузить закрытые бары через hypothesis_data и построить карту."""
    meta = hd.load_bars_meta(symbol, tf, allow_network=allow_network, refresh=refresh,
                             now=now, cache_dir=cache_dir)
    out = build_map(symbol, tf, meta.get("bars") or [], horizon=horizon, k=k,
                    source=meta.get("source"), origin=meta.get("origin"))
    out["hygiene"] = meta.get("hygiene") or {}
    if meta.get("error"):
        out["load_error"] = meta.get("error")
    return out


# ── калибровка walk-forward ─────────────────────────────────────────────────
def _event_arrays(atr: np.ndarray, fstats: dict[str, np.ndarray], close: np.ndarray,
                  horizon: int) -> dict[str, np.ndarray]:
    """Реализации 4 событий для каждого j (0..n-1-H)."""
    fwd, up, dn = fstats["fwd_ret"], fstats["up_max"], fstats["dn_min"]
    m = len(fwd)
    atr_rel = np.full(m, np.nan, dtype=np.float64)
    if m > 0:
        valid = np.isfinite(atr[:m]) & (close[:m] > 0)
        atr_rel[valid] = atr[:m][valid] / close[:m][valid]
    thr = atr_rel
    with np.errstate(invalid="ignore"):
        return {
            "touch_up_1atr": (up >= thr).astype(np.float64),
            "touch_dn_1atr": (dn <= -thr).astype(np.float64),
            "close_up_1atr": (fwd >= thr).astype(np.float64),
            "close_dn_1atr": (fwd <= -thr).astype(np.float64),
            "dir_up": (fwd > 0).astype(np.float64),
            "dir_down": (fwd < 0).astype(np.float64),
        }


def _reliability(pred: np.ndarray, obs: np.ndarray) -> dict:
    n = len(pred)
    if n == 0:
        return {"bins": [], "ece": None}
    bins: list[dict] = []
    ece = 0.0
    last_hi = RELIABILITY_BINS[-1]
    for lo, hi in zip(RELIABILITY_BINS[:-1], RELIABILITY_BINS[1:]):
        if hi >= last_hi:
            mask = (pred >= lo) & (pred <= hi)
        else:
            mask = (pred >= lo) & (pred < hi)
        cnt = int(np.sum(mask))
        if cnt == 0:
            continue
        mp = float(np.mean(pred[mask]))
        mo = float(np.mean(obs[mask]))
        ece += cnt / n * abs(mp - mo)
        bins.append({"lo": lo, "hi": hi, "n": cnt, "mean_pred": mp, "mean_obs": mo})
    return {"bins": bins, "ece": float(ece)}


def _merge_reliability(parts: list[dict]) -> dict:
    """Слить reliability-таблицы символов: n суммируется, средние взвешены по n."""
    acc: dict[tuple[float, float], dict[str, float]] = {}
    for part in parts:
        for b in (part or {}).get("bins") or []:
            key = (float(b["lo"]), float(b["hi"]))
            slot = acc.setdefault(key, {"n": 0.0, "p": 0.0, "o": 0.0})
            slot["n"] += float(b["n"])
            slot["p"] += float(b["mean_pred"]) * float(b["n"])
            slot["o"] += float(b["mean_obs"]) * float(b["n"])
    total = sum(v["n"] for v in acc.values())
    bins: list[dict] = []
    ece = 0.0
    for (lo, hi), v in sorted(acc.items()):
        if v["n"] <= 0:
            continue
        mp = v["p"] / v["n"]
        mo = v["o"] / v["n"]
        ece += v["n"] / total * abs(mp - mo) if total > 0 else 0.0
        bins.append({"lo": lo, "hi": hi, "n": int(v["n"]), "mean_pred": mp, "mean_obs": mo})
    return {"bins": bins, "ece": float(ece) if total > 0 else None}


def _logloss(pred: np.ndarray, obs: np.ndarray) -> float | None:
    if len(pred) == 0:
        return None
    p = np.clip(pred, 1e-4, 1.0 - 1e-4)
    return float(-np.mean(obs * np.log(p) + (1.0 - obs) * np.log(1.0 - p)))


def _metrics(pred_a: np.ndarray, pred_b: np.ndarray, obs: np.ndarray) -> dict:
    n = int(len(obs))
    if n == 0:
        return {"n": 0, "brier_analog": None, "brier_base": None, "bss": None,
                "base_rate": None, "reliability_analog": {"bins": [], "ece": None},
                "reliability_base": {"bins": [], "ece": None}}
    ba = (pred_a - obs) ** 2
    bb = (pred_b - obs) ** 2
    brier_a = float(np.mean(ba))
    brier_b = float(np.mean(bb))
    bss = (1.0 - brier_a / brier_b) if brier_b > 1e-12 else None
    return {
        "n": n,
        "brier_analog": brier_a,
        "brier_base": brier_b,
        "bss": bss,
        "mean_pred_analog": float(np.mean(pred_a)),
        "mean_pred_base": float(np.mean(pred_b)),
        "base_rate": float(np.mean(obs)),
        "logloss_analog": _logloss(pred_a, obs),
        "logloss_base": _logloss(pred_b, obs),
        "reliability_analog": _reliability(pred_a, obs),
        "reliability_base": _reliability(pred_b, obs),
    }


def _bootstrap_bss(pred_a: np.ndarray, pred_b: np.ndarray, obs: np.ndarray,
                   resamples: int, seed: int, block: int = 5) -> dict:
    """Парный блочный bootstrap для BSS = 1 - Brier_analog / Brier_base."""
    n = len(obs)
    if n < 2:
        return {"ci95": None, "p_value": None, "resamples": 0, "block": block}
    ba = (pred_a - obs) ** 2
    bb = (pred_b - obs) ** 2
    if float(np.sum(bb)) <= 1e-12:
        return {"ci95": None, "p_value": None, "resamples": 0, "block": block}
    rng = np.random.default_rng(seed)
    n_blocks = int(math.ceil(n / block))
    vals = np.empty(resamples, dtype=np.float64)
    for b in range(resamples):
        starts = rng.integers(0, n_blocks, size=n_blocks) * block
        idx = (starts[:, None] + np.arange(block)[None, :]).ravel()
        idx = idx[idx < n]
        num = float(np.mean(ba[idx]))
        den = float(np.mean(bb[idx]))
        vals[b] = 1.0 - num / den if den > 1e-12 else np.nan
    vals = vals[np.isfinite(vals)]
    if vals.size == 0:
        return {"ci95": None, "p_value": None, "resamples": 0, "block": block}
    lo, hi = np.quantile(vals, [0.025, 0.975])
    p_one_sided = float((1 + int(np.sum(vals <= 0.0))) / (len(vals) + 1))
    return {
        "ci95": [float(lo), float(hi)],
        "p_value": p_one_sided,
        "resamples": int(len(vals)),
        "block": block,
    }


def _corridor_coverage(fwd: np.ndarray, idx_list: list[tuple[np.ndarray, np.ndarray]]) -> dict:
    """Эмпирическое покрытие аналоговых и базовых коридоров."""
    cov = {"n": 0, "analog_90": None, "analog_50": None, "base_90": None, "base_50": None,
           "analog_width_90_atr": None, "base_width_90_atr": None}
    hits = {"a90": 0, "a50": 0, "b90": 0, "b50": 0}
    widths_a: list[float] = []
    widths_b: list[float] = []
    for i, (a_idx, b_idx) in enumerate(idx_list):
        y = fwd[i]
        if not math.isfinite(y):
            continue
        cov["n"] += 1
        if len(a_idx) >= 2:
            q05, q25, q75, q95 = np.quantile(fwd[a_idx], [0.05, 0.25, 0.75, 0.95])
            hits["a90"] += int(q05 <= y <= q95)
            hits["a50"] += int(q25 <= y <= q75)
            widths_a.append(float(q95 - q05))
        if len(b_idx) >= 2:
            q05, q25, q75, q95 = np.quantile(fwd[b_idx], [0.05, 0.25, 0.75, 0.95])
            hits["b90"] += int(q05 <= y <= q95)
            hits["b50"] += int(q25 <= y <= q75)
            widths_b.append(float(q95 - q05))
    n = cov["n"]
    if n > 0:
        cov["analog_90"] = hits["a90"] / n
        cov["analog_50"] = hits["a50"] / n
        cov["base_90"] = hits["b90"] / n
        cov["base_50"] = hits["b50"] / n
    if widths_a:
        cov["analog_width_90_atr"] = float(np.mean(widths_a))
    if widths_b:
        cov["base_width_90_atr"] = float(np.mean(widths_b))
    return cov


def _verdict(m_oos: dict, boot: dict, oos_n: int) -> str:
    if oos_n < MIN_OOS_N or m_oos.get("bss") is None or boot.get("ci95") is None:
        return "мало данных"
    lo, hi = boot["ci95"]
    if m_oos["bss"] > 0 and lo > 0:
        return "аналоги лучше базы (OOS)"
    if m_oos["bss"] < 0 and hi < 0:
        return "аналоги хуже базы (OOS)"
    return "не отличаются от базы (OOS)"


def calibrate(bars: list[dict], tf: str, *, horizon: int | None = None,
              k: int = K_ANALOGS, resamples: int = DEFAULT_BOOTSTRAP,
              seed: int = DEFAULT_SEED, warmup: int = MIN_HISTORY,
              oos_fraction: float = OOS_FRACTION, symbol: str = "") -> dict:
    """Walk-forward калибровка вероятностей аналогов против наивной базы."""
    tf_norm = str(tf).lower()
    if tf_norm not in TF_SECONDS:
        raise ValueError(f"unsupported tf: {tf}")
    horizon = int(horizon or DEFAULT_HORIZON[tf_norm])
    tf_sec = TF_SECONDS[tf_norm]
    names = feature_names(tf_norm)
    out: dict[str, Any] = {
        "symbol": symbol,
        "tf": tf_norm,
        "horizon_bars": horizon,
        "horizon_hours": round(horizon * tf_sec / 3600.0, 2),
        "status": "ok",
        "settings": {
            "k_analogs": k, "atr_period": ATR_PERIOD, "features": list(names),
            "warmup": warmup, "eval_step": horizon, "oos_fraction": oos_fraction,
            "bootstrap": resamples, "seed": seed, "block": 5,
            "events": list(EVENTS), "reliability_bins": list(RELIABILITY_BINS),
        },
    }
    bars = list(bars or [])
    start_i = warmup + horizon + k
    if len(bars) < start_i + horizon + MIN_OOS_N:
        out.update({
            "status": "insufficient",
            "n_bars": len(bars),
            "n_bars_needed": start_i + horizon + MIN_OOS_N,
            "note": f"мало данных: {len(bars)} баров, нужно >= {start_i + horizon + MIN_OOS_N}",
            "events": {},
        })
        return out
    arr = _arrays(bars)
    high, low, close, times = arr["high"], arr["low"], arr["close"], arr["time"]
    n = len(close)
    atr = atr_series(high, low, close)
    feat = feature_matrix(high, low, close, atr, times=times, tf_seconds=tf_sec)
    fstats = forward_stats(high, low, close, horizon)
    fwd = fstats["fwd_ret"]
    ev = _event_arrays(atr, fstats, close, horizon)

    eval_indices = list(range(start_i, n - horizon, horizon))
    if len(eval_indices) < 2:
        out.update({"status": "insufficient", "n_bars": n, "note": "мало данных: точек оценки < 2",
                    "events": {}})
        return out
    split = int(len(eval_indices) * oos_fraction)
    split = min(max(split, 1), len(eval_indices) - 1)

    per_event: dict[str, dict[str, np.ndarray]] = {
        e: {"pa": np.zeros(len(eval_indices)), "pb": np.zeros(len(eval_indices)),
            "y": np.zeros(len(eval_indices))}
        for e in EVENTS
    }
    idx_pairs: list[tuple[np.ndarray, np.ndarray]] = []
    for pos, i in enumerate(eval_indices):
        a_idx, _ = _nearest_analogs(feat, i, horizon, k, warmup=warmup)
        b_idx = _base_indices(i, horizon, warmup=warmup)
        idx_pairs.append((a_idx, b_idx))
        for e in EVENTS:
            arr_e = ev[e]
            pa = float(np.mean(arr_e[a_idx])) if len(a_idx) else float("nan")
            pb = float(np.mean(arr_e[b_idx])) if len(b_idx) else float("nan")
            per_event[e]["pa"][pos] = pa
            per_event[e]["pb"][pos] = pb
            per_event[e]["y"][pos] = float(arr_e[i])

    events_out: dict[str, dict] = {}
    for e in EVENTS:
        pa = per_event[e]["pa"]
        pb = per_event[e]["pb"]
        y = per_event[e]["y"]
        valid = np.isfinite(pa) & np.isfinite(pb)
        pa, pb, y = pa[valid], pb[valid], y[valid]
        if len(y) < 2:
            events_out[e] = {"label": EVENT_LABELS[e], "status": "insufficient",
                             "note": "мало данных", "n_eval": int(len(y))}
            continue
        m_all = _metrics(pa, pb, y)
        m_train = _metrics(pa[:split], pb[:split], y[:split])
        m_oos = _metrics(pa[split:], pb[split:], y[split:])
        boot_all = _bootstrap_bss(pa, pb, y, resamples, seed + 17, block=5)
        boot_oos = _bootstrap_bss(pa[split:], pb[split:], y[split:], resamples, seed + 31, block=5)
        events_out[e] = {
            "label": EVENT_LABELS[e],
            "status": "ok",
            "n_eval": int(len(y)),
            "n_eval_train": int(split),
            "n_eval_oos": int(len(y) - split),
            "all": m_all,
            "train": m_train,
            "oos": m_oos,
            "bootstrap_all": boot_all,
            "bootstrap_oos": boot_oos,
            "verdict": _verdict(m_oos, boot_oos, len(y) - split),
        }

    coverage = _corridor_coverage(fwd, idx_pairs)
    out.update({
        "n_bars": n,
        "period": {"start": _iso(times[0]), "end": _iso(times[-1] + tf_sec)},
        "n_eval": len(eval_indices),
        "n_eval_train": split,
        "n_eval_oos": len(eval_indices) - split,
        "eval_start": _iso(times[eval_indices[0]] + tf_sec),
        "eval_end": _iso(times[eval_indices[-1]] + tf_sec),
        "eval_oos_start": _iso(times[eval_indices[split]] + tf_sec),
        "events": events_out,
        "corridor_coverage": coverage,
    })
    return out


def _pool_events(results: dict[str, dict]) -> dict[str, dict]:
    """Пул по символам: средние Brier по символам, суммарные n и reliability."""
    pooled: dict[str, dict] = {}
    for e in EVENTS:
        parts = []
        for sym, res in results.items():
            if res.get("status") != "ok":
                continue
            ev = (res.get("events") or {}).get(e)
            if not ev or ev.get("status") != "ok":
                continue
            parts.append((sym, res, ev))
        if not parts:
            pooled[e] = {"status": "insufficient", "note": "мало данных", "n_eval": 0}
            continue
        n_all = sum(p[2]["n_eval"] for p in parts)
        n_train = sum(p[2]["n_eval_train"] for p in parts)
        n_oos = sum(p[2]["n_eval_oos"] for p in parts)
        bss_all = [p[2]["all"]["bss"] for p in parts if p[2]["all"]["bss"] is not None]
        bss_oos = [p[2]["oos"]["bss"] for p in parts if p[2]["oos"]["bss"] is not None]
        pooled[e] = {
            "status": "ok",
            "label": EVENT_LABELS[e],
            "symbols": [p[0] for p in parts],
            "n_eval": int(n_all),
            "n_eval_train": int(n_train),
            "n_eval_oos": int(n_oos),
            "brier_analog_all": float(np.mean([p[2]["all"]["brier_analog"] for p in parts])),
            "brier_base_all": float(np.mean([p[2]["all"]["brier_base"] for p in parts])),
            "brier_analog_oos": float(np.mean([p[2]["oos"]["brier_analog"] for p in parts])),
            "brier_base_oos": float(np.mean([p[2]["oos"]["brier_base"] for p in parts])),
            "mean_bss_all": float(np.mean(bss_all)) if bss_all else None,
            "mean_bss_oos": float(np.mean(bss_oos)) if bss_oos else None,
            "symbols_bss_oos_positive": int(sum(1 for v in bss_oos if v > 0)),
            "symbols_bss_oos_total": int(len(bss_oos)),
            "reliability_analog_oos": _merge_reliability(
                [p[2]["oos"]["reliability_analog"] for p in parts]),
            "reliability_base_oos": _merge_reliability(
                [p[2]["oos"]["reliability_base"] for p in parts]),
            "note": "средние Brier по символам (равный вес символов), не пул точек",
        }
    return pooled


def calibrate_symbols(symbols: list[str] | tuple[str, ...], tf: str, *,
                      horizon: int | None = None, k: int = K_ANALOGS,
                      resamples: int = DEFAULT_BOOTSTRAP, seed: int = DEFAULT_SEED,
                      allow_network: bool = False, refresh: bool = False,
                      cache_dir: str | Path | None = None, now: Any = None,
                      log_fn: Any = None) -> dict:
    """Калибровка по списку символов с BH-FDR по ячейкам symbol×event."""
    tf_norm = str(tf).lower()
    horizon = int(horizon or DEFAULT_HORIZON[tf_norm])
    results: dict[str, dict] = {}
    for sym in symbols:
        meta = hd.load_bars_meta(sym, tf_norm, allow_network=allow_network, refresh=refresh,
                                 now=now, cache_dir=cache_dir)
        res = calibrate(meta.get("bars") or [], tf_norm, horizon=horizon, k=k,
                        resamples=resamples, seed=seed, symbol=sym)
        res["source"] = meta.get("source")
        res["origin"] = meta.get("origin")
        res["hygiene"] = meta.get("hygiene") or {}
        results[sym] = res
        if callable(log_fn):
            log_fn(f"calibrate {tf_norm} {sym}: status={res.get('status')} "
                   f"n_eval={res.get('n_eval')}")

    cells: list[tuple[str, str, str]] = []
    pvals: list[float | None] = []
    for sym, res in results.items():
        if res.get("status") != "ok":
            continue
        for e in EVENTS:
            ev = (res.get("events") or {}).get(e)
            if not ev or ev.get("status") != "ok":
                continue
            cells.append(("symbol", sym, e))
            pvals.append((ev.get("bootstrap_oos") or {}).get("p_value"))
    qvals = bh_fdr(pvals, q=FDR_Q)
    fdr: dict[str, float | None] = {}
    for (kind, sym, e), qv in zip(cells, qvals):
        fdr[f"{sym}:{e}"] = qv
        res = results.get(sym)
        if res and res.get("status") == "ok" and e in res.get("events", {}):
            res["events"][e]["q_oos"] = qv
            ev = res["events"][e]
            if ev.get("status") == "ok":
                boot = ev.get("bootstrap_oos") or {}
                ci = boot.get("ci95")
                if (ev["verdict"] == "аналоги лучше базы (OOS)" and qv is not None
                        and qv < FDR_Q and ci and ci[0] > 0):
                    ev["verdict_fdr"] = "аналоги лучше базы (OOS, FDR)"
                elif ev["verdict"] == "аналоги лучше базы (OOS)":
                    ev["verdict_fdr"] = "не подтверждено FDR"
                else:
                    ev["verdict_fdr"] = ev["verdict"]

    pooled = _pool_events(results)
    pooled_cells = [e for e in EVENTS if pooled.get(e, {}).get("status") == "ok"]
    pooled_p = []
    for e in pooled_cells:
        parts = [r for r in results.values() if r.get("status") == "ok"
                 and (r.get("events") or {}).get(e, {}).get("status") == "ok"]
        ps = [(p["events"][e].get("bootstrap_oos") or {}).get("p_value") for p in parts]
        ps = [x for x in ps if x is not None]
        pooled_p.append(float(np.mean(ps)) if ps else None)
    pooled_q = bh_fdr(pooled_p, q=FDR_Q)
    for e, qv in zip(pooled_cells, pooled_q):
        pooled[e]["q_oos_mean_p"] = qv

    better_cells = sum(
        1 for sym, res in results.items() if res.get("status") == "ok"
        for e in EVENTS
        if ((res.get("events") or {}).get(e) or {}).get("verdict_fdr")
        == "аналоги лучше базы (OOS, FDR)"
    )
    tested_cells = len(cells)
    verdict = (
        "аналоги не превосходят наивную базу ни в одной ячейке (OOS, FDR 0.05)"
        if better_cells == 0
        else f"аналоги лучше базы в {better_cells} из {tested_cells} ячеек (OOS, FDR 0.05)"
    )
    return {
        "schema": CALIB_SCHEMA,
        "generated_at": _iso(time.time()),
        "tf": tf_norm,
        "horizon_bars": horizon,
        "horizon_hours": round(horizon * TF_SECONDS[tf_norm] / 3600.0, 2),
        "settings": {
            "k_analogs": k, "resamples": resamples, "seed": seed,
            "oos_fraction": OOS_FRACTION, "events": list(EVENTS),
            "fdr_q": FDR_Q, "min_oos_n": MIN_OOS_N,
        },
        "symbols": results,
        "pooled": pooled,
        "fdr": fdr,
        "cells_tested": tested_cells,
        "cells_better_fdr": better_cells,
        "verdict": verdict,
        "caveats": [
            "калибровка проверяет вероятности событий, а не прибыльность",
            "точки оценки не перекрываются по времени (шаг = H), но зависимость через режимы остаётся",
            "база — эмпирическая частота прошлых неперекрывающихся окон",
            "аналоги k=20: маленькая выборка, ДИ широкий; n<10 — мало данных",
            "OOS — последние 30% точек оценки; FDR — Benjamini–Hochberg по ячейкам symbol×event",
        ],
    }


# ── CLI ─────────────────────────────────────────────────────────────────────
def _fmt_p(value: float | None) -> str:
    return "—" if value is None else f"{value:.3f}"


def _fmt_ci(ci: list[float] | None) -> str:
    if not ci:
        return "—"
    return f"[{ci[0]:.3f}, {ci[1]:.3f}]"


def _fmt_price(value: float | None) -> str:
    if value is None:
        return "—"
    if abs(value) >= 1000:
        return f"{value:.2f}"
    if abs(value) >= 100:
        return f"{value:.3f}"
    return f"{value:.5f}"


def _print_map(payload: dict) -> None:
    maps = payload.get("symbols") or {payload.get("symbol"): payload}
    for sym, mp in maps.items():
        if not mp:
            continue
        if mp.get("status") != "ok":
            print(f"{sym} {mp.get('tf')}: {mp.get('note') or 'мало данных'}")
            continue
        print(f"\n{sym} {mp['tf']} | asof {mp['asof']} | close {_fmt_price(mp['last_close'])} "
              f"| ATR {_fmt_price(mp['atr'])} ({mp['atr_pct'] * 100:.2f}%) "
              f"| горизонт {mp['horizon_bars']} бар ({mp['horizon_hours']:g} ч)")
        for name, corr in (("аналоги", (mp.get("corridor") or {}).get("analog")),
                           ("база", (mp.get("corridor") or {}).get("base"))):
            if not corr:
                print(f"  коридор ({name}): мало данных")
                continue
            pq = corr["price_quantiles"]
            print(f"  коридор ({name}, n={corr['n']}): 90% [{_fmt_price(pq['p05'])}, "
                  f"{_fmt_price(pq['p95'])}], 50% [{_fmt_price(pq['p25'])}, "
                  f"{_fmt_price(pq['p75'])}, медиана {_fmt_price(pq['p50'])}], "
                  f"20–80% [{_fmt_price(pq['p20'])}, {_fmt_price(pq['p80'])}]")
        analogs = mp.get("analogs") or {}
        print(f"  аналоги: k={analogs.get('n')} из {analogs.get('n_candidates')} "
              f"кандидатов, период {analogs.get('min_date')} .. {analogs.get('max_date')}")
        oc = mp.get("analog_outcomes")
        if oc:
            print(f"  что было дальше: {oc['summary']}")
            bu, bd = oc["bars_to_up_1atr"], oc["bars_to_dn_1atr"]
            if bu.get("bars"):
                print(f"    время до +1 ATR: медиана {bu['bars']['median']:.1f} бар "
                      f"(квартили {bu['bars']['q25']:.0f}–{bu['bars']['q75']:.0f}, "
                      f"дошло {bu['hit']}/{oc['n']})")
            if bd.get("bars"):
                print(f"    время до −1 ATR: медиана {bd['bars']['median']:.1f} бар "
                      f"(квартили {bd['bars']['q25']:.0f}–{bd['bars']['q75']:.0f}, "
                      f"дошло {bd['hit']}/{oc['n']})")
            pk, tr, rv = oc.get("peak_high_bar"), oc.get("trough_low_bar"), oc.get("reversal")
            if pk:
                print(f"    бар максимума окна: медиана {pk['median']:.1f}; "
                      f"минимума: {tr['median']:.1f}")
            if rv and rv.get("bars"):
                print(f"    разворот (>=0.5 ATR): {rv['count']}/{oc['n']}, "
                      f"медиана {rv['bars']['median']:.1f} бар")
        print("  уровни:")
        for lv in mp.get("levels") or []:
            a, b = lv["analog"], lv["base"]
            note = f"  ! {lv['note']}" if lv.get("note") else ""
            print(f"    {_fmt_price(lv['price'])} {lv['kind']:16s} "
                  f"касание {_fmt_p(a['p_touch'])} {_fmt_ci(a['p_touch_ci95'])} "
                  f"(база {_fmt_p(b['p_touch'])}) | закрытие за {_fmt_p(a['p_close_beyond'])}"
                  f"{note}")


def _fmt_bins(rel: dict | None) -> str:
    if not rel or not rel.get("bins"):
        return "—"
    parts = [f"{b['mean_pred']:.2f}→{b['mean_obs']:.2f}({b['n']})" for b in rel["bins"]]
    return " ".join(parts)


def _print_calibration(result: dict) -> None:
    print(f"\nКалибровка {result['tf']} (горизонт {result['horizon_bars']} бар, "
          f"{result['horizon_hours']:g} ч), k={result['settings']['k_analogs']}, "
          f"FDR q={result['settings']['fdr_q']}")
    print(f"Вердикт: {result['verdict']} (ячеек лучше базы: {result['cells_better_fdr']}"
          f" из {result['cells_tested']})")
    for sym, res in (result.get("symbols") or {}).items():
        if res.get("status") != "ok":
            print(f"  {sym}: {res.get('note') or 'мало данных'}")
            continue
        cov = res.get("corridor_coverage") or {}
        print(f"  {sym}: n_eval={res['n_eval']} (OOS {res['n_eval_oos']}), "
              f"покрытие 90% аналог {_fmt_p(cov.get('analog_90'))} / база "
              f"{_fmt_p(cov.get('base_90'))}")
        for e, ev in (res.get("events") or {}).items():
            if ev.get("status") != "ok":
                print(f"    {e:15s} мало данных")
                continue
            oos = ev["oos"]
            boot = ev.get("bootstrap_oos") or {}
            ece_a = (oos.get("reliability_analog") or {}).get("ece")
            ece_b = (oos.get("reliability_base") or {}).get("ece")
            print(f"    {e:15s} OOS n={oos['n']:4d} Brier аналог {_fmt_p(oos['brier_analog'])} "
                  f"база {_fmt_p(oos['brier_base'])} BSS {_fmt_p(oos['bss'])} "
                  f"{_fmt_ci(boot.get('ci95'))} ECE {_fmt_p(ece_a)}/{_fmt_p(ece_b)} "
                  f"q={_fmt_p(ev.get('q_oos'))} "
                  f"→ {ev.get('verdict_fdr') or ev.get('verdict')}")
    pooled = result.get("pooled") or {}
    if pooled:
        print("  Пул (средние Brier по символам; reliability — слияние корзин OOS):")
        for e, ev in pooled.items():
            if ev.get("status") != "ok":
                print(f"    {e:15s} мало данных")
                continue
            print(f"    {e:15s} n={ev['n_eval']:5d} (OOS {ev['n_eval_oos']}) "
                  f"BSS OOS средний {_fmt_p(ev.get('mean_bss_oos'))} "
                  f"символов >0: {ev['symbols_bss_oos_positive']}/{ev['symbols_bss_oos_total']} "
                  f"ECE аналог {_fmt_p((ev.get('reliability_analog_oos') or {}).get('ece'))} "
                  f"база {_fmt_p((ev.get('reliability_base_oos') or {}).get('ece'))}")
            print(f"      бины аналог (пред→факт,n): {_fmt_bins(ev.get('reliability_analog_oos'))}")
            print(f"      бины база   (пред→факт,n): {_fmt_bins(ev.get('reliability_base_oos'))}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Карта цены: коридоры, касания уровней, аналоги, калибровка")
    parser.add_argument("--symbol", default="", help="один символ")
    parser.add_argument("--symbols", default="", help="список символов через запятую")
    parser.add_argument("--all", action="store_true", help="все 10 символов")
    parser.add_argument("--tf", default="1d", choices=list(TIMEFRAMES))
    parser.add_argument("--all-tf", action="store_true",
                        help="калибровка по всем ТФ (15m/1h/4h/1d)")
    parser.add_argument("--horizon", type=int, default=0, help="горизонт в барах")
    parser.add_argument("--k", type=int, default=K_ANALOGS)
    parser.add_argument("--calibrate", action="store_true", help="walk-forward калибровка")
    parser.add_argument("--resamples", type=int, default=DEFAULT_BOOTSTRAP)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--network", action="store_true", help="разрешить докачку баров")
    parser.add_argument("--refresh", action="store_true", help="перекачать кэш баров")
    parser.add_argument("--log", default="", help="файл лога прогона (строки с временем)")
    parser.add_argument("--out", default="", help="записать JSON сюда")
    parser.add_argument("--json", action="store_true", help="печатать JSON")
    args = parser.parse_args(argv)

    log_path = Path(args.log) if args.log else None

    def log(msg: str) -> None:
        if log_path is None:
            return
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"{_iso(time.time())} {msg}\n")

    if args.all:
        symbols = list(SYMBOLS)
    elif args.symbols:
        symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    elif args.symbol:
        symbols = [args.symbol.strip().upper()]
    else:
        symbols = list(SYMBOLS)

    if args.calibrate:
        if args.all_tf:
            log(f"calibrate all-tf start symbols={','.join(symbols)}")
            per_tf: dict[str, dict] = {}
            for tf in TIMEFRAMES:
                horizon = args.horizon or DEFAULT_HORIZON[tf]
                t0 = time.time()
                per_tf[tf] = calibrate_symbols(
                    symbols, tf, horizon=horizon, k=args.k, resamples=args.resamples,
                    seed=args.seed, allow_network=args.network, refresh=args.refresh,
                    log_fn=log)
                log(f"calibrate {tf} done in {time.time() - t0:.1f}s "
                    f"verdict={per_tf[tf]['verdict']}")
            result: dict[str, Any] = {
                "schema": CALIB_ALL_SCHEMA,
                "generated_at": _iso(time.time()),
                "results": per_tf,
            }
            if args.out:
                path = Path(args.out)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(result, ensure_ascii=False, indent=1),
                                encoding="utf-8")
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=1))
            else:
                for tf in TIMEFRAMES:
                    _print_calibration(per_tf[tf])
            return 0
        horizon = args.horizon or DEFAULT_HORIZON[args.tf]
        log(f"calibrate {args.tf} start symbols={','.join(symbols)} horizon={horizon}")
        t0 = time.time()
        result = calibrate_symbols(
            symbols, args.tf, horizon=horizon, k=args.k, resamples=args.resamples,
            seed=args.seed, allow_network=args.network, refresh=args.refresh, log_fn=log)
        log(f"calibrate {args.tf} done in {time.time() - t0:.1f}s verdict={result['verdict']}")
        if args.out:
            path = Path(args.out)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1))
        else:
            _print_calibration(result)
        return 0

    horizon = args.horizon or DEFAULT_HORIZON[args.tf]
    log(f"map {args.tf} start symbols={','.join(symbols)} horizon={horizon}")
    maps: dict[str, dict] = {}
    for sym in symbols:
        t0 = time.time()
        maps[sym] = map_symbol(sym, args.tf, horizon=horizon, k=args.k,
                               allow_network=args.network, refresh=args.refresh)
        log(f"map {args.tf} {sym} status={maps[sym].get('status')} "
            f"in {time.time() - t0:.2f}s")
    payload = {
        "schema": SCHEMA_VERSION,
        "generated_at": _iso(time.time()),
        "tf": args.tf,
        "horizon_bars": horizon,
        "horizon_hours": round(horizon * TF_SECONDS[args.tf] / 3600.0, 2),
        "symbols": maps,
    }
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    else:
        _print_map(payload)
    log(f"map {args.tf} done symbols={len(maps)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
