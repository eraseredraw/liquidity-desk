"""vembit_layer.py — optional research layer of Vembit-style M15 strategies.

This is an independent, research-only implementation of common rule shapes
listed on Vembit's public "AI trading bots" page (30 ready-made strategies,
17 named publicly). It is NOT affiliated with Vembit, does not call the
Vembit API, does not use an account or keys, and does not place orders.
Vembit is a new, unlicensed platform (Deepspot Ai LLC, Wyoming, formed
October 2026; no financial licence, cross margin, leverage up to 1000x), so
live integration stays disabled by default and requires owner-supplied keys
plus explicit activation while the Risk Engine remains authoritative.

Every detector uses closed M15 bars only and hands an event to the shared
next-open, stop-first evaluator in ``m15_strategies``. Costs remain an
assumption (measured=False); the layer is opt-in via the research checkbox
and API flag, never wired to live/alerts/paper auto.

Excluded on purpose: Grid Trader and DCA Accumulator require scale-in /
multiple positions and margin management, which the single-entry stop/target
research evaluator does not model. They are listed in VEMBIT_EXCLUDED.
"""

from __future__ import annotations

import math

from liquidity_desk.research.flip_lock import _atr, _ema
from liquidity_desk.research.m15_strategies import (
    DEFAULT_TP_R,
    _clean_rows,
    _parse_hhmm,
    backtest as _core_backtest,
    backtest_all as _core_backtest_all,
    evaluate_events,
    liquidity_sweep_m15,
    orb_m15,
    summarize,
    sweep as _core_sweep,
)

NOTE = (
    "Research-only Vembit-style layer: independently implemented rule shapes "
    "from Vembit's public strategy list; not affiliated with Vembit, no API "
    "key/account/live orders. Costs are assumption (measured=False)."
)
SOURCE = "Vembit public AI-trading-bots list (https://vembit.com/ai-trading-bots)"

VEMBIT_EXCLUDED = {
    "grid_trader": "grid/scale-in needs multiple positions and margin management; not modelled by single-entry next-open evaluator",
    "dca_accumulator": "DCA/scale-in needs multiple entries and margin management; not modelled by single-entry next-open evaluator",
}


def _sma(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if period < 1:
        raise ValueError("period must be >= 1")
    if len(values) < period:
        return out
    total = sum(values[:period])
    out[period - 1] = total / period
    for i in range(period, len(values)):
        total += values[i] - values[i - period]
        out[i] = total / period
    return out


def _rsi(closes: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    if period < 1:
        raise ValueError("period must be >= 1")
    if len(closes) <= period:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        diff = closes[i] - closes[i - 1]
        if diff > 0:
            gains += diff
        else:
            losses -= diff
    avg_gain, avg_loss = gains / period, losses / period

    def value(g: float, lo: float) -> float:
        if lo > 0:
            return 100.0 - 100.0 / (1.0 + g / lo)
        return 100.0 if g > 0 else 50.0

    out[period] = value(avg_gain, avg_loss)
    for i in range(period + 1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gain = max(diff, 0.0)
        loss = max(-diff, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = value(avg_gain, avg_loss)
    return out


def _ema_optional(values: list[float | None], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    start = next((i for i, v in enumerate(values) if v is not None), None)
    if start is None:
        return out
    sub = _ema([float(v) for v in values[start:] if v is not None], period)
    for offset, val in enumerate(sub):
        if val is not None:
            out[start + offset] = val
    return out


def _stop_from_bar(bar: dict, side: int, atr_i: float | None, buffer_atr: float) -> float:
    buf = float(buffer_atr) * (atr_i or 0.0)
    return bar["low"] - buf if side == 1 else bar["high"] + buf


def _cooldown_ok(i: int, last_signal: int, cooldown_bars: int) -> bool:
    return i - last_signal > int(cooldown_bars)


def _relabel(events: list[dict], name: str) -> list[dict]:
    for ev in events:
        ev["strategy"] = name
    return events


def ema_trend_cross_m15(rows, *, fast: int = 9, slow: int = 21,
                        atr_period: int = 14, stop_buffer_atr: float = 0.1,
                        tp_r: float = DEFAULT_TP_R, cooldown_bars: int = 0) -> list[dict]:
    """EMA fast crosses slow; stop beyond the signal bar, target tp_r."""
    bars = _clean_rows(rows)
    fast, slow = int(fast), int(slow)
    if fast < 1 or slow <= fast:
        raise ValueError("fast/slow EMA periods invalid (need 0 < fast < slow)")
    if float(tp_r) <= 0:
        raise ValueError("tp_r must be > 0")
    closes = [b["close"] for b in bars]
    ef, es = _ema(closes, fast), _ema(closes, slow)
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    last_signal = -10 ** 9
    for i in range(max(slow, int(atr_period)) + 1, len(bars) - 1):
        f, s = ef[i], es[i]
        pf, ps = ef[i - 1], es[i - 1]
        if None in (f, s, pf, ps) or not _cooldown_ok(i, last_signal, cooldown_bars):
            continue
        side = 1 if pf <= ps and f > s else -1 if pf >= ps and f < s else 0
        if not side:
            continue
        bar = bars[i]
        events.append({
            "strategy": "v_ema_trend_cross", "side": side,
            "signal_bar": i, "entry_bar": i + 1,
            "stop": _stop_from_bar(bar, side, atr[i], stop_buffer_atr),
            "tp_r": float(tp_r), "level": f, "ema_fast": f, "ema_slow": s,
        })
        last_signal = i
    return events


def channel_breakout_m15(rows, *, lookback: int = 20, atr_period: int = 14,
                         stop_buffer_atr: float = 0.1, tp_r: float = DEFAULT_TP_R,
                         cooldown_bars: int = 0) -> list[dict]:
    """Close breaks the prior N-bar high/low (Donchian channel)."""
    bars = _clean_rows(rows)
    lookback = int(lookback)
    if lookback < 2 or float(tp_r) <= 0:
        raise ValueError("lookback must be >= 2 and tp_r > 0")
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    last_signal = -10 ** 9
    start = max(lookback, int(atr_period)) + 1
    for i in range(start, len(bars) - 1):
        if not _cooldown_ok(i, last_signal, cooldown_bars):
            continue
        prior_high = max(b["high"] for b in bars[i - lookback:i])
        prior_low = min(b["low"] for b in bars[i - lookback:i])
        bar = bars[i]
        prev_close = bars[i - 1]["close"]
        side = 1 if prev_close <= prior_high and bar["close"] > prior_high else \
            -1 if prev_close >= prior_low and bar["close"] < prior_low else 0
        if not side:
            continue
        events.append({
            "strategy": "v_channel_breakout", "side": side,
            "signal_bar": i, "entry_bar": i + 1,
            "stop": _stop_from_bar(bar, side, atr[i], stop_buffer_atr),
            "tp_r": float(tp_r), "level": prior_high if side == 1 else prior_low,
            "channel_high": prior_high, "channel_low": prior_low,
        })
        last_signal = i
    return events


def rsi_reversal_m15(rows, *, period: int = 14, oversold: float = 30.0,
                     overbought: float = 70.0, atr_period: int = 14,
                     stop_buffer_atr: float = 0.1, tp_r: float = DEFAULT_TP_R,
                     cooldown_bars: int = 0) -> list[dict]:
    """RSI turns up out of oversold or down out of overbought."""
    bars = _clean_rows(rows)
    if not (0 < float(oversold) < float(overbought) < 100):
        raise ValueError("RSI levels must satisfy 0 < oversold < overbought < 100")
    if float(tp_r) <= 0:
        raise ValueError("tp_r must be > 0")
    closes = [b["close"] for b in bars]
    rsi = _rsi(closes, int(period))
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    last_signal = -10 ** 9
    for i in range(max(int(period), int(atr_period)) + 1, len(bars) - 1):
        cur, prev = rsi[i], rsi[i - 1]
        if cur is None or prev is None or not _cooldown_ok(i, last_signal, cooldown_bars):
            continue
        side = 1 if prev < float(oversold) and cur >= float(oversold) else \
            -1 if prev > float(overbought) and cur <= float(overbought) else 0
        if not side:
            continue
        bar = bars[i]
        events.append({
            "strategy": "v_rsi_reversal", "side": side,
            "signal_bar": i, "entry_bar": i + 1,
            "stop": _stop_from_bar(bar, side, atr[i], stop_buffer_atr),
            "tp_r": float(tp_r), "level": cur, "rsi": cur,
        })
        last_signal = i
    return events


def bollinger_mean_reversion_m15(rows, *, period: int = 20, mult: float = 2.0,
                                  atr_period: int = 14, stop_buffer_atr: float = 0.1,
                                  tp_r: float = DEFAULT_TP_R,
                                  cooldown_bars: int = 0) -> list[dict]:
    """Close re-enters the Bollinger band after closing outside it."""
    bars = _clean_rows(rows)
    period = int(period)
    if period < 2 or float(mult) <= 0 or float(tp_r) <= 0:
        raise ValueError("period >= 2, mult > 0 and tp_r > 0 required")
    closes = [b["close"] for b in bars]
    mean = _sma(closes, period)
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    last_signal = -10 ** 9
    for i in range(max(period, int(atr_period)) + 1, len(bars) - 1):
        m, pm = mean[i], mean[i - 1]
        if m is None or pm is None or not _cooldown_ok(i, last_signal, cooldown_bars):
            continue
        win = closes[i - period + 1:i + 1]
        pwin = closes[i - period:i]
        sd = math.sqrt(sum((x - m) ** 2 for x in win) / period)
        psd = math.sqrt(sum((x - pm) ** 2 for x in pwin) / period)
        if sd <= 0 or psd <= 0:
            continue
        upper, lower = m + float(mult) * sd, m - float(mult) * sd
        pupper, plower = pm + float(mult) * psd, pm - float(mult) * psd
        close, prev_close = closes[i], closes[i - 1]
        side = 1 if prev_close < plower and close >= lower else \
            -1 if prev_close > pupper and close <= upper else 0
        if not side:
            continue
        bar = bars[i]
        events.append({
            "strategy": "v_bollinger_mean_reversion", "side": side,
            "signal_bar": i, "entry_bar": i + 1,
            "stop": _stop_from_bar(bar, side, atr[i], stop_buffer_atr),
            "tp_r": float(tp_r), "level": lower if side == 1 else upper,
            "upper": upper, "lower": lower, "middle": m,
        })
        last_signal = i
    return events


def macd_momentum_m15(rows, *, fast: int = 12, slow: int = 26, signal: int = 9,
                      atr_period: int = 14, stop_buffer_atr: float = 0.1,
                      tp_r: float = DEFAULT_TP_R, cooldown_bars: int = 0) -> list[dict]:
    """MACD line crosses its signal line."""
    bars = _clean_rows(rows)
    fast, slow, signal = int(fast), int(slow), int(signal)
    if fast < 1 or slow <= fast or signal < 1 or float(tp_r) <= 0:
        raise ValueError("invalid MACD periods or tp_r")
    closes = [b["close"] for b in bars]
    ef, es = _ema(closes, fast), _ema(closes, slow)
    macd = [None if ef[i] is None or es[i] is None else ef[i] - es[i] for i in range(len(closes))]
    sig = _ema_optional(macd, signal)
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    last_signal = -10 ** 9
    start = max(slow, int(atr_period), slow + signal) + 1
    for i in range(start, len(bars) - 1):
        m, pm, sg, psg = macd[i], macd[i - 1], sig[i], sig[i - 1]
        if None in (m, pm, sg, psg) or not _cooldown_ok(i, last_signal, cooldown_bars):
            continue
        side = 1 if pm <= psg and m > sg else -1 if pm >= psg and m < sg else 0
        if not side:
            continue
        bar = bars[i]
        events.append({
            "strategy": "v_macd_momentum", "side": side,
            "signal_bar": i, "entry_bar": i + 1,
            "stop": _stop_from_bar(bar, side, atr[i], stop_buffer_atr),
            "tp_r": float(tp_r), "level": m, "macd": m, "signal": sg,
        })
        last_signal = i
    return events


def supertrend_flip_m15(rows, *, period: int = 10, mult: float = 3.0,
                        atr_period: int = 14, stop_buffer_atr: float = 0.0,
                        tp_r: float = DEFAULT_TP_R, cooldown_bars: int = 0) -> list[dict]:
    """ATR Supertrend flips direction on a closed bar."""
    bars = _clean_rows(rows)
    if int(period) < 1 or float(mult) <= 0 or float(tp_r) <= 0:
        raise ValueError("period >= 1, mult > 0 and tp_r > 0 required")
    atr = _atr(bars, int(atr_period))
    n = len(bars)
    final_upper: list[float | None] = [None] * n
    final_lower: list[float | None] = [None] * n
    trend: list[int | None] = [None] * n
    for i, bar in enumerate(bars):
        a = atr[i]
        if not a or a <= 0:
            continue
        hl2 = (bar["high"] + bar["low"]) / 2.0
        bu, bl = hl2 + float(mult) * a, hl2 - float(mult) * a
        if i == 0 or final_upper[i - 1] is None or final_lower[i - 1] is None:
            fu, fl = bu, bl
            tr = 1 if bar["close"] >= hl2 else -1
        else:
            prev_close = bars[i - 1]["close"]
            fu = bu if (bu < final_upper[i - 1] or prev_close > final_upper[i - 1]) else final_upper[i - 1]
            fl = bl if (bl > final_lower[i - 1] or prev_close < final_lower[i - 1]) else final_lower[i - 1]
            prev_tr = trend[i - 1]
            tr = -1 if prev_tr == 1 and bar["close"] < fl else 1 if prev_tr == -1 and bar["close"] > fu else prev_tr
        final_upper[i], final_lower[i], trend[i] = fu, fl, tr
    events: list[dict] = []
    last_signal = -10 ** 9
    for i in range(max(int(atr_period), int(period)) + 1, n - 1):
        if trend[i] is None or trend[i - 1] is None or trend[i] == trend[i - 1]:
            continue
        if not _cooldown_ok(i, last_signal, cooldown_bars):
            continue
        side = 1 if trend[i] == 1 else -1
        bar = bars[i]
        buf = float(stop_buffer_atr) * (atr[i] or 0.0)
        line = final_lower[i] if side == 1 else final_upper[i]
        if line is None:
            continue
        stop = min(bar["low"], line) - buf if side == 1 else max(bar["high"], line) + buf
        events.append({
            "strategy": "v_supertrend_flip", "side": side,
            "signal_bar": i, "entry_bar": i + 1, "stop": stop,
            "tp_r": float(tp_r), "level": line,
        })
        last_signal = i
    return events


def golden_cross_m15(rows, *, fast: int = 50, slow: int = 200,
                     atr_period: int = 14, stop_buffer_atr: float = 0.1,
                     tp_r: float = DEFAULT_TP_R, cooldown_bars: int = 0) -> list[dict]:
    """SMA fast crosses SMA slow (golden/death cross family)."""
    bars = _clean_rows(rows)
    fast, slow = int(fast), int(slow)
    if fast < 1 or slow <= fast or float(tp_r) <= 0:
        raise ValueError("invalid SMA periods or tp_r")
    closes = [b["close"] for b in bars]
    sf, ss = _sma(closes, fast), _sma(closes, slow)
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    last_signal = -10 ** 9
    for i in range(max(slow, int(atr_period)) + 1, len(bars) - 1):
        f, s, pf, ps = sf[i], ss[i], sf[i - 1], ss[i - 1]
        if None in (f, s, pf, ps) or not _cooldown_ok(i, last_signal, cooldown_bars):
            continue
        side = 1 if pf <= ps and f > s else -1 if pf >= ps and f < s else 0
        if not side:
            continue
        bar = bars[i]
        events.append({
            "strategy": "v_golden_cross", "side": side,
            "signal_bar": i, "entry_bar": i + 1,
            "stop": _stop_from_bar(bar, side, atr[i], stop_buffer_atr),
            "tp_r": float(tp_r), "level": f, "sma_fast": f, "sma_slow": s,
        })
        last_signal = i
    return events


def ichimoku_breakout_m15(rows, *, tenkan: int = 9, kijun: int = 26,
                          senkou: int = 52, atr_period: int = 14,
                          stop_buffer_atr: float = 0.1, tp_r: float = DEFAULT_TP_R,
                          cooldown_bars: int = 0) -> list[dict]:
    """Close breaks the current Ichimoku cloud with Tenkan/Kijun alignment."""
    bars = _clean_rows(rows)
    tenkan, kijun, senkou = int(tenkan), int(kijun), int(senkou)
    if min(tenkan, kijun, senkou) < 1 or float(tp_r) <= 0:
        raise ValueError("invalid Ichimoku periods or tp_r")
    n = len(bars)
    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]

    def mid(period: int) -> list[float | None]:
        out: list[float | None] = [None] * n
        for i in range(period - 1, n):
            out[i] = (max(highs[i - period + 1:i + 1]) + min(lows[i - period + 1:i + 1])) / 2.0
        return out

    tk, kj, sb = mid(tenkan), mid(kijun), mid(senkou)
    span_a: list[float | None] = [None] * n
    span_b: list[float | None] = [None] * n
    for i in range(kijun, n):
        a, b = tk[i - kijun], kj[i - kijun]
        if a is not None and b is not None:
            span_a[i] = (a + b) / 2.0
        span_b[i] = sb[i - kijun]
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    last_signal = -10 ** 9
    start = max(kijun + senkou, int(atr_period), tenkan, kijun) + 1
    for i in range(start, n - 1):
        if span_a[i] is None or span_b[i] is None or tk[i] is None or kj[i] is None:
            continue
        if span_a[i - 1] is None or span_b[i - 1] is None or tk[i - 1] is None or kj[i - 1] is None:
            continue
        if not _cooldown_ok(i, last_signal, cooldown_bars):
            continue
        top, bottom = max(span_a[i], span_b[i]), min(span_a[i], span_b[i])
        ptop, pbottom = max(span_a[i - 1], span_b[i - 1]), min(span_a[i - 1], span_b[i - 1])
        close, prev_close = bars[i]["close"], bars[i - 1]["close"]
        side = 1 if prev_close <= ptop and close > top and tk[i] > kj[i] else \
            -1 if prev_close >= pbottom and close < bottom and tk[i] < kj[i] else 0
        if not side:
            continue
        bar = bars[i]
        buf = float(stop_buffer_atr) * (atr[i] or 0.0)
        stop = min(bar["low"], kj[i]) - buf if side == 1 else max(bar["high"], kj[i]) + buf
        events.append({
            "strategy": "v_ichimoku_cloud_breakout", "side": side,
            "signal_bar": i, "entry_bar": i + 1, "stop": stop,
            "tp_r": float(tp_r), "level": top if side == 1 else bottom,
            "cloud_top": top, "cloud_bottom": bottom, "kijun": kj[i],
        })
        last_signal = i
    return events


def heikin_ashi_trend_m15(rows, *, streak: int = 3, atr_period: int = 14,
                          stop_buffer_atr: float = 0.1, tp_r: float = DEFAULT_TP_R,
                          cooldown_bars: int = 0) -> list[dict]:
    """N consecutive green/red Heikin Ashi candles trigger a trend entry."""
    bars = _clean_rows(rows)
    streak = int(streak)
    if streak < 1 or float(tp_r) <= 0:
        raise ValueError("streak >= 1 and tp_r > 0 required")
    n = len(bars)
    ha_open = [0.0] * n
    ha_close = [0.0] * n
    green = [False] * n
    for i, bar in enumerate(bars):
        ha_close[i] = (bar["open"] + bar["high"] + bar["low"] + bar["close"]) / 4.0
        ha_open[i] = (bar["open"] + bar["close"]) / 2.0 if i == 0 else (ha_open[i - 1] + ha_close[i - 1]) / 2.0
        green[i] = ha_close[i] > ha_open[i]
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    last_signal = -10 ** 9
    start = max(streak, int(atr_period)) + 1
    for i in range(start, n - 1):
        if not _cooldown_ok(i, last_signal, cooldown_bars):
            continue
        is_green = all(green[k] for k in range(i - streak + 1, i + 1))
        is_red = all(not green[k] for k in range(i - streak + 1, i + 1))
        prev_green = green[i - streak]
        side = 1 if is_green and not prev_green else -1 if is_red and prev_green else 0
        if not side:
            continue
        bar = bars[i]
        buf = float(stop_buffer_atr) * (atr[i] or 0.0)
        if side == 1:
            stop = min(bars[k]["low"] for k in range(i - streak + 1, i + 1)) - buf
        else:
            stop = max(bars[k]["high"] for k in range(i - streak + 1, i + 1)) + buf
        events.append({
            "strategy": "v_heikin_ashi_trend", "side": side,
            "signal_bar": i, "entry_bar": i + 1, "stop": stop,
            "tp_r": float(tp_r), "level": ha_close[i], "streak": streak,
        })
        last_signal = i
    return events


def keltner_channel_breakout_m15(rows, *, ema_period: int = 20, atr_period: int = 10,
                                 mult: float = 2.0, stop_buffer_atr: float = 0.1,
                                 tp_r: float = DEFAULT_TP_R,
                                 cooldown_bars: int = 0) -> list[dict]:
    """Close breaks the upper/lower Keltner channel (EMA +/- mult*ATR)."""
    bars = _clean_rows(rows)
    ema_period = int(ema_period)
    if ema_period < 1 or float(mult) <= 0 or float(tp_r) <= 0:
        raise ValueError("ema_period >= 1, mult > 0 and tp_r > 0 required")
    closes = [b["close"] for b in bars]
    ema = _ema(closes, ema_period)
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    last_signal = -10 ** 9
    start = max(ema_period, int(atr_period)) + 1
    for i in range(start, len(bars) - 1):
        e, pe, a, pa = ema[i], ema[i - 1], atr[i], atr[i - 1]
        if None in (e, pe, a, pa) or a <= 0 or pa <= 0:
            continue
        if not _cooldown_ok(i, last_signal, cooldown_bars):
            continue
        upper, lower = e + float(mult) * a, e - float(mult) * a
        pupper, plower = pe + float(mult) * pa, pe - float(mult) * pa
        close, prev_close = closes[i], closes[i - 1]
        side = 1 if prev_close <= pupper and close > upper else \
            -1 if prev_close >= plower and close < lower else 0
        if not side:
            continue
        bar = bars[i]
        buf = float(stop_buffer_atr) * a
        stop = min(bar["low"], e) - buf if side == 1 else max(bar["high"], e) + buf
        events.append({
            "strategy": "v_keltner_channel_breakout", "side": side,
            "signal_bar": i, "entry_bar": i + 1, "stop": stop,
            "tp_r": float(tp_r), "level": upper if side == 1 else lower,
            "upper": upper, "lower": lower, "middle": e,
        })
        last_signal = i
    return events


def session_range_breakout_m15(rows, *, session_start_utc: str = "14:30",
                               range_bars: int = 2, session_hours: float = 4.0,
                               tp_r: float = DEFAULT_TP_R, buffer_atr: float = 0.0,
                               atr_period: int = 14,
                               one_trade_per_session: bool = True) -> list[dict]:
    """Vembit-style Session Range Breakout; same closed-bar rules as ORB."""
    events = orb_m15(rows, session_start_utc=session_start_utc, range_bars=range_bars,
                     session_hours=session_hours, tp_r=tp_r, buffer_atr=buffer_atr,
                     atr_period=atr_period, one_trade_per_session=one_trade_per_session)
    return _relabel(events, "v_session_range_breakout")


def vwap_reversion_m15(rows, *, band_mult: float = 2.0, window: int = 20,
                       min_session_bars: int = 8, session_start_utc: str = "00:00",
                       atr_period: int = 14, stop_buffer_atr: float = 0.1,
                       tp_r: float = DEFAULT_TP_R, cooldown_bars: int = 0) -> list[dict]:
    """Fade a wick outside session VWAP +/- band_mult * rolling std, on reclaim."""
    bars = _clean_rows(rows)
    if float(band_mult) <= 0 or int(window) < 2 or int(min_session_bars) < 1 or float(tp_r) <= 0:
        raise ValueError("invalid VWAP reversion parameters")
    start_sec = _parse_hhmm(session_start_utc)
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    last_signal = -10 ** 9
    day = None
    pv_sum = 0.0
    pv_count = 0
    tps: list[float] = []
    for i, bar in enumerate(bars):
        t = bar["time"]
        cur_day = int((t - start_sec) // 86400)
        if cur_day != day:
            day = cur_day
            pv_sum = 0.0
            pv_count = 0
            tps = []
        tp = (bar["high"] + bar["low"] + bar["close"]) / 3.0
        pv_sum += tp
        pv_count += 1
        tps.append(tp)
        if pv_count < int(min_session_bars) or i < max(int(atr_period), int(window)) + 1 or i >= len(bars) - 1:
            continue
        if not _cooldown_ok(i, last_signal, cooldown_bars):
            continue
        vwap = pv_sum / pv_count
        win = tps[-int(window):]
        mean = sum(win) / len(win)
        sd = math.sqrt(sum((x - mean) ** 2 for x in win) / len(win))
        if sd <= 0:
            continue
        upper, lower = vwap + float(band_mult) * sd, vwap - float(band_mult) * sd
        bar = bars[i]
        side = 1 if bar["low"] <= lower and bar["close"] > lower and bar["close"] > bar["open"] else \
            -1 if bar["high"] >= upper and bar["close"] < upper and bar["close"] < bar["open"] else 0
        if not side:
            continue
        events.append({
            "strategy": "v_vwap_reversion", "side": side,
            "signal_bar": i, "entry_bar": i + 1,
            "stop": _stop_from_bar(bar, side, atr[i], stop_buffer_atr),
            "tp_r": float(tp_r), "level": lower if side == 1 else upper,
            "vwap": vwap, "upper": upper, "lower": lower,
        })
        last_signal = i
    return events


def fvg_retest_m15(rows, *, min_gap_atr: float = 0.05, stop_buffer_atr: float = 0.1,
                   tp_r: float = DEFAULT_TP_R, atr_period: int = 14,
                   retest_window: int = 8) -> list[dict]:
    """Three-bar fair-value gap forms, then price retests the gap and closes in it."""
    bars = _clean_rows(rows)
    if float(min_gap_atr) < 0 or float(tp_r) <= 0 or int(retest_window) < 1:
        raise ValueError("invalid FVG retest parameters")
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    pending = None
    n = len(bars)
    for i, bar in enumerate(bars):
        a = atr[i] or 0.0
        if pending is not None:
            side = pending["side"]
            top, bottom = pending["fvg_top"], pending["fvg_bottom"]
            stop = pending["stop"]
            expired = i > pending["expires_bar"]
            if side == 1:
                invalid = bar["low"] <= stop or bar["close"] < bottom
                retest = bar["low"] <= top and bar["close"] >= bottom
            else:
                invalid = bar["high"] >= stop or bar["close"] > top
                retest = bar["high"] >= bottom and bar["close"] <= top
            if invalid:
                pending = None
            elif retest and i < n - 1:
                events.append({
                    "strategy": "v_fvg_retest", "side": side,
                    "signal_bar": i, "entry_bar": i + 1, "stop": stop,
                    "tp_r": float(tp_r), "fvg_top": top, "fvg_bottom": bottom,
                    "level": top if side == 1 else bottom,
                })
                pending = None
                continue
            elif expired:
                pending = None
        if a <= 0 or i < 2 or i >= n - 1:
            continue
        gap_min = float(min_gap_atr) * a
        if bars[i - 2]["high"] < bar["low"] - gap_min and bars[i - 1]["close"] > bars[i - 1]["open"]:
            bottom, top = bars[i - 2]["high"], bar["low"]
            stop = bottom - float(stop_buffer_atr) * a
            pending = {"side": 1, "fvg_top": top, "fvg_bottom": bottom,
                       "stop": stop, "expires_bar": i + int(retest_window)}
        elif bars[i - 2]["low"] > bar["high"] + gap_min and bars[i - 1]["close"] < bars[i - 1]["open"]:
            top, bottom = bars[i - 2]["low"], bar["high"]
            stop = top + float(stop_buffer_atr) * a
            pending = {"side": -1, "fvg_top": top, "fvg_bottom": bottom,
                       "stop": stop, "expires_bar": i + int(retest_window)}
    return events


def ict_silver_bullet_m15(rows, *, windows=((8, 9), (15, 16), (19, 20)),
                          min_gap_atr: float = 0.05, stop_buffer_atr: float = 0.1,
                          tp_r: float = DEFAULT_TP_R, atr_period: int = 14,
                          retest_window: int = 4) -> list[dict]:
    """ICT Silver Bullet: first FVG in a session window, retested inside it.

    Default windows are UTC hours for the winter New York session
    (03-04, 10-11, 14-15 ET -> 08-09, 15-16, 19-20 UTC). DST requires a
    different window tuple; this is a research approximation, not a claim
    about Vembit's exact implementation.
    """
    bars = _clean_rows(rows)
    if float(tp_r) <= 0 or int(retest_window) < 1:
        raise ValueError("tp_r and retest_window must be positive")
    wins = []
    for w in windows or ():
        try:
            start_h, end_h = int(w[0]), int(w[1])
        except (TypeError, ValueError, IndexError) as exc:
            raise ValueError("windows must contain (start_hour, end_hour) pairs") from exc
        if not (0 <= start_h < end_h <= 24):
            raise ValueError("window hours must satisfy 0 <= start < end <= 24")
        wins.append((start_h, end_h))
    if not wins:
        raise ValueError("at least one Silver Bullet window is required")
    atr = _atr(bars, int(atr_period))
    events: list[dict] = []
    pending = None
    n = len(bars)

    def in_window(t: float) -> bool:
        sec = int(round(t)) % 86400
        hour = sec / 3600.0
        return any(start_h <= hour < end_h for start_h, end_h in wins)

    for i, bar in enumerate(bars):
        a = atr[i] or 0.0
        day = int(round(bar["time"])) // 86400
        if pending is not None:
            side = pending["side"]
            top, bottom, stop = pending["fvg_top"], pending["fvg_bottom"], pending["stop"]
            still_same = in_window(bar["time"]) and day == pending["day"]
            expired = i > pending["expires_bar"] or not still_same
            if side == 1:
                invalid = bar["low"] <= stop or bar["close"] < bottom
                retest = bar["low"] <= top and bar["close"] >= bottom
            else:
                invalid = bar["high"] >= stop or bar["close"] > top
                retest = bar["high"] >= bottom and bar["close"] <= top
            if invalid:
                pending = None
            elif retest and still_same and i < n - 1:
                events.append({
                    "strategy": "v_ict_silver_bullet", "side": side,
                    "signal_bar": i, "entry_bar": i + 1, "stop": stop,
                    "tp_r": float(tp_r), "fvg_top": top, "fvg_bottom": bottom,
                    "level": top if side == 1 else bottom,
                })
                pending = None
                continue
            elif expired:
                pending = None
        if a <= 0 or i < 2 or i >= n - 1 or not in_window(bar["time"]):
            continue
        gap_min = float(min_gap_atr) * a
        if bars[i - 2]["high"] < bar["low"] - gap_min and bars[i - 1]["close"] > bars[i - 1]["open"]:
            bottom, top = bars[i - 2]["high"], bar["low"]
            stop = bottom - float(stop_buffer_atr) * a
            pending = {"side": 1, "fvg_top": top, "fvg_bottom": bottom,
                       "stop": stop, "expires_bar": i + int(retest_window), "day": day}
        elif bars[i - 2]["low"] > bar["high"] + gap_min and bars[i - 1]["close"] < bars[i - 1]["open"]:
            top, bottom = bars[i - 2]["low"], bar["high"]
            stop = top + float(stop_buffer_atr) * a
            pending = {"side": -1, "fvg_top": top, "fvg_bottom": bottom,
                       "stop": stop, "expires_bar": i + int(retest_window), "day": day}
    return events


def liquidity_sweep_reversal_m15(rows, **kwargs) -> list[dict]:
    """Vembit-style Liquidity Sweep Reversal; same closed-bar sweep rules."""
    return _relabel(liquidity_sweep_m15(rows, **kwargs), "v_liquidity_sweep_reversal")


VEMBIT_STRATEGIES: dict[str, dict] = {
    "v_ema_trend_cross": {
        "fn": ema_trend_cross_m15,
        "title": "Vembit-style: EMA Trend Cross",
        "defaults": {"fast": 9, "slow": 21, "atr_period": 14,
                     "stop_buffer_atr": 0.1, "tp_r": DEFAULT_TP_R, "cooldown_bars": 0},
        "source": SOURCE + " — EMA Trend Cross",
    },
    "v_channel_breakout": {
        "fn": channel_breakout_m15,
        "title": "Vembit-style: Channel Breakout",
        "defaults": {"lookback": 20, "atr_period": 14, "stop_buffer_atr": 0.1,
                     "tp_r": DEFAULT_TP_R, "cooldown_bars": 0},
        "source": SOURCE + " — Channel Breakout",
    },
    "v_rsi_reversal": {
        "fn": rsi_reversal_m15,
        "title": "Vembit-style: RSI Reversal",
        "defaults": {"period": 14, "oversold": 30.0, "overbought": 70.0,
                     "atr_period": 14, "stop_buffer_atr": 0.1, "tp_r": DEFAULT_TP_R,
                     "cooldown_bars": 0},
        "source": SOURCE + " — RSI Reversal",
    },
    "v_bollinger_mean_reversion": {
        "fn": bollinger_mean_reversion_m15,
        "title": "Vembit-style: Bollinger Mean Reversion",
        "defaults": {"period": 20, "mult": 2.0, "atr_period": 14,
                     "stop_buffer_atr": 0.1, "tp_r": DEFAULT_TP_R, "cooldown_bars": 0},
        "source": SOURCE + " — Bollinger Mean Reversion",
    },
    "v_macd_momentum": {
        "fn": macd_momentum_m15,
        "title": "Vembit-style: MACD Momentum",
        "defaults": {"fast": 12, "slow": 26, "signal": 9, "atr_period": 14,
                     "stop_buffer_atr": 0.1, "tp_r": DEFAULT_TP_R, "cooldown_bars": 0},
        "source": SOURCE + " — MACD Momentum",
    },
    "v_supertrend_flip": {
        "fn": supertrend_flip_m15,
        "title": "Vembit-style: Supertrend Flip",
        "defaults": {"period": 10, "mult": 3.0, "atr_period": 14,
                     "stop_buffer_atr": 0.0, "tp_r": DEFAULT_TP_R, "cooldown_bars": 0},
        "source": SOURCE + " — Supertrend Flip",
    },
    "v_golden_cross": {
        "fn": golden_cross_m15,
        "title": "Vembit-style: Golden Cross",
        "defaults": {"fast": 50, "slow": 200, "atr_period": 14,
                     "stop_buffer_atr": 0.1, "tp_r": DEFAULT_TP_R, "cooldown_bars": 0},
        "source": SOURCE + " — Golden Cross",
    },
    "v_ichimoku_cloud_breakout": {
        "fn": ichimoku_breakout_m15,
        "title": "Vembit-style: Ichimoku Cloud Breakout",
        "defaults": {"tenkan": 9, "kijun": 26, "senkou": 52, "atr_period": 14,
                     "stop_buffer_atr": 0.1, "tp_r": DEFAULT_TP_R, "cooldown_bars": 0},
        "source": SOURCE + " — Ichimoku Cloud Breakout",
    },
    "v_heikin_ashi_trend": {
        "fn": heikin_ashi_trend_m15,
        "title": "Vembit-style: Heikin Ashi Trend",
        "defaults": {"streak": 3, "atr_period": 14, "stop_buffer_atr": 0.1,
                     "tp_r": DEFAULT_TP_R, "cooldown_bars": 0},
        "source": SOURCE + " — Heikin Ashi Trend",
    },
    "v_keltner_channel_breakout": {
        "fn": keltner_channel_breakout_m15,
        "title": "Vembit-style: Keltner Channel Breakout",
        "defaults": {"ema_period": 20, "atr_period": 10, "mult": 2.0,
                     "stop_buffer_atr": 0.1, "tp_r": DEFAULT_TP_R, "cooldown_bars": 0},
        "source": SOURCE + " — Keltner Channel Breakout",
    },
    "v_session_range_breakout": {
        "fn": session_range_breakout_m15,
        "title": "Vembit-style: Session Range Breakout",
        "defaults": {"session_start_utc": "14:30", "range_bars": 2,
                     "session_hours": 4.0, "tp_r": DEFAULT_TP_R, "buffer_atr": 0.0,
                     "atr_period": 14, "one_trade_per_session": True},
        "source": SOURCE + " — Session Range Breakout",
    },
    "v_vwap_reversion": {
        "fn": vwap_reversion_m15,
        "title": "Vembit-style: VWAP Reversion",
        "defaults": {"band_mult": 2.0, "window": 20, "min_session_bars": 8,
                     "session_start_utc": "00:00", "atr_period": 14,
                     "stop_buffer_atr": 0.1, "tp_r": DEFAULT_TP_R, "cooldown_bars": 0},
        "source": SOURCE + " — VWAP Reversion",
    },
    "v_fvg_retest": {
        "fn": fvg_retest_m15,
        "title": "Vembit-style: FVG Retest",
        "defaults": {"min_gap_atr": 0.05, "stop_buffer_atr": 0.1,
                     "tp_r": DEFAULT_TP_R, "atr_period": 14, "retest_window": 8},
        "source": SOURCE + " — FVG Retest",
    },
    "v_ict_silver_bullet": {
        "fn": ict_silver_bullet_m15,
        "title": "Vembit-style: ICT Silver Bullet",
        "defaults": {"windows": ((8, 9), (15, 16), (19, 20)), "min_gap_atr": 0.05,
                     "stop_buffer_atr": 0.1, "tp_r": DEFAULT_TP_R, "atr_period": 14,
                     "retest_window": 4},
        "source": SOURCE + " — ICT Silver Bullet (winter UTC windows)",
    },
    "v_liquidity_sweep_reversal": {
        "fn": liquidity_sweep_reversal_m15,
        "title": "Vembit-style: Liquidity Sweep Reversal",
        "defaults": {"lookback": 20, "min_sweep_atr": 0.1, "stop_buffer_atr": 0.1,
                     "tp_r": DEFAULT_TP_R, "atr_period": 14, "cooldown_bars": 0},
        "source": SOURCE + " — Liquidity Sweep Reversal",
    },
}

VEMBIT_SWEEP_GRIDS: dict[str, dict[str, list]] = {
    "v_ema_trend_cross": {"fast": [9, 20], "slow": [21, 50], "tp_r": [1.5, 2.0, 3.0]},
    "v_channel_breakout": {"lookback": [10, 20], "tp_r": [1.5, 2.0, 3.0]},
    "v_rsi_reversal": {"period": [7, 14], "oversold": [25.0, 30.0],
                       "overbought": [70.0, 75.0], "tp_r": [1.5, 2.0, 3.0]},
    "v_bollinger_mean_reversion": {"period": [14, 20], "mult": [1.5, 2.0],
                                   "tp_r": [1.5, 2.0, 3.0]},
    "v_macd_momentum": {"fast": [8, 12], "slow": [21, 26], "tp_r": [1.5, 2.0, 3.0]},
    "v_supertrend_flip": {"period": [7, 10], "mult": [2.0, 3.0],
                          "tp_r": [1.5, 2.0, 3.0]},
    "v_golden_cross": {"fast": [20, 50], "slow": [100, 200],
                       "tp_r": [1.5, 2.0, 3.0]},
    "v_ichimoku_cloud_breakout": {"tenkan": [9], "kijun": [26], "senkou": [52],
                                  "tp_r": [1.5, 2.0, 3.0]},
    "v_heikin_ashi_trend": {"streak": [2, 3, 4], "tp_r": [1.5, 2.0, 3.0]},
    "v_keltner_channel_breakout": {"ema_period": [20, 40], "mult": [1.5, 2.0],
                                   "tp_r": [1.5, 2.0, 3.0]},
    "v_session_range_breakout": {"session_start_utc": ["07:00", "12:00", "14:30"],
                                 "range_bars": [1, 2], "tp_r": [1.5, 2.0, 3.0],
                                 "buffer_atr": [0.0, 0.1]},
    "v_vwap_reversion": {"band_mult": [1.5, 2.0, 2.5], "tp_r": [1.5, 2.0, 3.0]},
    "v_fvg_retest": {"min_gap_atr": [0.05, 0.15], "retest_window": [6, 10],
                     "tp_r": [1.5, 2.0, 3.0]},
    "v_ict_silver_bullet": {"min_gap_atr": [0.05, 0.15], "retest_window": [3, 5],
                            "tp_r": [1.5, 2.0, 3.0]},
    "v_liquidity_sweep_reversal": {"lookback": [10, 20], "min_sweep_atr": [0.1, 0.25],
                                   "tp_r": [1.5, 2.0, 3.0]},
}


def backtest(rows, strategy: str, params: dict | None = None, *,
             cost_r: float = 0.0, max_hold_bars: int = 32) -> dict:
    return _core_backtest(rows, strategy, params, cost_r=cost_r,
                          max_hold_bars=max_hold_bars, registry=VEMBIT_STRATEGIES)


def backtest_all(rows, *, cost_r: float = 0.0, max_hold_bars: int = 32) -> dict:
    return _core_backtest_all(rows, cost_r=cost_r, max_hold_bars=max_hold_bars,
                              registry=VEMBIT_STRATEGIES)


def sweep(rows, strategy: str, grid: dict | None = None, *, train_frac: float = 0.7,
          cost_r: float = 0.0, max_hold_bars: int = 32, min_trades: int = 20,
          metric: str = "avg_net_r") -> dict:
    use_grid = VEMBIT_SWEEP_GRIDS.get(strategy, {}) if grid is None else grid
    return _core_sweep(rows, strategy, use_grid, train_frac=train_frac, cost_r=cost_r,
                       max_hold_bars=max_hold_bars, min_trades=min_trades,
                       metric=metric, registry=VEMBIT_STRATEGIES)


def metadata() -> dict:
    return {
        "layer": "vembit",
        "title": "Vembit-style research layer",
        "note": NOTE,
        "source": SOURCE,
        "affiliated": False,
        "api_connected": False,
        "promotion": "research_only_no_promotion",
        "paper_status": "paper_replay_only",
        "paper_note": (
            "M15 replay through the isolated virtual paper engine (5 enabled "
            "symbols) shows tight-stop signals hit the margin cap and paper "
            "costs (assumption) run ~0.07-0.19R, above the flat 0.05R research "
            "assumption; no strategy is promoted. See docs/VEMBIT_LAYER.md."
        ),
        "wave2": {
            "report": "reports/vembit_wave2.json",
            "promotion": "research_only_no_promotion",
            "note": ("Second-wave grid/filter search (H1 2y + M15 60d): 0 strict "
                     "survivors after BH multiple-testing; watchlist is "
                     "v_ichimoku_cloud_breakout (weak, research-only). See "
                     "docs/VEMBIT_LAYER.md section 8."),
        },
        "available": {
            name: {"title": spec["title"], "defaults": spec["defaults"],
                   "source": spec["source"]}
            for name, spec in VEMBIT_STRATEGIES.items()
        },
        "excluded": dict(VEMBIT_EXCLUDED),
    }
