"""setups.py — единый источник сетапов входа: reversal + breakout.

Два сетапа (E1):
  - reversal: M5 BOS (break of structure) в зоне поддержки/сопротивления.
    Зона ``side == "long"`` — ожидаемый отскок вверх от поддержки; ``"short"`` —
    отказ вниз от сопротивления. Триггер — закрытие последней закрытой свечи
    за подтверждённый swing (BOS). Касание зоны обязательно.
  - breakout: закрытие H1 за границей зоны на ``band_atr * ATR`` в сторону
    ПРОДОЛЖЕНИЯ (пробой поддержки → short, пробой сопротивления → long).
    SL = ``sl_atr * ATR``, TP = ``tp_atr * ATR`` (геометрия из конфига).

Модуль чистый: никакой сети, никакого чтения будущих баров. Все функции
принимают уже подготовленные данные до текущего закрытого бара; бэктест и лайв
вызывают одни и те же функции (event-driven = live).

Тиры A–D — слой маркировки (не фильтр), как в signals_log.py. Wilson CI для
каждого тира считается в ``tier_stats``.
"""
from __future__ import annotations

from typing import Iterable

import pandas as pd

from liquidity_desk.core.signals_log import wilson

# ── конфиг по умолчанию (переопределяется аргументом cfg) ────────────────────
DEFAULTS = {
    "reversal": {
        "period_atr": 14,
        "swing_k": 2,
        "zone_tol_atr": 0.5,
        "stop_atr_pad": 0.1,
        "rr": 2.0,
    },
    "breakout": {
        "period_atr": 14,
        "band_atr": 0.5,
        "sl_atr": 1.5,
        "tp_atr": 2.0,
    },
}

TIERS = {
    "A": "вход: сетап, холдаут пройден, вето нет, согласие ТФ и окно входа",
    "B": "сетап есть, но не все условия тира A (см. blocking)",
    "C": "сетапа нет, есть только направление/контекст",
    "D": "нет картины",
}
MIN_TIER_N = 10  # меньше закрытых сделок в тире — срез не измерим, только копим


def _cfg(kind: str, cfg: dict | None) -> dict:
    base = dict(DEFAULTS[kind])
    if cfg:
        base.update(cfg.get(kind) or cfg)
    return base


def atr_series(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """ATR как в strategy.atr: rolling mean истинного диапазона."""
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - df["close"].shift(1)).abs(),
        (df["low"] - df["close"].shift(1)).abs(),
    ], axis=1).max(axis=1)
    return tr.rolling(period).mean()


def _atr_last(df: pd.DataFrame, period: int) -> float:
    if len(df) < 2:
        return 0.0
    val = atr_series(df, period).iloc[-1]
    if pd.isna(val):
        return 0.0
    return float(val)


def _swings(highs: list[float], lows: list[float], k: int,
            last_idx: int) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """Подтверждённые swing-точки до last_idx включительно.

    Точка i подтверждается только баров через k после неё (i + k <= last_idx),
    поэтому будущие бары в расчёт не попадают.
    """
    sh: list[tuple[int, float]] = []
    sl: list[tuple[int, float]] = []
    end = last_idx - k
    for i in range(k, end + 1):
        window_h = highs[i - k:i + k + 1]
        window_l = lows[i - k:i + k + 1]
        if highs[i] == max(window_h):
            sh.append((i, float(highs[i])))
        if lows[i] == min(window_l):
            sl.append((i, float(lows[i])))
    return sh, sl


def _zone_level_side(zone: dict) -> tuple[float, str]:
    level = float(zone["level"])
    side = str(zone.get("side") or zone.get("direction") or "").lower()
    if side not in ("long", "short"):
        raise ValueError("zone.side должен быть 'long' или 'short'")
    return level, side


def reversal_setup(df: pd.DataFrame, zone: dict, cfg: dict | None = None,
                   atr_value: float | None = None) -> dict | None:
    """M5 BOS в зоне (только закрытые бары, без lookahead)."""
    c = _cfg("reversal", cfg)
    k = int(c["swing_k"])
    if df is None or len(df) < 2 * k + 3:
        return None
    level, side = _zone_level_side(zone)
    atr = float(atr_value) if atr_value is not None else _atr_last(df, int(c["period_atr"]))
    if not atr or atr <= 0:
        return None

    highs = [float(x) for x in df["high"].tolist()]
    lows = [float(x) for x in df["low"].tolist()]
    closes = [float(x) for x in df["close"].tolist()]
    n = len(closes)
    last = n - 1
    prev_close = closes[last - 1]
    entry = closes[last]
    tol = float(c["zone_tol_atr"]) * atr

    sh, sl = _swings(highs, lows, k, last)
    if not sh or not sl:
        return None
    swing_high = sh[-1][1]
    swing_low = sl[-1][1]
    pad = float(c["stop_atr_pad"]) * atr

    if side == "long":
        touched = lows[last] <= level + tol
        bos = entry > swing_high and prev_close <= swing_high
        if not (touched and bos):
            return None
        stop = swing_low - pad
        risk = entry - stop
        if risk <= 0:
            return None
        tp = entry + float(c["rr"]) * risk
        return {
            "setup": "reversal", "side": "long", "entry": entry,
            "sl": stop, "tp": tp, "rr": round(float(c["rr"]), 2),
            "atr": atr, "zone_level": level, "bos_level": swing_high,
            "swing": swing_low, "bar_index": last,
        }

    touched = highs[last] >= level - tol
    bos = entry < swing_low and prev_close >= swing_low
    if not (touched and bos):
        return None
    stop = swing_high + pad
    risk = stop - entry
    if risk <= 0:
        return None
    tp = entry - float(c["rr"]) * risk
    return {
        "setup": "reversal", "side": "short", "entry": entry,
        "sl": stop, "tp": tp, "rr": round(float(c["rr"]), 2),
        "atr": atr, "zone_level": level, "bos_level": swing_low,
        "swing": swing_high, "bar_index": last,
    }


def breakout_setup(bar: dict, zone: dict, atr: float,
                   cfg: dict | None = None,
                   prev_close: float | None = None) -> dict | None:
    """H1 close за зоной + band_atr*ATR → вход в сторону продолжения.

    Если передан ``prev_close``, пробой должен быть свежим: предыдущее
    закрытие ещё внутри полосы (иначе это догон уже пробитой зоны).
    """
    c = _cfg("breakout", cfg)
    if bar is None or atr is None or float(atr) <= 0:
        return None
    level, zone_side = _zone_level_side(zone)
    a = float(atr)
    close = float(bar["c"])
    band = float(c["band_atr"]) * a

    if zone_side == "long" and close < level - band:
        trade_side = "short"
        if prev_close is not None and float(prev_close) < level - band:
            return None
    elif zone_side == "short" and close > level + band:
        trade_side = "long"
        if prev_close is not None and float(prev_close) > level + band:
            return None
    else:
        return None

    sl_dist = float(c["sl_atr"]) * a
    tp_dist = float(c["tp_atr"]) * a
    if trade_side == "short":
        stop, tp = close + sl_dist, close - tp_dist
    else:
        stop, tp = close - sl_dist, close + tp_dist
    return {
        "setup": "breakout", "side": trade_side, "entry": close,
        "sl": stop, "tp": tp,
        "rr": round(float(c["tp_atr"]) / float(c["sl_atr"]), 2),
        "atr": a, "zone_level": level, "zone_side": zone_side,
    }


def tier_for(setup: dict | None, ctx: dict | None = None) -> dict:
    """Тир A–D слой маркировки; не влияет на entry/sl/tp."""
    ctx = ctx or {}
    blocking: list[str] = []
    if setup:
        if not ctx.get("holdout_ok"):
            blocking.append("холдаут не пройден — инструмент не валидирован")
        if ctx.get("veto"):
            blocking.append("новостное вето")
        if not ctx.get("is_crypto") and not ctx.get("kill_zone"):
            blocking.append("вне kill-zone")
        if int(ctx.get("conviction") or 0) < 2:
            blocking.append("согласие ТФ < 2/3")
        tier = "A" if not blocking else "B"
    else:
        blocking.append("сетапа нет")
        tier = "C" if ctx.get("direction") in ("long", "short") else "D"
    return {"tier": tier, "tier_text": TIERS[tier], "blocking": blocking}


def tier_stats(rows: Iterable[dict]) -> dict:
    """WR, Wilson CI и ожидание по тирам; gross-R is recorded value."""
    rows = list(rows)
    out: dict[str, dict] = {}
    for tier in sorted(TIERS):
        t = [r for r in rows if r.get("tier") == tier
             and (r.get("status") in ("win", "loss") or "win" in r)]
        wins = sum(1 for r in t if (r.get("status") == "win" or r.get("win") is True))
        n = len(t)
        lo, hi = wilson(wins, n)
        rs = [float(r.get("r")) for r in t if isinstance(r.get("r"), (int, float))]
        out[tier] = {
            "n_closed": n,
            "wins": wins,
            "winrate": round(wins / n * 100, 1) if n else None,
            "ci_low": round(lo * 100, 1),
            "ci_high": round(hi * 100, 1),
            "expectancy_r": round(sum(rs) / len(rs), 3) if rs else None,
            "measurable": n >= MIN_TIER_N,
        }
    return out
