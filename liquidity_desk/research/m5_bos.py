"""m5_bos.py — offline research bench for the M5 BOS sniper strategy.

Research-only harness around the existing `m5_sniper.check` rules. It feeds
closed M5 bars as a historical window, derives causal D1/H4 trend labels from
closed higher-timeframe bars, enters on the next M5 open (never on the signal
close), and evaluates stop-first through the shared M15 evaluator. Nothing
here is wired to live alerts, paper auto or `signal_from_features()`.

The live M5 sniper marks Kill Zone and H4 agreement as labels, not filters;
this bench records them on every event so results can be compared for all
signals, Kill-Zone-only signals and H4-agreeing signals without changing live
behaviour. Costs are an explicit assumption (`measured=False`).
"""

from __future__ import annotations

import bisect
import math

import pandas as pd

from liquidity_desk.research import m5_sniper
from liquidity_desk.research.m15_strategies import evaluate_events, summarize
from liquidity_desk.trading.strategy import ema

NOTE = (
    "Research only: offline M5 BOS study, next-open entry, stop-first, costs "
    "assumption (measured=False). Reuses live M5 rules but places no orders, "
    "does not change live signals, and is not a profitability claim."
)
LOOKBACK = m5_sniper.LOOKBACK
WINDOW_BARS = LOOKBACK + 5
DEFAULTS = {"max_hold_bars": 24, "cost_r": 0.05, "dedup_hours": 12}


def _to_df(bars, *, label: str = "bars") -> pd.DataFrame:
    """Normalize a list of OHLC dicts or a DataFrame to a UTC DatetimeIndex."""
    if isinstance(bars, pd.DataFrame):
        df = bars.copy()
        if not isinstance(df.index, pd.DatetimeIndex):
            raise ValueError(f"{label}: DataFrame index must be DatetimeIndex")
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        else:
            df.index = df.index.tz_convert("UTC")
        cols = ["open", "high", "low", "close"]
        if any(c not in df.columns for c in cols):
            raise ValueError(f"{label}: open/high/low/close required")
        df = df[cols].astype(float)
        if df.empty:
            raise ValueError(f"{label}: empty")
        if not df.index.is_monotonic_increasing:
            df = df.sort_index()
        return df
    if not isinstance(bars, (list, tuple)) or not bars:
        raise ValueError(f"{label}: expected a non-empty list or DataFrame")
    rows = []
    times = []
    for idx, row in enumerate(bars):
        if not isinstance(row, dict):
            raise ValueError(f"{label}[{idx}]: expected an object")
        try:
            t = float(row["time"])
            o = float(row["open"])
            h = float(row["high"])
            lo = float(row["low"])
            c = float(row["close"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{label}[{idx}]: time/open/high/low/close required") from exc
        vals = (t, o, h, lo, c)
        if any(isinstance(v, bool) or not math.isfinite(v) for v in vals):
            raise ValueError(f"{label}[{idx}]: non-finite OHLC/time")
        if min(o, h, lo, c) <= 0 or h < max(o, c) or lo > min(o, c):
            raise ValueError(f"{label}[{idx}]: invalid OHLC geometry")
        if times and t <= times[-1]:
            raise ValueError(f"{label}[{idx}]: bars must be strictly time-ordered")
        times.append(t)
        rows.append((o, h, lo, c))
    idx = pd.to_datetime(times, unit="s", utc=True)
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)


def _rows(df: pd.DataFrame) -> list[dict]:
    return [
        {"time": float(ts.timestamp()), "open": float(r.open),
         "high": float(r.high), "low": float(r.low), "close": float(r.close)}
        for ts, r in zip(df.index, df.itertuples(index=False))
    ]


def _trend_label(close: float, ema_value: float) -> str:
    return "bullish" if close > ema_value else "bearish"


def _d1_trends(df1: pd.DataFrame, bar_times) -> list[str | None]:
    """Causal D1 EMA50 label: only days strictly before the bar date."""
    if df1 is None or len(df1) < 50:
        return [None] * len(bar_times)
    closes = df1["close"].astype(float)
    e50 = ema(closes, 50)
    labels = [_trend_label(float(c), float(e)) for c, e in zip(closes, e50)]
    dates = [ts.date() for ts in df1.index]
    out = []
    for ts in bar_times:
        idx = bisect.bisect_left(dates, ts.date()) - 1
        out.append(labels[idx] if idx >= 0 else None)
    return out


def _h4_trends(df5: pd.DataFrame, bar_times, h4_df: pd.DataFrame | None = None) -> list[str | None]:
    """Causal H4 EMA50 label from completed 4h bars (optional bonus tag)."""
    if h4_df is not None:
        src = h4_df
    else:
        src = df5.resample("4h", label="left", closed="left").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last"}
        ).dropna()
    if src is None or len(src) < 50:
        return [None] * len(bar_times)
    closes = src["close"].astype(float)
    e50 = ema(closes, 50)
    labels = [_trend_label(float(c), float(e)) for c, e in zip(closes, e50)]
    labels_at = list(src.index)
    out = []
    for ts in bar_times:
        cutoff = ts - pd.Timedelta(hours=4)
        idx = bisect.bisect_right(labels_at, cutoff) - 1
        out.append(labels[idx] if idx >= 0 else None)
    return out


def detect_events(df5, df1, *, symbol: str, params: dict | None = None,
                  cfg: dict | None = None, start_bar: int | None = None,
                  end_bar: int | None = None, h4_df=None,
                  kz_only: bool = False, dedup_hours: float = 12.0) -> list[dict]:
    """Detect next-open M5 BOS events from closed bars only.

    `start_bar` is inclusive and `end_bar` exclusive; both index the 5m
    frame. The signal bar must have a following bar for next-open entry.
    """
    df5 = _to_df(df5, label="m5")
    df1 = _to_df(df1, label="d1")
    h4 = _to_df(h4_df, label="h4") if h4_df is not None else None
    n = len(df5)
    if n < WINDOW_BARS + 1:
        raise ValueError("not enough M5 bars for M5 BOS research")
    start = max(WINDOW_BARS - 1, int(start_bar) if start_bar is not None else WINDOW_BARS - 1)
    end = min(n - 1, int(end_bar) if end_bar is not None else n - 1)
    if end <= start:
        return []
    params = params or {}
    is_crypto = bool(params.get("crypto"))
    d1_trends = _d1_trends(df1, df5.index)
    h4_trends = _h4_trends(df5, df5.index, h4)
    last_by_side: dict[int, float] = {}
    events = []
    for i in range(start, end):
        window = df5.iloc[i - (WINDOW_BARS - 1):i + 1]
        res = m5_sniper.check(symbol, symbol, params, cfg=cfg,
                              d1_trend=d1_trends[i], h4_trend=h4_trends[i],
                              at_ts=df5.index[i], df5=window)
        if not res:
            continue
        if kz_only and not is_crypto and not res.get("kz_in"):
            continue
        side = 1 if res.get("dir") == "buy" else -1
        entry_bar = i + 1
        try:
            entry = float(df5["open"].iloc[entry_bar])
            stop = float(res["sl"])
            tp = float(res["tp"])
        except (TypeError, ValueError, KeyError):
            continue
        if not all(math.isfinite(v) for v in (entry, stop, tp)):
            continue
        if side == 1 and not (stop < entry < tp):
            continue
        if side == -1 and not (tp < entry < stop):
            continue
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        tp_r = abs(tp - entry) / risk
        if not math.isfinite(tp_r) or tp_r <= 0:
            continue
        sig_ts = float(df5.index[i].timestamp())
        if float(dedup_hours) > 0:
            last = last_by_side.get(side)
            if last is not None and sig_ts - last < float(dedup_hours) * 3600:
                continue
        last_by_side[side] = sig_ts
        events.append({
            "strategy": "m5_sniper", "side": side,
            "signal_bar": i, "entry_bar": entry_bar,
            "entry": round(entry, 8), "stop": round(stop, 8),
            "tp": round(tp, 8), "tp_r": round(tp_r, 6),
            "signal_close": round(float(df5["close"].iloc[i]), 8),
            "signal_rr": res.get("rr"),
            "signal_time": df5.index[i].isoformat(),
            "entry_time": df5.index[entry_bar].isoformat(),
            "d1_trend": res.get("d1_trend"),
            "h4_ok": res.get("h4_ok"),
            "kz_in": bool(res.get("kz_in")),
            "kz_name": res.get("kz_name"),
            "is_crypto": is_crypto,
        })
    return events


def backtest_m5(df5, df1, *, symbol: str, params: dict | None = None,
                cfg: dict | None = None, cost_r: float = 0.05,
                max_hold_bars: int = 24, start_bar: int | None = None,
                end_bar: int | None = None, h4_df=None,
                kz_only: bool = False, dedup_hours: float = 12.0) -> dict:
    """Run the M5 BOS detector plus deterministic next-open evaluation."""
    df5 = _to_df(df5, label="m5")
    events = detect_events(df5, df1, symbol=symbol, params=params, cfg=cfg,
                           start_bar=start_bar, end_bar=end_bar, h4_df=h4_df,
                           kz_only=kz_only, dedup_hours=dedup_hours)
    trades = evaluate_events(_rows(df5), events, cost_r=cost_r,
                             max_hold_bars=max_hold_bars)
    return {
        "strategy": "m5_sniper", "symbol": symbol,
        "read_only": True, "production_change_allowed": False,
        "costs": {"cost_r": cost_r, "measured": False, "source": "assumption"},
        "filters": {"kz_only": bool(kz_only), "dedup_hours": float(dedup_hours)},
        "events": events, "trades": trades, "summary": summarize(trades),
        "note": NOTE,
    }
