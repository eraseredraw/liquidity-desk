# -*- coding: utf-8 -*-
"""strategy_registry.py — единый реестр стратегий.

Каждая стратегия — модуль с функцией check(yahoo_symbol, sym, cfg) -> dict|None.
Возврат: {"dir":"buy"|"sell", "entry":float, "sl":float, "tp":float,
           "rr":float, "strategy":str, "ts":str, ...}
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from liquidity_desk.research.m5_sniper import check as m5_check, DEFAULTS as M5_DEFAULTS
from liquidity_desk.research.ny_open import check as ny_check, DEFAULTS as NY_DEFAULTS
from liquidity_desk.trading.strategy import SYMBOL_PARAMS, fetch_candles, in_kill_zone, ema

# ── Registry ────────────────────────────────────────────────────────────────

STRATEGIES = {}  # id -> {"name": str, "module": ..., "defaults": dict, "enabled": bool}


def register(id_: str, name: str, check_fn, defaults: dict = None, enabled: bool = True):
    STRATEGIES[id_] = {
        "id": id_,
        "name": name,
        "check": check_fn,
        "defaults": defaults or {},
        "enabled": enabled,
    }


# ── Strategy №1: M5 BOS (Break of Structure) ──────────────────────────────


def _trend_to_dir(value) -> str | None:
    return {"bullish": "buy", "bearish": "sell",
            "buy": "buy", "sell": "sell"}.get(
        value.strip().lower() if isinstance(value, str) else None)


def _check_m5(yahoo_symbol: str, sym: str, cfg: dict,
              _analysis: list = None) -> dict | None:
    """Обёртка над m5_sniper.check() в единый формат."""
    params = SYMBOL_PARAMS.get(sym)
    if not params:
        return None
    # Направление = D1 EMA50, согласие H4 — метка, не фильтр. Если цикл уже
    # посчитал analysis, берём тренды оттуда и не тянем дневные/4ч свечи заново.
    a = _analysis[0] if _analysis else None
    d1_trend = _trend_to_dir((a or {}).get("trend_d1"))
    h4_trend = (a or {}).get("trend_h4")
    if not d1_trend:
        try:
            df1 = fetch_candles(yahoo_symbol, "1d", "2y")
            if df1 is None or len(df1) < 50:
                return None
            last = float(df1["close"].iloc[-1])
            ema50d = float(ema(df1["close"], 50).iloc[-1])
            d1_trend = "buy" if last > ema50d else "sell"
        except Exception:
            return None
    if not h4_trend:
        try:
            df4 = fetch_candles(yahoo_symbol, "4h", "3mo")
            if df4 is not None and len(df4) >= 50:
                last4 = float(df4["close"].iloc[-1])
                ema50h = float(ema(df4["close"], 50).iloc[-1])
                h4_trend = "bullish" if last4 > ema50h else "bearish"
        except Exception:
            h4_trend = None

    result = m5_check(yahoo_symbol, sym, params, cfg=cfg,
                      d1_trend=d1_trend, h4_trend=h4_trend)
    if not result:
        return None
    return {
        "dir": result["dir"],
        "entry": result["entry"],
        "sl": result["sl"],
        "tp": result["tp"],
        "rr": result["rr"],
        "strategy": result.get("strategy", "m5_sniper"),
        "ts": result.get("ts", datetime.now(timezone.utc).isoformat()),
        "symbol": sym,
        "kz_in": result.get("kz_in", False),
        "kz_name": result.get("kz_name"),
        "is_crypto": result.get("is_crypto", False),
        "h4_ok": result.get("h4_ok"),
        "d1_trend": d1_trend,
        "swing": result.get("swing"),
        "extra": {"swing": result.get("swing")},
    }


register("m5", "M5 Break of Structure", _check_m5, M5_DEFAULTS, enabled=False)


# ── Strategy №2: NY Open 5m Candle (Casper SMC) ───────────────────────────


def _check_ny(yahoo_symbol: str, sym: str, cfg: dict,
              _analysis: list = None) -> dict | None:
    """Обёртка над ny_open.check() в единый формат."""
    result = ny_check(yahoo_symbol, sym=sym, cfg=cfg)
    if not result:
        return None
    return {
        "dir": result["dir"],
        "entry": result["entry"],
        "sl": result["sl"],
        "tp": result["tp"],
        "rr": result["rr"],
        "strategy": "ny_open",
        "ts": result.get("ts", datetime.now(timezone.utc).isoformat()),
        "symbol": sym,
        "kz_in": result.get("kz_in", False),
        "kz_name": result.get("kz_name"),
        "is_crypto": result.get("is_crypto", False),
        "extra": {
            "range_high": result.get("range_high"),
            "range_low": result.get("range_low"),
            "range_50pct": result.get("range_50pct"),
            "breakout_candle": result.get("breakout_candle_idx"),
            "confirm_candle": result.get("confirm_candle_idx"),
        },
    }


register("ny_open", "NY Open 5m Candle", _check_ny, NY_DEFAULTS)


# ── Strategy №3: Zone Liquidity (Institutional Levels) ────────────────────


def _check_zone(yahoo_symbol: str, sym: str, cfg: dict,
                _analysis: list = None) -> dict | None:
    """Сигнал Zone Liquidity по той же геометрии, что валидировал бэктест.

    Направление, зона входа, SL и TP берутся из движка `strategy.analyze_symbol`
    (он вызывает `signal_from_features` с `SYMBOL_PARAMS[sym]`: трендовый фильтр
    h4/d1/w1, multiplier zone, sl_buf, tp_buf). Раньше эта функция продавала
    у любого ближайшего пула без трендового фильтра и пересчитывала TP как
    entry±2R от рынка, поэтому её алерты не совпадали с бэктестом.
    """
    from liquidity_desk.trading.strategy import SYMBOL_PARAMS, analyze_all

    try:
        if _analysis is None:
            analysis, _ = analyze_all(sym)
            if not analysis:
                return None
            a = analysis[0]
        else:
            a = _analysis[0] if _analysis else None
            if not a:
                return None
    except Exception:
        return None

    engine_signal = a.get("signal")
    if engine_signal not in ("buy", "sell"):
        return None
    params = a.get("params") or SYMBOL_PARAMS.get(sym)
    if not params:
        return None

    entry = a.get("last_price")
    if not entry or entry <= 0:
        return None

    if engine_signal == "buy":
        level = a.get("liquidity_pool_below")
        nearest = a.get("nearest_resistance")
        if not level:
            return None
        sl = level * params["sl_buf"]
        tp = nearest * params["tp_buf"] if nearest else level * (2 - params["sl_buf"])
        zone_key = "liquidity_pool_below"
    else:
        level = a.get("liquidity_pool_above")
        nearest = a.get("nearest_support")
        if not level:
            return None
        sl = level / params["sl_buf"]
        tp = nearest / params["tp_buf"] if nearest else level * (2 - params["sl_buf"])
        zone_key = "liquidity_pool_above"

    # Same geometry validation as backtest/grid_backtest: no negative risk or
    # target on the wrong side of entry.
    if engine_signal == "buy" and not (sl < entry < tp):
        return None
    if engine_signal == "sell" and not (tp < entry < sl):
        return None
    risk = abs(entry - sl)
    reward = abs(tp - entry)
    if risk <= 0 or reward <= 0:
        return None
    rr = round(reward / risk, 2)

    kz_in, kz_name = in_kill_zone()
    is_crypto = bool(params.get("crypto"))

    return {
        "dir": engine_signal,
        "entry": round(entry, 5),
        "sl": round(sl, 5),
        "tp": round(tp, 5),
        "rr": rr,
        "strategy": "zone_liquidity",
        "ts": datetime.now(timezone.utc).isoformat(),
        "symbol": sym,
        "kz_in": kz_in,
        "kz_name": kz_name,
        "is_crypto": is_crypto,
        "extra": {
            "zone_key": zone_key,
            "zone_level": level,
            "zone_dist_pct": round(abs(entry - level) / entry * 100, 2),
            "signal": engine_signal,
            "filter": params.get("filter"),
            "trend_h1": a.get("trend_h1"),
            "trend_h4": a.get("trend_h4"),
            "trend_d1": a.get("trend_d1"),
            "trend_w1": a.get("trend_w1"),
            "confluence": a.get("confluence"),
        },
    }


register("zone", "Zone Liquidity", _check_zone,
         {"zone_pct": 0.5, "min_rr": 1.0, "max_rr": 6.0})


# ── Strategy №4: FXSSI Sentiment (розничный ratio, контрарианский) ────────


def _check_fxssi(yahoo_symbol: str, sym: str, cfg: dict,
                 _analysis: list = None) -> dict | None:
    """Сигнал по настроению рынка FXSSI (Current Ratio).

    Источник: fxssi.py — % покупателей от 10 брокеров (average, взвешенный).
    Контрарианская логика: розница в крайности (buy <= low_buy% или
    >= high_buy%) -> вход против толпы. Структурный фильтр: цена у пула
    ликвидности на стороне входа (как у Zone Liquidity).

    cfg:
      low_buy/high_buy: пороги % покупателей (по умолчанию 25/75)
      sl_atr/tp_atr: стоп/тейк в ATR(H1)
      min_rr/max_rr: рамки по RR
    """
    try:
        from liquidity_desk.trading.strategy import analyze_all
        from liquidity_desk.data.fxssi import get as fxssi_get
        s = fxssi_get(sym)
        if not s:
            return None
        if _analysis:
            a = _analysis[0]
        else:
            analysis, _ = analyze_all(sym)
            if not analysis:
                return None
            a = analysis[0]
    except Exception:
        return None

    buy = s["buy"]
    low_buy = cfg.get("low_buy", 25)
    high_buy = cfg.get("high_buy", 75)

    if buy <= low_buy:
        signal = "buy"
        pool = a.get("liquidity_pool_below")
        reason = f"розница шортит ({buy:.1f}% buy) — контрарианский buy"
    elif buy >= high_buy:
        signal = "sell"
        pool = a.get("liquidity_pool_above")
        reason = f"розница в лонгах ({buy:.1f}% buy) — контрарианский sell"
    else:
        return None

    last = a["last_price"]
    if pool:
        dist = abs(last - pool) / last * 100
        pool_ok = dist <= cfg.get("zone_pct", 0.5)
    else:
        pool_ok = False
    if not pool_ok:
        return None

    atr_h1 = a.get("atr_h1")
    if not atr_h1:
        return None
    sl_atr = cfg.get("sl_atr", 1.0)
    tp_atr = cfg.get("tp_atr", 2.5)

    if signal == "buy":
        entry = last
        sl = entry - sl_atr * atr_h1
        tp = entry + tp_atr * atr_h1
    else:
        entry = last
        sl = entry + sl_atr * atr_h1
        tp = entry - tp_atr * atr_h1
    if sl <= 0 or tp <= 0:
        return None

    risk = abs(entry - sl)
    reward = abs(tp - entry)
    rr = round(reward / risk, 2) if risk > 0 else 0.0
    min_rr = cfg.get("min_rr", 1.8)
    max_rr = cfg.get("max_rr", 6.0)
    if not (min_rr <= rr <= max_rr):
        return None

    kz_in, kz_name = in_kill_zone()
    is_crypto = bool((a.get("params") or {}).get("crypto"))

    return {
        "dir": signal,
        "entry": round(entry, 5),
        "sl": round(sl, 5),
        "tp": round(tp, 5),
        "rr": rr,
        "strategy": "fxssi_sentiment",
        "ts": datetime.now(timezone.utc).isoformat(),
        "symbol": sym,
        "kz_in": kz_in,
        "kz_name": kz_name,
        "is_crypto": is_crypto,
        "extra": {
            "reason": reason,
            "buy_pct": s["buy"],
            "sell_pct": s["sell"],
            "broker_spread": s.get("spread"),
            "formed": s.get("formed"),
            "signal": a.get("signal"),
            "trend_h1": a.get("trend_h1"),
            "confluence": a.get("confluence"),
        },
    }


register("fxssi", "FXSSI Sentiment (contrarian)", _check_fxssi,
         {"low_buy": 25, "high_buy": 75, "sl_atr": 1.0, "tp_atr": 2.5,
          "min_rr": 1.8, "max_rr": 6.0})


# ── Strategy №5: D1 Donchian breakout (chart entries + Telegram) ──────────


def _check_d1(yahoo_symbol: str, sym: str, cfg: dict,
              _analysis: list = None) -> dict | None:
    """Daily Donchian-20 breakout with 2×ATR stop, 4R target, 20-day hold."""
    from liquidity_desk.trading import d1_breakout
    sig = d1_breakout.check(yahoo_symbol, sym, cfg, _analysis=_analysis)
    if not sig:
        return None
    return {
        "dir": sig["dir"],
        "entry": sig["entry"],
        "sl": sig["sl"],
        "tp": sig["tp"],
        "rr": sig["rr"],
        "strategy": d1_breakout.STRATEGY_ID,
        "ts": sig["ts"],
        "symbol": sym,
        "kz_in": True,
        "kz_name": "D1",
        "is_crypto": sig.get("is_crypto", False),
        "bar_time": sig.get("bar_time"),
        "extra": sig.get("extra") or {},
    }


register("d1", "D1 Breakout (Donchian 20)", _check_d1, {
    "lookback": 20, "atr_period": 14, "stop_atr": 2.0,
    "target_r": 4.0, "max_hold": 20,
})


# ── API ────────────────────────────────────────────────────────────────────


def list_strategies() -> list:
    """Список всех зарегистрированных стратегий."""
    return [{"id": s["id"], "name": s["name"], "enabled": s["enabled"]}
            for s in STRATEGIES.values()]


def check_strategy(strategy_id: str, yahoo_symbol: str, sym: str,
                   cfg: dict = None) -> dict | None:
    """Запустить конкретную стратегию."""
    s = STRATEGIES.get(strategy_id)
    if not s or not s["enabled"]:
        return None
    merged = {**s["defaults"], **(cfg or {})}
    try:
        # Один и тот же analysis из AnalysisContext передаётся ВСЕМ стратегиям
        # цикла: раньше каждая из них тянула analyze_all заново (2–3 прогона).
        analysis = merged.get("_analysis")
        return s["check"](yahoo_symbol, sym, merged, _analysis=analysis)
    except Exception:
        return None


def check_all_for_symbol(yahoo_symbol: str, sym: str,
                         config: dict = None) -> dict:
    """Запустить все стратегии для одного символа."""
    all_cfg = config or {}
    results = {}
    for sid, s in STRATEGIES.items():
        if not s["enabled"]:
            continue
        strategy_cfg = all_cfg.get(sid, {})
        if not strategy_cfg.get("enabled", True):
            continue
        result = check_strategy(sid, yahoo_symbol, sym, strategy_cfg)
        if result:
            results[sid] = result
    return results