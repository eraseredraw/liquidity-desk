"""backfill.py — детерминированный бэкфилл исторических прогнозов по свечам.

Прогоняет существующие правила репозитория по реальным историческим свечам
(data/providers.py, Yahoo) без переписывания стратегий:
- research/m15_strategies.py: orb_m15, liquidity_sweep_m15, bos_fvg_retest_m15,
  ema_pullback_m15, session_extreme_raid, equal_highs_lows_sweep, vwap_reclaim
  (только подтверждённые свинги/закрытые бары);
- trading/d1_breakout.py: Donchian-20 (compute_signal на закрытых D1 барах).

Каждый сигнал пишется в журнал по контракту: known_at = close бара + latency,
вход next open, invalidation, targets с R, окно, rationale.facts по факту,
source='backtest'; грейдится единым грейдером (net R, издержки assumption с
явной пометкой). Журнал идемпотентен; чего нет — не выдумывается.

CLI:
    python -m liquidity_desk.desk.backfill [--symbols ...] [--rules ...] [--offline]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from liquidity_desk.core.progress import (
    CycleTimeout, Progress, hard_timeout, resolve_timeout,
)
from liquidity_desk.desk import context as context_mod
from liquidity_desk.desk import grader, journal
from liquidity_desk.desk.models import (
    compute_expires_at, compute_known_at, finite, iso_utc, normalize_signal,
    parse_iso, utc_now,
)

HERE = Path(__file__).resolve().parents[2]
ENV_CACHE = "LD_DESK_BACKFILL_CACHE"
DEFAULT_CACHE = HERE / "var" / "desk_cache" / "backfill"
CACHE_TTL = 6 * 3600
LATENCY_S = 5

WATCHLIST = [
    "XAUUSD", "BTCUSD", "EURUSD", "GBPUSD", "USDJPY",
    "AUDUSD", "EURJPY", "GBPJPY", "USDCHF", "DAX",
]
M15_RULES = ("orb_m15", "liquidity_sweep_m15", "bos_fvg_retest_m15",
             "ema_pullback_m15", "session_extreme_raid",
             "equal_highs_lows_sweep", "vwap_reclaim")
ALL_RULES = M15_RULES + ("d1_breakout",)
WINDOW_BY_RULE = {
    "orb_m15": 32, "liquidity_sweep_m15": 32, "bos_fvg_retest_m15": 32,
    "ema_pullback_m15": 32, "session_extreme_raid": 20,
    "equal_highs_lows_sweep": 24, "vwap_reclaim": 24,
}
M15_RANGE = "60d"
D1_RANGE = "2y"
M15_WINDOW = 32
D1_WINDOW = 20

SETUP_NAMES = {
    "orb_m15": "ORB M15",
    "liquidity_sweep_m15": "Liquidity Sweep M15",
    "bos_fvg_retest_m15": "BOS + FVG Retest M15",
    "ema_pullback_m15": "EMA Pullback M15",
    "session_extreme_raid": "Рейд азиатского экстремума M15",
    "equal_highs_lows_sweep": "Свип равных хаёв/лоёв M15",
    "vwap_reclaim": "Возврат к VWAP M15",
    "d1_breakout": "D1 Donchian-20",
}
MECHANISMS = {
    "orb_m15": "Пробой opening range после 07:00 UTC снимает ликвидность на открытии Лондона и запускает momentum.",
    "liquidity_sweep_m15": "Снятие равных/локальных хаёв или лоёв выбивает стопы, реклейм возвращает цену в диапазон — ликвидность-магнит.",
    "bos_fvg_retest_m15": "Пробой подтверждённого свинга (BOS) с имбалансом (FVG) и ретест гэпа продолжает движение.",
    "ema_pullback_m15": "Откат к быстрой EMA в тренде с отбойной свечой — продолжение тренда.",
    "session_extreme_raid": "На открытии Лондона снимают стопы за экстремумом азиатского диапазона; возврат закрытия внутрь диапазона разворачивает цену обратно.",
    "equal_highs_lows_sweep": "Равные хаи/лои — скопление стопов; снятие уровня и возврат закрытием выбивает поздних покупателей/продавцов и разворачивает цену.",
    "vwap_reclaim": "Прокол сессионного VWAP и возврат закрытием за него показывает, что отклонение от средневзвешенной цены выкупается — возврат к VWAP.",
    "d1_breakout": "Пробой 20-дневного экстремума выбивает стопы и привлекает momentum-поток.",
}
RULE_SUMMARIES = {
    "orb_m15": "ORB M15: пробой диапазона 07:00 UTC, стоп за противоположной стороной, цель 2R.",
    "liquidity_sweep_m15": "Liquidity Sweep M15: снятие N-барного экстремума + закрытие обратно за уровень, стоп за экстремумом.",
    "bos_fvg_retest_m15": "BOS + FVG Retest M15: подтверждённый свинг пробит с FVG, вход на ретесте гэпа.",
    "ema_pullback_m15": "EMA Pullback M15: откат к EMA50 при EMA50>EMA200 (или зеркально), стоп за отбойной свечой.",
    "session_extreme_raid": "Session Extreme Raid M15: рейд хая/лоя азиатского диапазона 00:00–07:00 UTC в окне 07:00–10:00 UTC с возвратом закрытия внутрь, стоп за экстремумом, цель 1.5R.",
    "equal_highs_lows_sweep": "Equal Highs/Lows Sweep M15: ≥2 подтверждённых свинга в пределах 0.1×ATR(14), снятие уровня и возврат закрытием, стоп за экстремумом, цель 1.5R.",
    "vwap_reclaim": "VWAP Reclaim M15: прокол сессионного VWAP (сброс в 07:00 UTC) и возврат закрытием, только инструменты с надёжным объёмом, стоп за экстремумом, цель 1.5R.",
    "d1_breakout": "D1 Donchian-20: закрытие выше 20D high / ниже 20D low, стоп 2×ATR(14), цель 4R.",
}


def cache_dir(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_CACHE, "").strip()
    return Path(env) if env else DEFAULT_CACHE


def available_symbols() -> list[str]:
    try:
        from liquidity_desk.core.symbols import SYMBOLS
        return [s for s in WATCHLIST if s in SYMBOLS]
    except Exception:
        return list(WATCHLIST)


def _cache_file(symbol: str, tf: str, base: Path | None = None) -> Path:
    return cache_dir(base) / f"{symbol.upper()}_{tf}.json"


def _context_cache_file(symbol: str, tf: str) -> Path:
    return context_mod.cache_dir() / f"{symbol.upper()}_{tf}.json"


def _load_cache(path: Path) -> dict | None:
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(blob, dict):
        return None
    bars = context_mod._filter_rows(blob.get("bars") if isinstance(blob.get("bars"), list) else [])
    if not bars:
        return None
    return {"bars": bars, "fetched_at": float(blob.get("fetched_at") or 0.0),
            "provider": blob.get("provider")}


def _save_cache(path: Path, payload: dict) -> None:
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


def load_history(symbol: str, tf: str, *, allow_network: bool = True,
                 fetcher=None, now: Any = None,
                 cache_base: str | Path | None = None) -> list[dict]:
    """Исторические свечи: кэш бэкфилла (6 ч) -> сеть -> кэш контекста."""
    sym = str(symbol or "").upper()
    tf = str(tf or "15m").lower()
    now_ts = utc_now(now).timestamp()
    base = cache_dir(cache_base)
    cached = _load_cache(_cache_file(sym, tf, base))
    if cached and now_ts - cached["fetched_at"] <= CACHE_TTL:
        return cached["bars"]
    range_ = M15_RANGE if tf == "15m" else D1_RANGE
    if allow_network:
        try:
            from liquidity_desk.core.symbols import YAHOO_SYMBOLS
            yahoo = YAHOO_SYMBOLS.get(sym, sym)
        except Exception:
            yahoo = sym
        if fetcher is None:
            try:
                from liquidity_desk.data.providers import fetch as fetcher
            except Exception:
                fetcher = None
        if fetcher is not None:
            try:
                df = fetcher(yahoo, tf, range_)
                provider = None
                try:
                    provider = getattr(df, "attrs", {}).get("provider")
                except Exception:
                    provider = None
                bars = context_mod._filter_rows(context_mod._df_to_rows(df))
                if bars:
                    payload = {"symbol": sym, "tf": tf, "provider": provider or "unknown",
                               "fetched_at": time.time(), "bars": bars}
                    _save_cache(_cache_file(sym, tf, base), payload)
                    _save_cache(_context_cache_file(sym, tf), payload)
                    return bars
            except Exception:
                pass
    if cached:
        return cached["bars"]
    ctx_cached = _load_cache(_context_cache_file(sym, tf))
    return ctx_cached["bars"] if ctx_cached else []


def _volume_ratio(bars: list[dict], idx: int) -> float | None:
    if idx < 20 or idx >= len(bars):
        return None
    prev = [float(b.get("volume") or 0.0) for b in bars[idx - 20:idx]]
    avg = sum(prev) / len(prev) if prev else 0.0
    last = float(bars[idx].get("volume") or 0.0)
    if avg > 0 and last > 0:
        return round(last / avg, 2)
    return None


def _degenerate_reason(symbol: str, entry: float, stop: float,
                       risk: float) -> str | None:
    """Фильтр вырожденных сигналов (контракт v1.2): слишком узкий риск или
    издержки съедают > 0.5R."""
    if not finite(entry) or entry <= 0:
        return "invalid_entry"
    if not finite(risk) or risk <= 0:
        return "invalid_risk"
    if risk / entry < 0.0005:
        return "risk_distance_below_0.05pct"
    try:
        from liquidity_desk.core import costs as costs_mod
        cost = float(costs_mod.cost_r(symbol, entry, stop).get("cost_r") or 0.0)
        if cost > 0.5:
            return f"cost_r_above_0.5R ({cost:.2f}R)"
    except Exception:
        pass
    return None


def _m15_signal(ev: dict, bars: list[dict], symbol: str, rule_id: str,
                atr_vals: list | None = None,
                reasons: list | None = None) -> dict | None:
    def skip(reason: str) -> None:
        if reasons is not None:
            reasons.append(reason)
        return None

    side = ev.get("side")
    if side not in (1, -1):
        return skip("invalid_side")
    try:
        signal_bar = int(ev["signal_bar"])
        entry_bar = int(ev["entry_bar"])
        stop = float(ev["stop"])
        tp_r = float(ev.get("tp_r") or 2.0)
    except (KeyError, TypeError, ValueError):
        return skip("invalid_geometry")
    if signal_bar < 0 or entry_bar >= len(bars) or entry_bar <= signal_bar:
        return skip("invalid_geometry")
    entry = float(bars[entry_bar]["open"])
    risk = (entry - stop) * side
    if not finite(risk) or risk <= 0 or tp_r <= 0:
        return skip("invalid_geometry")
    deg = _degenerate_reason(symbol, entry, stop, risk)
    if deg:
        return skip(deg)
    target = entry + side * tp_r * risk
    bar_time = int(bars[signal_bar]["time"])
    direction = "long" if side == 1 else "short"
    tf = "15m"
    window = M15_WINDOW
    try:
        ev_window = int(ev.get("window_bars") or 0)
    except (TypeError, ValueError):
        ev_window = 0
    window = ev_window if ev_window > 0 else WINDOW_BY_RULE.get(rule_id, M15_WINDOW)
    known_at = compute_known_at(bar_time, tf, LATENCY_S)
    facts = [{"label": "Стратегия", "value": rule_id}]
    for key, label in (("level", "Уровень"), ("range_high", "Range high"),
                       ("range_low", "Range low"), ("swept_level", "Снятый уровень"),
                       ("sweep_extreme", "Экстремум свипа"), ("fvg_top", "FVG top"),
                       ("fvg_bottom", "FVG bottom"), ("swing_level", "Swing level"),
                       ("session_high", "Азия high"), ("session_low", "Азия low"),
                       ("raid_extreme", "Экстремум рейда"),
                       ("equal_level", "Равный уровень"), ("vwap", "VWAP")):
        if finite(ev.get(key)):
            facts.append({"label": label, "value": f"{float(ev[key]):.6g}"})
    atr_val = None
    if atr_vals is not None and signal_bar < len(atr_vals):
        atr_val = atr_vals[signal_bar]
    if finite(atr_val):
        facts.append({"label": "ATR(14)", "value": f"{float(atr_val):.6g}"})
    vol = _volume_ratio(bars, signal_bar)
    if vol is not None:
        facts.append({"label": "Объём vs среднее", "value": f"{vol:.2f}"})
    return normalize_signal({
        "id": f"bt_{rule_id}_{symbol}_{tf}_{bar_time}",
        "created_at_utc": known_at,
        "known_at_utc": known_at,
        "expires_at_utc": compute_expires_at(bar_time, tf, window),
        "window_bars": window, "tf": tf, "symbol": symbol, "direction": direction,
        "rule_id": rule_id, "rule_version": "1", "setup_name": SETUP_NAMES[rule_id],
        "status": "triggered",
        "entry": {"price": round(entry, 8), "zone": None},
        "invalidation": {"price": round(stop, 8),
                         "reason": "стоп правила за экстремумом/уровнем"},
        "targets": [{"price": round(target, 8), "label": "TP1", "r": round(tp_r, 2)}],
        "rr": round(tp_r, 2),
        "rationale": {
            "facts": facts,
            "mechanism": MECHANISMS.get(rule_id),
            "rule_summary": RULE_SUMMARIES.get(rule_id),
            "invalidation_text": f"касание {round(stop, 8)} или истечение {window} баров M15",
        },
        "stats": None,
        "context": {"strategy": rule_id, "signal_bar": signal_bar,
                    "entry_bar": entry_bar, "atr": atr_val, "volume_ratio": vol},
        "outcome": None, "source": "backtest", "rulebook_status": "probation",
        "bar_time": bar_time, "strategy_version": "1", "strength": None,
    })


def generate_m15_signals(symbol: str, bars: list[dict],
                         rules: tuple[str, ...] = M15_RULES,
                         skip_reasons: list | None = None) -> tuple[list[dict], int]:
    """Сигналы M15 по существующим детекторам. -> (сигналы, пропущено)."""
    from liquidity_desk.research import m15_strategies as m15
    if len(bars) < 30:
        return [], 0
    rows = [{"time": b["time"], "open": b["open"], "high": b["high"],
             "low": b["low"], "close": b["close"],
             "volume": float(b.get("volume") or 0.0)} for b in bars]
    try:
        clean = m15._clean_rows(rows)
    except Exception:
        return [], 0
    atr_vals = None
    try:
        atr_vals = m15._atr(clean, 14)
    except Exception:
        atr_vals = None
    detectors = {
        "orb_m15": m15.orb_m15,
        "liquidity_sweep_m15": m15.liquidity_sweep_m15,
        "bos_fvg_retest_m15": m15.bos_fvg_retest_m15,
        "ema_pullback_m15": m15.ema_pullback_m15,
        "session_extreme_raid": m15.session_extreme_raid,
        "equal_highs_lows_sweep": m15.equal_highs_lows_sweep,
        "vwap_reclaim": m15.vwap_reclaim,
    }
    out: list[dict] = []
    skipped = 0
    for rule_id in rules:
        fn = detectors.get(rule_id)
        if fn is None:
            continue
        try:
            events = fn(clean)
        except Exception:
            continue
        for ev in events:
            reasons: list = []
            sig = _m15_signal(ev, bars, symbol, rule_id, atr_vals=atr_vals,
                              reasons=reasons)
            if sig is None:
                skipped += 1
                if skip_reasons is not None:
                    skip_reasons.extend(reasons or ["invalid_geometry"])
            else:
                out.append(sig)
    return out, skipped


def _bars_to_df(bars: list[dict]):
    import pandas as pd
    rows = [{"ts": pd.to_datetime(int(b["time"]), unit="s", utc=True),
             "open": float(b["open"]), "high": float(b["high"]),
             "low": float(b["low"]), "close": float(b["close"]),
             "volume": float(b.get("volume") or 0.0)} for b in bars]
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df.set_index("ts").sort_index()


def generate_d1_signals(symbol: str, bars: list[dict],
                        skip_reasons: list | None = None) -> tuple[list[dict], int]:
    """Исторические D1 Donchian-20 сигналы через d1_breakout.compute_signal."""
    from liquidity_desk.trading import d1_breakout
    if len(bars) < d1_breakout.DEFAULTS["lookback"] + d1_breakout.DEFAULTS["atr_period"] + 4:
        return [], 0
    df = _bars_to_df(bars)
    if df.empty:
        return [], 0
    need = max(int(d1_breakout.DEFAULTS["lookback"]),
               int(d1_breakout.DEFAULTS["atr_period"])) + 2
    out: list[dict] = []
    skipped = 0
    for i in range(need - 1, len(bars) - 1):
        bar_time = int(bars[i]["time"])
        now = datetime.fromtimestamp(bar_time + 86400 + 1, timezone.utc)
        try:
            sig = d1_breakout.compute_signal(df.iloc[:i + 1], symbol, now=now)
        except Exception:
            continue
        if not sig:
            continue
        side = 1 if sig.get("dir") == "buy" else -1
        stop = float(sig["sl"])
        entry = float(bars[i + 1]["open"])
        risk = (entry - stop) * side
        tp_r = float(sig.get("rr") or d1_breakout.DEFAULTS["target_r"])
        if not finite(risk) or risk <= 0 or tp_r <= 0:
            skipped += 1
            if skip_reasons is not None:
                skip_reasons.append("invalid_geometry")
            continue
        deg = _degenerate_reason(symbol, entry, stop, risk)
        if deg:
            skipped += 1
            if skip_reasons is not None:
                skip_reasons.append(deg)
            continue
        target = entry + side * tp_r * risk
        direction = "long" if side == 1 else "short"
        tf = "1d"
        window = int(d1_breakout.DEFAULTS["max_hold"])
        known_at = compute_known_at(bar_time, tf, LATENCY_S)
        extra = sig.get("extra") if isinstance(sig.get("extra"), dict) else {}
        facts = [{"label": "Стратегия", "value": "d1_breakout"}]
        for key, label in (("prior_high", "20D high"), ("prior_low", "20D low"),
                           ("bar_close", "Close сигнального бара")):
            if finite(extra.get(key)):
                facts.append({"label": label, "value": f"{float(extra[key]):.6g}"})
        atr_val = None
        try:
            atr_val = float(d1_breakout._atr(
                df.iloc[:i + 1], int(d1_breakout.DEFAULTS["atr_period"])).iloc[-1])
        except Exception:
            atr_val = None
        if finite(atr_val):
            facts.append({"label": "ATR(14)", "value": f"{atr_val:.6g}"})
        if finite(extra.get("atr_pct")):
            facts.append({"label": "ATR % от цены", "value": f"{float(extra['atr_pct']):.3f}%"})
        if finite(extra.get("volume_ratio")):
            facts.append({"label": "Объём vs среднее",
                          "value": f"{float(extra['volume_ratio']):.2f}"})
        out.append(normalize_signal({
            "id": f"bt_d1_breakout_{symbol}_{tf}_{bar_time}",
            "created_at_utc": known_at,
            "known_at_utc": known_at,
            "expires_at_utc": compute_expires_at(bar_time, tf, window),
            "window_bars": window, "tf": tf, "symbol": symbol,
            "direction": direction, "rule_id": "d1_breakout",
            "rule_version": "1", "setup_name": SETUP_NAMES["d1_breakout"],
            "status": "triggered",
            "entry": {"price": round(entry, 8), "zone": None},
            "invalidation": {"price": round(stop, 8),
                             "reason": "стоп 2×ATR(14) за пробоем Donchian-20"},
            "targets": [{"price": round(target, 8), "label": "TP1", "r": round(tp_r, 2)}],
            "rr": round(tp_r, 2),
            "rationale": {
                "facts": facts,
                "mechanism": MECHANISMS["d1_breakout"],
                "rule_summary": RULE_SUMMARIES["d1_breakout"],
                "invalidation_text": f"касание {round(stop, 8)} или истечение {window} дней",
            },
            "stats": None,
            "context": {"strategy": "d1_breakout", "signal_bar": i,
                        "entry_bar": i + 1,
                        "atr": atr_val,
                        "volume_ratio": extra.get("volume_ratio")},
            "outcome": None, "source": "backtest", "rulebook_status": "probation",
            "bar_time": bar_time, "strategy_version": "1", "strength": None,
        }))
    return out, skipped


def backfill_signals(*, symbols: list[str] | None = None,
                     rules: tuple[str, ...] | list[str] | None = None,
                     bars_by_key: dict | None = None,
                     journal_path: str | Path | None = None,
                     allow_network: bool = True, fetcher=None,
                     cache_base: str | Path | None = None,
                     now: Any = None, progress=None) -> dict:
    """Сгенерировать сигналы по истории, перегрейдить и записать в журнал."""
    rules = tuple(rules) if rules else ALL_RULES
    universe = available_symbols()
    requested = [s.upper() for s in (symbols or WATCHLIST)]
    skipped_symbols = {}
    chosen = []
    for sym in requested:
        if sym in universe:
            chosen.append(sym)
        else:
            skipped_symbols[sym] = "нет в core/symbols.py"
    fixture_mode = bars_by_key is not None
    bars_by_key = bars_by_key or {}
    counts: dict[str, dict] = {}
    total_created = total_updated = total_closed = total_pending = 0
    per_symbol_tfs = ((1 if any(r in rules for r in M15_RULES) else 0)
                      + (1 if "d1_breakout" in rules else 0))
    total_pairs = per_symbol_tfs * len(chosen)
    done_pairs = 0
    for sym in chosen:
        tf_list = []
        if any(r in rules for r in M15_RULES):
            tf_list.append("15m")
        if "d1_breakout" in rules:
            tf_list.append("1d")
        for tf in tf_list:
            key = (sym, tf)
            bars = bars_by_key.get(key)
            if bars is None:
                bars = bars_by_key.get(f"{sym}:{tf}")
            if bars is None and fixture_mode:
                # явно переданные фикстуры без этого ключа — сеть не трогаем
                bars = []
            if progress is not None:
                progress.update(f"backfill {sym}:{tf}", done=done_pairs,
                                total=total_pairs, message="loading")
            if bars is None:
                bars = load_history(sym, tf, allow_network=allow_network,
                                    fetcher=fetcher, now=now, cache_base=cache_base)
            if not bars:
                skipped_symbols[f"{sym}:{tf}"] = "нет исторических свечей"
                done_pairs += 1
                if progress is not None:
                    progress.update(f"backfill {sym}:{tf}", done=done_pairs,
                                    total=total_pairs)
                continue
            reasons: list[str] = []
            if tf == "15m":
                sigs, skipped = generate_m15_signals(
                    sym, bars, tuple(r for r in rules if r in M15_RULES),
                    skip_reasons=reasons)
            else:
                sigs, skipped = (generate_d1_signals(sym, bars, skip_reasons=reasons)
                                 if "d1_breakout" in rules else ([], 0))
            graded_batch = []
            per_rule: dict[str, int] = {}
            import bisect
            bar_times = [int(b["time"]) for b in bars]
            for sig in sigs:
                bt = int(sig["bar_time"])
                start = bisect.bisect_right(bar_times, bt)
                window = int(sig.get("window_bars") or 32)
                sliced = bars[max(0, start - 1):start + window + 2]
                graded = grader.grade_signal(sig, sliced)
                if graded is None:
                    total_pending += 1
                    continue
                graded_batch.append(graded)
                per_rule[sig["rule_id"]] = per_rule.get(sig["rule_id"], 0) + 1
            if graded_batch:
                batch_res = journal.record_many(graded_batch, path=journal_path, now=now)
                total_closed += len(graded_batch)
                total_created += int(batch_res.get("created") or 0)
                total_updated += int(batch_res.get("updated") or 0)
                for rule_id, cnt in per_rule.items():
                    bucket = counts.setdefault(f"{rule_id}:{sym}:{tf}", {
                        "rule_id": rule_id, "symbol": sym, "tf": tf,
                        "generated": 0, "closed": 0, "created": 0, "updated": 0,
                    })
                    bucket["generated"] += cnt
                    bucket["closed"] += cnt
                    if batch_res.get("created"):
                        bucket["created"] += cnt
                    elif batch_res.get("updated"):
                        bucket["updated"] += cnt
            if skipped:
                reason_counts: dict[str, int] = {}
                for reason in reasons:
                    reason_counts[reason] = reason_counts.get(reason, 0) + 1
                skipped_symbols[f"{sym}:{tf}:skipped_signals"] = {
                    "count": skipped, "reasons": reason_counts}
            done_pairs += 1
            if progress is not None:
                progress.update(f"backfill {sym}:{tf}", done=done_pairs,
                                total=total_pairs)
    return {
        "created": total_created,
        "updated": total_updated,
        "closed": total_closed,
        "pending_skipped": total_pending,
        "groups": list(counts.values()),
        "skipped": skipped_symbols,
        "journal_signals": len(journal.load_latest(journal_path)),
        "generated_at_utc": iso_utc(now or datetime.now(timezone.utc)),
    }


def run_backfill(*, symbols: list[str] | None = None,
                 rules: tuple[str, ...] | list[str] | None = None,
                 allow_network: bool | None = None,
                 journal_path: str | Path | None = None,
                 fetcher=None, now: Any = None, progress=None) -> dict:
    if allow_network is None:
        allow_network = os.environ.get("LD_DESK_NETWORK", "1").strip() != "0"
    result = backfill_signals(symbols=symbols, rules=rules,
                              journal_path=journal_path,
                              allow_network=allow_network, fetcher=fetcher, now=now,
                              progress=progress)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill historical desk signals")
    parser.add_argument("--symbols", default="", help="comma-separated symbols (default: watchlist)")
    parser.add_argument("--rules", default="", help="comma-separated rules (default: all)")
    parser.add_argument("--offline", action="store_true", help="use cache only, no network")
    parser.add_argument("--timeout", type=float, default=None,
                        help="жёсткий таймаут прогона, сек "
                             "(env LD_BACKFILL_TIMEOUT_SEC / LD_RUN_TIMEOUT_SEC)")
    args = parser.parse_args(argv)
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] or None
    rules = [r.strip() for r in args.rules.split(",") if r.strip()] or None
    allow_network = not args.offline and os.environ.get("LD_DESK_NETWORK", "1").strip() != "0"
    timeout = resolve_timeout(args.timeout, 1800.0,
                              env_names=("LD_BACKFILL_TIMEOUT_SEC",))
    prog = Progress("backfill", stream=sys.stderr)
    try:
        with prog, hard_timeout(timeout, label="backfill"):
            result = run_backfill(symbols=symbols, rules=rules,
                                  allow_network=allow_network, progress=prog)
    except CycleTimeout as exc:
        prog.log(f"[TIMEOUT] {exc}")
        print(json.dumps({"error": "timeout", "message": str(exc)},
                         ensure_ascii=False), flush=True)
        return 124
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
