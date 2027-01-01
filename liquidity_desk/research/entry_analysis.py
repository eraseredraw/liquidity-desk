"""entry_analysis.py — признаки входов журнала, train/OOS-проверка фильтров и
структурных улучшений (издержки, цели/стопы, BE/трейлинг, старший ТФ).

Только исследование: ничего не торгует и не меняет журнал. Все признаки
считаются point-in-time (только бары, закрытые к моменту входа):
- ATR% и его перцентиль по трейлинг-окну баров до сигнального бара;
- тренд D1 по EMA50/EMA200 и положению закрытия в 20-дневном диапазоне,
  используя только D1-бары, закрытые до входа (time + 86400 <= entry_ts);
- сессия/час/день недели по времени входа (open следующего бара).

Train/OOS — хронологический 70/30 внутри каждой группы rule×symbol×tf
(как в desk/accuracy.py). Проверки множественных сравнений: кластер-робастные
t-тесты по дню входа + Benjamini-Hochberg FDR. Структурные варианты
пересчитываются по тем же барам (stop-first, next-open fill) и оцениваются
как парная разница к базе на тех же сделках.

CLI:
    python -m liquidity_desk.research.entry_analysis --out analysis.json
"""
from __future__ import annotations

import argparse
import bisect
import datetime as dt
import json
import math
import os
import zlib
from pathlib import Path
from typing import Any

import numpy as np

from liquidity_desk.desk import journal as journal_mod
from liquidity_desk.desk.models import finite, parse_iso, tf_seconds

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_JOURNAL = ROOT / "var" / "desk_predictions.jsonl"
DEFAULT_BARS_DIR = ROOT / "var" / "desk_cache" / "backfill"
ENV_JOURNAL = "LD_DESK_JOURNAL"
ENV_BARS = "LD_DESK_BARS_DIR"
SCHEMA_VERSION = "entry_analysis_v1"
OOS_FRACTION = 0.7
DEFAULT_RESAMPLES = 500
DEFAULT_SEED = 20270101
MIN_BUCKET_N = 20
MIN_TRAIN_BUCKET_N = 10
FDR_Q = 0.05
CLUSTER_KEY = "entry_date"

SESSIONS = ((0, 7, "asia"), (7, 13, "london"), (13, 21, "ny"), (21, 24, "off"))
DOW_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

# Пороги решений зафиксированы до прогона, не подбираются по результату.
GATES = {
    "min_train_n": 100,
    "min_oos_n": 50,
    "fdr_q": FDR_Q,
    "min_avg_r_oos": 0.0,
    "min_avg_r_train": 0.0,
    "min_delta_r": 0.05,
    "both_halves_positive": True,
    "loo_symbols_positive": True,
}

STRUCT_VARIANTS = (
    ("tp_1.0", {"tp_r": 1.0}),
    ("tp_1.25", {"tp_r": 1.25}),
    ("tp_1.5", {"tp_r": 1.5}),
    ("tp_2.5", {"tp_r": 2.5}),
    ("tp_3.0", {"tp_r": 3.0}),
    ("tp_4.0", {"tp_r": 4.0}),
    ("stop_x1.25", {"stop_mult": 1.25}),
    ("stop_x1.5", {"stop_mult": 1.5}),
    ("stop_x2.0", {"stop_mult": 2.0}),
    ("stop_x3.0", {"stop_mult": 3.0}),
    ("atrstop_1.0", {"atr_stop_mult": 1.0}),
    ("atrstop_1.5", {"atr_stop_mult": 1.5}),
    ("atrstop_2.0", {"atr_stop_mult": 2.0}),
    ("be_0.5", {"be_at": 0.5}),
    ("be_1.0", {"be_at": 1.0}),
    ("be_1.5", {"be_at": 1.5}),
    ("trail_0.5_after_1.0", {"trail_after": 1.0, "trail_dist": 0.5}),
    ("trail_1.0_after_1.5", {"trail_after": 1.5, "trail_dist": 1.0}),
    ("maker_entry", {"cost_mode": "maker_entry"}),
    ("maker_both", {"cost_mode": "maker_both"}),
    ("stop_x2.0_maker_entry", {"stop_mult": 2.0, "cost_mode": "maker_entry"}),
    ("stop_x3.0_maker_entry", {"stop_mult": 3.0, "cost_mode": "maker_entry"}),
    ("stop_x3.0_maker_both", {"stop_mult": 3.0, "cost_mode": "maker_both"}),
)

HIGHER_TF_RULES = (
    "orb_m15", "liquidity_sweep_m15", "bos_fvg_retest_m15", "ema_pullback_m15",
    "session_extreme_raid", "equal_highs_lows_sweep", "vwap_reclaim",
)


# ── базовые утилиты ─────────────────────────────────────────────────────────

def _mean(values: list[float]) -> float | None:
    vals = [float(v) for v in values if finite(v)]
    return sum(vals) / len(vals) if vals else None


def _median(values: list[float]) -> float | None:
    vals = sorted(float(v) for v in values if finite(v))
    if not vals:
        return None
    mid = len(vals) // 2
    if len(vals) % 2:
        return vals[mid]
    return (vals[mid - 1] + vals[mid]) / 2.0


def _quantile(values: list[float], q: float) -> float | None:
    vals = sorted(float(v) for v in values if finite(v))
    if not vals:
        return None
    if len(vals) == 1:
        return vals[0]
    pos = max(0.0, min(1.0, q)) * (len(vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return vals[lo]
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)


def _round(value: Any, ndigits: int = 4) -> float | None:
    if value is None or not finite(value):
        return None
    return round(float(value), ndigits)


def _session_of(hour: int) -> str:
    for start, end, name in SESSIONS:
        if start <= hour < end:
            return name
    return "off"


def _iso_from_ts(ts: float) -> str:
    return dt.datetime.fromtimestamp(float(ts), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _date_from_ts(ts: float) -> str:
    return dt.datetime.fromtimestamp(float(ts), dt.timezone.utc).strftime("%Y-%m-%d")


def _rng(key: str, seed: int = DEFAULT_SEED) -> np.random.Generator:
    return np.random.default_rng((int(seed) + zlib.crc32(key.encode("utf-8"))) % (2 ** 32))


def atr_series(bars: list[dict], period: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(bars)
    trs: list[float] = []
    for i, bar in enumerate(bars):
        hi, lo = float(bar["high"]), float(bar["low"])
        if i == 0:
            tr = hi - lo
        else:
            prev = float(bars[i - 1]["close"])
            tr = max(hi - lo, abs(hi - prev), abs(lo - prev))
        trs.append(tr)
        if len(trs) >= period:
            out[i] = sum(trs[-period:]) / period
    return out


def ema_series(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < period or period <= 0:
        return out
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    k = 2.0 / (period + 1)
    for i in range(period, len(values)):
        out[i] = values[i] * k + out[i - 1] * (1 - k)
    return out


def _clean_bars(rows: Any) -> list[dict]:
    out = []
    seen = set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            t = int(row["time"])
            o, h, lo, c = (float(row["open"]), float(row["high"]),
                           float(row["low"]), float(row["close"]))
        except (KeyError, TypeError, ValueError):
            continue
        if t <= 0 or not all(math.isfinite(v) and v > 0 for v in (o, h, lo, c)):
            continue
        if h < lo or h < max(o, c) or lo > min(o, c):
            continue
        if t in seen:
            continue
        seen.add(t)
        try:
            vol = float(row.get("volume") or 0.0)
        except (TypeError, ValueError):
            vol = 0.0
        out.append({"time": t, "open": o, "high": h, "low": lo, "close": c,
                    "volume": vol if math.isfinite(vol) and vol > 0 else 0.0})
    out.sort(key=lambda b: b["time"])
    return out


def load_bars_cache(bars_dir: str | Path, symbol: str, tf: str) -> list[dict]:
    path = Path(bars_dir) / f"{str(symbol).upper()}_{str(tf).lower()}.json"
    if not path.is_file():
        return []
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(blob, dict):
        rows = blob.get("bars") if isinstance(blob.get("bars"), list) else []
    elif isinstance(blob, list):
        rows = blob
    else:
        rows = []
    return _clean_bars(rows)


def load_journal(path: str | Path) -> list[dict]:
    try:
        latest = journal_mod.load_latest(path)
    except Exception:
        latest = {}
    if not latest:
        p = Path(path)
        latest = {}
        if p.is_file():
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict) and obj.get("id"):
                    latest[str(obj["id"])] = obj
    return list(latest.values())


def resample_bars(bars: list[dict], step_seconds: int, base_seconds: int = 900) -> list[dict]:
    """Ресемпл 15m-баров в старший ТФ с левыми метками и отбрасыванием неполных."""
    if step_seconds <= base_seconds:
        return list(bars)
    buckets: dict[int, dict] = {}
    for bar in bars:
        t = (int(bar["time"]) // step_seconds) * step_seconds
        cur = buckets.get(t)
        if cur is None:
            buckets[t] = {"time": t, "open": float(bar["open"]), "high": float(bar["high"]),
                          "low": float(bar["low"]), "close": float(bar["close"]),
                          "volume": float(bar.get("volume") or 0.0), "n": 1}
        else:
            cur["high"] = max(cur["high"], float(bar["high"]))
            cur["low"] = min(cur["low"], float(bar["low"]))
            cur["close"] = float(bar["close"])
            cur["volume"] += float(bar.get("volume") or 0.0)
            cur["n"] += 1
    expected = step_seconds // base_seconds
    out = []
    for t in sorted(buckets):
        cur = buckets[t]
        if cur["n"] < expected:
            continue
        out.append({k: cur[k] for k in ("time", "open", "high", "low", "close", "volume")})
    return out


class BarsStore:
    """Кэш баров и point-in-time контекста D1/ATR по (symbol, tf)."""

    def __init__(self, bars_dir: str | Path):
        self.bars_dir = Path(bars_dir)
        self._bars: dict[tuple[str, str], list[dict]] = {}
        self._times: dict[tuple[str, str], list[int]] = {}
        self._atr: dict[tuple[str, str], list[float | None]] = {}
        self._atr_pct: dict[tuple[str, str], list[float | None]] = {}
        self._d1: dict[str, dict] = {}

    def bars(self, symbol: str, tf: str) -> list[dict]:
        key = (str(symbol).upper(), str(tf).lower())
        if key not in self._bars:
            self._bars[key] = load_bars_cache(self.bars_dir, key[0], key[1])
            self._times[key] = [int(b["time"]) for b in self._bars[key]]
        return self._bars[key]

    def times(self, symbol: str, tf: str) -> list[int]:
        self.bars(symbol, tf)
        return self._times[(str(symbol).upper(), str(tf).lower())]

    def atr(self, symbol: str, tf: str) -> list[float | None]:
        key = (str(symbol).upper(), str(tf).lower())
        if key not in self._atr:
            self._atr[key] = atr_series(self.bars(symbol, tf), 14)
        return self._atr[key]

    def atr_pct_series(self, symbol: str, tf: str) -> list[float | None]:
        key = (str(symbol).upper(), str(tf).lower())
        if key not in self._atr_pct:
            bars = self.bars(symbol, tf)
            atr = self.atr(symbol, tf)
            self._atr_pct[key] = [
                (atr[i] / bars[i]["close"] * 100.0) if atr[i] is not None and bars[i]["close"] > 0
                else None
                for i in range(len(bars))
            ]
        return self._atr_pct[key]

    def _d1_ctx(self, symbol: str) -> dict:
        sym = str(symbol).upper()
        if sym in self._d1:
            return self._d1[sym]
        bars = self.bars(sym, "1d")
        closes = [float(b["close"]) for b in bars]
        ctx = {
            "bars": bars,
            "ema50": ema_series(closes, 50),
            "ema200": ema_series(closes, 200),
            "atr": atr_series(bars, 14),
            "known": [int(b["time"]) + 86400 for b in bars],
        }
        self._d1[sym] = ctx
        return ctx

    def d1_at(self, symbol: str, entry_ts: int) -> dict | None:
        """Тренд D1 на момент входа: только бары с time + 86400 <= entry_ts."""
        ctx = self._d1_ctx(symbol)
        j = bisect.bisect_right(ctx["known"], int(entry_ts)) - 1
        if j < 20:
            return None
        bars = ctx["bars"]
        close = float(bars[j]["close"])
        e50 = ctx["ema50"][j]
        e200 = ctx["ema200"][j]
        atr = ctx["atr"][j]
        if e50 is None:
            return None
        if close > e50 and (e200 is None or e50 > e200):
            trend = "up"
        elif close < e50 and (e200 is None or e50 < e200):
            trend = "down"
        else:
            trend = "mixed"
        hi20 = max(float(b["high"]) for b in bars[max(0, j - 19):j + 1])
        lo20 = min(float(b["low"]) for b in bars[max(0, j - 19):j + 1])
        pos = (close - lo20) / (hi20 - lo20) if hi20 > lo20 else 0.5
        don = "up" if pos > 0.5 else "down" if pos < 0.5 else "mixed"
        dist_atr = (close - e50) / atr if atr and atr > 0 else None
        return {"trend": trend, "donchian": don, "don_pos": pos,
                "dist_atr": dist_atr, "close": close, "ema50": e50,
                "ema200": e200, "atr": atr}

    def atr_percentile(self, symbol: str, tf: str, idx: int) -> float | None:
        """Перцентиль ATR% в трейлинг-окне до signal_bar включительно."""
        series = self.atr_pct_series(symbol, tf)
        if idx < 0 or idx >= len(series):
            return None
        cur = series[idx]
        if cur is None:
            return None
        window = 1920 if str(tf).lower() == "15m" else 100
        min_obs = 30 if str(tf).lower() == "15m" else 15
        start = max(0, idx - window + 1)
        vals = [v for v in series[start:idx + 1] if v is not None]
        if len(vals) < min_obs:
            return None
        return sum(1 for v in vals if v <= cur) / len(vals)


# ── признаки ────────────────────────────────────────────────────────────────

def build_features(signals: list[dict], store: BarsStore) -> list[dict]:
    records: list[dict] = []
    for sig in signals or []:
        if not isinstance(sig, dict):
            continue
        outcome = sig.get("outcome")
        if not isinstance(outcome, dict) or not finite(outcome.get("r")):
            continue
        sym = str(sig.get("symbol") or "").upper()
        tf = str(sig.get("tf") or "").lower()
        if not sym or not tf or not finite(sig.get("bar_time")):
            continue
        step = tf_seconds(tf)
        bar_time = int(sig["bar_time"])
        entry_ts = bar_time + step
        entry_dt = dt.datetime.fromtimestamp(entry_ts, dt.timezone.utc)
        entry_raw = sig.get("entry")
        inv_raw = sig.get("invalidation")
        entry = float(entry_raw.get("price")) if isinstance(entry_raw, dict) and finite(entry_raw.get("price")) else None
        stop = float(inv_raw.get("price")) if isinstance(inv_raw, dict) and finite(inv_raw.get("price")) else None
        if entry is None or stop is None or entry <= 0:
            continue
        direction = str(sig.get("direction") or "").lower()
        if direction not in ("long", "short"):
            continue
        side = 1 if direction == "long" else -1
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        ctx = sig.get("context") if isinstance(sig.get("context"), dict) else {}
        atr = float(ctx["atr"]) if finite(ctx.get("atr")) and float(ctx["atr"]) > 0 else None
        rr = sig.get("rr")
        if not finite(rr):
            targets = sig.get("targets") or []
            rr = targets[0].get("r") if targets and isinstance(targets[0], dict) else None
        rr_val = float(rr) if finite(rr) and float(rr) > 0 else None

        bars = store.bars(sym, tf)
        times = store.times(sym, tf)
        idx = bisect.bisect_left(times, bar_time)
        if idx >= len(bars) or bars[idx]["time"] != bar_time:
            idx = None
        atr_pct = atr / entry * 100.0 if atr is not None else None
        atr_pctl = store.atr_percentile(sym, tf, idx) if idx is not None else None
        gap_atr = None
        bar_range_atr = None
        if idx is not None and atr is not None:
            gap_atr = (entry - float(bars[idx]["close"])) / atr
            bar_range_atr = (float(bars[idx]["high"]) - float(bars[idx]["low"])) / atr
        risk_atr = risk / atr if atr is not None else None
        risk_pct = risk / entry * 100.0

        d1 = store.d1_at(sym, entry_ts)
        d1_trend = d1["trend"] if d1 else None
        d1_align = None
        d1_don_align = None
        if d1:
            if d1["trend"] == "up":
                d1_align = 1 if side == 1 else -1
            elif d1["trend"] == "down":
                d1_align = 1 if side == -1 else -1
            if d1["donchian"] == "up":
                d1_don_align = 1 if side == 1 else -1
            elif d1["donchian"] == "down":
                d1_don_align = 1 if side == -1 else -1

        exit_ts = None
        exit_dt = parse_iso(outcome.get("exit_at_utc"))
        if exit_dt is not None:
            exit_ts = exit_dt.timestamp()
        duration_bars = round((exit_ts - entry_ts) / step, 2) if exit_ts is not None else None
        duration_hours = (exit_ts - entry_ts) / 3600.0 if exit_ts is not None else None
        reason = outcome.get("reason")
        records.append({
            "id": sig.get("id"), "rule_id": sig.get("rule_id"), "symbol": sym, "tf": tf,
            "direction": direction, "side": side,
            "bar_time": bar_time, "entry_ts": entry_ts,
            "entry_utc": _iso_from_ts(entry_ts),
            "entry_date": _date_from_ts(entry_ts),
            "hour": entry_dt.hour, "dow": entry_dt.weekday(),
            "session": _session_of(entry_dt.hour),
            "entry": entry, "stop": stop, "risk": risk, "atr": atr,
            "atr_pct": _round(atr_pct, 6), "atr_pctl": _round(atr_pctl, 4),
            "risk_atr": _round(risk_atr, 4), "risk_pct": _round(risk_pct, 6),
            "rr": _round(rr_val, 3),
            "d1_trend": d1_trend, "d1_align": d1_align, "d1_don_align": d1_don_align,
            "d1_don_pos": _round(d1["don_pos"], 4) if d1 else None,
            "d1_dist_atr": _round(d1["dist_atr"], 4) if d1 else None,
            "gap_atr": _round(gap_atr, 4), "bar_range_atr": _round(bar_range_atr, 4),
            "duration_bars": _round(duration_bars, 2),
            "duration_hours": _round(duration_hours, 3),
            "window_bars": int(sig.get("window_bars") or 0) or None,
            "r": float(outcome["r"]),
            "gross_r": float(outcome["gross_r"]) if finite(outcome.get("gross_r")) else None,
            "cost_r": float(outcome["cost_r"]) if finite(outcome.get("cost_r")) else None,
            "mae_r": float(outcome["mae_r"]) if finite(outcome.get("mae_r")) else None,
            "mfe_r": float(outcome["mfe_r"]) if finite(outcome.get("mfe_r")) else None,
            "reason": reason, "bars_to_target": outcome.get("bars_to_target"),
            "hit": 1 if reason == "tp" else 0,
            "costs_measured": bool(outcome.get("costs_measured")),
            "costs_source": outcome.get("costs_source"),
        })
    records.sort(key=lambda r: (r["entry_ts"], str(r["id"] or "")))
    return records


def assign_split(records: list[dict], fraction: float = OOS_FRACTION) -> None:
    """Хронологический train/OOS внутри каждой группы rule×symbol×tf."""
    groups: dict[tuple, list[dict]] = {}
    for rec in records:
        groups.setdefault((rec["rule_id"], rec["symbol"], rec["tf"]), []).append(rec)
    for group in groups.values():
        group.sort(key=lambda r: (r["entry_ts"], str(r["id"] or "")))
        n = len(group)
        split_idx = max(1, int(n * fraction)) if n >= 2 else n
        for i, rec in enumerate(group):
            rec["split"] = "train" if i < split_idx else "oos"


# ── статистика ──────────────────────────────────────────────────────────────

def _betacf(a: float, b: float, x: float) -> float:
    max_iter = 200
    eps = 3.0e-12
    fpmin = 1.0e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _betai(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    front = math.exp(lbeta + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def t_two_sided_p(t: float, df: float) -> float:
    if not math.isfinite(t) or df <= 0:
        return 1.0
    return float(_betai(df / 2.0, 0.5, df / (df + t * t)))


def _clusters(records: list[dict], key: str = CLUSTER_KEY) -> list[str]:
    return [str(r.get(key) or "") for r in records]


def cluster_robust_diff(values: list[float], indicator: list[float],
                        clusters: list[str]) -> dict:
    """OLS y = a + b*indicator с кластер-робастной SE (CR1) по кластерам."""
    y = np.asarray([float(v) for v in values], dtype=float)
    x = np.asarray([float(v) for v in indicator], dtype=float)
    if len(y) < 3 or len(y) != len(x) or len(y) != len(clusters):
        return {"diff": None, "se": None, "t": None, "p": 1.0, "clusters": 0}
    if np.all(x == x[0]):
        return {"diff": None, "se": None, "t": None, "p": 1.0, "clusters": 0}
    X = np.column_stack([np.ones_like(x), x])
    xtx_inv = np.linalg.pinv(X.T @ X)
    beta = xtx_inv @ X.T @ y
    resid = y - X @ beta
    groups: dict[str, list[int]] = {}
    for i, cl in enumerate(clusters):
        groups.setdefault(cl, []).append(i)
    meat = np.zeros((2, 2), dtype=float)
    for idxs in groups.values():
        score = X[idxs].T @ resid[idxs]
        meat += np.outer(score, score)
    G = len(groups)
    n = len(y)
    k = 2
    if G < 2 or n <= k:
        return {"diff": float(beta[1]), "se": None, "t": None, "p": 1.0, "clusters": G}
    scale = (G / (G - 1.0)) * ((n - 1.0) / (n - k))
    cov = xtx_inv @ meat @ xtx_inv * scale
    se = math.sqrt(max(0.0, float(cov[1, 1])))
    if se <= 1e-12:
        return {"diff": float(beta[1]), "se": 0.0, "t": None, "p": 1.0, "clusters": G}
    t = float(beta[1]) / se
    return {"diff": float(beta[1]), "se": se, "t": t,
            "p": t_two_sided_p(t, G - 1), "clusters": G}


def cluster_robust_mean(values: list[float], clusters: list[str]) -> dict:
    """Одновыборочный тест среднего с кластер-робастной SE (CR1)."""
    y = np.asarray([float(v) for v in values], dtype=float)
    n = len(y)
    if n < 3 or len(clusters) != n:
        return {"mean": float(y.mean()) if n else None, "se": None, "t": None,
                "p": 1.0, "clusters": 0}
    mean = float(y.mean())
    groups: dict[str, list[int]] = {}
    for i, cl in enumerate(clusters):
        groups.setdefault(str(cl), []).append(i)
    G = len(groups)
    if G < 2:
        return {"mean": mean, "se": None, "t": None, "p": 1.0, "clusters": G}
    resid = y - mean
    meat = 0.0
    for idxs in groups.values():
        meat += float(np.sum(resid[idxs])) ** 2
    var = meat / (n * n) * (G / (G - 1.0))
    se = math.sqrt(max(0.0, var))
    if se <= 1e-12:
        return {"mean": mean, "se": 0.0, "t": None, "p": 1.0, "clusters": G}
    t = mean / se
    return {"mean": mean, "se": se, "t": t, "p": t_two_sided_p(t, G - 1), "clusters": G}


def bootstrap_mean_ci(values: list[float], clusters: list[str] | None = None, *,
                      resamples: int = DEFAULT_RESAMPLES, seed: int = DEFAULT_SEED,
                      key: str = "boot") -> list[float | None]:
    vals = [float(v) for v in values if finite(v)]
    n = len(vals)
    if n == 0:
        return [None, None]
    if n == 1:
        return [round(vals[0], 4), round(vals[0], 4)]
    rng = _rng(key, seed)
    if clusters is not None and len(clusters) == n:
        grouped: dict[str, list[float]] = {}
        for v, cl in zip(vals, clusters):
            grouped.setdefault(str(cl), []).append(v)
        keys = list(grouped)
        g = len(keys)
        if g >= 2:
            sums = np.asarray([sum(grouped[k]) for k in keys], dtype=float)
            counts = np.asarray([len(grouped[k]) for k in keys], dtype=float)
            chosen = rng.integers(0, g, size=(int(resamples), g))
            totals = sums[chosen].sum(axis=1)
            cnts = counts[chosen].sum(axis=1)
            valid = cnts > 0
            if np.any(valid):
                means = np.sort(totals[valid] / cnts[valid])
                lo = float(means[int(0.025 * (len(means) - 1))])
                hi = float(means[int(0.975 * (len(means) - 1))])
                return [round(lo, 4), round(hi, 4)]
    arr = np.asarray(vals, dtype=float)
    idx = rng.integers(0, n, size=(int(resamples), n))
    means = arr[idx].mean(axis=1)
    means.sort()
    lo = float(means[int(0.025 * (len(means) - 1))])
    hi = float(means[int(0.975 * (len(means) - 1))])
    return [round(lo, 4), round(hi, 4)]


def bh_fdr(pvalues: list[float]) -> list[float]:
    """Benjamini-Hochberg adjusted p-values (q-values), в исходном порядке."""
    m = len(pvalues)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: (pvalues[i], i))
    q = [0.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        val = min(running, pvalues[i] * m / rank)
        running = val
        q[i] = min(1.0, max(0.0, val))
    return q


def _rankdata(values: list[float]) -> np.ndarray:
    arr = np.asarray(values, dtype=float)
    order = np.argsort(arr, kind="mergesort")
    ranks = np.empty(len(arr), dtype=float)
    sorted_vals = arr[order]
    i = 0
    n = len(arr)
    while i < n:
        j = i + 1
        while j < n and sorted_vals[j] == sorted_vals[i]:
            j += 1
        avg_rank = (i + j - 1) / 2.0 + 1.0
        ranks[order[i:j]] = avg_rank
        i = j
    return ranks


def cluster_robust_spearman(xs: list[float], ys: list[float],
                            clusters: list[str]) -> dict:
    pairs = [(float(x), float(y), str(c)) for x, y, c in zip(xs, ys, clusters)
             if finite(x) and finite(y)]
    n = len(pairs)
    if n < 10:
        return {"rho": None, "p": 1.0, "n": n, "clusters": 0}
    x = _rankdata([p[0] for p in pairs])
    y = _rankdata([p[1] for p in pairs])
    if np.std(x) <= 1e-12 or np.std(y) <= 1e-12:
        return {"rho": None, "p": 1.0, "n": n, "clusters": 0}
    xz = (x - x.mean()) / x.std()
    yz = (y - y.mean()) / y.std()
    res = cluster_robust_diff(yz.tolist(), xz.tolist(), [p[2] for p in pairs])
    rho = float(np.corrcoef(x, y)[0, 1])
    return {"rho": round(rho, 4), "p": res["p"], "n": n,
            "clusters": res["clusters"], "t": res["t"]}


# ── срезы и модели ──────────────────────────────────────────────────────────

def _subset_metrics(records: list[dict], key: str = "boot") -> dict:
    rs = [r["r"] for r in records if finite(r.get("r"))]
    n = len(rs)
    if not n:
        return {"n": 0, "hit": None, "avg_r_net": None, "avg_gross_r": None,
                "avg_cost_r": None, "ci95": [None, None], "median_r": None,
                "sum_r": 0.0, "low_sample": True}
    clusters = _clusters(records)
    ci = bootstrap_mean_ci(rs, clusters, key=key)
    return {
        "n": n,
        "hit": _round(sum(r["hit"] for r in records) / n),
        "avg_r_net": _round(_mean(rs)),
        "avg_gross_r": _round(_mean([r["gross_r"] for r in records])),
        "avg_cost_r": _round(_mean([r["cost_r"] for r in records])),
        "ci95": ci,
        "median_r": _round(_median(rs)),
        "sum_r": _round(sum(rs), 2),
        "low_sample": n < MIN_BUCKET_N,
    }


def _split_metrics(records: list[dict]) -> dict:
    train = [r for r in records if r.get("split") == "train"]
    oos = [r for r in records if r.get("split") == "oos"]
    return {
        "all": _subset_metrics(records),
        "train": _subset_metrics(train, key="train"),
        "oos": _subset_metrics(oos, key="oos"),
    }


BUCKET_FEATURES: dict[str, tuple[str, Any]] = {
    "rule_id": ("rule", lambda r: r.get("rule_id")),
    "symbol": ("symbol", lambda r: r.get("symbol")),
    "tf": ("tf", lambda r: r.get("tf")),
    "direction": ("direction", lambda r: r.get("direction")),
    "session": ("session", lambda r: r.get("session")),
    "dow": ("dow", lambda r: DOW_NAMES[r["dow"]] if r.get("dow") is not None else None),
    "hour_utc": ("hour", lambda r: f"{int(r['hour']):02d}" if r.get("hour") is not None else None),
    "atr_pctl_bucket": ("atr_percentile_bucket", lambda r: _atr_pctl_bucket(r.get("atr_pctl"))),
    "risk_atr_bucket": ("risk_atr_bucket", lambda r: _risk_atr_bucket(r.get("risk_atr"))),
    "rr_bucket": ("rr", lambda r: f"{float(r['rr']):g}R" if r.get("rr") is not None else None),
    "d1_align": ("d1_trend_alignment", lambda r: None if r.get("d1_align") is None else str(r["d1_align"])),
    "d1_donchian_align": ("d1_donchian_alignment",
                          lambda r: None if r.get("d1_don_align") is None else str(r["d1_don_align"])),
    "d1_trend": ("d1_trend", lambda r: r.get("d1_trend")),
    "duration_bucket": ("duration_bucket", lambda r: _duration_bucket(r)),
}

NUMERIC_FEATURES: dict[str, str] = {
    "atr_pct": "atr_pct",
    "atr_pctl": "atr_pctl",
    "risk_atr": "risk_atr",
    "risk_pct": "risk_pct",
    "rr": "rr",
    "d1_don_pos": "d1_don_pos",
    "d1_dist_atr": "d1_dist_atr",
    "gap_atr": "gap_atr",
    "bar_range_atr": "bar_range_atr",
    "duration_bars": "duration_bars",
}


def _atr_pctl_bucket(value: float | None) -> str | None:
    if value is None:
        return None
    if value < 1.0 / 3.0:
        return "low"
    if value > 2.0 / 3.0:
        return "high"
    return "mid"


def _risk_atr_bucket(value: float | None) -> str | None:
    if value is None:
        return None
    if value < 0.5:
        return "narrow<0.5atr"
    if value < 1.0:
        return "mid0.5-1atr"
    return "wide>=1atr"


def _duration_bucket(rec: dict) -> str | None:
    bars = rec.get("duration_bars")
    window = rec.get("window_bars")
    if bars is None or not window:
        return None
    frac = float(bars) / float(window)
    if frac < 0.25:
        return "fast<25%"
    if frac <= 0.75:
        return "mid25-75%"
    return "slow>75%"


def analyze_univariate(records: list[dict]) -> dict:
    """Одномерные срезы: bucket vs complement, кластер-робастный тест на train,
    BH-FDR по всем тестам, OOS-эффект и стабильность."""
    tests: list[dict] = []
    slices: dict[str, dict] = {}
    for feature, (label, fn) in BUCKET_FEATURES.items():
        buckets: dict[str, list[dict]] = {}
        for rec in records:
            key = fn(rec)
            if key is None:
                continue
            buckets.setdefault(str(key), []).append(rec)
        slices[feature] = {}
        for bucket, bucket_recs in sorted(buckets.items()):
            if len(bucket_recs) < MIN_BUCKET_N:
                continue
            train_in = [r for r in bucket_recs if r.get("split") == "train"]
            train_out = [r for r in records if r.get("split") == "train"
                         and fn(r) is not None and str(fn(r)) != bucket]
            oos_in = [r for r in bucket_recs if r.get("split") == "oos"]
            oos_out = [r for r in records if r.get("split") == "oos"
                       and fn(r) is not None and str(fn(r)) != bucket]
            metrics = _split_metrics(bucket_recs)
            slices[feature][bucket] = {
                **metrics,
                "feature_label": label,
                "actionable": feature not in ("duration_bucket",),
            }
            if len(train_in) < MIN_TRAIN_BUCKET_N or len(train_out) < MIN_TRAIN_BUCKET_N:
                continue
            y_train = [r["r"] for r in train_in + train_out]
            ind_train = [1.0] * len(train_in) + [0.0] * len(train_out)
            clusters = _clusters(train_in + train_out)
            test = cluster_robust_diff(y_train, ind_train, clusters)
            oos_in_avg = _mean([r["r"] for r in oos_in]) if oos_in else None
            oos_out_avg = _mean([r["r"] for r in oos_out]) if oos_out else None
            tests.append({
                "family": "univariate_slice",
                "feature": feature,
                "feature_label": label,
                "bucket": bucket,
                "actionable": feature not in ("duration_bucket",),
                "train_n": len(train_in),
                "train_out_n": len(train_out),
                "train_avg_r": _round(_mean([r["r"] for r in train_in])),
                "train_out_avg_r": _round(_mean([r["r"] for r in train_out])),
                "train_diff_r": _round(test["diff"]),
                "train_se": _round(test["se"]),
                "train_t": _round(test["t"], 3),
                "train_p": test["p"],
                "clusters": test["clusters"],
                "oos_n": len(oos_in),
                "oos_avg_r": _round(oos_in_avg),
                "oos_out_avg_r": _round(oos_out_avg),
                "oos_diff_r": _round(oos_in_avg - oos_out_avg)
                if oos_in_avg is not None and oos_out_avg is not None else None,
                "oos_hit": _round(sum(r["hit"] for r in oos_in) / len(oos_in)) if oos_in else None,
                "low_sample": len(bucket_recs) < MIN_BUCKET_N or len(oos_in) < 10,
            })
    numeric: dict[str, dict] = {}
    for feature, field in NUMERIC_FEATURES.items():
        train = [r for r in records if r.get("split") == "train"]
        oos = [r for r in records if r.get("split") == "oos"]
        tr = cluster_robust_spearman(
            [r.get(field) for r in train], [r.get("r") for r in train], _clusters(train))
        oo = cluster_robust_spearman(
            [r.get(field) for r in oos], [r.get("r") for r in oos], _clusters(oos))
        numeric[feature] = {
            "label": field,
            "actionable": feature != "duration_bars",
            "train_rho": tr["rho"], "train_p": tr["p"], "train_n": tr["n"],
            "oos_rho": oo["rho"], "oos_p": oo["p"], "oos_n": oo["n"],
        }
        if tr["rho"] is not None:
            tests.append({
                "family": "univariate_numeric",
                "feature": feature,
                "feature_label": field,
                "bucket": "spearman",
                "actionable": feature != "duration_bars",
                "train_n": tr["n"],
                "train_diff_r": tr["rho"],
                "train_p": tr["p"],
                "clusters": tr["clusters"],
                "oos_n": oo["n"],
                "oos_diff_r": oo["rho"],
                "low_sample": tr["n"] < MIN_BUCKET_N,
            })
    # BH-FDR по всем одномерным тестам
    pvals = [t["train_p"] for t in tests]
    qvals = bh_fdr(pvals)
    for test, q in zip(tests, qvals):
        test["train_q"] = round(float(q), 6)
    return {"tests": tests, "slices": slices, "numeric": numeric,
            "family_size": len(tests)}


def _design_matrix(records: list[dict], stats: dict | None = None) -> tuple[np.ndarray, list[str], dict]:
    rules = sorted({str(r.get("rule_id")) for r in records})
    sessions = sorted({str(r.get("session")) for r in records})
    names = ["side", "atr_pct", "atr_pctl", "risk_atr", "risk_pct", "rr",
             "d1_don_pos", "d1_dist_atr", "gap_atr", "bar_range_atr",
             "hour_sin", "hour_cos", "dow"]
    names += [f"rule_{r}" for r in rules[1:]]
    names += [f"session_{s}" for s in sessions[1:]]
    raw_cols = {
        "side": [float(r.get("side") or 0) for r in records],
        "atr_pct": [r.get("atr_pct") for r in records],
        "atr_pctl": [r.get("atr_pctl") for r in records],
        "risk_atr": [r.get("risk_atr") for r in records],
        "risk_pct": [r.get("risk_pct") for r in records],
        "rr": [r.get("rr") for r in records],
        "d1_don_pos": [r.get("d1_don_pos") for r in records],
        "d1_dist_atr": [r.get("d1_dist_atr") for r in records],
        "gap_atr": [r.get("gap_atr") for r in records],
        "bar_range_atr": [r.get("bar_range_atr") for r in records],
        "hour_sin": [math.sin(2 * math.pi * (r.get("hour") or 0) / 24.0) for r in records],
        "hour_cos": [math.cos(2 * math.pi * (r.get("hour") or 0) / 24.0) for r in records],
        "dow": [float(r.get("dow") or 0) for r in records],
    }
    for rule in rules[1:]:
        raw_cols[f"rule_{rule}"] = [1.0 if r.get("rule_id") == rule else 0.0 for r in records]
    for sess in sessions[1:]:
        raw_cols[f"session_{sess}"] = [1.0 if r.get("session") == sess else 0.0 for r in records]
    if stats is None:
        stats = {}
    matrix = np.zeros((len(records), len(names)), dtype=float)
    for j, name in enumerate(names):
        col = np.asarray([float(v) if finite(v) else np.nan for v in raw_cols[name]], dtype=float)
        if name not in stats:
            med = float(np.nanmedian(col)) if np.any(np.isfinite(col)) else 0.0
            filled = np.where(np.isfinite(col), col, med)
            mean = float(np.mean(filled))
            std = float(np.std(filled))
            stats[name] = {"median": med, "mean": mean, "std": std if std > 1e-12 else 1.0}
        s = stats[name]
        col = np.where(np.isfinite(col), col, s["median"])
        if name not in ("side",) and not name.startswith("rule_") and not name.startswith("session_"):
            col = (col - s["mean"]) / s["std"]
        matrix[:, j] = col
    return matrix, names, stats


def analyze_model(records: list[dict]) -> dict:
    """Ridge-регрессия на r_net и логистическая на hit: train -> OOS, без продакшна."""
    train = [r for r in records if r.get("split") == "train"]
    oos = [r for r in records if r.get("split") == "oos"]
    if len(train) < 50 or len(oos) < 20:
        return {"available": False, "reason": "мало строк"}
    stats: dict = {}
    X_tr, names, stats = _design_matrix(train, stats=None)
    X_oo, _, _ = _design_matrix(oos, stats=stats)
    y_tr = np.asarray([r["r"] for r in train], dtype=float)
    y_oo = np.asarray([r["r"] for r in oos], dtype=float)
    Xb_tr = np.column_stack([np.ones(len(train)), X_tr])
    Xb_oo = np.column_stack([np.ones(len(oos)), X_oo])
    alpha = 10.0
    reg = np.eye(Xb_tr.shape[1]) * alpha
    reg[0, 0] = 0.0
    coef = np.linalg.solve(Xb_tr.T @ Xb_tr + reg, Xb_tr.T @ y_tr)
    pred_tr = Xb_tr @ coef
    pred_oo = Xb_oo @ coef
    sst_oo = float(np.sum((y_oo - y_oo.mean()) ** 2))
    r2_oo = 1.0 - float(np.sum((y_oo - pred_oo) ** 2)) / sst_oo if sst_oo > 0 else None
    sst_tr = float(np.sum((y_tr - y_tr.mean()) ** 2))
    r2_tr = 1.0 - float(np.sum((y_tr - pred_tr) ** 2)) / sst_tr if sst_tr > 0 else None
    ic_oo = cluster_robust_spearman(pred_oo.tolist(), y_oo.tolist(), _clusters(oos))
    coefs = sorted(
        [{"feature": name, "coef": round(float(c), 5)}
         for name, c in zip(["intercept"] + names, coef) if name != "intercept"],
        key=lambda x: abs(x["coef"]), reverse=True)

    # логистическая регрессия на hit (tp) с L2, IRLS
    h_tr = np.asarray([r["hit"] for r in train], dtype=float)
    h_oo = np.asarray([r["hit"] for r in oos], dtype=float)
    w = np.zeros(Xb_tr.shape[1], dtype=float)
    for _ in range(25):
        logits = np.clip(Xb_tr @ w, -30, 30)
        p = 1.0 / (1.0 + np.exp(-logits))
        grad = Xb_tr.T @ (p - h_tr) + alpha * np.r_[0.0, w[1:]]
        weights = p * (1.0 - p) + 1e-6
        hess = Xb_tr.T @ (Xb_tr * weights[:, None]) + alpha * np.eye(Xb_tr.shape[1])
        hess[0, 0] -= alpha
        step = np.linalg.solve(hess, grad)
        w -= step
        if float(np.max(np.abs(step))) < 1e-8:
            break
    p_oo = 1.0 / (1.0 + np.exp(-np.clip(Xb_oo @ w, -30, 30)))
    base_rate = float(h_tr.mean()) if len(h_tr) else 0.0
    brier = float(np.mean((p_oo - h_oo) ** 2))
    brier_base = float(np.mean((base_rate - h_oo) ** 2))
    return {
        "available": True,
        "ridge": {
            "alpha": alpha, "train_n": len(train), "oos_n": len(oos),
            "train_r2": _round(r2_tr), "oos_r2": _round(r2_oo),
            "oos_ic": ic_oo["rho"], "oos_ic_p": ic_oo["p"],
            "top_coefs": coefs[:10],
        },
        "logistic_hit": {
            "train_hit_rate": _round(base_rate),
            "oos_auc": _round(_auc(p_oo.tolist(), h_oo.tolist())),
            "oos_brier": _round(brier), "oos_brier_baseline": _round(brier_base),
        },
    }


def _auc(scores: list[float], labels: list[float]) -> float | None:
    pairs = [(s, y) for s, y in zip(scores, labels) if finite(s) and finite(y)]
    if not pairs:
        return None
    pos = [s for s, y in pairs if y >= 0.5]
    neg = [s for s, y in pairs if y < 0.5]
    if not pos or not neg:
        return None
    ranks = _rankdata([s for s, _ in pairs])
    # ранги для positives
    pos_idx = [i for i, (_, y) in enumerate(pairs) if y >= 0.5]
    n_pos, n_neg = len(pos), len(neg)
    rank_sum = float(sum(ranks[i] for i in pos_idx))
    return (rank_sum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


# ── издержки и структурные варианты ─────────────────────────────────────────

def _cost_params(store: BarsStore) -> dict[str, dict]:
    try:
        from liquidity_desk.core import costs as costs_mod
    except Exception:
        return {}
    out = {}
    for sym in ("AUDUSD", "BTCUSD", "DAX", "EURJPY", "EURUSD", "GBPJPY",
                "GBPUSD", "USDCHF", "USDJPY", "XAUUSD"):
        try:
            out[sym] = dict(costs_mod.symbol_costs(sym))
        except Exception:
            continue
    return out


def analyze_costs(records: list[dict], cost_params: dict[str, dict]) -> dict:
    overall = _subset_metrics(records)
    cost_vals = [r["cost_r"] for r in records if finite(r.get("cost_r"))]
    gross_vals = [r["gross_r"] for r in records if finite(r.get("gross_r"))]
    thresholds = {f">{t:g}R": sum(1 for c in cost_vals if c > t) for t in (0.1, 0.2, 0.3, 0.4, 0.5)}
    by_rule: dict[str, dict] = {}
    for rule in sorted({r["rule_id"] for r in records}):
        recs = [r for r in records if r["rule_id"] == rule]
        rr = _mean([r["rr"] for r in recs])
        cost = _mean([r["cost_r"] for r in recs])
        hit = sum(r["hit"] for r in recs) / len(recs) if recs else None
        required = ((1.0 + cost) / (1.0 + rr)) if rr and cost is not None else None
        by_rule[rule] = {
            **_subset_metrics(recs, key=f"cost_rule_{rule}"),
            "rr": _round(rr),
            "avg_cost_r": _round(cost),
            "median_cost_r": _round(_median([r["cost_r"] for r in recs])),
            "required_hit_rate": _round(required),
            "hit_rate": _round(hit),
            "edge_vs_required": _round(hit - required) if hit is not None and required is not None else None,
            "share_cost_above_0.2r": _round(sum(1 for r in recs if (r.get("cost_r") or 0) > 0.2) / len(recs)),
        }
    by_symbol: dict[str, dict] = {}
    for sym in sorted({r["symbol"] for r in records}):
        recs = [r for r in records if r["symbol"] == sym]
        by_symbol[sym] = {
            **_subset_metrics(recs, key=f"cost_sym_{sym}"),
            "avg_cost_r": _round(_mean([r["cost_r"] for r in recs])),
            "median_cost_r": _round(_median([r["cost_r"] for r in recs])),
            "costs_measured": bool(recs and all(r.get("costs_measured") for r in recs)),
            "costs_source": recs[0].get("costs_source") if recs else None,
        }
    by_tf: dict[str, dict] = {}
    for tf in sorted({r["tf"] for r in records}):
        recs = [r for r in records if r["tf"] == tf]
        by_tf[tf] = {**_subset_metrics(recs, key=f"cost_tf_{tf}"),
                     "avg_cost_r": _round(_mean([r["cost_r"] for r in recs]))}
    symbols_with_cost = sorted({r["symbol"] for r in records})
    maker_entry_factor = {}
    maker_both_factor = {}
    for sym in symbols_with_cost:
        p = cost_params.get(sym) or {}
        total = float(p.get("spread_pct") or 0) + float(p.get("commission_pct") or 0) + float(p.get("swap_pct_per_day") or 0) + float(p.get("slippage_pct") or 0)
        if total <= 0:
            maker_entry_factor[sym] = 1.0
            maker_both_factor[sym] = 1.0
            continue
        saved_entry = float(p.get("commission_pct") or 0) * 0.5
        saved_both = saved_entry + float(p.get("spread_pct") or 0) * 0.5
        maker_entry_factor[sym] = max(0.0, (total - saved_entry) / total)
        maker_both_factor[sym] = max(0.0, (total - saved_both) / total)
    return {
        "overall": overall,
        "avg_cost_r": _round(_mean(cost_vals)),
        "avg_gross_r": _round(_mean(gross_vals)),
        "sum_cost_r": _round(sum(cost_vals), 2),
        "sum_gross_r": _round(sum(gross_vals), 2),
        "cost_thresholds": thresholds,
        "structurally_unprofitable": {
            "net_le_zero": sum(1 for r in records if r["r"] <= 0),
            "gross_le_zero": sum(1 for r in records if (r.get("gross_r") or 0) <= 0),
            "gross_positive_but_net_negative": sum(
                1 for r in records if (r.get("gross_r") or 0) > 0 and r["r"] <= 0),
        },
        "by_rule": by_rule, "by_symbol": by_symbol, "by_tf": by_tf,
        "maker_entry_cost_factor": {k: _round(v, 4) for k, v in maker_entry_factor.items()},
        "maker_both_cost_factor": {k: _round(v, 4) for k, v in maker_both_factor.items()},
    }


def _simulate(bars: list[dict], bar_time: int, step: int, entry: float, stop: float,
              side: int, tp_r: float, window: int, *,
              stop_mult: float = 1.0, atr_stop_mult: float | None = None,
              atr: float | None = None, be_at: float | None = None,
              trail_after: float | None = None,
              trail_dist: float | None = None,
              start: int | None = None) -> dict | None:
    if start is None:
        times = [int(b["time"]) for b in bars]
        start = bisect.bisect_right(times, int(bar_time))
    if start >= len(bars) or window <= 0:
        return None
    risk = abs(entry - stop)
    if not finite(risk) or risk <= 0:
        return None
    if atr_stop_mult is not None and atr is not None and atr > 0:
        risk = float(atr_stop_mult) * float(atr)
        stop_price = entry - side * risk
    else:
        risk = risk * float(stop_mult)
        stop_price = entry - side * risk
    if risk <= 0:
        return None
    target = entry + side * float(tp_r) * risk
    future = bars[start:start + int(window)]
    if not future:
        return None
    mfe = 0.0
    mae = 0.0
    cur_stop = stop_price
    be_done = False
    exit_price = None
    exit_ts = None
    reason = None
    for idx, bar in enumerate(future):
        if side == 1:
            mfe = max(mfe, (bar["high"] - entry) / risk)
            mae = min(mae, (bar["low"] - entry) / risk)
            hit_stop = bar["low"] <= cur_stop
            hit_tp = bar["high"] >= target
        else:
            mfe = max(mfe, (entry - bar["low"]) / risk)
            mae = min(mae, (entry - bar["high"]) / risk)
            hit_stop = bar["high"] >= cur_stop
            hit_tp = bar["low"] <= target
        if hit_stop:
            exit_price = cur_stop
            exit_ts = int(bar["time"]) + step
            reason = "sl" if cur_stop == stop_price else ("be" if be_done and cur_stop == entry else "trail")
            break
        if hit_tp:
            exit_price = target
            exit_ts = int(bar["time"]) + step
            reason = "tp"
            break
        if be_at is not None and not be_done and mfe >= float(be_at):
            be_done = True
            cur_stop = max(cur_stop, entry) if side == 1 else min(cur_stop, entry)
        if trail_after is not None and trail_dist is not None and mfe >= float(trail_after):
            cand = entry + side * (mfe - float(trail_dist)) * risk
            cur_stop = max(cur_stop, cand) if side == 1 else min(cur_stop, cand)
    if exit_price is None:
        if len(future) < int(window):
            return None
        last = future[-1]
        exit_price = float(last["close"])
        exit_ts = int(last["time"]) + step
        reason = "timeout"
    gross = (exit_price - entry) * side / risk
    days = max(0.0, (exit_ts - (int(bar_time) + step)) / 86400.0)
    return {"gross_r": gross, "exit_ts": exit_ts, "reason": reason,
            "mfe_r": mfe, "mae_r": mae, "days": days, "risk": risk}


def _variant_cost(record: dict, days: float, risk: float, cost_params: dict[str, dict],
                  cost_mode: str | None) -> float:
    p = cost_params.get(record["symbol"]) or {}
    total = (float(p.get("spread_pct") or 0) + float(p.get("commission_pct") or 0)
             + float(p.get("swap_pct_per_day") or 0) * max(0.0, days)
             + float(p.get("slippage_pct") or 0))
    entry = float(record["entry"])
    if cost_mode == "maker_entry":
        total -= float(p.get("commission_pct") or 0) * 0.5
    elif cost_mode == "maker_both":
        total -= float(p.get("commission_pct") or 0) * 0.5
        total -= float(p.get("spread_pct") or 0) * 0.5
    total = max(0.0, total)
    return abs(entry) * total / risk if risk > 0 else 0.0


def _run_variant(records: list[dict], store: BarsStore, cost_params: dict[str, dict],
                 variant: str, kwargs: dict) -> list[dict]:
    rows = []
    start_cache: dict[tuple[str, str], tuple[list[int], list[dict]]] = {}
    for rec in records:
        key = (rec["symbol"], rec["tf"])
        if key not in start_cache:
            bars = store.bars(rec["symbol"], rec["tf"])
            start_cache[key] = (store.times(rec["symbol"], rec["tf"]), bars)
        times, bars = start_cache[key]
        if not bars:
            continue
        step = tf_seconds(rec["tf"])
        window = int(rec.get("window_bars") or 32)
        tp_r = float(kwargs.get("tp_r") if kwargs.get("tp_r") is not None else (rec.get("rr") or 2.0))
        sim = _simulate(
            bars, rec["bar_time"], step, float(rec["entry"]), float(rec["stop"]),
            int(rec["side"]), tp_r, window,
            stop_mult=float(kwargs.get("stop_mult") or 1.0),
            atr_stop_mult=kwargs.get("atr_stop_mult"),
            atr=rec.get("atr"),
            be_at=kwargs.get("be_at"),
            trail_after=kwargs.get("trail_after"),
            trail_dist=kwargs.get("trail_dist"),
            start=bisect.bisect_right(times, int(rec["bar_time"])),
        )
        if sim is None:
            continue
        cost = _variant_cost(rec, sim["days"], sim["risk"], cost_params, kwargs.get("cost_mode"))
        rows.append({
            "id": rec["id"], "rule_id": rec["rule_id"], "symbol": rec["symbol"],
            "tf": rec["tf"], "entry_ts": rec["entry_ts"], "entry_date": rec["entry_date"],
            "split": rec.get("split"),
            "r": round(sim["gross_r"] - cost, 4),
            "gross_r": round(sim["gross_r"], 4), "cost_r": round(cost, 4),
            "reason": sim["reason"], "hit": 1 if sim["reason"] == "tp" else 0,
        })
    return rows


def _paired_delta(base_rows: list[dict], var_rows: list[dict]) -> dict:
    base = {r["id"]: r for r in base_rows}
    pairs = [(base[r["id"]]["r"], r["r"], r) for r in var_rows if r["id"] in base]
    if not pairs:
        return {"n": 0, "delta": None, "p": 1.0, "clusters": 0}
    train = [p for p in pairs if p[2].get("split") == "train"]
    oos = [p for p in pairs if p[2].get("split") == "oos"]
    train_res = cluster_robust_mean(
        [p[1] - p[0] for p in train], [p[2]["entry_date"] for p in train]
    ) if len(train) >= 3 else {"mean": None, "p": 1.0, "clusters": 0}
    oos_delta = _mean([p[1] - p[0] for p in oos]) if oos else None
    return {
        "n": len(pairs),
        "delta": _round(_mean([p[1] - p[0] for p in pairs])),
        "train_delta": _round(_mean([p[1] - p[0] for p in train])) if train else None,
        "train_p": train_res["p"], "train_t": _round(train_res.get("t"), 3),
        "clusters": train_res.get("clusters", 0),
        "oos_delta": _round(oos_delta),
        "oos_n": len(oos),
    }


def _stability(rows: list[dict], *, value_key: str = "r", min_symbol_n: int = 10) -> dict:
    ordered = sorted(rows, key=lambda r: (r.get("entry_ts") or 0, str(r.get("id") or "")))
    n = len(ordered)
    half = n // 2
    halves = [ordered[:half], ordered[half:]] if n >= 2 else [ordered]
    half_means = [_round(_mean([r[value_key] for r in h])) for h in halves]
    by_symbol: dict[str, list[float]] = {}
    for r in rows:
        by_symbol.setdefault(r["symbol"], []).append(r[value_key])
    loo_positive = True
    for sym in by_symbol:
        rest = [v for s, vals in by_symbol.items() if s != sym for v in vals]
        if _mean(rest) is None or _mean(rest) <= 0:
            loo_positive = False
            break
    sym_breadth = None
    syms_with_n = {s: vals for s, vals in by_symbol.items() if len(vals) >= min_symbol_n}
    if syms_with_n:
        sym_breadth = round(sum(1 for vals in syms_with_n.values() if _mean(vals) > 0) / len(syms_with_n), 4)
    return {
        "halves_avg_r": half_means,
        "both_halves_positive": bool(len(half_means) == 2 and all(h is not None and h > 0 for h in half_means)),
        "loo_symbols_positive": bool(loo_positive),
        "symbol_breadth_positive": sym_breadth,
        "symbols_with_n": len(syms_with_n),
    }


def _gate_verdict(*, train_n: int, oos_n: int, train_avg: float | None,
                  oos_avg: float | None, oos_ci_low: float | None,
                  train_q: float | None, delta_train: float | None,
                  delta_oos: float | None, stability: dict | None,
                  min_delta: float | None = None) -> dict:
    gates = dict(GATES)
    if min_delta is not None:
        gates["min_delta_r"] = min_delta
    reasons = []
    if train_n < gates["min_train_n"]:
        reasons.append(f"train n={train_n} < {gates['min_train_n']}")
    if oos_n < gates["min_oos_n"]:
        reasons.append(f"OOS n={oos_n} < {gates['min_oos_n']}")
    if train_avg is None or train_avg <= gates["min_avg_r_train"]:
        reasons.append(f"train avg_r={train_avg} <= 0")
    if oos_avg is None or oos_avg <= gates["min_avg_r_oos"]:
        reasons.append(f"OOS avg_r={oos_avg} <= 0")
    if train_q is not None and train_q > gates["fdr_q"]:
        reasons.append(f"FDR q={train_q} > {gates['fdr_q']}")
    if delta_train is not None and delta_train <= 0:
        reasons.append(f"train delta<=0 ({delta_train})")
    elif delta_train is not None and delta_train < gates["min_delta_r"]:
        reasons.append(f"train delta={delta_train} < {gates['min_delta_r']}")
    if delta_oos is not None and delta_oos <= 0:
        reasons.append(f"OOS delta={delta_oos} <= 0")
    if oos_ci_low is not None and oos_ci_low <= 0:
        reasons.append(f"OOS CI low={oos_ci_low} <= 0")
    if stability:
        if gates["both_halves_positive"] and not stability.get("both_halves_positive"):
            reasons.append("не обе половины OOS положительны")
        if gates["loo_symbols_positive"] and not stability.get("loo_symbols_positive"):
            reasons.append("leave-one-symbol-out уходит <= 0")
    if not reasons:
        return {"verdict": "внедрять", "reasons": []}
    hard = ("train avg_r", "OOS avg_r", "OOS delta", "OOS CI low",
            "не обе половины", "leave-one-symbol-out", "train delta<=0")
    if any(any(r.startswith(h) for h in hard) for r in reasons):
        return {"verdict": "отклонить", "reasons": reasons}
    return {"verdict": "проверить в форварде", "reasons": reasons}


def analyze_structural(records: list[dict], store: BarsStore,
                       cost_params: dict[str, dict]) -> dict:
    base_rows = _run_variant(records, store, cost_params, "base", {})
    by_id = {r["id"]: r for r in records}
    base_mismatch = 0
    for row in base_rows:
        rec = by_id.get(row["id"])
        if rec and abs(row["r"] - rec["r"]) > 0.02:
            base_mismatch += 1
    variant_tests: list[dict] = []
    results: dict[str, dict] = {}
    scopes: list[tuple[str, list[dict]]] = [("all", records)]
    for rule in sorted({r["rule_id"] for r in records}):
        scopes.append((rule, [r for r in records if r["rule_id"] == rule]))
    for variant, kwargs in STRUCT_VARIANTS:
        rows = _run_variant(records, store, cost_params, variant, kwargs)
        base_subset = base_rows
        delta = _paired_delta(base_rows, rows)
        metrics = _split_metrics(rows)
        results[variant] = {
            "kwargs": kwargs,
            "all": metrics,
            "delta_vs_base": delta,
            "by_rule": {},
        }
        # per-scope tests for FDR
        for scope, scope_recs in scopes:
            if scope == "all":
                scope_rows = rows
                scope_base = base_rows
            else:
                ids = {r["id"] for r in scope_recs}
                scope_rows = [r for r in rows if r["id"] in ids]
                scope_base = [r for r in base_rows if r["id"] in ids]
            if len(scope_rows) < MIN_BUCKET_N:
                continue
            scope_delta = _paired_delta(scope_base, scope_rows)
            scope_metrics = _split_metrics(scope_rows)
            tr = [r for r in scope_rows if r.get("split") == "train"]
            oo = [r for r in scope_rows if r.get("split") == "oos"]
            p_delta = scope_delta.get("train_p", 1.0)
            variant_tests.append({
                "family": "structural_variant",
                "variant": variant,
                "scope": scope,
                "train_n": len(tr),
                "oos_n": len(oo),
                "train_avg_r": _round(_mean([r["r"] for r in tr])) if tr else None,
                "oos_avg_r": _round(_mean([r["r"] for r in oo])) if oo else None,
                "all_avg_r": scope_metrics["all"]["avg_r_net"],
                "oos_ci95": scope_metrics["oos"]["ci95"],
                "train_delta": scope_delta.get("train_delta"),
                "oos_delta": scope_delta.get("oos_delta"),
                "train_p": p_delta,
                "clusters": scope_delta.get("clusters", 0),
                "low_sample": len(scope_rows) < 50 or len(oo) < 20,
            })
            if scope != "all":
                results[variant]["by_rule"][scope] = {
                    "all": scope_metrics["all"],
                    "train": scope_metrics["train"],
                    "oos": scope_metrics["oos"],
                    "delta_vs_base": scope_delta,
                    "stability_all": _stability(scope_rows),
                    "stability_oos": _stability(
                        [r for r in scope_rows if r.get("split") == "oos"]),
                }
        # stability for all-trade variant
        results[variant]["stability_oos"] = _stability(
            [r for r in rows if r.get("split") == "oos"])
        results[variant]["stability_all"] = _stability(rows)
    qvals = bh_fdr([t["train_p"] for t in variant_tests])
    for test, q in zip(variant_tests, qvals):
        test["train_q"] = round(float(q), 6)
        q_by = {(test["variant"], test["scope"]): test["train_q"]}
        if test["scope"] == "all":
            results[test["variant"]]["train_q"] = test["train_q"]
        else:
            if test["scope"] in results[test["variant"]]["by_rule"]:
                results[test["variant"]]["by_rule"][test["scope"]]["train_q"] = test["train_q"]
    # вердикты по вариантам (scope=all и по правилам с n>=100)
    for variant in results:
        res = results[variant]
        q_all = res.get("train_q")
        allm = res["all"]
        delta = res["delta_vs_base"]
        verdict = _gate_verdict(
            train_n=allm["train"]["n"], oos_n=allm["oos"]["n"],
            train_avg=allm["train"]["avg_r_net"], oos_avg=allm["oos"]["avg_r_net"],
            oos_ci_low=allm["oos"]["ci95"][0], train_q=q_all,
            delta_train=delta.get("train_delta"), delta_oos=delta.get("oos_delta"),
            stability={"both_halves_positive": res["stability_all"]["both_halves_positive"],
                       "loo_symbols_positive": res["stability_all"]["loo_symbols_positive"]},
        )
        res["verdict"] = verdict
        for rule, sub in res["by_rule"].items():
            sm = sub
            if sm["all"]["n"] < 50:
                continue
            stab = sm.get("stability_all") or {}
            sub["verdict"] = _gate_verdict(
                train_n=sm["train"]["n"], oos_n=sm["oos"]["n"],
                train_avg=sm["train"]["avg_r_net"], oos_avg=sm["oos"]["avg_r_net"],
                oos_ci_low=sm["oos"]["ci95"][0], train_q=sub.get("train_q"),
                delta_train=sm["delta_vs_base"].get("train_delta"),
                delta_oos=sm["delta_vs_base"].get("oos_delta"),
                stability={"both_halves_positive": stab.get("both_halves_positive"),
                           "loo_symbols_positive": stab.get("loo_symbols_positive")},
                min_delta=0.0,
            )
    return {
        "base_resim": {
            "all": _split_metrics(base_rows),
            "stability_all": _stability(base_rows),
            "stability_oos": _stability([r for r in base_rows if r.get("split") == "oos"]),
            "reproduction_mismatch_gt_0.02r": base_mismatch,
            "reproduction_checked": len(base_rows),
        },
        "variants": results,
        "tests": variant_tests,
        "family_size": len(variant_tests),
    }


def analyze_higher_tf(store: BarsStore, cost_params: dict[str, dict],
                      symbols: list[str] | None = None) -> dict:
    """Те же детекторы на H1/H4 из 15m-баров (окна масштабированы по времени)."""
    from liquidity_desk.research import m15_strategies as m15
    syms = symbols or sorted({p.name.split("_15m.json")[0]
                              for p in store.bars_dir.glob("*_15m.json")})
    out: dict[str, dict] = {}
    tests: list[dict] = []
    for tf, step in (("1h", 3600), ("4h", 14400)):
        rows: list[dict] = []
        for sym in syms:
            bars15 = store.bars(sym, "15m")
            if len(bars15) < 100:
                continue
            bars = resample_bars(bars15, step)
            if len(bars) < 210:
                continue
            rows.extend(_htf_signals(sym, tf, step, bars, cost_params))
        groups: dict[tuple, list[dict]] = {}
        for row in rows:
            groups.setdefault((row["rule_id"], row["symbol"], row["tf"]), []).append(row)
        for group in groups.values():
            group.sort(key=lambda r: (r["entry_ts"], r["id"]))
            n = len(group)
            k = max(1, int(n * OOS_FRACTION)) if n >= 2 else n
            for i, row in enumerate(group):
                row["split"] = "train" if i < k else "oos"
        by_rule = {}
        for rule in sorted({r["rule_id"] for r in rows}):
            rule_rows = [r for r in rows if r["rule_id"] == rule]
            metrics = _split_metrics(rule_rows)
            by_rule[rule] = metrics
            tr = [r["r"] for r in rule_rows if r["split"] == "train"]
            oo = [r["r"] for r in rule_rows if r["split"] == "oos"]
            if len(tr) >= MIN_TRAIN_BUCKET_N:
                res = cluster_robust_mean(
                    tr, [r["entry_date"] for r in rule_rows if r["split"] == "train"])
                p = res["p"]
            else:
                p = 1.0
            tests.append({
                "family": "higher_tf",
                "variant": tf,
                "scope": rule,
                "train_n": len(tr), "oos_n": len(oo),
                "train_avg_r": _round(_mean(tr)), "oos_avg_r": _round(_mean(oo)),
                "all_avg_r": metrics["all"]["avg_r_net"],
                "train_p": p, "low_sample": len(rule_rows) < 50 or len(oo) < 20,
            })
        out[tf] = {"all": _split_metrics(rows), "by_rule": by_rule,
                   "n": len(rows)}
    qvals = bh_fdr([t["train_p"] for t in tests])
    for test, q in zip(tests, qvals):
        test["train_q"] = round(float(q), 6)
        out[test["variant"]]["by_rule"][test["scope"]]["train_q"] = test["train_q"]
        out[test["variant"]]["by_rule"][test["scope"]]["train_p"] = round(test["train_p"], 6)
        out[test["variant"]]["by_rule"][test["scope"]]["verdict"] = (
            "отклонить" if (test["all_avg_r"] is None or test["all_avg_r"] <= 0)
            else "проверить в форварде")
    return {"by_tf": out, "tests": tests, "family_size": len(tests)}


def _htf_signals(symbol: str, tf: str, step: int, bars: list[dict],
                 cost_params: dict[str, dict]) -> list[dict]:
    from liquidity_desk.research import m15_strategies as m15
    rows = [{"time": b["time"], "open": b["open"], "high": b["high"], "low": b["low"],
             "close": b["close"], "volume": b["volume"]} for b in bars]
    try:
        clean = m15._clean_rows(rows)
    except Exception:
        return []
    atr = m15._atr(clean, 14)
    scale = 900.0 / float(step)

    def s(n: int, lo: int = 1) -> int:
        return max(lo, int(round(n * scale)))

    configs = [
        ("orb_m15", m15.orb_m15, {"tp_r": 2.0}),
        ("liquidity_sweep_m15", m15.liquidity_sweep_m15, {"tp_r": 2.0}),
        ("bos_fvg_retest_m15", m15.bos_fvg_retest_m15, {"tp_r": 2.0}),
        ("ema_pullback_m15", m15.ema_pullback_m15, {"tp_r": 2.0}),
        ("session_extreme_raid", m15.session_extreme_raid,
         {"tp_r": 1.5, "min_asia_bars": max(2, int(7 * 3600 / step)), "window_bars": s(20)}),
        ("equal_highs_lows_sweep", m15.equal_highs_lows_sweep,
         {"tp_r": 1.5, "cooldown_bars": s(8), "max_level_age": s(48, 4), "window_bars": s(24)}),
        ("vwap_reclaim", m15.vwap_reclaim,
         {"tp_r": 1.5, "cooldown_bars": s(4), "min_session_bars": s(4), "window_bars": s(24)}),
    ]
    out: list[dict] = []
    for rule_id, fn, kwargs in configs:
        try:
            events = fn(clean, **kwargs)
        except Exception:
            continue
        for ev in events:
            side = ev.get("side")
            sb = int(ev.get("signal_bar", -1))
            eb = int(ev.get("entry_bar", -1))
            if side not in (1, -1) or sb < 0 or eb < 0 or eb >= len(bars):
                continue
            stop = float(ev.get("stop"))
            entry = float(bars[eb]["open"])
            risk = (entry - stop) * side
            if not finite(risk) or risk <= 0 or abs(entry - stop) / entry < 0.0005:
                continue
            tp_r = float(ev.get("tp_r") or 2.0)
            window = int(ev.get("window_bars") or (
                s(32) if rule_id not in ("session_extreme_raid", "equal_highs_lows_sweep",
                                         "vwap_reclaim") else s(24)))
            bt = int(bars[sb]["time"])
            sim = _simulate(bars, bt, step, entry, stop, side, tp_r, window)
            if sim is None:
                continue
            p = cost_params.get(symbol) or {}
            total = (float(p.get("spread_pct") or 0) + float(p.get("commission_pct") or 0)
                     + float(p.get("swap_pct_per_day") or 0) * max(0.0, sim["days"])
                     + float(p.get("slippage_pct") or 0))
            cost = abs(entry) * total / sim["risk"]
            entry_ts = bt + step
            out.append({
                "id": f"htf_{rule_id}_{symbol}_{tf}_{bt}", "rule_id": rule_id,
                "symbol": symbol, "tf": tf, "bar_time": bt, "entry_ts": entry_ts,
                "entry_utc": _iso_from_ts(entry_ts), "entry_date": _date_from_ts(entry_ts),
                "r": round(sim["gross_r"] - cost, 4),
                "gross_r": round(sim["gross_r"], 4), "cost_r": round(cost, 4),
                "reason": sim["reason"], "hit": 1 if sim["reason"] == "tp" else 0,
                "atr": atr[sb] if sb < len(atr) else None,
            })
    return out


# ── гипотезы и итог ─────────────────────────────────────────────────────────

def build_hypotheses(analysis: dict) -> list[dict]:
    hypotheses: list[dict] = []
    univ = analysis.get("univariate") or {}
    for test in univ.get("tests", []):
        if test["family"] != "univariate_slice":
            continue
        feature = test["feature"]
        bucket = test["bucket"]
        if not test.get("actionable", True):
            continue
        sl = (univ.get("slices") or {}).get(feature, {}).get(bucket)
        if not sl:
            continue
        stability = analysis.get("slice_stability", {}).get(f"{feature}:{bucket}") or {}
        verdict = _gate_verdict(
            train_n=test.get("train_n") or 0, oos_n=test.get("oos_n") or 0,
            train_avg=test.get("train_avg_r"), oos_avg=test.get("oos_avg_r"),
            oos_ci_low=(sl.get("oos", {}).get("ci95") or [None, None])[0],
            train_q=test.get("train_q"),
            delta_train=test.get("train_diff_r"),
            delta_oos=test.get("oos_diff_r"),
            stability=stability or None,
            min_delta=0.0,
        )
        hypotheses.append({
            "kind": "filter",
            "name": f"{test['feature_label']}={bucket}",
            "feature": feature, "bucket": bucket,
            "train_n": test.get("train_n"), "oos_n": test.get("oos_n"),
            "train_avg_r": test.get("train_avg_r"), "oos_avg_r": test.get("oos_avg_r"),
            "oos_ci95": sl.get("oos", {}).get("ci95"),
            "train_diff_r": test.get("train_diff_r"), "oos_diff_r": test.get("oos_diff_r"),
            "train_p": test.get("train_p"), "train_q": test.get("train_q"),
            "low_sample": test.get("low_sample"),
            **verdict,
        })
    for feature, info in (univ.get("numeric") or {}).items():
        if not info.get("actionable", True):
            continue
        test = next((t for t in univ.get("tests", [])
                     if t.get("family") == "univariate_numeric" and t.get("feature") == feature), None)
        if not test:
            continue
        tr_rho = info.get("train_rho")
        oo_rho = info.get("oos_rho")
        q = test.get("train_q")
        same_sign = tr_rho is not None and oo_rho is not None and tr_rho * oo_rho > 0
        if same_sign and (q or 1.0) <= FDR_Q and (info.get("oos_p") or 1.0) <= 0.05:
            verdict = {"verdict": "проверить в форварде",
                       "reasons": ["монотонная связь train/OOS значима, но это фактор, "
                                   "а не готовый фильтр — нужен порог и форвард"]}
        else:
            verdict = {"verdict": "отклонить",
                       "reasons": ["связь нестабильна или не значима на OOS"]}
        hypotheses.append({
            "kind": "factor",
            "name": feature,
            "train_n": info.get("train_n"), "oos_n": info.get("oos_n"),
            "train_rho": tr_rho, "oos_rho": oo_rho,
            "train_p": info.get("train_p"), "train_q": q,
            "oos_p": info.get("oos_p"),
            "low_sample": (info.get("train_n") or 0) < MIN_BUCKET_N,
            **verdict,
        })
    struct = analysis.get("structural") or {}
    for variant, res in (struct.get("variants") or {}).items():
        allm = res.get("all") or {}
        delta = res.get("delta_vs_base") or {}
        verdict = res.get("verdict") or {"verdict": "отклонить", "reasons": []}
        hypotheses.append({
            "kind": "structural",
            "name": variant,
            "train_n": (allm.get("train") or {}).get("n"),
            "oos_n": (allm.get("oos") or {}).get("n"),
            "train_avg_r": (allm.get("train") or {}).get("avg_r_net"),
            "oos_avg_r": (allm.get("oos") or {}).get("avg_r_net"),
            "oos_ci95": (allm.get("oos") or {}).get("ci95"),
            "train_delta_r": delta.get("train_delta"),
            "oos_delta_r": delta.get("oos_delta"),
            "train_q": res.get("train_q"),
            "low_sample": False,
            **verdict,
        })
        for rule, sub in (res.get("by_rule") or {}).items():
            sm = sub.get("all") or {}
            if sm.get("n", 0) < 100:
                continue
            tr_avg = (sub.get("train") or {}).get("avg_r_net")
            oo_avg = (sub.get("oos") or {}).get("avg_r_net")
            if (tr_avg is None or tr_avg <= 0) and (oo_avg is None or oo_avg <= 0):
                continue
            sub_verdict = sub.get("verdict") or {"verdict": "отклонить", "reasons": []}
            hypotheses.append({
                "kind": "structural_rule",
                "name": f"{variant}@{rule}",
                "train_n": (sub.get("train") or {}).get("n"),
                "oos_n": (sub.get("oos") or {}).get("n"),
                "train_avg_r": tr_avg, "oos_avg_r": oo_avg,
                "oos_ci95": (sub.get("oos") or {}).get("ci95"),
                "train_delta_r": (sub.get("delta_vs_base") or {}).get("train_delta"),
                "oos_delta_r": (sub.get("delta_vs_base") or {}).get("oos_delta"),
                "train_q": sub.get("train_q"),
                "low_sample": False,
                **sub_verdict,
            })
    htf = analysis.get("higher_tf") or {}
    for tf, data in (htf.get("by_tf") or {}).items():
        for rule, metrics in (data.get("by_rule") or {}).items():
            allm = metrics.get("all") or {}
            hypotheses.append({
                "kind": "higher_tf",
                "name": f"{tf}:{rule}",
                "train_n": (metrics.get("train") or {}).get("n"),
                "oos_n": (metrics.get("oos") or {}).get("n"),
                "train_avg_r": (metrics.get("train") or {}).get("avg_r_net"),
                "oos_avg_r": (metrics.get("oos") or {}).get("avg_r_net"),
                "oos_ci95": (metrics.get("oos") or {}).get("ci95"),
                "train_q": metrics.get("train_q"),
                "train_p": metrics.get("train_p"),
                "verdict": metrics.get("verdict", "отклонить"),
                "reasons": ["старший ТФ не даёт положительного OOS-ожидания"
                            if (allm.get("avg_r_net") or 0) <= 0 else "мало данных"],
            })
    rank = {"внедрять": 0, "проверить в форварде": 1, "отклонить": 2}
    hypotheses.sort(key=lambda h: (
        rank.get(h.get("verdict"), 3),
        -abs(h.get("oos_avg_r") or 0),
        h.get("name") or "",
    ))
    return hypotheses


def analyze(*, journal_path: str | Path | None = None,
            bars_dir: str | Path | None = None,
            resamples: int = DEFAULT_RESAMPLES,
            seed: int = DEFAULT_SEED,
            include_htf: bool = True,
            include_features: bool = False) -> dict:
    journal_path = Path(journal_path or os.environ.get(ENV_JOURNAL) or DEFAULT_JOURNAL)
    bars_dir = Path(bars_dir or os.environ.get(ENV_BARS) or DEFAULT_BARS_DIR)
    store = BarsStore(bars_dir)
    signals = load_journal(journal_path)
    records = build_features(signals, store)
    assign_split(records)
    cost_params = _cost_params(store)
    univariate = analyze_univariate(records)
    # стабильность каждого среза (для вердиктов фильтров)
    slice_stability: dict[str, dict] = {}
    for feature, (_, fn) in BUCKET_FEATURES.items():
        if feature == "duration_bucket":
            continue
        buckets: dict[str, list[dict]] = {}
        for rec in records:
            key = fn(rec)
            if key is not None:
                buckets.setdefault(str(key), []).append(rec)
        for bucket, bucket_recs in buckets.items():
            if len(bucket_recs) >= MIN_BUCKET_N:
                slice_stability[f"{feature}:{bucket}"] = _stability(
                    [r for r in bucket_recs if r.get("split") == "oos"])
    model = analyze_model(records)
    costs = analyze_costs(records, cost_params)
    structural = analyze_structural(records, store, cost_params)
    higher_tf = analyze_higher_tf(store, cost_params) if include_htf else {}
    result = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "inputs": {
            "journal": str(journal_path), "bars_dir": str(bars_dir),
            "closed_signals": len(records),
            "symbols": sorted({r["symbol"] for r in records}),
            "rules": sorted({r["rule_id"] for r in records}),
            "date_min": records[0]["entry_utc"] if records else None,
            "date_max": records[-1]["entry_utc"] if records else None,
            "costs_measured_symbols": sorted({r["symbol"] for r in records if r.get("costs_measured")}),
        },
        "settings": {
            "oos_fraction": OOS_FRACTION, "split": "chronological within rule×symbol×tf",
            "bootstrap_resamples": resamples, "seed": seed,
            "cluster": CLUSTER_KEY, "fdr_method": "Benjamini-Hochberg",
            "gates": GATES,
            "trial_count": {
                "univariate_tests": univariate.get("family_size", 0),
                "structural_tests": structural.get("family_size", 0),
                "higher_tf_tests": higher_tf.get("family_size", 0) if higher_tf else 0,
                "total": (univariate.get("family_size", 0)
                          + structural.get("family_size", 0)
                          + (higher_tf.get("family_size", 0) if higher_tf else 0)),
            },
        },
        "overall": _split_metrics(records),
        "costs": costs,
        "univariate": univariate,
        "slice_stability": slice_stability,
        "model": model,
        "structural": structural,
        "higher_tf": higher_tf,
    }
    result["hypotheses"] = build_hypotheses(result)
    result["summary"] = {
        "overall_avg_r_net": result["overall"]["all"]["avg_r_net"],
        "overall_avg_gross_r": costs.get("avg_gross_r"),
        "overall_avg_cost_r": costs.get("avg_cost_r"),
        "overall_train_avg_r_net": result["overall"]["train"]["avg_r_net"],
        "overall_oos_avg_r_net": result["overall"]["oos"]["avg_r_net"],
        "verdict_counts": {v: sum(1 for h in result["hypotheses"] if h.get("verdict") == v)
                           for v in ("внедрять", "проверить в форварде", "отклонить")},
    }
    if include_features:
        result["features"] = records
    return result


def _print_summary(result: dict) -> None:
    s = result["summary"]
    print(f"Signals: {result['inputs']['closed_signals']} "
          f"({result['inputs']['date_min']} .. {result['inputs']['date_max']})")
    print(f"Net avg R: {s['overall_avg_r_net']:+.3f} "
          f"(train {s['overall_train_avg_r_net']:+.3f}, OOS {s['overall_oos_avg_r_net']:+.3f}); "
          f"gross {s['overall_avg_gross_r']:+.3f}, cost {s['overall_avg_cost_r']:.3f}")
    print(f"Trials: {result['settings']['trial_count']}")
    print(f"Verdicts: {s['verdict_counts']}")
    print("\nBy rule (all / train / oos):")
    for rule, st in result["costs"]["by_rule"].items():
        print(f"  {rule:24s} n={st['n']:4d} avg={st['avg_r_net']:+.3f} "
              f"gross={st['avg_gross_r']:+.3f} cost={st['avg_cost_r']:.3f} "
              f"hit={st['hit']:.2f} req={st['required_hit_rate']} "
              f"cost>0.2R={st['share_cost_above_0.2r']}")
    print("\nTop hypotheses:")
    for h in result["hypotheses"][:15]:
        print(f"  [{h['verdict']}] {h['kind']}:{h['name']} "
              f"train_n={h.get('train_n')} oos_n={h.get('oos_n')} "
              f"train={h.get('train_avg_r')} oos={h.get('oos_avg_r')} "
              f"q={h.get('train_q')} reasons={'; '.join(h.get('reasons') or [])}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Entry-point feature & OOS analysis")
    parser.add_argument("--journal", default="")
    parser.add_argument("--bars-dir", default="")
    parser.add_argument("--out", default="", help="write full JSON here")
    parser.add_argument("--features-out", default="", help="write feature table JSONL here")
    parser.add_argument("--resamples", type=int, default=DEFAULT_RESAMPLES)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--no-htf", action="store_true")
    parser.add_argument("--json", action="store_true", help="print JSON instead of tables")
    args = parser.parse_args(argv)
    result = analyze(
        journal_path=args.journal or None,
        bars_dir=args.bars_dir or None,
        resamples=args.resamples,
        seed=args.seed,
        include_htf=not args.no_htf,
        include_features=False,
    )
    if args.features_out:
        store = BarsStore(args.bars_dir or os.environ.get(ENV_BARS) or DEFAULT_BARS_DIR)
        journal_path = Path(args.journal or os.environ.get(ENV_JOURNAL) or DEFAULT_JOURNAL)
        records = build_features(load_journal(journal_path), store)
        assign_split(records)
        path = Path(args.features_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
                        encoding="utf-8")
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        _print_summary(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
