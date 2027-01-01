"""grader.py — единый детерминированный грейдер прогнозов по свечам.

Правила:
- known_at = close бара сигнала + latency (по умолчанию 5 c);
- исполнение оценивается только по барам ПОСЛЕ бара сигнала;
- stop-first внутри бара (если бар касается и стопа, и цели — стоп);
- timeout — close последнего бара окна window_bars;
- R: gross = (exit - entry)*dir / |entry - stop|, net = gross - cost_r
  (core/costs.py; при недоступности — явная assumption-пометка);
- MFE/MAE — по high/low будущих баров до выхода, в R;
- bars_to_target — номер бара окна, где достигнута цель (иначе null).
"""
from __future__ import annotations

import math
from typing import Any

from liquidity_desk.desk.models import (
    CLOSED_STATUSES, DEFAULT_LATENCY_S, finite, iso_utc, parse_iso, tf_seconds,
)

FALLBACK_COST_R = 0.05
_FALLBACK_COST_SOURCE = "assumption-fallback"


def _bar_list(bars: Any) -> list[dict]:
    """Принимает DataFrame или список dict; валидирует OHLC и сортирует."""
    rows = []
    if bars is None:
        return rows
    if hasattr(bars, "iterrows") and not isinstance(bars, (list, tuple, dict)):
        for ts, row in bars.iterrows():
            try:
                t = int(ts.timestamp()) if hasattr(ts, "timestamp") else int(ts)
            except Exception:
                continue
            try:
                item = {
                    "time": t,
                    "open": float(row["open"]), "high": float(row["high"]),
                    "low": float(row["low"]), "close": float(row["close"]),
                    "volume": float(row.get("volume", 0.0) or 0.0),
                }
            except Exception:
                continue
            rows.append(item)
    elif isinstance(bars, dict):
        # {"bars": [...]} envelope
        return _bar_list(bars.get("bars"))
    else:
        for b in bars:
            if not isinstance(b, dict):
                continue
            t_raw = b.get("time", b.get("ts"))
            if isinstance(t_raw, str):
                dt = parse_iso(t_raw)
                if dt is None:
                    continue
                t = int(dt.timestamp())
            elif finite(t_raw):
                t = int(t_raw)
            else:
                continue
            try:
                item = {
                    "time": t,
                    "open": float(b["open"]), "high": float(b["high"]),
                    "low": float(b["low"]), "close": float(b["close"]),
                    "volume": float(b.get("volume", 0.0) or 0.0),
                }
            except (KeyError, TypeError, ValueError):
                continue
            rows.append(item)
    clean = []
    seen = set()
    for b in rows:
        vals = (b["open"], b["high"], b["low"], b["close"])
        if any(not math.isfinite(v) or v <= 0 for v in vals):
            continue
        if b["high"] < b["low"] or b["high"] < max(b["open"], b["close"]) \
                or b["low"] > min(b["open"], b["close"]):
            continue
        if b["time"] in seen:
            continue
        seen.add(b["time"])
        clean.append(b)
    clean.sort(key=lambda b: b["time"])
    return clean


def validate_bars(bars: Any) -> list[dict]:
    return _bar_list(bars)


def signal_bar_time(signal: dict, latency_s: int = DEFAULT_LATENCY_S) -> int | None:
    bt = signal.get("bar_time")
    if finite(bt):
        return int(bt)
    known = parse_iso(signal.get("known_at_utc"))
    if known is None:
        return None
    return int(known.timestamp()) - tf_seconds(signal.get("tf")) - int(latency_s)


def _cost_for(symbol: str, entry: float, stop: float, days: float) -> dict:
    try:
        from liquidity_desk.core.costs import cost_r
        c = cost_r(symbol, entry, stop, days=max(0.0, days))
        return {
            "cost_r": float(c.get("cost_r") or 0.0),
            "measured": bool(c.get("measured")),
            "source": str(c.get("source") or "assumption"),
        }
    except Exception:
        return {"cost_r": FALLBACK_COST_R, "measured": False,
                "source": _FALLBACK_COST_SOURCE}


def _targets(signal: dict, direction: str) -> list[dict]:
    entry = (signal.get("entry") or {}).get("price") if isinstance(signal.get("entry"), dict) \
        else signal.get("entry")
    out = []
    for t in signal.get("targets") or []:
        if not isinstance(t, dict):
            continue
        price = t.get("price")
        if not finite(price) or not finite(entry):
            continue
        if direction == "long" and float(price) <= float(entry):
            continue
        if direction == "short" and float(price) >= float(entry):
            continue
        out.append(t)
    if direction == "long":
        out.sort(key=lambda t: float(t["price"]))
    else:
        out.sort(key=lambda t: -float(t["price"]))
    return out


def grade_signal(signal: dict, bars: Any, *, now: Any = None,
                 latency_s: int = DEFAULT_LATENCY_S) -> dict | None:
    """Вернуть обновлённый сигнал (status closed_*, outcome) или None (pending).

    Закрытый сигнал с outcome возвращается как есть (идемпотентность).
    """
    if not isinstance(signal, dict):
        return None
    if signal.get("status") in CLOSED_STATUSES and signal.get("outcome"):
        return dict(signal)
    direction = str(signal.get("direction") or "").lower()
    if direction not in ("long", "short"):
        return None
    entry_raw = signal.get("entry")
    entry = entry_raw.get("price") if isinstance(entry_raw, dict) else entry_raw
    inv_raw = signal.get("invalidation")
    stop = inv_raw.get("price") if isinstance(inv_raw, dict) else inv_raw
    if not finite(entry) or not finite(stop):
        return None
    entry, stop = float(entry), float(stop)
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    if direction == "long" and stop >= entry:
        return None
    if direction == "short" and stop <= entry:
        return None
    targets = _targets(signal, direction)
    if not targets:
        return None
    tp = float(targets[0]["price"])
    tp_r = targets[0].get("r")
    side = 1.0 if direction == "long" else -1.0
    tf = str(signal.get("tf") or "15m").lower()
    tfs = tf_seconds(tf)
    window = int(signal.get("window_bars") or 0)
    if window <= 0:
        return None
    bar_time = signal_bar_time(signal, latency_s)
    if bar_time is None:
        return None
    now_dt = parse_iso(now)
    now_ts = now_dt.timestamp() if now_dt else None
    clean = _bar_list(bars)
    if not clean:
        return None
    future = [b for b in clean if b["time"] > bar_time]
    if now_ts is not None:
        future = [b for b in future if b["time"] + tfs <= now_ts]
    if not future:
        return None
    future = future[:window]

    mfe = 0.0
    mae = 0.0
    outcome = None
    for idx, bar in enumerate(future):
        if direction == "long":
            mfe = max(mfe, (bar["high"] - entry) / risk)
            mae = min(mae, (bar["low"] - entry) / risk)
            hit_stop = bar["low"] <= stop
            hit_tp = bar["high"] >= tp
        else:
            mfe = max(mfe, (entry - bar["low"]) / risk)
            mae = min(mae, (entry - bar["high"]) / risk)
            hit_stop = bar["high"] >= stop
            hit_tp = bar["low"] <= tp
        if hit_stop:
            gross = -1.0
            exit_price = stop
            exit_ts = bar["time"] + tfs
            outcome = {
                "exit_price": round(exit_price, 8),
                "exit_at_utc": iso_utc(exit_ts),
                "gross_r": round(gross, 4),
                "bars_to_target": None,
                "reason": "sl",
                "status": "closed_sl",
                "_exit_ts": exit_ts,
            }
            break
        if hit_tp:
            gross = (tp - entry) * side / risk
            exit_price = tp
            exit_ts = bar["time"] + tfs
            outcome = {
                "exit_price": round(exit_price, 8),
                "exit_at_utc": iso_utc(exit_ts),
                "gross_r": round(gross, 4),
                "bars_to_target": idx + 1,
                "reason": "tp",
                "status": "closed_tp",
                "_exit_ts": exit_ts,
            }
            break
    if outcome is None:
        if len(future) < window:
            return None
        last = future[-1]
        exit_ts = last["time"] + tfs
        exit_price = float(last["close"])
        gross = (exit_price - entry) * side / risk
        outcome = {
            "exit_price": round(exit_price, 8),
            "exit_at_utc": iso_utc(exit_ts),
            "gross_r": round(gross, 4),
            "bars_to_target": None,
            "reason": "timeout",
            "status": "closed_timeout",
            "_exit_ts": exit_ts,
        }
    exit_ts = outcome.pop("_exit_ts")
    status = outcome.pop("status")
    days = max(0.0, (exit_ts - (bar_time + tfs)) / 86400.0)
    cost = _cost_for(str(signal.get("symbol") or ""), entry, stop, days)
    gross = float(outcome["gross_r"])
    net = round(gross - cost["cost_r"], 4)
    outcome.update({
        "r": net,
        "mfe_r": round(mfe, 4),
        "mae_r": round(mae, 4),
        "cost_r": round(cost["cost_r"], 4),
        "costs_measured": cost["measured"],
        "costs_source": cost["source"],
    })
    updated = dict(signal)
    updated["status"] = status
    updated["outcome"] = outcome
    return updated


def grade_signals(signals: list[dict], bars_by_key: dict, *, now: Any = None,
                  latency_s: int = DEFAULT_LATENCY_S) -> tuple[list[dict], int]:
    """Пакетный грейдинг. bars_by_key: (symbol, tf) -> bars или symbol -> bars.

    Возвращает (обновлённые сигналы с новым статусом/исходом, сколько обновлено).
    """
    updated = []
    changed = 0
    for sig in signals or []:
        if not isinstance(sig, dict):
            continue
        if sig.get("status") in CLOSED_STATUSES and sig.get("outcome"):
            continue
        sym = str(sig.get("symbol") or "")
        tf = str(sig.get("tf") or "15m").lower()
        bars = None
        if isinstance(bars_by_key, dict):
            bars = bars_by_key.get((sym, tf))
            if bars is None:
                bars = bars_by_key.get(sym)
            if bars is None:
                bars = bars_by_key.get(f"{sym}:{tf}")
        graded = grade_signal(sig, bars, now=now, latency_s=latency_s)
        if graded is not None and (graded.get("status") != sig.get("status")
                                   or graded.get("outcome") != sig.get("outcome")):
            updated.append(graded)
            changed += 1
    return updated, changed
