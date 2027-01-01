"""swing.py — честный бэктест свинг-систем (горизонт 1–5 дней) на 10 инструментах.

Только исследование: ничего не торгует, не меняет журнал/rulebook и не
подключается к прод-деску. Варианты зафиксированы заранее (см. VARIANTS) и
считаются все вместе в DSR/PBO/BH-FDR; параметры не подбираются по результату.

Данные: H1 (~2 года, Yahoo) → H4 (агрегация H1 по UTC-бакетам 4ч) и D1
(~17 лет, Yahoo). Кэш — в var/cache/swing (runtime, gitignored). Гигиена:
UTC, сортировка, дубли, битые OHLC, нулевой диапазон, формирующийся бар,
выходные/пропуски — с честным отчётом по каждому символу.

Исполнение без look-ahead: сигнал считается на закрытии бара t (только бары
≤ t), вход — по open следующего бара t+1. Стоп/цель проверяются со бара входа;
при неоднозначности внутри бара стоп срабатывает раньше цели (консервативно).
Удержание ≤ max_hold_days календарных дней: выход по open первого бара, чьё
время ≥ entry_time + max_hold_days. Издержки: core/costs.py (спред+комиссия+
проскальзывание roundtrip + swap_pct_per_day × дни удержания, всегда как
стоимость); gross и net считаются раздельно.

Позитивный риск (E1/E2): база 1R + доливка 0.5R на +1R, стоп всей позиции
переводится в БУ; R считается на суммарную позицию в единицах базового риска
1R (худший случай после доливки −0.5R до издержек, цель 2R → +2.5R до
издержек). Сравнение с single-leg — A1/C1 на тех же сигналах.

CLI:
    python -m liquidity_desk.research.swing --out report.json
    python -m liquidity_desk.research.swing --refresh --out report.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import statistics
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from liquidity_desk.core.costs import symbol_costs
from liquidity_desk.core.symbols import SYMBOLS, YAHOO_SYMBOLS
from liquidity_desk.research.entry_analysis import (
    bh_fdr,
    bootstrap_mean_ci,
    cluster_robust_mean,
)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = ROOT / "var" / "cache" / "swing"
SCHEMA_VERSION = "swing_research_v1"
OOS_FRACTION = 0.7
DEFAULT_RESAMPLES = 2000
DEFAULT_SEED = 20270101
RISK_FRACTION = 0.005          # 1R = 0.5% капитала (для дневной кривой/DSR/PBO)
MAX_GROSS_LEVERAGE = 2.0       # потолок суммарного плеча портфеля
PBO_BLOCKS = 16
FDR_Q = 0.05
ANNUALIZATION = 365            # календарные дни; портфель смешанный (крипта 24/7)
MIN_SYMBOL_N = 5
MIN_YEAR_N = 5

# Пороги вердикта зафиксированы до прогона.
GATES = {
    "min_oos_n": 30,
    "min_oos_avg_r": 0.0,
    "oos_bootstrap_ci_lower_gt": 0.0,
    "min_train_avg_r": 0.0,
    "fdr_q_max": FDR_Q,
    "dsr_min": 0.95,
    "pbo_max": 0.5,
    "min_symbols_positive": 6,
    "min_years_positive_share": 0.5,
    "min_symbol_n": MIN_SYMBOL_N,
    "min_year_n": MIN_YEAR_N,
}

# ── заранее зафиксированные варианты ───────────────────────────────────────
VARIANTS: dict[str, dict[str, Any]] = {
    "A1_donchian20_h4": {
        "tf": "h4", "signal": "donchian", "n": 20,
        "stop_atr": 2.0, "target_r": 2.0, "max_hold_days": 5, "add_on": None,
        "note": "Donchian-20 H4 breakout, stop 2×ATR14, target 2R, hold ≤5d",
    },
    "A2_donchian10_d1": {
        "tf": "d1", "signal": "donchian", "n": 10,
        "stop_atr": 1.5, "target_r": 2.0, "max_hold_days": 5, "add_on": None,
        "note": "Donchian-10 D1 breakout, stop 1.5×ATR14, target 2R, hold ≤5d",
    },
    "B1_pullback_h4": {
        "tf": "h4", "signal": "pullback",
        "stop_atr": 1.5, "target_r": 2.0, "max_hold_days": 5, "add_on": None,
        "note": "H4 EMA50/200 trend + RSI(2) cross-back + close beyond EMA20, "
                "stop 1.5×ATR14, target 2R, hold ≤5d",
    },
    "C1_mom3_d1": {
        "tf": "d1", "signal": "mom3",
        "stop_atr": 1.5, "target_r": 2.0, "max_hold_days": 5, "add_on": None,
        "note": "D1 3-day extreme breakout with EMA50/200 filter, "
                "stop 1.5×ATR14, target 2R, hold ≤5d",
    },
    "D1_nr7_h4": {
        "tf": "h4", "signal": "nr7",
        "stop_atr": 1.5, "target_r": 2.0, "max_hold_days": 5, "add_on": None,
        "note": "H4 NR7 compression on t-1 + breakout close vs t-1 range, "
                "stop 1.5×ATR14, target 2R, hold ≤5d",
    },
    "D2_atrcomp_h4": {
        "tf": "h4", "signal": "atr_comp",
        "stop_atr": 1.5, "target_r": 2.0, "max_hold_days": 5, "add_on": None,
        "note": "H4 ATR% ≤25th pct (100-bar) on t-1 + breakout close vs t-1 range, "
                "stop 1.5×ATR14, target 2R, hold ≤5d",
    },
    "E1_donchian20_h4_pyr": {
        "tf": "h4", "signal": "donchian", "n": 20,
        "stop_atr": 2.0, "target_r": 2.0, "max_hold_days": 5,
        "add_on": {"trigger_r": 1.0, "size_r": 0.5, "move_stop_be": True},
        "note": "A1 + add-on 0.5R at +1R, stop to BE, target 2R, hold ≤5d",
    },
    "E2_mom3_d1_pyr": {
        "tf": "d1", "signal": "mom3",
        "stop_atr": 1.5, "target_r": 2.0, "max_hold_days": 5,
        "add_on": {"trigger_r": 1.0, "size_r": 0.5, "move_stop_be": True},
        "note": "C1 + add-on 0.5R at +1R, stop to BE, target 2R, hold ≤5d",
    },
}
TSMOM_VARIANT = "T1_tsmom_d1"
TSMOM_SPEC = {
    "tf": "d1", "signal": "tsmom", "lookbacks": (21, 63, 252),
    "target_vol_per_instrument": 0.10, "cap_weight": 1.0,
    "max_leverage": MAX_GROSS_LEVERAGE, "rebalance_days": 5,
    "note": "Reference: 1/3/12m TSMOM on D1, weekly rebalance, vol target 10% "
            "per instrument, gross leverage cap 2x",
}
ALL_TRIALS = list(VARIANTS) + [TSMOM_VARIANT]
PAIRED_BASE = {
    "E1_donchian20_h4_pyr": "A1_donchian20_h4",
    "E2_mom3_d1_pyr": "C1_mom3_d1",
}


# ── утилиты ─────────────────────────────────────────────────────────────────
def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return dt.datetime.fromtimestamp(float(ts), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _round(value: Any, ndigits: int = 4) -> float | None:
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return round(f, ndigits)


def _mean(values) -> float | None:
    vals = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    return sum(vals) / len(vals) if vals else None


def _median(values) -> float | None:
    vals = sorted(float(v) for v in values if v is not None and math.isfinite(float(v)))
    if not vals:
        return None
    mid = len(vals) // 2
    if len(vals) % 2:
        return vals[mid]
    return 0.5 * (vals[mid - 1] + vals[mid])


def _normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _normal_ppf(p: float) -> float:
    p = min(max(float(p), 1e-12), 1.0 - 1e-12)
    return statistics.NormalDist().inv_cdf(p)


def _epoch_seconds(index) -> np.ndarray:
    """UTC epoch seconds for a DatetimeIndex regardless of its unit (ns/us/s)."""
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_convert("UTC")
    else:
        idx = idx.tz_localize("UTC")
    base = pd.Timestamp("1970-01-01", tz="UTC")
    return (idx - base).total_seconds().to_numpy(float)


# ── данные: загрузка, кэш, гигиена ──────────────────────────────────────────
def cache_path(symbol: str, tf: str, data_dir: Path | str | None = None) -> Path:
    base = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    return base / f"{symbol}_{tf}.json"


def _df_from_rows(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame(rows)
    df["ts"] = pd.to_datetime(df["time"], unit="s", utc=True)
    df = df.drop(columns=["time"]).set_index("ts").sort_index()
    for col in ("open", "high", "low", "close", "volume"):
        if col not in df.columns:
            df[col] = 0.0
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df[["open", "high", "low", "close", "volume"]]


def load_cached(symbol: str, tf: str, data_dir: Path | str | None = None) -> pd.DataFrame | None:
    path = cache_path(symbol, tf, data_dir)
    if not path.is_file():
        return None
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rows = blob.get("rows") if isinstance(blob, dict) else None
    if not isinstance(rows, list) or not rows:
        return None
    return _df_from_rows(rows)


def _yfinance_fetch(symbol: str, tf: str) -> pd.DataFrame:
    import yfinance as yf
    yahoo = YAHOO_SYMBOLS[symbol]
    if tf == "1d":
        raw = yf.download(yahoo, start="2010-01-01", interval="1d",
                          progress=False, auto_adjust=False, threads=False)
    else:
        raw = yf.download(yahoo, period="730d", interval="1h",
                          progress=False, auto_adjust=False, threads=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = [c[0] for c in raw.columns]
    if raw is None or raw.empty:
        return pd.DataFrame()
    raw = raw.dropna(subset=["Open", "High", "Low", "Close"])
    idx = pd.DatetimeIndex(raw.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    else:
        idx = idx.tz_convert("UTC")
    if tf == "1d":
        idx = idx.normalize()
    out = pd.DataFrame({
        "open": raw["Open"].to_numpy(float),
        "high": raw["High"].to_numpy(float),
        "low": raw["Low"].to_numpy(float),
        "close": raw["Close"].to_numpy(float),
        "volume": raw["Volume"].to_numpy(float) if "Volume" in raw.columns else 0.0,
    }, index=idx)
    out.index.name = "ts"
    return out.sort_index()


def _providers_fetch(symbol: str, tf: str) -> pd.DataFrame:
    from liquidity_desk.data import providers
    range_ = "10y" if tf == "1d" else "2y"
    df = providers.fetch(YAHOO_SYMBOLS[symbol], tf, range_)
    idx = pd.DatetimeIndex(df.index)
    idx = idx.tz_convert("UTC") if idx.tz is not None else idx.tz_localize("UTC")
    if tf == "1d":
        idx = idx.normalize()
    out = pd.DataFrame({
        "open": df["open"].to_numpy(float),
        "high": df["high"].to_numpy(float),
        "low": df["low"].to_numpy(float),
        "close": df["close"].to_numpy(float),
        "volume": df["volume"].to_numpy(float) if "volume" in df.columns else 0.0,
    }, index=idx)
    out.index.name = "ts"
    return out.sort_index()


def fetch_symbol(symbol: str, tf: str, *, data_dir: Path | str | None = None,
                 refresh: bool = False, now_ts: float | None = None) -> tuple[pd.DataFrame, dict]:
    """Load cached bars or fetch via Yahoo (yfinance) with providers.py fallback."""
    base = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    if not refresh:
        cached = load_cached(symbol, tf, base)
        if cached is not None and not cached.empty:
            meta = {"source": "cache", "path": str(cache_path(symbol, tf, base))}
            try:
                blob = json.loads(cache_path(symbol, tf, base).read_text(encoding="utf-8"))
                meta["source"] = blob.get("source", "cache")
                meta["fetched_at"] = blob.get("fetched_at")
            except (OSError, ValueError):
                pass
            return cached, meta
    errors: list[str] = []
    df = pd.DataFrame()
    source = ""
    for name, fn in (("yahoo-yfinance", _yfinance_fetch), ("providers-yahoo", _providers_fetch)):
        try:
            cand = fn(symbol, tf)
            if cand is not None and not cand.empty:
                df, source = cand, name
                break
            errors.append(f"{name}: empty")
        except Exception as exc:  # noqa: BLE001 - fail over to next source
            errors.append(f"{name}: {type(exc).__name__}: {str(exc)[:160]}")
    if df.empty:
        raise RuntimeError(f"{symbol} {tf}: нет данных ({'; '.join(errors)})")
    rows = [{
        "time": int(ts.timestamp()), "open": float(r.open), "high": float(r.high),
        "low": float(r.low), "close": float(r.close), "volume": float(r.volume),
    } for ts, r in df.iterrows()]
    payload = {
        "symbol": symbol, "yahoo": YAHOO_SYMBOLS[symbol], "timeframe": tf,
        "source": source, "fetched_at": now_ts or time.time(), "rows": rows,
    }
    path = cache_path(symbol, tf, base)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return df, {"source": source, "path": str(path), "errors": errors}


def sanitize_bars(df: pd.DataFrame, symbol: str, tf: str, *,
                  now_ts: float | None = None, crypto: bool = False) -> tuple[pd.DataFrame, dict]:
    """Validate/clean bars without inventing rows; returns (clean_df, report)."""
    report: dict[str, Any] = {"symbol": symbol, "timeframe": tf}
    if df is None or df.empty:
        report.update({"rows_raw": 0, "rows_clean": 0})
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"]), report
    out = df.copy()
    idx = pd.DatetimeIndex(out.index)
    idx = idx.tz_convert("UTC") if idx.tz is not None else idx.tz_localize("UTC")
    out.index = idx
    if tf == "1d":
        out.index = out.index.normalize()
    out = out.sort_index()
    report["rows_raw"] = int(len(out))
    dups = int(out.index.duplicated(keep="last").sum())
    if dups:
        out = out[~out.index.duplicated(keep="last")]
    report["removed_duplicates"] = dups
    for col in ("open", "high", "low", "close", "volume"):
        if col not in out.columns:
            out[col] = 0.0
        out[col] = pd.to_numeric(out[col], errors="coerce")
    finite = np.isfinite(out[["open", "high", "low", "close"]].to_numpy(float)).all(axis=1)
    nonfinite = int((~finite).sum())
    out = out[finite]
    report["removed_nonfinite"] = nonfinite
    if out.empty:
        report.update({"rows_clean": 0})
        return out, report
    hi = out["high"]
    lo = out["low"]
    op = out["open"]
    cl = out["close"]
    gross_bad = (hi < lo) | (lo <= 0) | (hi <= 0)
    viol_high = (np.maximum(op, cl) - hi).clip(lower=0.0)
    viol_low = (lo - np.minimum(op, cl)).clip(lower=0.0)
    viol_rel = np.maximum(viol_high, viol_low) / cl.replace(0, np.nan)
    invalid = gross_bad | (viol_rel > 1e-3)
    minor = (~invalid) & (viol_rel > 0)
    report["removed_invalid_ohlc"] = int(invalid.sum())
    report["repaired_ohlc_minor"] = int(minor.sum())
    out = out[~invalid].copy()
    if minor.any():
        idx = out.index[minor.reindex(out.index).fillna(False).to_numpy()]
        out.loc[idx, "high"] = out.loc[idx, ["open", "close", "high"]].max(axis=1)
        out.loc[idx, "low"] = out.loc[idx, ["open", "close", "low"]].min(axis=1)
    zero_range = (out["high"] == out["low"])
    report["removed_zero_range"] = int(zero_range.sum())
    out = out[~zero_range]
    if now_ts is not None and not out.empty:
        step = {"1h": 3600, "4h": 14400, "1d": 86400}.get(tf, 0)
        if step:
            sec = _epoch_seconds(out.index)
            forming = (sec + step) > float(now_ts)
            report["removed_forming"] = int(forming.sum())
            out = out[~forming]
        else:
            report["removed_forming"] = 0
    else:
        report["removed_forming"] = 0
    if tf == "1d" and not crypto and not out.empty:
        weekend = out.index.day_of_week >= 5
        report["removed_weekend"] = int(weekend.sum())
        out = out[~weekend]
    else:
        report["removed_weekend"] = 0
    out = out.sort_index()
    report["rows_clean"] = int(len(out))
    if out.empty:
        return out, report
    sec = _epoch_seconds(out.index)
    report["start_utc"] = _iso(float(sec[0]))
    report["end_utc"] = _iso(float(sec[-1]))
    span_days = max(1.0, (float(sec[-1]) - float(sec[0])) / 86400.0)
    report["years"] = round(span_days / 365.25, 3)
    dates = pd.DatetimeIndex(out.index).normalize().unique()
    report["trading_days"] = int(len(dates))
    calendar_days = int((dates[-1] - dates[0]).days) + 1 if len(dates) else 0
    report["calendar_days"] = calendar_days
    if crypto:
        expected_days = calendar_days
        report["weekday_coverage"] = round(len(dates) / expected_days, 4) if expected_days else None
        report["weekend_dates"] = int((dates.day_of_week >= 5).sum())
    else:
        weekdays = int(np.busday_count(dates[0].date(), (dates[-1] + pd.Timedelta(days=1)).date())) if len(dates) else 0
        weekday_dates = dates[dates.day_of_week < 5]
        report["weekday_coverage"] = round(len(weekday_dates) / weekdays, 4) if weekdays else None
        report["weekend_dates"] = int(len(dates) - len(weekday_dates))
    diffs = np.diff(sec)
    if len(diffs):
        report["max_gap_hours"] = round(float(diffs.max()) / 3600.0, 2)
        report["max_gap_days"] = round(float(diffs.max()) / 86400.0, 2)
        report["gaps_over_3_days"] = int((diffs > 3 * 86400).sum())
        report["gaps_over_10_days"] = int((diffs > 10 * 86400).sum())
        report["median_gap_hours"] = round(float(np.median(diffs)) / 3600.0, 3)
    report["weekend_bars"] = int((out.index.day_of_week >= 5).sum())
    report["stale_close_share"] = round(float((out["close"].diff() == 0).mean()), 4)
    report["zero_volume_share"] = round(float((out["volume"] <= 0).mean()), 4)
    return out, report


def aggregate_h4(h1: pd.DataFrame, *, crypto: bool = False) -> tuple[pd.DataFrame, dict]:
    """Aggregate left-labelled H1 UTC bars into left-labelled 4h UTC buckets."""
    if h1 is None or h1.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"]), {"rows": 0}
    df = h1.copy()
    df["bucket"] = df.index.floor("4h")
    g = df.groupby("bucket", sort=True)
    out = pd.DataFrame({
        "open": g["open"].first(),
        "high": g["high"].max(),
        "low": g["low"].min(),
        "close": g["close"].last(),
        "volume": g["volume"].sum(),
        "h1_bars": g["close"].size(),
    })
    out.index.name = "ts"
    partial = int((out["h1_bars"] < 4).sum())
    if crypto and len(out) > 1:
        keep = out["h1_bars"] >= 4
        if not keep.iloc[0]:
            keep.iloc[0] = True
        if not keep.iloc[-1]:
            keep.iloc[-1] = True
        out = out[keep]
    report = {
        "rows_h4": int(len(out)),
        "partial_buckets_h1_lt_4": partial,
        "median_h1_bars_per_h4": _median(out["h1_bars"].tolist()) if len(out) else None,
        "start_utc": _iso(float(out.index[0].timestamp())) if len(out) else None,
        "end_utc": _iso(float(out.index[-1].timestamp())) if len(out) else None,
    }
    return out, report


def load_universe(*, data_dir: Path | str | None = None, refresh: bool = False,
                  now_ts: float | None = None, symbols: list[str] | None = None) -> dict:
    """Load H1/H4/D1 + costs + hygiene report for the 10-symbol universe."""
    now_ts = time.time() if now_ts is None else float(now_ts)
    base = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    universe: dict[str, dict[str, Any]] = {}
    for sym in symbols or list(SYMBOLS):
        meta = SYMBOLS[sym]
        crypto = bool(meta.get("crypto"))
        h1_raw, src_h1 = fetch_symbol(sym, "1h", data_dir=base, refresh=refresh, now_ts=now_ts)
        h1, rep_h1 = sanitize_bars(h1_raw, sym, "1h", now_ts=now_ts, crypto=crypto)
        h1.attrs["source"] = src_h1
        h4, rep_h4 = aggregate_h4(h1, crypto=crypto)
        h4, rep_h4_san = sanitize_bars(h4.drop(columns=["h1_bars"], errors="ignore"),
                                       sym, "4h", now_ts=now_ts, crypto=crypto)
        rep_h4.update(rep_h4_san)
        d1_raw, src_d1 = fetch_symbol(sym, "1d", data_dir=base, refresh=refresh, now_ts=now_ts)
        d1, rep_d1 = sanitize_bars(d1_raw, sym, "1d", now_ts=now_ts, crypto=crypto)
        costs = symbol_costs(sym)
        cost = {
            "spread_pct": float(costs["spread_pct"]),
            "commission_pct": float(costs["commission_pct"]),
            "swap_pct_per_day": float(costs["swap_pct_per_day"]),
            "slippage_pct": float(costs.get("slippage_pct", 0.0) or 0.0),
            "measured": bool(costs["measured"]),
            "source": str(costs["source"]),
            "roundtrip_pct": round(float(costs["spread_pct"] + costs["commission_pct"]
                                         + float(costs.get("slippage_pct", 0.0) or 0.0)), 8),
        }
        universe[sym] = {
            "h1": h1, "h4": h4, "d1": d1,
            "cost": cost, "crypto": crypto,
            "hygiene": {"h1": rep_h1, "h4": rep_h4, "d1": rep_d1},
            "source": {"h1": src_h1, "d1": src_d1},
        }
    return universe


# ── индикаторы и сигналы (point-in-time: только бары ≤ t) ───────────────────
def atr_wilder(df: pd.DataFrame, period: int = 14) -> pd.Series:
    h, lo, c = df["high"], df["low"], df["close"]
    prev_c = c.shift(1)
    tr = pd.concat([h - lo, (h - prev_c).abs(), (lo - prev_c).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False, min_periods=span).mean()


def rsi_wilder(close: pd.Series, period: int = 2) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss
    rsi = 100.0 - 100.0 / (1.0 + rs)
    rsi = rsi.mask((avg_loss == 0) & (avg_gain > 0), 100.0)
    rsi = rsi.mask((avg_gain == 0) & (avg_loss > 0), 0.0)
    rsi = rsi.mask((avg_gain == 0) & (avg_loss == 0), 50.0)
    return rsi


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    out = df.copy()
    out["atr14"] = atr_wilder(out, 14)
    out["ema20"] = ema(out["close"], 20)
    out["ema50"] = ema(out["close"], 50)
    out["ema200"] = ema(out["close"], 200)
    out["rsi2"] = rsi_wilder(out["close"], 2)
    rng = out["high"] - out["low"]
    out["range"] = rng
    out["atr_pct"] = out["atr14"] / out["close"]
    out["atr_pct_rank"] = out["atr_pct"].rolling(100, min_periods=100).apply(
        lambda x: float(np.mean(x <= x[-1])), raw=True)
    return out


def signal_series(df: pd.DataFrame, spec: dict) -> pd.Series:
    """Signal at close of bar t: +1 long, -1 short, 0 flat (uses bars ≤ t only)."""
    kind = spec["signal"]
    close = df["close"]
    open_ = df["open"]
    high = df["high"]
    low = df["low"]
    valid = df["atr14"].notna() & (df["atr14"] > 0)
    sig = pd.Series(0, index=df.index, dtype=int)
    if kind == "donchian":
        n = int(spec["n"])
        prior_high = high.shift(1).rolling(n, min_periods=n).max()
        prior_low = low.shift(1).rolling(n, min_periods=n).min()
        long = (close > prior_high) & prior_high.notna()
        short = (close < prior_low) & prior_low.notna()
        sig[long] = 1
        sig[short & ~long] = -1
    elif kind == "pullback":
        ema50 = df["ema50"]
        ema200 = df["ema200"]
        ema20 = df["ema20"]
        rsi = df["rsi2"]
        rsi_prev = rsi.shift(1)
        trend_long = ema50 > ema200
        trend_short = ema50 < ema200
        long = (trend_long & (rsi_prev <= 10.0) & (rsi > rsi_prev)
                & (close > ema20) & (close > open_))
        short = (trend_short & (rsi_prev >= 90.0) & (rsi < rsi_prev)
                 & (close < ema20) & (close < open_))
        sig[long] = 1
        sig[short & ~long] = -1
    elif kind == "mom3":
        ema50 = df["ema50"]
        ema200 = df["ema200"]
        prior_high = high.shift(1).rolling(3, min_periods=3).max()
        prior_low = low.shift(1).rolling(3, min_periods=3).min()
        long = (ema50 > ema200) & (close > prior_high) & prior_high.notna()
        short = (ema50 < ema200) & (close < prior_low) & prior_low.notna()
        sig[long] = 1
        sig[short & ~long] = -1
    elif kind == "nr7":
        rng = df["range"]
        rng_prev = rng.shift(1)
        nr7_prev = rng_prev <= rng_prev.rolling(7, min_periods=7).min()
        long = nr7_prev & (close > high.shift(1))
        short = nr7_prev & (close < low.shift(1))
        sig[long] = 1
        sig[short & ~long] = -1
    elif kind == "atr_comp":
        comp_prev = df["atr_pct_rank"].shift(1) <= 0.25
        long = comp_prev & (close > high.shift(1))
        short = comp_prev & (close < low.shift(1))
        sig[long] = 1
        sig[short & ~long] = -1
    else:
        raise ValueError(f"unknown signal kind: {kind}")
    sig[~valid] = 0
    return sig


# ── бэктест по инструменту (next-open вход, stop-first, ≤5 дней) ────────────
def _make_trade(pos: dict, exit_price: float, exit_time: float, reason: str,
                cost: dict, symbol: str, variant: str, tf: str) -> dict:
    d = pos["dir"]
    risk = pos["risk_dist"]
    tx_frac = (cost["spread_pct"] + cost["commission_pct"]
               + float(cost.get("slippage_pct", 0.0) or 0.0))
    swap_day = cost["swap_pct_per_day"]
    gross_total = 0.0
    cost_total = 0.0
    tx_total = 0.0
    swap_total = 0.0
    for leg in pos["legs"]:
        gross = d * (exit_price - leg["entry"]) / risk * leg["size"]
        days = max(0.0, (exit_time - leg["entry_time"]) / 86400.0)
        if leg["is_addon"]:
            leg_risk_dist = abs(leg["entry"] - pos["entry_price"])
        else:
            leg_risk_dist = risk
        leg_risk_pct = leg_risk_dist / leg["entry"] if leg["entry"] > 0 else 0.0
        if leg_risk_pct > 0:
            tx_r = leg["size"] * tx_frac / leg_risk_pct
            swap_r = leg["size"] * swap_day * days / leg_risk_pct
        else:
            tx_r = swap_r = 0.0
        gross_total += gross
        tx_total += tx_r
        swap_total += swap_r
        cost_total += tx_r + swap_r
    net = gross_total - cost_total
    days_held = max(0.0, (exit_time - pos["entry_time"]) / 86400.0)
    return {
        "symbol": symbol, "variant": variant, "tf": tf,
        "direction": "long" if d == 1 else "short",
        "entry_ts": float(pos["entry_time"]), "exit_ts": float(exit_time),
        "entry_utc": _iso(pos["entry_time"]), "exit_utc": _iso(exit_time),
        "entry_price": _round(pos["entry_price"], 6),
        "exit_price": _round(exit_price, 6),
        "stop_initial": _round(pos["initial_stop"], 6),
        "stop_final": _round(pos["stop"], 6),
        "target": _round(pos["target"], 6),
        "exit_reason": reason,
        "days_held": _round(days_held, 3),
        "risk_dist_pct": _round(risk / pos["entry_price"], 6) if pos["entry_price"] else None,
        "risk_dist": _round(risk, 8),
        "gross_r": _round(gross_total, 4),
        "cost_r": _round(cost_total, 4),
        "net_r": _round(net, 4),
        "tx_cost_r": _round(tx_total, 4),
        "swap_cost_r": _round(swap_total, 4),
        "addon_triggered": bool(pos["addon_triggered"]),
        "addon_fill": _round(pos.get("addon_fill"), 6) if pos.get("addon_fill") else None,
        "addon_utc": _iso(pos.get("addon_time")) if pos.get("addon_time") else None,
        "legs": len(pos["legs"]),
        "measured": bool(cost["measured"]),
        "cost_source": cost["source"],
    }


def run_symbol_variant(df: pd.DataFrame, sig: pd.Series, spec: dict, symbol: str,
                       cost: dict, variant: str) -> list[dict]:
    n = len(df)
    if n < 3:
        return []
    o = df["open"].to_numpy(float)
    h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    atr = df["atr14"].to_numpy(float)
    times = _epoch_seconds(df.index)
    sigv = sig.reindex(df.index).fillna(0).to_numpy(int)
    tf = spec.get("tf", "h4")
    stop_atr = float(spec["stop_atr"])
    target_r = float(spec["target_r"])
    max_hold_sec = float(spec["max_hold_days"]) * 86400.0
    add = spec.get("add_on")
    trades: list[dict] = []
    pos: dict | None = None

    def finish(exit_price: float, exit_time: float, reason: str) -> None:
        nonlocal pos
        assert pos is not None
        trades.append(_make_trade(pos, exit_price, exit_time, reason, cost, symbol, variant, tf))
        pos = None

    for i in range(n):
        t = times[i]
        if pos is not None:
            if t >= pos["entry_time"] + max_hold_sec:
                finish(o[i], t, "time_exit_open")
                continue
            d = pos["dir"]
            if d == 1:
                if o[i] <= pos["stop"]:
                    finish(o[i], t, "gap_stop")
                    continue
                if o[i] >= pos["target"]:
                    finish(o[i], t, "gap_target")
                    continue
                if lo[i] <= pos["stop"]:
                    finish(pos["stop"], t, "stop")
                    continue
            else:
                if o[i] >= pos["stop"]:
                    finish(o[i], t, "gap_stop")
                    continue
                if o[i] <= pos["target"]:
                    finish(o[i], t, "gap_target")
                    continue
                if h[i] >= pos["stop"]:
                    finish(pos["stop"], t, "stop")
                    continue
            if add and not pos["addon_triggered"]:
                trig = pos["entry_price"] + d * float(add["trigger_r"]) * pos["risk_dist"]
                hit = (h[i] >= trig) if d == 1 else (lo[i] <= trig)
                if hit:
                    fill = max(trig, o[i]) if d == 1 else min(trig, o[i])
                    pos["legs"].append({"size": float(add["size_r"]), "entry": fill,
                                        "entry_time": t, "is_addon": True})
                    pos["addon_triggered"] = True
                    pos["addon_fill"] = fill
                    pos["addon_time"] = t
                    if add.get("move_stop_be", True):
                        pos["stop"] = pos["entry_price"]
                    # консервативно: на баре доливки цель не исполняем; стоп в БУ проверяем
                    if d == 1:
                        if lo[i] <= pos["stop"]:
                            finish(pos["stop"], t, "stop_after_addon")
                            continue
                    else:
                        if h[i] >= pos["stop"]:
                            finish(pos["stop"], t, "stop_after_addon")
                            continue
                    continue
            if d == 1:
                if h[i] >= pos["target"]:
                    finish(pos["target"], t, "target")
                    continue
            else:
                if lo[i] <= pos["target"]:
                    finish(pos["target"], t, "target")
                    continue
            continue
        if i >= 1 and sigv[i - 1] != 0 and np.isfinite(atr[i - 1]) and atr[i - 1] > 0:
            d = int(sigv[i - 1])
            entry = float(o[i])
            risk_dist = stop_atr * float(atr[i - 1])
            if entry > 0 and risk_dist > 0:
                stop = entry - d * risk_dist
                target = entry + d * target_r * risk_dist
                pos = {
                    "dir": d, "entry_price": entry, "entry_time": t,
                    "risk_dist": risk_dist, "initial_stop": stop, "stop": stop,
                    "target": target, "addon_triggered": False,
                    "addon_fill": None, "addon_time": None,
                    "legs": [{"size": 1.0, "entry": entry, "entry_time": t, "is_addon": False}],
                }
                if d == 1:
                    if lo[i] <= pos["stop"]:
                        finish(pos["stop"], t, "stop_entry_bar")
                        continue
                else:
                    if h[i] >= pos["stop"]:
                        finish(pos["stop"], t, "stop_entry_bar")
                        continue
                if add and not pos["addon_triggered"]:
                    trig = pos["entry_price"] + d * float(add["trigger_r"]) * pos["risk_dist"]
                    hit = (h[i] >= trig) if d == 1 else (lo[i] <= trig)
                    if hit:
                        fill = max(trig, o[i]) if d == 1 else min(trig, o[i])
                        pos["legs"].append({"size": float(add["size_r"]), "entry": fill,
                                            "entry_time": t, "is_addon": True})
                        pos["addon_triggered"] = True
                        pos["addon_fill"] = fill
                        pos["addon_time"] = t
                        if add.get("move_stop_be", True):
                            pos["stop"] = pos["entry_price"]
                        if d == 1:
                            if lo[i] <= pos["stop"]:
                                finish(pos["stop"], t, "stop_after_addon")
                                continue
                        else:
                            if h[i] >= pos["stop"]:
                                finish(pos["stop"], t, "stop_after_addon")
                                continue
                        continue
                if d == 1:
                    if h[i] >= pos["target"]:
                        finish(pos["target"], t, "target_entry_bar")
                        continue
                else:
                    if lo[i] <= pos["target"]:
                        finish(pos["target"], t, "target_entry_bar")
                        continue
    if pos is not None:
        finish(float(c[-1]), float(times[-1]), "end_of_data")
    return trades


def run_variant(universe: dict, variant: str, *, prepared: dict | None = None) -> list[dict]:
    """Run one pre-registered swing variant across all symbols."""
    spec = VARIANTS[variant]
    tf = spec["tf"]
    trades: list[dict] = []
    for sym, item in universe.items():
        key = (sym, tf)
        if prepared is not None and key in prepared:
            df = prepared[key]
        else:
            df = compute_indicators(item[tf])
            if prepared is not None:
                prepared[key] = df
        if df.empty:
            continue
        sig = signal_series(df, spec)
        trades.extend(run_symbol_variant(df, sig, spec, sym, item["cost"], variant))
    trades.sort(key=lambda r: (r["entry_ts"], r["symbol"]))
    return trades


# ── TSMOM 1/3/12m на D1 (референсный портфельный вариант) ──────────────────
def run_tsmom(universe: dict, spec: dict | None = None) -> dict:
    spec = spec or TSMOM_SPEC
    lookbacks = tuple(int(x) for x in spec["lookbacks"])
    target_vol = float(spec["target_vol_per_instrument"])
    cap_w = float(spec["cap_weight"])
    max_lev = float(spec["max_leverage"])
    closes: dict[str, pd.Series] = {}
    costs: dict[str, dict] = {}
    for sym, item in universe.items():
        df = item["d1"]
        if df is None or df.empty:
            continue
        s = df["close"].copy()
        s.index = pd.DatetimeIndex(s.index).tz_convert("UTC").normalize()
        closes[sym] = s[~s.index.duplicated(keep="last")].sort_index()
        costs[sym] = item["cost"]
    if not closes:
        return {"daily": pd.Series(dtype=float), "weights": pd.DataFrame(), "rebalances": 0}
    start = max(s.index[0] for s in closes.values())
    end = min(s.index[-1] for s in closes.values())
    calendar = pd.date_range(start, end, freq="D", tz="UTC")
    syms = list(closes)
    rets = pd.DataFrame(index=calendar, columns=syms, dtype=float)
    for sym in syms:
        r = closes[sym].pct_change()
        rets[sym] = r.reindex(calendar).fillna(0.0)
    # weekly rebalance: last calendar day of each ISO week
    iso = [(d.isocalendar()[0], d.isocalendar()[1]) for d in calendar]
    last_by_week: dict[tuple[int, int], pd.Timestamp] = {}
    for d, key in zip(calendar, iso):
        last_by_week[key] = d
    rebal_dates = sorted(last_by_week.values())
    rebal_weights = pd.DataFrame(0.0, index=rebal_dates, columns=syms)
    for date in rebal_dates:
        raw: dict[str, float] = {}
        for sym in syms:
            s = closes[sym]
            idx = int(s.index.searchsorted(date, side="right")) - 1
            if idx < max(lookbacks):
                raw[sym] = 0.0
                continue
            moms = []
            for lb in lookbacks:
                prev = s.iloc[idx - lb]
                if prev > 0:
                    moms.append(float(s.iloc[idx] / prev - 1.0))
            if not moms:
                raw[sym] = 0.0
                continue
            mom = sum(moms) / len(moms)
            direction = 1.0 if mom > 0 else (-1.0 if mom < 0 else 0.0)
            r = s.pct_change().iloc[max(1, idx - 62):idx + 1]
            vol = float(r.std(ddof=1)) * math.sqrt(252) if len(r) > 2 else 0.0
            raw[sym] = direction * min(target_vol / vol, cap_w) if (direction != 0 and vol > 1e-9) else 0.0
        gross_abs = sum(abs(v) for v in raw.values())
        scale = min(1.0, max_lev / gross_abs) if gross_abs > max_lev and gross_abs > 0 else 1.0
        for sym in syms:
            rebal_weights.loc[date, sym] = raw[sym] * scale
    weights = rebal_weights.reindex(calendar).ffill().fillna(0.0)
    held = weights.shift(1).fillna(0.0)
    gross = (held * rets).sum(axis=1)
    prev = held.shift(1).fillna(0.0)
    turnover = (held - prev).abs()
    tx_cost = pd.Series(0.0, index=calendar)
    swap_cost = pd.Series(0.0, index=calendar)
    for sym in syms:
        c = costs[sym]
        half_rt = 0.5 * (c["spread_pct"] + c["commission_pct"] + c["slippage_pct"])
        tx_cost += turnover[sym] * half_rt
        swap_cost += held[sym].abs() * c["swap_pct_per_day"]
    net = gross - tx_cost - swap_cost
    gross_lev = held.abs().sum(axis=1)
    return {
        "daily": net,
        "daily_gross": gross,
        "weights": held,
        "turnover": turnover.sum(axis=1),
        "gross_leverage": gross_lev,
        "tx_cost": tx_cost,
        "swap_cost": swap_cost,
        "rebalances": len(rebal_dates),
        "active_start": _iso(float(calendar[0].timestamp())) if len(calendar) else None,
        "active_end": _iso(float(calendar[-1].timestamp())) if len(calendar) else None,
    }

# ── дневная кривая R и портфельные метрики ─────────────────────────────────
def daily_close_series(df: pd.DataFrame) -> pd.Series:
    if df is None or df.empty:
        return pd.Series(dtype=float)
    idx = pd.DatetimeIndex(df.index).tz_convert("UTC").normalize()
    s = pd.Series(df["close"].to_numpy(float), index=idx)
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s


def build_daily_pnl(trades: list[dict], daily_closes: dict[str, pd.Series]) -> tuple[pd.Series, pd.Series]:
    """Daily portfolio PnL in R and uncapped gross leverage per calendar day.

    Sum over trades of daily marked-to-market R; the sum of daily PnL equals
    the sum of trade net_r (entry/exit costs and swap accrued per day).
    """
    pnl_by_day: dict[pd.Timestamp, float] = {}
    lev_by_day: dict[pd.Timestamp, float] = {}
    for tr in trades:
        sym = tr["symbol"]
        closes = daily_closes.get(sym)
        if closes is None or closes.empty:
            continue
        entry_ts = float(tr["entry_ts"])
        exit_ts = float(tr["exit_ts"])
        entry_date = pd.Timestamp(entry_ts, unit="s", tz="UTC").normalize()
        exit_date = pd.Timestamp(exit_ts, unit="s", tz="UTC").normalize()
        dates = pd.date_range(entry_date, exit_date, freq="D", tz="UTC")
        if len(dates) == 0:
            continue
        risk = float(tr.get("risk_dist") or (tr["risk_dist_pct"] * tr["entry_price"]))
        d = 1 if tr["direction"] == "long" else -1
        # mark prices: last close on/before each date (carry over gaps)
        s = closes.reindex(closes.index.union(dates)).sort_index().ffill()
        marks = s.reindex(dates).to_numpy(float)
        if len(marks) == 0:
            continue
        marks = np.where(np.isfinite(marks), marks, tr["entry_price"])
        marks[-1] = float(tr["exit_price"])
        addon_fill = tr.get("addon_fill")
        addon_date = (pd.Timestamp(tr["addon_utc"]).tz_convert("UTC").normalize()
                      if tr.get("addon_utc") else None)
        base_entry = float(tr["entry_price"])
        base_risk_pct = risk / base_entry if base_entry else 0.0
        tx_cost_r = float(tr.get("tx_cost_r", 0.0))
        swap_cost_r = float(tr.get("swap_cost_r", 0.0))
        days_held = max(0.0, (exit_ts - entry_ts) / 86400.0)
        n_dates = len(dates)
        swap_daily = swap_cost_r / n_dates if n_dates else 0.0
        gross = np.zeros(n_dates)
        for k, mark in enumerate(marks):
            g = d * (mark - base_entry) / risk * 1.0
            if addon_fill and addon_date is not None and dates[k] >= addon_date:
                g += d * (mark - float(addon_fill)) / risk * 0.5
            gross[k] = g
        net_mark = np.zeros(n_dates)
        for k in range(n_dates):
            entry_half = 0.5 * tx_cost_r
            # split entry cost across base and add-on dates: base half on entry date,
            # add-on half on add-on date (approximate by charging all entry half at entry
            # for simplicity, exit half at exit date)
            exit_half = 0.5 * tx_cost_r if k == n_dates - 1 else 0.0
            net_mark[k] = gross[k] - entry_half - swap_daily * (k + 1) - exit_half
        prev_mark = 0.0
        for k, date in enumerate(dates):
            pnl_day = net_mark[k] - prev_mark
            prev_mark = net_mark[k]
            pnl_by_day[date] = pnl_by_day.get(date, 0.0) + pnl_day
        # gross leverage proxy: notional/equity = size * RISK_FRACTION / stop_pct
        base_lev = (1.0 * RISK_FRACTION / base_risk_pct) if base_risk_pct > 0 else 0.0
        addon_lev = 0.0
        if addon_fill:
            addon_risk_pct = abs(float(addon_fill) - base_entry) / float(addon_fill) if addon_fill else 0.0
            addon_lev = (0.5 * RISK_FRACTION / addon_risk_pct) if addon_risk_pct > 0 else 0.0
        for k, date in enumerate(dates):
            lev = base_lev + (addon_lev if (addon_fill and addon_date is not None and date >= addon_date) else 0.0)
            lev_by_day[date] = lev_by_day.get(date, 0.0) + lev
    if not pnl_by_day:
        return pd.Series(dtype=float), pd.Series(dtype=float)
    idx = pd.DatetimeIndex(sorted(pnl_by_day.keys()))
    pnl = pd.Series([pnl_by_day[d] for d in idx], index=idx)
    lev = pd.Series([lev_by_day.get(d, 0.0) for d in idx], index=idx)
    return pnl, lev


def capped_returns(pnl_r: pd.Series, leverage: pd.Series, *, risk_fraction: float = RISK_FRACTION,
                   max_leverage: float = MAX_GROSS_LEVERAGE) -> tuple[pd.Series, dict]:
    raw = pnl_r * risk_fraction
    lev = leverage.reindex(pnl_r.index).fillna(0.0)
    scale = pd.Series(1.0, index=pnl_r.index)
    over = lev > max_leverage
    scale[over] = max_leverage / lev[over]
    out = raw * scale
    info = {
        "max_gross_leverage_uncapped": _round(float(lev.max()) if len(lev) else 0.0, 3),
        "days_over_leverage_cap": int(over.sum()),
        "share_days_over_leverage_cap": _round(float(over.mean()) if len(lev) else 0.0, 4),
        "avg_scale_when_capped": _round(float(scale[over].mean()) if over.any() else 1.0, 4),
    }
    return out, info


def fill_calendar(series: pd.Series) -> pd.Series:
    """Reindex a daily PnL/return series to a full calendar with 0 on flat days."""
    if series is None or len(series) == 0:
        return pd.Series(dtype=float)
    idx = pd.date_range(series.index[0], series.index[-1], freq="D", tz="UTC")
    return series.reindex(idx).fillna(0.0)


def perf_metrics(returns: pd.Series, *, annualization: int = ANNUALIZATION) -> dict:
    r = pd.Series(returns, dtype=float).dropna()
    n = len(r)
    if n == 0:
        return {"n_days": 0}
    start = r.index[0]
    end = r.index[-1]
    years = max(1e-9, (end - start).days / 365.25) if hasattr(end, "year") else n / annualization
    eq = (1.0 + r).cumprod()
    total_return = float(eq.iloc[-1] - 1.0)
    cagr = float(eq.iloc[-1] ** (1.0 / years) - 1.0) if years >= 1.0 and eq.iloc[-1] > 0 else None
    mean = float(r.mean())
    std = float(r.std(ddof=1)) if n > 1 else 0.0
    ann_vol = std * math.sqrt(annualization) if n > 1 else None
    sharpe = (mean / std * math.sqrt(annualization)) if std > 0 else None
    downside = r.clip(upper=0.0)
    down_std = math.sqrt(float((downside ** 2).mean())) if n else 0.0
    sortino = (mean / down_std * math.sqrt(annualization)) if down_std > 0 else None
    peak = eq.cummax()
    dd = eq / peak - 1.0
    max_dd = float(dd.min()) if len(dd) else 0.0
    trough = dd.idxmin() if len(dd) else None
    calmar = (cagr / abs(max_dd)) if (cagr is not None and max_dd < 0) else None
    skew = float(r.skew()) if n > 2 else None
    kurt_excess = float(r.kurt()) if n > 3 else None
    return {
        "n_days": int(n),
        "start_utc": str(start)[:10],
        "end_utc": str(end)[:10],
        "years": round(years, 3),
        "total_return": _round(total_return, 4),
        "cagr": _round(cagr, 4) if cagr is not None else None,
        "cagr_note": None if years >= 1.0 else "not annualised (<1 year)",
        "ann_vol": _round(ann_vol, 4),
        "sharpe": _round(sharpe, 4),
        "sortino": _round(sortino, 4),
        "max_dd": _round(max_dd, 4),
        "max_dd_date": str(trough)[:10] if trough is not None else None,
        "calmar": _round(calmar, 4) if calmar is not None else None,
        "skew": _round(skew, 4),
        "kurt_excess": _round(kurt_excess, 4),
        "hit_rate_days": _round(float((r > 0).mean()), 4),
        "avg_daily_return": _round(mean, 6),
        "annualization_days": annualization,
    }


def max_dd_r(trades: list[dict]) -> float | None:
    if not trades:
        return None
    ordered = sorted(trades, key=lambda t: (t["exit_ts"], t["entry_ts"]))
    cum = 0.0
    peak = 0.0
    mdd = 0.0
    for tr in ordered:
        cum += float(tr["net_r"])
        peak = max(peak, cum)
        mdd = min(mdd, cum - peak)
    return round(mdd, 4)


def trade_metrics(trades: list[dict]) -> dict:
    n = len(trades)
    if n == 0:
        return {"n": 0, "hit_rate": None, "avg_gross_r": None, "avg_cost_r": None,
                "avg_net_r": None, "total_net_r": None, "profit_factor": None,
                "max_dd_r": None, "avg_days_held": None,
                "share_cost_gt_0_1": None, "share_cost_gt_0_2": None,
                "avg_cost_share_of_gross": None}
    gross = [float(t["gross_r"]) for t in trades]
    cost = [float(t["cost_r"]) for t in trades]
    net = [float(t["net_r"]) for t in trades]
    wins = [v for v in net if v > 0]
    losses = [-v for v in net if v < 0]
    avg_gross = sum(gross) / n
    avg_cost = sum(cost) / n
    avg_net = sum(net) / n
    return {
        "n": n,
        "hit_rate": _round(sum(1 for v in net if v > 0) / n, 4),
        "avg_gross_r": _round(avg_gross, 4),
        "avg_cost_r": _round(avg_cost, 4),
        "avg_net_r": _round(avg_net, 4),
        "total_gross_r": _round(sum(gross), 3),
        "total_cost_r": _round(sum(cost), 3),
        "total_net_r": _round(sum(net), 3),
        "profit_factor": _round(sum(wins) / sum(losses), 3) if losses else None,
        "max_dd_r": max_dd_r(trades),
        "avg_days_held": _round(sum(float(t["days_held"]) for t in trades) / n, 3),
        "median_days_held": _round(_median([t["days_held"] for t in trades]), 3),
        "share_cost_gt_0_1": _round(sum(1 for c in cost if c > 0.1) / n, 4),
        "share_cost_gt_0_2": _round(sum(1 for c in cost if c > 0.2) / n, 4),
        "avg_cost_share_of_gross": _round(avg_cost / avg_gross, 4) if avg_gross > 0 else None,
        "share_addon": _round(sum(1 for t in trades if t.get("addon_triggered")) / n, 4),
    }


def _entry_date_clusters(trades: list[dict]) -> list[str]:
    return [str(t["entry_utc"])[:10] for t in trades]


def split_oos(trades: list[dict], fraction: float = OOS_FRACTION) -> tuple[list[dict], list[dict], float | None]:
    if not trades:
        return [], [], None
    start = min(float(t["entry_ts"]) for t in trades)
    end = max(float(t["exit_ts"]) for t in trades)
    cutoff = start + fraction * (end - start)
    train = [t for t in trades if float(t["entry_ts"]) < cutoff]
    oos = [t for t in trades if float(t["entry_ts"]) >= cutoff]
    return train, oos, cutoff


def _group_metrics(trades: list[dict], key_fn) -> dict:
    groups: dict[str, list[dict]] = {}
    for tr in trades:
        groups.setdefault(str(key_fn(tr)), []).append(tr)
    out = {}
    for k in sorted(groups):
        m = trade_metrics(groups[k])
        out[k] = {kk: m[kk] for kk in ("n", "hit_rate", "avg_gross_r", "avg_cost_r",
                                       "avg_net_r", "total_net_r", "avg_days_held",
                                       "share_cost_gt_0_1")}
        stops = [float(t["risk_dist_pct"]) for t in groups[k] if t.get("risk_dist_pct")]
        out[k]["median_stop_pct"] = _round(_median(stops), 5) if stops else None
    return out


# ── overfitting control: DSR, PBO/CSCV, FDR ─────────────────────────────────
def _sharpe_per_period(x: np.ndarray) -> float:
    if len(x) < 2:
        return 0.0
    sd = float(np.std(x, ddof=1))
    if sd <= 0 or not math.isfinite(sd):
        return 0.0
    return float(np.mean(x) / sd)


def _skew_kurt(x: np.ndarray) -> tuple[float, float]:
    x = np.asarray(x, dtype=float)
    n = len(x)
    if n < 4:
        return 0.0, 3.0
    m = float(np.mean(x))
    d = x - m
    m2 = float(np.mean(d ** 2))
    if m2 <= 0:
        return 0.0, 3.0
    skew = float(np.mean(d ** 3) / m2 ** 1.5)
    kurt = float(np.mean(d ** 4) / m2 ** 2)
    return skew, kurt


def deflated_sharpe(trial_returns: pd.DataFrame, *, n_trials: int | None = None) -> dict:
    """DSR for the best trial (and each trial against the same SR0).

    trial_returns: T × N daily net returns on the same dates (NaNs → 0).
    Uses per-period Sharpe, raw kurtosis and skew (Bailey & López de Prado 2014).
    """
    mat = trial_returns.apply(pd.to_numeric, errors="coerce").fillna(0.0)
    T = int(len(mat))
    cols = list(mat.columns)
    N = int(n_trials if n_trials is not None else len(cols))
    if T < 4 or not cols:
        return {"n_trials": N, "T": T, "best_variant": None, "dsr": None}
    arr = mat.to_numpy(float)
    srs = np.array([_sharpe_per_period(arr[:, j]) for j in range(arr.shape[1])])
    best_idx = int(np.argmax(srs))
    best_sr = float(srs[best_idx])
    if len(srs) > 1:
        v_sr = float(np.var(srs, ddof=1))
        v_source = "measured across trials"
    else:
        v_sr = 1.0 / max(1, T - 1)
        v_source = "independent-noise assumption 1/(T-1)"
    gamma = 0.5772156649015329
    n_eff = max(2, N)
    sr0 = math.sqrt(max(v_sr, 0.0)) * (
        (1.0 - gamma) * _normal_ppf(1.0 - 1.0 / n_eff)
        + gamma * _normal_ppf(1.0 - 1.0 / (n_eff * math.e))
    )
    skew, kurt = _skew_kurt(arr[:, best_idx])
    denom = math.sqrt(max(1e-12, 1.0 - skew * best_sr + ((kurt - 1.0) / 4.0) * best_sr ** 2))
    z = (best_sr - sr0) * math.sqrt(max(1, T - 1)) / denom
    dsr = _normal_cdf(z)
    psr = _normal_cdf(best_sr * math.sqrt(max(1, T - 1)) / denom)
    per_variant = {}
    for j, col in enumerate(cols):
        sk, ku = _skew_kurt(arr[:, j])
        dn = math.sqrt(max(1e-12, 1.0 - sk * srs[j] + ((ku - 1.0) / 4.0) * srs[j] ** 2))
        zj = (srs[j] - sr0) * math.sqrt(max(1, T - 1)) / dn
        per_variant[str(col)] = {
            "sharpe_per_period": _round(float(srs[j]), 5),
            "sharpe_annual": _round(float(srs[j]) * math.sqrt(ANNUALIZATION), 4),
            "dsr": _round(_normal_cdf(zj), 4),
        }
    min_trl = None
    if best_sr > 0:
        min_trl = int(math.ceil(1.0 + (1.0 - skew * best_sr + ((kurt - 1.0) / 4.0) * best_sr ** 2)
                                 * (_normal_ppf(0.95) / max(best_sr, 1e-12)) ** 2))
    return {
        "n_trials": N,
        "T": T,
        "best_variant": str(cols[best_idx]),
        "best_sr_per_period": _round(best_sr, 5),
        "best_sr_annual": _round(best_sr * math.sqrt(ANNUALIZATION), 4),
        "sr0_per_period": _round(sr0, 5),
        "sr0_annual": _round(sr0 * math.sqrt(ANNUALIZATION), 4),
        "V_sr_per_period": _round(v_sr, 8),
        "V_sr_source": v_source,
        "skew": _round(skew, 4),
        "kurt_raw": _round(kurt, 4),
        "psr_undeflated": _round(psr, 4),
        "dsr": _round(dsr, 4),
        "min_trl_days": min_trl,
        "per_variant": per_variant,
    }


def pbo_cscv(trial_returns: pd.DataFrame, *, blocks: int = PBO_BLOCKS) -> dict:
    """Probability of Backtest Overfitting by CSCV (Bailey et al. 2017).

    Exact CSCV over all C(blocks, blocks/2) splits using per-block sums/sumsq
    (sample variance from moments), so no split sampling is needed.
    """
    mat = trial_returns.apply(pd.to_numeric, errors="coerce").fillna(0.0)
    T, N = mat.shape
    if T < 8 or N < 2:
        return {"pbo": None, "n_splits": 0, "blocks": 0, "N": int(N), "T": int(T)}
    blocks = min(int(blocks), max(2, T // 5))
    if blocks % 2:
        blocks -= 1
    blocks = max(2, blocks)
    arr = mat.to_numpy(float)
    edges = np.linspace(0, T, blocks + 1).astype(int)
    b_sum = np.zeros((blocks, N))
    b_sq = np.zeros((blocks, N))
    b_n = np.zeros(blocks)
    for bi in range(blocks):
        chunk = arr[edges[bi]:edges[bi + 1]]
        b_n[bi] = chunk.shape[0]
        b_sum[bi] = chunk.sum(axis=0)
        b_sq[bi] = (chunk ** 2).sum(axis=0)
    total_sum = b_sum.sum(axis=0)
    total_sq = b_sq.sum(axis=0)
    total_n = float(b_n.sum())
    half = blocks // 2
    from itertools import combinations
    combs = list(combinations(range(blocks), half))

    def _sr_from_moments(s: np.ndarray, sq: np.ndarray, n: float) -> np.ndarray:
        if n < 2:
            return np.zeros_like(s)
        mean = s / n
        var = (sq - s * s / n) / (n - 1.0)
        out = np.zeros_like(s)
        ok = var > 0
        out[ok] = mean[ok] / np.sqrt(var[ok])
        return out

    below = 0
    ranks: list[int] = []
    logits: list[float] = []
    for comb in combs:
        sel = list(comb)
        is_sum = b_sum[sel].sum(axis=0)
        is_sq = b_sq[sel].sum(axis=0)
        is_n = float(b_n[sel].sum())
        oos_sum = total_sum - is_sum
        oos_sq = total_sq - is_sq
        oos_n = total_n - is_n
        is_sr = _sr_from_moments(is_sum, is_sq, is_n)
        oos_sr = _sr_from_moments(oos_sum, oos_sq, oos_n)
        best = int(np.argmax(is_sr))
        best_oos = float(oos_sr[best])
        less = float(np.sum(oos_sr < best_oos))
        equal = float(np.sum(oos_sr == best_oos))
        rank = max(1.0, min(float(N), 0.5 + less + 0.5 * equal))
        lam = rank / (N + 1.0)
        logit = math.log(lam / (1.0 - lam)) if 0 < lam < 1 else 0.0
        ranks.append(int(round(rank)))
        logits.append(logit)
        if lam <= 0.5:
            below += 1
    return {
        "pbo": _round(below / len(combs), 4),
        "n_splits": len(combs),
        "blocks": blocks,
        "N": int(N),
        "T": int(T),
        "median_logit": _round(float(np.median(logits)), 4),
        "rank_counts": {str(k): int(ranks.count(k)) for k in sorted(set(ranks))},
    }

# ── анализ ──────────────────────────────────────────────────────────────────
def analyze(*, data_dir: Path | str | None = None, refresh: bool = False,
            resamples: int = DEFAULT_RESAMPLES, seed: int = DEFAULT_SEED,
            now_ts: float | None = None) -> dict:
    now_ts = time.time() if now_ts is None else float(now_ts)
    universe = load_universe(data_dir=data_dir, refresh=refresh, now_ts=now_ts)
    prepared: dict[tuple[str, str], pd.DataFrame] = {}
    daily_closes: dict[tuple[str, str], pd.Series] = {}
    for sym, item in universe.items():
        for tf in ("h4", "d1"):
            df = compute_indicators(item[tf])
            prepared[(sym, tf)] = df
            daily_closes[(sym, tf)] = daily_close_series(item[tf])

    trades_by_variant: dict[str, list[dict]] = {}
    for variant in VARIANTS:
        trades_by_variant[variant] = run_variant(universe, variant, prepared=prepared)

    paired: dict[str, dict] = {}
    for scaled, base in PAIRED_BASE.items():
        base_map = {(t["symbol"], t["entry_ts"], t["direction"]): t
                    for t in trades_by_variant.get(base, [])}
        matched = []
        unmatched = 0
        for tr in trades_by_variant.get(scaled, []):
            b = base_map.get((tr["symbol"], tr["entry_ts"], tr["direction"]))
            if b is None:
                unmatched += 1
                continue
            matched.append((tr, b))
        if matched:
            deltas = [tr["net_r"] - b["net_r"] for tr, b in matched]
            addon_deltas = [tr["net_r"] - b["net_r"] for tr, b in matched if tr.get("addon_triggered")]
            noaddon_deltas = [tr["net_r"] - b["net_r"] for tr, b in matched if not tr.get("addon_triggered")]
            paired[scaled] = {
                "base_variant": base,
                "n_scaled": len(trades_by_variant.get(scaled, [])),
                "n_matched": len(matched),
                "n_unmatched_scaled": unmatched,
                "avg_scaled_net_r_matched": _round(_mean([tr["net_r"] for tr, _ in matched]), 4),
                "avg_base_net_r_matched": _round(_mean([b["net_r"] for _, b in matched]), 4),
                "avg_delta_net_r": _round(_mean(deltas), 4),
                "median_delta_net_r": _round(_median(deltas), 4),
                "total_delta_net_r": _round(sum(deltas), 3),
                "share_delta_positive": _round(sum(1 for d in deltas if d > 0) / len(deltas), 4),
                "n_addon": len(addon_deltas),
                "avg_delta_addon_trades": _round(_mean(addon_deltas), 4),
                "avg_delta_no_addon": _round(_mean(noaddon_deltas), 4),
            }
        else:
            paired[scaled] = {"base_variant": base, "n_scaled": len(trades_by_variant.get(scaled, [])),
                              "n_matched": 0, "n_unmatched_scaled": unmatched}

    # TSMOM reference daily series (D1)
    tsmom = run_tsmom(universe, TSMOM_SPEC)

    # daily PnL / returns per swing variant
    daily_r: dict[str, pd.Series] = {}
    daily_ret: dict[str, pd.Series] = {}
    daily_ret_oos: dict[str, pd.Series] = {}
    daily_info: dict[str, dict] = {}
    variant_results: dict[str, dict] = {}
    p_values_oos: dict[str, float] = {}
    p_values_all: dict[str, float] = {}
    cutoffs: dict[str, float | None] = {}
    for variant in VARIANTS:
        spec = VARIANTS[variant]
        trades = trades_by_variant[variant]
        tf = spec["tf"]
        closes = {sym: daily_closes[(sym, tf)] for sym in universe}
        pnl_r, lev = build_daily_pnl(trades, closes)
        ret_capped, lev_info = capped_returns(pnl_r, lev)
        ret_full = fill_calendar(ret_capped)
        daily_r[variant] = pnl_r
        daily_ret[variant] = ret_full
        train, oos, cutoff = split_oos(trades)
        cutoffs[variant] = cutoff
        if cutoff is not None and len(ret_full):
            cutoff_date = pd.Timestamp(cutoff, unit="s", tz="UTC").normalize()
            daily_ret_oos[variant] = fill_calendar(ret_full[ret_full.index >= cutoff_date])
        else:
            daily_ret_oos[variant] = pd.Series(dtype=float)
        ci_oos = bootstrap_mean_ci([t["net_r"] for t in oos],
                                   _entry_date_clusters(oos) if oos else None,
                                   resamples=resamples, seed=seed,
                                   key=f"{variant}:oos")
        ci_all = bootstrap_mean_ci([t["net_r"] for t in trades],
                                   _entry_date_clusters(trades) if trades else None,
                                   resamples=resamples, seed=seed,
                                   key=f"{variant}:all")
        cr_oos = (cluster_robust_mean([t["net_r"] for t in oos], _entry_date_clusters(oos))
                  if len(oos) >= 3 else {"mean": _mean([t["net_r"] for t in oos]),
                                         "se": None, "t": None, "p": 1.0, "clusters": 0})
        cr_all = (cluster_robust_mean([t["net_r"] for t in trades], _entry_date_clusters(trades))
                  if len(trades) >= 3 else {"mean": _mean([t["net_r"] for t in trades]),
                                            "se": None, "t": None, "p": 1.0, "clusters": 0})
        p_values_oos[variant] = float(cr_oos.get("p") if cr_oos.get("p") is not None else 1.0)
        p_values_all[variant] = float(cr_all.get("p") if cr_all.get("p") is not None else 1.0)
        daily_info[variant] = lev_info
        by_symbol = _group_metrics(trades, lambda tr: tr["symbol"])
        by_symbol_oos = _group_metrics(oos, lambda tr: tr["symbol"])
        by_year = _group_metrics(trades, lambda tr: tr["entry_utc"][:4])
        by_year_oos = _group_metrics(oos, lambda tr: tr["entry_utc"][:4])
        variant_results[variant] = {
            "spec": {**spec, "tf": tf},
            "trades": len(trades),
            "metrics_all": trade_metrics(trades),
            "metrics_train": trade_metrics(train),
            "metrics_oos": trade_metrics(oos),
            "oos_cutoff_utc": _iso(cutoff),
            "bootstrap_ci_oos_avg_net_r": ci_oos,
            "bootstrap_ci_all_avg_net_r": ci_all,
            "cluster_t_oos": cr_oos,
            "cluster_t_all": cr_all,
            "daily_all": perf_metrics(ret_capped),
            "daily_oos": perf_metrics(daily_ret_oos[variant]),
            "leverage": lev_info,
            "by_symbol": by_symbol,
            "by_symbol_oos": by_symbol_oos,
            "by_year": by_year,
            "by_year_oos": by_year_oos,
            "costs_note": ("gross и net раздельно; издержки = roundtrip спред+комиссия+"
                           "проскальзывание + swap_pct_per_day×дни; BTC измерен, "
                           "FX/XAU/DAX — assumption (measured=false)"),
        }

    # secondary common window: last 2 years (2025-01-02 .. 2026-12-30) for all variants
    common_oos_start = pd.Timestamp("2025-01-02", tz="UTC")
    common_oos_end = pd.Timestamp("2026-12-30", tz="UTC")
    common_start_ts = common_oos_start.timestamp()
    common_end_ts = (common_oos_end + pd.Timedelta(days=1)).timestamp()
    for variant in VARIANTS:
        trs = trades_by_variant[variant]
        sub = [t for t in trs if common_start_ts <= float(t["entry_ts"]) < common_end_ts]
        m = trade_metrics(sub)
        ci = bootstrap_mean_ci([t["net_r"] for t in sub],
                               _entry_date_clusters(sub) if sub else None,
                               resamples=resamples, seed=seed, key=f"{variant}:common2y")
        s = daily_ret[variant]
        s2 = s[(s.index >= common_oos_start) & (s.index <= common_oos_end)]
        variant_results[variant]["common_oos_2y"] = {
            "window": "2025-01-02..2026-12-30",
            "metrics": m,
            "bootstrap_ci_avg_net_r": ci,
            "daily": perf_metrics(fill_calendar(s2)),
        }

    for scaled, info in paired.items():
        variant_results[scaled]["paired_vs_base"] = info

    # TSMOM reference daily returns (cap leverage already applied in run_tsmom)
    tsmom_daily = fill_calendar(tsmom["daily"])
    tsmom_gross = fill_calendar(tsmom["daily_gross"])
    tsmom_daily_oos = pd.Series(dtype=float)
    tsmom_info: dict[str, Any] = {"spec": TSMOM_SPEC, "rebalances": tsmom.get("rebalances")}
    if len(tsmom_daily):
        tsmom_info["daily_all"] = perf_metrics(tsmom_daily)
        tsmom_info["daily_gross_all"] = perf_metrics(tsmom_gross)
        start = tsmom_daily.index[0]
        end = tsmom_daily.index[-1]
        cutoff_ts = start + pd.Timedelta(days=OOS_FRACTION * max(1, (end - start).days))
        tsmom_daily_oos = tsmom_daily[tsmom_daily.index >= cutoff_ts]
        tsmom_info["daily_oos"] = perf_metrics(tsmom_daily_oos)
        tsmom_info["oos_cutoff_utc"] = str(cutoff_ts)[:10]
        tsmom_info["max_gross_leverage"] = _round(float(tsmom["gross_leverage"].max()), 3)
        tsmom_info["avg_gross_leverage"] = _round(float(tsmom["gross_leverage"].mean()), 3)
        tsmom_info["avg_daily_tx_cost"] = _round(float(tsmom["tx_cost"].mean()), 6)
        tsmom_info["avg_daily_swap_cost"] = _round(float(tsmom["swap_cost"].mean()), 6)
        tsmom_info["total_tx_cost"] = _round(float(tsmom["tx_cost"].sum()), 4)
        tsmom_info["total_swap_cost"] = _round(float(tsmom["swap_cost"].sum()), 4)
        tsmom_info["avg_turnover"] = _round(float(tsmom["turnover"].mean()), 4)
        tsmom_info["by_year"] = {}
        for year, grp in tsmom_daily.groupby(tsmom_daily.index.year):
            tsmom_info["by_year"][str(year)] = perf_metrics(grp)
        vals = tsmom_daily.to_numpy(float)
        sd = float(np.std(vals, ddof=1)) if len(vals) > 1 else 0.0
        tstat = (float(np.mean(vals)) / (sd / math.sqrt(len(vals)))) if sd > 0 else 0.0
        s_common = tsmom_daily[(tsmom_daily.index >= common_oos_start) & (tsmom_daily.index <= common_oos_end)]
        tsmom_info["common_oos_2y"] = {
            "window": "2025-01-02..2026-12-30",
            "daily": perf_metrics(fill_calendar(s_common)),
        }
        g_all = tsmom_info.get("daily_gross_all") or {}
        n_all = tsmom_info.get("daily_all") or {}
        tsmom_info["gross_vs_net"] = {
            "gross_total_return": g_all.get("total_return"),
            "net_total_return": n_all.get("total_return"),
            "gross_sharpe": g_all.get("sharpe"),
            "net_sharpe": n_all.get("sharpe"),
            "cost_drag_total_return": _round((n_all.get("total_return") or 0) - (g_all.get("total_return") or 0), 4),
        }
        tsmom_info["daily_t_stat"] = _round(tstat, 4)
        tsmom_info["daily_p_normal_two_sided"] = _round(2.0 * (1.0 - _normal_cdf(abs(tstat))), 6)
    variant_results[TSMOM_VARIANT] = tsmom_info

    # buy & hold benchmark (D1 equal weight, daily rebalanced, gross)
    bh_series = _buy_hold_returns(universe)
    bh_all = perf_metrics(bh_series)
    bh_info = {"spec": "equal-weight daily-rebalanced buy & hold of 10 instruments, D1, gross",
               "daily_all": bh_all}

    # common trial matrix for DSR/PBO: common dates where all swing variants + TSMOM exist
    trial_series: dict[str, pd.Series] = {}
    for variant in VARIANTS:
        trial_series[variant] = daily_ret[variant]
    if len(tsmom_daily):
        trial_series[TSMOM_VARIANT] = tsmom_daily
    common_start = max(s.index[0] for s in trial_series.values() if len(s))
    common_end = min(s.index[-1] for s in trial_series.values() if len(s))
    common_idx = pd.date_range(common_start, common_end, freq="D", tz="UTC")
    trial_matrix = pd.DataFrame({
        name: s.reindex(common_idx).fillna(0.0) for name, s in trial_series.items()
    }, index=common_idx)
    dsr = deflated_sharpe(trial_matrix, n_trials=len(ALL_TRIALS))
    pbo = pbo_cscv(trial_matrix, blocks=PBO_BLOCKS)
    # sensitivity: D1-only long window (A2, C1, E2, T1) — H4 history is short
    d1_trials = {v: daily_ret[v] for v in VARIANTS if VARIANTS[v]["tf"] == "d1"}
    if len(tsmom_daily):
        d1_trials[TSMOM_VARIANT] = tsmom_daily
    d1_sens = {"note": "sensitivity only: D1 trials on common long window; primary uses all 9 trials on 2024-05..2026-12"}
    if len(d1_trials) >= 2:
        d1_start = max(s.index[0] for s in d1_trials.values() if len(s))
        d1_end = min(s.index[-1] for s in d1_trials.values() if len(s))
        d1_idx = pd.date_range(d1_start, d1_end, freq="D", tz="UTC")
        d1_matrix = pd.DataFrame({name: s.reindex(d1_idx).fillna(0.0)
                                  for name, s in d1_trials.items()}, index=d1_idx)
        d1_sens.update({
            "start_utc": str(d1_start)[:10], "end_utc": str(d1_end)[:10],
            "days": int(len(d1_idx)), "trials": list(d1_trials),
            "dsr": deflated_sharpe(d1_matrix, n_trials=len(d1_trials)),
            "pbo": pbo_cscv(d1_matrix, blocks=PBO_BLOCKS),
        })

    # BH-FDR across swing variants (trade-level OOS / all net R)
    q_oos = bh_fdr([p_values_oos[v] for v in VARIANTS])
    q_all = bh_fdr([p_values_all[v] for v in VARIANTS])
    for i, variant in enumerate(VARIANTS):
        variant_results[variant]["fdr"] = {
            "p_oos": _round(p_values_oos[variant], 6),
            "q_oos": _round(q_oos[i], 6),
            "p_all": _round(p_values_all[variant], 6),
            "q_all": _round(q_all[i], 6),
        }

    # correlation with buy & hold on common dates
    for variant in VARIANTS:
        s = daily_ret[variant]
        if len(s) and len(bh_series):
            idx = s.index.intersection(bh_series.index)
            if len(idx) > 2:
                a = s.reindex(idx).to_numpy(float)
                b = bh_series.reindex(idx).to_numpy(float)
                if np.std(a) > 0 and np.std(b) > 0:
                    variant_results[variant]["corr_buy_hold"] = _round(float(np.corrcoef(a, b)[0, 1]), 4)
                else:
                    variant_results[variant]["corr_buy_hold"] = None
    if len(tsmom_daily) and len(bh_series):
        idx = tsmom_daily.index.intersection(bh_series.index)
        if len(idx) > 2:
            a = tsmom_daily.reindex(idx).to_numpy(float)
            b = bh_series.reindex(idx).to_numpy(float)
            tsmom_info["corr_buy_hold"] = _round(float(np.corrcoef(a, b)[0, 1]), 4) if np.std(a) > 0 and np.std(b) > 0 else None

    # reference gate for TSMOM (not primary; kept for completeness)
    if len(tsmom_daily):
        yr = [v for v in (tsmom_info.get("by_year") or {}).values() if v.get("n_days", 0) >= 20]
        yr_pos = sum(1 for v in yr if (v.get("total_return") or 0) > 0)
        yr_share = yr_pos / len(yr) if yr else None
        dsr_t = (dsr.get("per_variant") or {}).get(TSMOM_VARIANT) or {}
        tsmom_info["gate_reference"] = {
            "checks": {
                "oos_sharpe_gt_0_5": bool((tsmom_info.get("daily_oos") or {}).get("sharpe", 0) > 0.5),
                "all_sharpe_gt_0_5": bool((tsmom_info.get("daily_all") or {}).get("sharpe", 0) > 0.5),
                "dsr_ge_0_95": bool((dsr_t.get("dsr") or 0) >= 0.95),
                "pbo_lt_0_5": bool(pbo.get("pbo") is not None and pbo["pbo"] < 0.5),
                "years_positive_share_ge_0_5": bool(yr_share is not None and yr_share >= 0.5),
            },
            "years_positive": yr_pos, "years_tested": len(yr),
            "years_positive_share": _round(yr_share, 4),
            "passed": False,
            "note": "reference only: fails DSR and all-period Sharpe <0.5; OOS subperiod 2023-2026 is favorable",
        }
        tsmom_info["gate_reference"]["passed"] = all(tsmom_info["gate_reference"]["checks"].values())

    # attach DSR per variant and evaluate gates
    dsr_pv = dsr.get("per_variant") or {}
    for variant in VARIANTS:
        variant_results[variant]["dsr"] = dsr_pv.get(variant)
        variant_results[variant]["gate"] = _gate_variant(
            variant_results[variant], dsr_pv.get(variant), pbo, q_oos[list(VARIANTS).index(variant)])

    passed = [v for v in VARIANTS if variant_results[v]["gate"]["passed"]]
    verdict = {
        "any_passed": bool(passed),
        "passed_variants": passed,
        "summary": ("есть прошедшие гейты: " + ", ".join(passed)) if passed else
                   "ни один заранее зафиксированный свинг-вариант не прошёл все гейты",
        "next_step": (
            "paper forward-портфель: свинг-сигналы на H4/D1, вход next-open, горизонт 1–5 дней, "
            "доливки 0.5R на +1R с переводом стопа в БУ, издержки по символам + swap"
        ) if passed else "направление на наших данных/издержках не подтвердилось; не внедрять в rulebook",
    }

    # data summary
    data_summary = {}
    for sym, item in universe.items():
        data_summary[sym] = {
            "crypto": item["crypto"],
            "costs": item["cost"],
            "hygiene": item["hygiene"],
            "source": item.get("source"),
        }

    result = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": _iso(now_ts),
        "inputs": {
            "symbols": list(universe),
            "data": data_summary,
            "data_dir": str(data_dir or DEFAULT_DATA_DIR),
            "costs_note": ("BTCUSD measured=true (Kraken spread + Binance taker roundtrip); "
                           "FX/XAU/DAX assumption measured=false; swap — как стоимость "
                           "(положительный swap_pct_per_day всегда вычитается)"),
        },
        "settings": {
            "oos_fraction": OOS_FRACTION,
            "risk_fraction_per_1r": RISK_FRACTION,
            "max_gross_leverage": MAX_GROSS_LEVERAGE,
            "bootstrap_resamples": resamples,
            "seed": seed,
            "annualization_days": ANNUALIZATION,
            "pbo_blocks": PBO_BLOCKS,
            "fdr_method": "Benjamini-Hochberg",
            "gates": GATES,
            "trial_count": len(ALL_TRIALS),
            "trials": ALL_TRIALS,
            "variants_note": ("все варианты зафиксированы заранее; параметры не подбирались "
                              "по результату; все попытки входят в DSR/PBO/FDR"),
        },
        "variants": variant_results,
        "benchmark_buy_hold": bh_info,
        "reference_m15_rules": {
            "source": "HOME-26 entry_analysis.json (8 M15 rules, journal n=5596)",
            "n": 5596, "hit": 0.2843,
            "avg_gross_r": 0.0124, "avg_cost_r": 0.1564, "avg_net_r": -0.1441,
            "ci95": [-0.183, -0.1055],
            "oos_n": 1711, "oos_avg_net_r": -0.0934, "oos_ci95": [-0.1671, -0.006],
        },
        "overfitting": {
            "dsr": dsr,
            "pbo": pbo,
            "fdr": {v: variant_results[v]["fdr"] for v in VARIANTS},
            "sensitivity_d1_long_window": d1_sens,
            "trial_matrix": {
                "start_utc": str(common_start)[:10],
                "end_utc": str(common_end)[:10],
                "days": int(len(common_idx)),
                "columns": list(trial_matrix.columns),
                "sharpe_annual_by_trial": {
                    col: _round(_sharpe_per_period(trial_matrix[col].to_numpy(float))
                                * math.sqrt(ANNUALIZATION), 4)
                    for col in trial_matrix.columns
                },
            },
        },
        "verdict": verdict,
    }
    return result


def _buy_hold_returns(universe: dict) -> pd.Series:
    closes = {}
    for sym, item in universe.items():
        df = item["d1"]
        if df is None or df.empty:
            continue
        s = df["close"].copy()
        s.index = pd.DatetimeIndex(s.index).normalize()
        closes[sym] = s[~s.index.duplicated(keep="last")].sort_index()
    if not closes:
        return pd.Series(dtype=float)
    start = max(s.index[0] for s in closes.values())
    end = min(s.index[-1] for s in closes.values())
    calendar = pd.date_range(start, end, freq="D", tz="UTC")
    px = pd.DataFrame({sym: s.reindex(calendar).ffill() for sym, s in closes.items()}, index=calendar)
    rets = px.pct_change().fillna(0.0)
    rets = rets.where(px.notna(), 0.0)
    return rets.mean(axis=1)


def _gate_variant(res: dict, dsr_v: dict | None, pbo: dict, q_oos: float) -> dict:
    m_all = res["metrics_all"]
    m_train = res["metrics_train"]
    m_oos = res["metrics_oos"]
    ci_oos = res["bootstrap_ci_oos_avg_net_r"]
    by_symbol_oos = res.get("by_symbol_oos") or {}
    by_year_oos = res.get("by_year_oos") or {}
    sym_ok = [s for s, st in by_symbol_oos.items()
              if st["n"] >= GATES["min_symbol_n"] and (st["avg_net_r"] or 0) > 0]
    sym_tested = [s for s, st in by_symbol_oos.items() if st["n"] >= GATES["min_symbol_n"]]
    years_ok = [y for y, st in by_year_oos.items()
                if st["n"] >= GATES["min_year_n"] and (st["avg_net_r"] or 0) > 0]
    years_tested = [y for y, st in by_year_oos.items() if st["n"] >= GATES["min_year_n"]]
    year_share = (len(years_ok) / len(years_tested)) if years_tested else None
    checks = {
        "oos_n_ge_min": (m_oos["n"] or 0) >= GATES["min_oos_n"],
        "oos_avg_net_r_gt_0": (m_oos["avg_net_r"] or 0) > GATES["min_oos_avg_r"],
        "oos_bootstrap_ci_lower_gt_0": (ci_oos[0] is not None and ci_oos[0] > GATES["oos_bootstrap_ci_lower_gt"]),
        "train_avg_net_r_gt_0": (m_train["avg_net_r"] or 0) > GATES["min_train_avg_r"],
        "fdr_q_le_max": (q_oos <= GATES["fdr_q_max"]),
        "dsr_ge_min": bool(dsr_v and (dsr_v.get("dsr") or 0) >= GATES["dsr_min"]),
        "pbo_lt_max": bool(pbo.get("pbo") is not None and pbo["pbo"] < GATES["pbo_max"]),
        "symbols_positive_ge_min": len(sym_ok) >= GATES["min_symbols_positive"],
        "years_positive_share_ge_min": (year_share is not None
                                        and year_share >= GATES["min_years_positive_share"]),
    }
    reasons = []
    if not checks["oos_n_ge_min"]:
        reasons.append(f"OOS n={m_oos['n']} < {GATES['min_oos_n']} (мало данных)")
    if not checks["oos_avg_net_r_gt_0"]:
        reasons.append(f"OOS avg_net_r={m_oos['avg_net_r']} <= 0")
    if not checks["oos_bootstrap_ci_lower_gt_0"]:
        reasons.append(f"OOS bootstrap CI lower={ci_oos[0]} <= 0")
    if not checks["train_avg_net_r_gt_0"]:
        reasons.append(f"train avg_net_r={m_train['avg_net_r']} <= 0")
    if not checks["fdr_q_le_max"]:
        reasons.append(f"BH-FDR q_oos={q_oos:.4f} > {GATES['fdr_q_max']}")
    if not checks["dsr_ge_min"]:
        reasons.append(f"DSR={dsr_v.get('dsr') if dsr_v else None} < {GATES['dsr_min']}")
    if not checks["pbo_lt_max"]:
        reasons.append(f"PBO={pbo.get('pbo')} >= {GATES['pbo_max']}")
    if not checks["symbols_positive_ge_min"]:
        reasons.append(f"positive symbols OOS {len(sym_ok)}/{len(sym_tested)} < {GATES['min_symbols_positive']}")
    if not checks["years_positive_share_ge_min"]:
        reasons.append(f"positive years OOS share={_round(year_share, 3)} < {GATES['min_years_positive_share']}")
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "reasons": reasons,
        "oos_positive_symbols": sym_ok,
        "oos_tested_symbols": sym_tested,
        "oos_positive_years": years_ok,
        "oos_tested_years": years_tested,
        "oos_year_positive_share": _round(year_share, 4),
        "all_metrics_ref": {"n": m_all["n"], "avg_net_r": m_all["avg_net_r"]},
    }


def _print_summary(result: dict) -> None:
    print(f"Window trials: {result['overfitting']['trial_matrix']['start_utc']} .. "
          f"{result['overfitting']['trial_matrix']['end_utc']} "
          f"({result['overfitting']['trial_matrix']['days']} days, N={result['settings']['trial_count']})")
    print(f"{'variant':26s} {'n':>4s} {'oos_n':>5s} {'hit':>5s} {'gross':>7s} {'cost':>6s} "
          f"{'net':>7s} {'oos_net':>8s} {'CI_oos':>18s} {'q':>7s} {'DSR':>6s} {'pass'}")
    for v in ALL_TRIALS:
        res = result["variants"].get(v)
        if not res:
            continue
        if v == TSMOM_VARIANT:
            da = res.get("daily_all", {})
            do = res.get("daily_oos", {})
            print(f"{v:26s} {'-':>4s} {'-':>5s} {'-':>5s} {'-':>7s} {'-':>6s} {'-':>7s} "
                  f"{str(do.get('sharpe')):>8s} {'-':>18s} {'-':>7s} "
                  f"{str((res.get('dsr') or {}).get('dsr')):>6s} reference")
            continue
        ma = res["metrics_all"]
        mo = res["metrics_oos"]
        ci = res["bootstrap_ci_oos_avg_net_r"]
        ci_s = f"[{ci[0]}, {ci[1]}]"
        q = res["fdr"]["q_oos"]
        dsr_v = (res.get("dsr") or {}).get("dsr")
        passed = res["gate"]["passed"]
        print(f"{v:26s} {ma['n']:4d} {mo['n']:5d} {ma['hit_rate']:5.2f} {ma['avg_gross_r']:+7.3f} "
              f"{ma['avg_cost_r']:6.3f} {ma['avg_net_r']:+7.3f} {mo['avg_net_r']:+8.3f} "
              f"{ci_s:>18s} {q:7.4f} {str(dsr_v):>6s} {'YES' if passed else 'no'}")
    print(f"PBO={result['overfitting']['pbo'].get('pbo')} "
          f"(blocks={result['overfitting']['pbo'].get('blocks')}, splits={result['overfitting']['pbo'].get('n_splits')}); "
          f"DSR best={result['overfitting']['dsr'].get('best_variant')} "
          f"dsr={result['overfitting']['dsr'].get('dsr')} "
          f"sr0_annual={result['overfitting']['dsr'].get('sr0_annual')}")
    bh = result["benchmark_buy_hold"]["daily_all"]
    print(f"Buy&hold: CAGR={bh.get('cagr')} vol={bh.get('ann_vol')} Sharpe={bh.get('sharpe')} "
          f"maxDD={bh.get('max_dd')}")
    print(f"Verdict: {result['verdict']['summary']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Swing (1–5d) honest backtest research")
    parser.add_argument("--data-dir", default="")
    parser.add_argument("--refresh", action="store_true", help="refetch Yahoo data into cache")
    parser.add_argument("--out", default="", help="write report JSON here")
    parser.add_argument("--trades-out", default="", help="write all trades JSONL here")
    parser.add_argument("--resamples", type=int, default=DEFAULT_RESAMPLES)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    result = analyze(
        data_dir=args.data_dir or None,
        refresh=args.refresh,
        resamples=args.resamples,
        seed=args.seed,
    )
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.trades_out:
        universe = load_universe(data_dir=args.data_dir or None)
        prepared = {}
        for sym, item in universe.items():
            for tf in ("h4", "d1"):
                prepared[(sym, tf)] = compute_indicators(item[tf])
        path = Path(args.trades_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for variant in VARIANTS:
                for tr in run_variant(universe, variant, prepared=prepared):
                    fh.write(json.dumps(tr, ensure_ascii=False) + "\n")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        _print_summary(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
