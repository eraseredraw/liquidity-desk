"""replay_agent.py — headless-агент на тренажёре replay_engine.

Тренажёрный зал (gym): ``run_session(policy, symbol, tf, ...)`` создаёт сессию
через ``replay_engine.create_session`` и шагает по барам. На каждом шаге
политика получает ТОЛЬКО видимое состояние (``bars[:cursor + 1]``, открытые
позиции, реализованный R, настройки; производные признаки считаются по
видимому префиксу) и возвращает действие:

- ``pass`` — пропустить бар;
- ``enter`` — вход (side, stop, target или rr, type market|limit|stop,
  size_r / risk_pct, expires_bars);
- ``modify`` — управление позицией (be, close, move_stop, move_target);
- ``skip`` — сигнал был, но отфильтрован (с причиной).

Действия исполняются через ``place_order`` / ``modify_trade``: вход market —
open следующего бара, SL/TP stop-first, издержки core.costs; в конце —
``finish_session``. Журнал решений хранит обоснование (короткий текст) и
снимок видимых условий.

Политики:
- ``pass`` — нулевая база;
- ``random`` — случайный вход с тем же стопом/целью и фильтром издержек;
- ``rule`` — правило ``replay_engine.bot_signal`` (orb_m15 / d1_breakout) +
  фильтры (тренд EMA, часы, волатильность, издержки, стоп/цель, БУ/трейлинг,
  лимит сделок за сессию);
- ``breakout`` / ``pullback`` / ``meanrev`` — параметризованное семейство:
  тренд-фильтр EMA на видимых барах + вход + стоп ATR + цель R + опционально
  БУ/трейлинг + фильтры сессии/часа/волатильности + макс. сделок в сессии.

Цикл обучения без подглядывания:
- ``--train``: train-сессии (ранние окна) — базовые политики, анализ ошибок
  журнала сделок, заранее объявленная сетка гипотез ``HYPOTHESES``, до двух
  уточнений от лучшей train-гипотезы. Все испытанные конфигурации входят в
  N испытаний (BH-FDR и DSR на train, PBO CSCV по train-сессиям). Выбор
  кандидата фиксируется в ``state.json``;
- ``--validate``: ОДИН финальный прогон выбранного кандидата и баз на
  held-out OOS-сессиях (более поздние окна), метрики, CI, DSR с N испытаний,
  гейты и вердикт. Повторная валидация запрещена без ``--force`` (новая
  версия политики — новый id и новый OOS-период);
- ``--play SYMBOL TF``: одна показательная сессия с печатью решений.

Прод не трогает: пишет только в ``--out-dir`` (по умолчанию
``var/replay_agent``): ``state.json``, ``train_report.json``,
``validation.json``, ``report.json``, ``decisions*.jsonl``, ``diary.md``,
``run.log``, ``signal_cache.json``.

CLI:
    python -m liquidity_desk.research.replay_agent --train
    python -m liquidity_desk.research.replay_agent --validate
    python -m liquidity_desk.research.replay_agent --play EURUSD 15m
    python -m liquidity_desk.research.replay_agent run --quick
    python -m liquidity_desk.research.replay_agent show
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import os
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from liquidity_desk.desk import hypotheses as hyp
from liquidity_desk.desk import replay_engine as replay
from liquidity_desk.desk.models import iso_utc, parse_iso

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = ROOT / "var" / "replay_agent"
ENV_OUT_DIR = "LD_REPLAY_AGENT_DIR"
ENV_HYP_CACHE = "LD_HYP_CACHE_DIR"
SCHEMA_VERSION = "replay_agent_v2"
STATE_VERSION = "replay_agent_state_v1"

DEFAULT_SYMBOLS = ("EURUSD", "GBPUSD", "AUDUSD", "USDCHF", "USDJPY",
                   "EURJPY", "GBPJPY", "XAUUSD", "DAX", "BTCUSD")
DEFAULT_TFS = ("15m", "1h", "4h")
TF_HORIZON = {"15m": 64, "1h": 48, "4h": 36, "1d": 45}
TF_WARMUP = {"15m": 200, "1h": 200, "4h": 60, "1d": 200}
TF_HISTORY_TAIL = {"15m": None, "1h": None, "4h": None, "1d": 4200}
TF_HISTORY_DAYS = {"15m": 80, "1h": 80, "4h": 80, "1d": None}
DEFAULT_TRAIN_PER_TF = 24
DEFAULT_OOS_PER_TF = 30
DEFAULT_RESAMPLES = 2000
DEFAULT_SEED = 20270101
DEFAULT_COST_MAX_R = 0.5
DEFAULT_MIN_RISK_PCT = 0.05
DEFAULT_RANDOM_PROB = 0.04
FEATURE_TAIL = 250

GATES = {
    "min_train_n": 30,
    "min_oos_n": 20,
    "min_oos_sessions": 30,
    "fdr_q": 0.05,
    "dsr_min": 0.95,
    "pbo_max": 0.5,
    "min_symbols_positive": 5,
    "min_avg_r_net": 0.0,
    "must_beat_baselines": True,
    "oos_halves_positive": True,
}

# ── описания политик ─────────────────────────────────────────────────────────

def make_policy(pid: str, title: str, kind: str, tf: str = "any", **params: Any) -> dict:
    pol: dict[str, Any] = {
        "id": pid, "title": title, "kind": kind, "tf": tf, "rule_id": None,
        "entry_type": "breakout", "lookback": 20,
        "trend_filter": "none", "ema_fast": 20, "ema_slow": 50,
        "hour_start": 0, "hour_end": 24, "vol_filter": "any",
        "max_cost_r": DEFAULT_COST_MAX_R, "min_risk_pct": DEFAULT_MIN_RISK_PCT,
        "stop_atr": 1.5, "tp_r": 2.0, "stop_mult": 1.0,
        "window_bars": 32, "side_mode": "both",
        "max_trades_per_session": 0,
        "be_at": None, "trail_after": None, "trail_dist": 0.5,
        "entry_prob": DEFAULT_RANDOM_PROB, "rsi_low": 10.0, "rsi_high": 90.0,
        "size_r": 1.0, "expires_bars": 1,
    }
    pol.update(params)
    return pol


PASS_POLICY = make_policy("pass", "Пропуск всех сигналов", "pass")
RANDOM_POLICY = make_policy("random", "Случайный вход (стоп 1.5 ATR, цель 2R)",
                            "random", stop_atr=1.5, tp_r=2.0, window_bars=32,
                            entry_prob=DEFAULT_RANDOM_PROB)
ORB_POLICY = make_policy("orb_m15", "ORB M15 (правило бота)", "rule", "15m",
                         rule_id="orb_m15", window_bars=32)
D1_POLICY = make_policy("d1_breakout", "D1 Donchian-20 (правило бота)", "rule", "1d",
                        rule_id="d1_breakout", window_bars=20)
DEFAULT_BASELINES = (PASS_POLICY, RANDOM_POLICY, ORB_POLICY, D1_POLICY)

# Сетка гипотез зафиксирована до прогона; все испытанные конфиги входят в
# счёт испытаний (BH-FDR, DSR). Уточнения итерации 2 добавляются к счёту.
HYPOTHESES = (
    # 15m: правило orb_m15 + фильтры/структура
    make_policy("orb_m15_base", "ORB M15 без фильтров", "rule", "15m",
                rule_id="orb_m15", window_bars=32),
    make_policy("orb_m15_trend_with", "ORB M15 по тренду EMA20/50", "rule", "15m",
                rule_id="orb_m15", window_bars=32, trend_filter="with"),
    make_policy("orb_m15_london_ny", "ORB M15 07–17 UTC", "rule", "15m",
                rule_id="orb_m15", window_bars=32, hour_start=7, hour_end=17),
    make_policy("orb_m15_cost_030", "ORB M15 с cost_r ≤ 0.3", "rule", "15m",
                rule_id="orb_m15", window_bars=32, max_cost_r=0.3),
    make_policy("orb_m15_vol_high", "ORB M15 в высокой волатильности", "rule", "15m",
                rule_id="orb_m15", window_bars=32, vol_filter="high"),
    make_policy("orb_m15_stop_x2", "ORB M15 стоп ×2", "rule", "15m",
                rule_id="orb_m15", window_bars=32, stop_mult=2.0),
    make_policy("orb_m15_be", "ORB M15 безубыток после +1R", "rule", "15m",
                rule_id="orb_m15", window_bars=32, be_at=1.0),
    # 15m: параметризованное семейство
    make_policy("param_breakout_20_tp2", "Пробой 20 баров (стоп 1.5 ATR, цель 2R)",
                "breakout", "15m", entry_type="breakout", lookback=20,
                stop_atr=1.5, tp_r=2.0, window_bars=32),
    make_policy("param_breakout_20_trend", "Пробой 20 баров по тренду EMA20/50",
                "breakout", "15m", entry_type="breakout", lookback=20,
                stop_atr=1.5, tp_r=2.0, window_bars=32, trend_filter="with"),
    make_policy("param_pullback_trend", "Откат к EMA20 по тренду EMA20/50",
                "pullback", "15m", entry_type="pullback",
                stop_atr=1.5, tp_r=2.0, window_bars=32, trend_filter="with"),
    make_policy("param_meanrev_rsi2", "RSI2-возврат к EMA50 (стоп 1.5 ATR, цель 2R)",
                "meanrev", "15m", entry_type="meanrev",
                stop_atr=1.5, tp_r=2.0, window_bars=32),
    # 1h
    make_policy("h1_breakout_20_tp2", "H1 пробой 20 баров (стоп 1.5 ATR, цель 2R)",
                "breakout", "1h", entry_type="breakout", lookback=20,
                stop_atr=1.5, tp_r=2.0, window_bars=24),
    make_policy("h1_breakout_20_trend", "H1 пробой 20 баров по тренду EMA20/50",
                "breakout", "1h", entry_type="breakout", lookback=20,
                stop_atr=1.5, tp_r=2.0, window_bars=24, trend_filter="with"),
    make_policy("h1_pullback_trend", "H1 откат к EMA20 по тренду",
                "pullback", "1h", entry_type="pullback",
                stop_atr=1.5, tp_r=2.0, window_bars=24, trend_filter="with"),
    make_policy("h1_meanrev_rsi2", "H1 RSI2-возврат к EMA50",
                "meanrev", "1h", entry_type="meanrev",
                stop_atr=1.5, tp_r=2.0, window_bars=24),
    make_policy("h1_breakout_20_vol_high", "H1 пробой 20 в высокой волатильности",
                "breakout", "1h", entry_type="breakout", lookback=20,
                stop_atr=1.5, tp_r=2.0, window_bars=24, vol_filter="high"),
    # 4h
    make_policy("h4_breakout_20_tp2", "H4 пробой 20 баров (стоп 1.5 ATR, цель 2R)",
                "breakout", "4h", entry_type="breakout", lookback=20,
                stop_atr=1.5, tp_r=2.0, window_bars=18),
    make_policy("h4_breakout_20_trend", "H4 пробой 20 баров по тренду EMA20/50",
                "breakout", "4h", entry_type="breakout", lookback=20,
                stop_atr=1.5, tp_r=2.0, window_bars=18, trend_filter="with"),
    make_policy("h4_pullback_trend", "H4 откат к EMA20 по тренду",
                "pullback", "4h", entry_type="pullback",
                stop_atr=1.5, tp_r=2.0, window_bars=18, trend_filter="with"),
    make_policy("h4_breakout_20_be", "H4 пробой 20 + безубыток после +1R",
                "breakout", "4h", entry_type="breakout", lookback=20,
                stop_atr=1.5, tp_r=2.0, window_bars=18, be_at=1.0),
    make_policy("h4_breakout_20_trail", "H4 пробой 20 + трейлинг 0.5R после +1R",
                "breakout", "4h", entry_type="breakout", lookback=20,
                stop_atr=1.5, tp_r=2.0, window_bars=18, trail_after=1.0,
                trail_dist=0.5),
)


# ── утилиты ──────────────────────────────────────────────────────────────────

def _finite(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _round(v: Any, nd: int = 4) -> float | None:
    if not _finite(v):
        return None
    return round(float(v), nd)


def _mean(values: list[float]) -> float | None:
    vals = [float(v) for v in values if _finite(v)]
    return float(sum(vals) / len(vals)) if vals else None


def _ts_of(value: Any) -> int | None:
    if not value:
        return None
    if isinstance(value, (int, float)) and _finite(value):
        return int(value)
    dt = parse_iso(str(value))
    return int(dt.timestamp()) if dt is not None else None


def _ema_tail(values: np.ndarray, span: int) -> float:
    if len(values) == 0:
        return float("nan")
    return float(pd.Series(values, dtype=float).ewm(span=span, adjust=False).mean().iloc[-1])


def _cost_estimate(symbol: str, entry: float, stop: float, days: float = 0.0) -> tuple[float, bool]:
    try:
        from liquidity_desk.core.costs import cost_r as _core_cost_r
        res = _core_cost_r(symbol, float(entry), float(stop), days=max(0.0, float(days)))
        return float(res.get("cost_r") or 0.0), bool(res.get("measured"))
    except Exception:
        return float(replay.DEFAULT_COST_R), False


# ── причинные признаки (только видимые бары) ────────────────────────────────

def compute_features(visible: list[dict]) -> dict:
    """Признаки на закрытии последнего видимого бара; окно — хвост прошлого."""
    n = len(visible)
    if n < 20:
        return {}
    tail = visible[-FEATURE_TAIL:]
    closes = np.array([float(b["close"]) for b in tail], dtype=float)
    highs = np.array([float(b["high"]) for b in tail], dtype=float)
    lows = np.array([float(b["low"]) for b in tail], dtype=float)
    close = float(closes[-1])
    if not (math.isfinite(close) and close > 0):
        return {}
    prev = closes[:-1]
    tr = np.maximum(highs[1:] - lows[1:],
                    np.maximum(np.abs(highs[1:] - prev), np.abs(lows[1:] - prev)))
    if len(tr) < 14:
        return {}
    atr14 = float(np.mean(tr[-14:]))
    atr_pct = atr14 / close * 100.0
    cs = np.cumsum(np.insert(tr, 0, 0.0))
    atr_series = (cs[14:] - cs[:-14]) / 14.0
    atr_pct_series = atr_series / closes[14:] * 100.0
    window = atr_pct_series[-100:]
    vol_rank = float(np.mean(window <= atr_pct)) if len(window) else 0.5
    ema_fast = _ema_tail(closes[-150:], 20)
    ema_slow = _ema_tail(closes[-200:], 50)
    trend = 1 if ema_fast > ema_slow else (-1 if ema_fast < ema_slow else 0)
    last = visible[-1]
    out: dict[str, Any] = {
        "bar_time": int(last["time"]),
        "hour": datetime.fromtimestamp(int(last["time"]), timezone.utc).hour,
        "open": round(float(last["open"]), 8),
        "high": round(float(last["high"]), 8),
        "low": round(float(last["low"]), 8),
        "close": round(close, 8),
        "atr14": round(atr14, 8),
        "atr_pct": round(atr_pct, 4),
        "vol_rank": round(vol_rank, 4),
        "ema_fast": round(ema_fast, 8),
        "ema_slow": round(ema_slow, 8),
        "trend": trend,
    }
    for lb in (20, 50):
        if len(highs) > lb:
            out[f"prior_high_{lb}"] = round(float(np.max(highs[-lb - 1:-1])), 8)
            out[f"prior_low_{lb}"] = round(float(np.min(lows[-lb - 1:-1])), 8)
    if len(closes) >= 6:
        out["ret_5"] = round((close / float(closes[-6]) - 1.0) * 100.0, 4)
    if len(closes) >= 3:
        d = np.diff(closes[-3:])
        gains = float(np.mean(np.clip(d, 0.0, None)))
        losses = float(np.mean(np.clip(-d, 0.0, None)))
        if losses <= 0 and gains > 0:
            rsi2 = 100.0
        elif gains <= 0 and losses <= 0:
            rsi2 = 50.0
        else:
            rsi2 = 100.0 - 100.0 / (1.0 + gains / max(losses, 1e-12))
        out["rsi2"] = round(rsi2, 4)
    return out


def _feature_snapshot(feats: dict | None) -> dict:
    if not feats:
        return {}
    keys = ("hour", "trend", "vol_rank", "atr_pct", "rsi2", "ret_5",
            "ema_fast", "ema_slow", "close", "atr14")
    return {k: feats.get(k) for k in keys if k in feats}


# ── кэш сигналов правил бота (ключ включает отпечаток серии баров) ──────────

class SignalCache:
    """Кэш bot_signal по префиксу видимых баров: ключ (rule, symbol, tf, bar)."""

    def __init__(self, path: str | Path | None = None, *, persist: bool = True):
        self.path = Path(path) if path else None
        self.persist = bool(persist and self.path is not None)
        self.entries: dict[str, Any] = {}
        self.hits = 0
        self.misses = 0
        if self.path and self.path.is_file():
            try:
                blob = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(blob, dict) and isinstance(blob.get("entries"), dict):
                    self.entries = blob["entries"]
            except (OSError, ValueError):
                self.entries = {}

    def get(self, rule_id: str, symbol: str, tf: str, bar_ts: int,
            visible: list[dict], bars_sig: str = "") -> dict | None:
        key = f"{rule_id}|{symbol}|{tf}|{bars_sig}|{int(bar_ts)}"
        if key in self.entries:
            self.hits += 1
            return self.entries[key]
        self.misses += 1
        sig = replay.bot_signal(rule_id, visible, symbol, tf)
        self.entries[key] = sig
        return sig

    def save(self) -> None:
        if not self.persist or self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "entries": self.entries},
                                  ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)


# ── политики: obs -> action ──────────────────────────────────────────────────

class BasePolicy:
    def __init__(self, spec: dict):
        self.spec = dict(spec)
        self.id = str(spec["id"])
        self.title = str(spec.get("title") or spec["id"])
        self.seed = 0

    def reset(self, seed: int) -> None:
        self.seed = int(seed)

    def act(self, obs: dict) -> dict:
        raise NotImplementedError


class PassPolicy(BasePolicy):
    def act(self, obs: dict) -> dict:
        return {"action": "pass", "reason": "policy_pass"}


class RandomPolicy(BasePolicy):
    def reset(self, seed: int) -> None:
        super().reset(seed)
        self.rng = random.Random(int(seed))

    def act(self, obs: dict) -> dict:
        if obs.get("positions"):
            return {"action": "pass", "reason": "position_open"}
        feats = obs.get("features") or {}
        close = feats.get("close")
        atr = feats.get("atr14")
        if not close or not atr:
            return {"action": "pass", "reason": "no_features"}
        prob = float(self.spec.get("entry_prob") or DEFAULT_RANDOM_PROB)
        if self.rng.random() >= prob:
            return {"action": "pass", "reason": "random_no_entry"}
        side = 1 if self.rng.random() < 0.5 else -1
        risk = float(self.spec.get("stop_atr") or 1.5) * float(atr)
        tp_r = float(self.spec.get("tp_r") or 2.0)
        stop = close - side * risk
        target = close + side * tp_r * risk
        return {
            "action": "enter", "side": "long" if side == 1 else "short",
            "type": "market", "stop": round(stop, 8), "target": round(target, 8),
            "size_r": 1.0, "expires_bars": 1,
            "reason": "random_entry",
            "rationale": (f"random: {'лонг' if side == 1 else 'шорт'} от {close:.5f}; "
                          f"стоп {stop:.5f} (1.5 ATR), цель {target:.5f} ({tp_r:g}R)"),
            "features": feats,
        }


def _filter_reason(spec: dict, side: int, feats: dict, close: float, stop: float,
                   symbol: str) -> tuple[str | None, dict]:
    """Проверить фильтры входа; вернуть (причина_скипа|None, метаданные)."""
    side_mode = str(spec.get("side_mode") or "both")
    if side_mode == "long" and side != 1:
        return "side_mode", {}
    if side_mode == "short" and side != -1:
        return "side_mode", {}
    hour = int(feats.get("hour") or 0)
    hs, he = int(spec.get("hour_start", 0)), int(spec.get("hour_end", 24))
    if not (hs <= hour < he):
        return "hour", {}
    tfilt = str(spec.get("trend_filter") or "none")
    trend = int(feats.get("trend") or 0)
    if tfilt == "with" and trend * side <= 0:
        return "trend", {}
    if tfilt == "against" and trend * side >= 0:
        return "trend", {}
    vf = str(spec.get("vol_filter") or "any")
    vr = float(feats.get("vol_rank") if feats.get("vol_rank") is not None else 0.5)
    if vf == "high" and vr < 0.5:
        return "vol", {}
    if vf == "low" and vr >= 0.5:
        return "vol", {}
    risk_pct = abs(close - stop) / close * 100.0 if close > 0 else 0.0
    if risk_pct < float(spec.get("min_risk_pct") or DEFAULT_MIN_RISK_PCT):
        return "risk_too_small", {"risk_pct": round(risk_pct, 4)}
    cost_r, measured = _cost_estimate(symbol, close, stop, days=0.0)
    if cost_r > float(spec.get("max_cost_r") or DEFAULT_COST_MAX_R):
        return "cost", {"cost_est_r": round(cost_r, 4), "risk_pct": round(risk_pct, 4)}
    if side == 1 and not (stop < close):
        return "bad_geometry", {}
    if side == -1 and not (stop > close):
        return "bad_geometry", {}
    return None, {"risk_pct": round(risk_pct, 4), "cost_est_r": round(cost_r, 4),
                  "cost_measured": measured}


def _entry_action(spec: dict, side: int, feats: dict, stop: float, tp_r: float,
                  window_bars: int, symbol: str, close: float,
                  rule_id: str | None = None, signal_level: Any = None) -> dict:
    risk = abs(close - stop)
    target = close + side * tp_r * risk
    base = {
        "side": "long" if side == 1 else "short", "type": "market",
        "stop": round(stop, 8), "target": round(target, 8),
        "size_r": float(spec.get("size_r") or 1.0),
        "expires_bars": int(spec.get("expires_bars") or 1),
        "window_bars": window_bars, "rule_id": rule_id,
        "signal_level": signal_level,
    }
    if side == 1 and not (stop < close < target):
        return {"action": "skip", "reason": "bad_geometry", **base}
    if side == -1 and not (target < close < stop):
        return {"action": "skip", "reason": "bad_geometry", **base}
    reason, extra = _filter_reason(spec, side, feats, close, stop, symbol)
    if reason:
        return {"action": "skip", "reason": reason, **base, **extra}
    dir_txt = "лонг" if side == 1 else "шорт"
    parts = [f"{spec.get('title') or spec['id']}: {dir_txt} от {close:.5f}"]
    if rule_id:
        parts.append(f"правило {rule_id}")
    if spec.get("kind") == "breakout":
        parts.append(f"пробой {spec.get('lookback')} баров")
    elif spec.get("kind") == "pullback":
        parts.append("откат к EMA20 в тренде")
    elif spec.get("kind") == "meanrev":
        parts.append(f"RSI2={feats.get('rsi2')}")
    if spec.get("trend_filter") == "with":
        parts.append(f"тренд EMA20/50={'вверх' if feats.get('trend', 0) > 0 else 'вниз'}")
    if spec.get("vol_filter") != "any":
        parts.append(f"волатильность {spec.get('vol_filter')} (rank {feats.get('vol_rank')})")
    parts.append(f"стоп {stop:.5f} (риск {extra.get('risk_pct')}%), цель {target:.5f} "
                 f"({tp_r:g}R)")
    parts.append(f"издержки ~{extra.get('cost_est_r')}R")
    return {
        "action": "enter", **base, "reason": "signal",
        "rationale": "; ".join(parts), "features": feats, **extra,
    }


def _manage_position(spec: dict, obs: dict) -> dict:
    """БУ/трейлинг для открытой позиции (или pass, если нечего делать)."""
    positions = obs.get("positions") or []
    if not positions:
        return {"action": "pass", "reason": "flat"}
    pos = positions[0]
    tid = pos.get("id")
    side = 1 if pos.get("side") == "long" else -1
    entry = float(pos.get("entry_fill") or pos.get("entry") or 0.0)
    init_stop = float(pos.get("initial_stop") or pos.get("stop") or entry)
    risk_unit = abs(entry - init_stop)
    mfe = float(pos.get("mfe_r") or 0.0)
    feats = obs.get("features") or {}
    close = float(feats.get("close") or 0.0)
    be_at = spec.get("be_at")
    if be_at is not None and not pos.get("be_moved") and mfe >= float(be_at) and risk_unit > 0:
        return {
            "action": "modify", "trade_id": tid, "modify": "be",
            "reason": f"be_after_{float(be_at):g}R",
            "rationale": (f"перенос стопа в безубыток: MFE {mfe:.2f}R ≥ {float(be_at):g}R, "
                          f"стоп {pos.get('stop')} → {entry:.5f}"),
            "features": feats,
        }
    trail_after = spec.get("trail_after")
    trail_dist = float(spec.get("trail_dist") or 0.5)
    if trail_after is not None and mfe >= float(trail_after) and risk_unit > 0 and close > 0:
        want = entry + side * max(0.0, (mfe - trail_dist)) * risk_unit
        old_stop = float(pos.get("stop") or init_stop)
        if side == 1:
            valid = old_stop + 1e-9 < want < close and want >= entry
        else:
            valid = close < want < old_stop - 1e-9 and want <= entry
        if valid:
            return {
                "action": "modify", "trade_id": tid, "modify": "move_stop",
                "stop": round(want, 8),
                "reason": f"trail_{trail_dist:g}R_after_{float(trail_after):g}R",
                "rationale": (f"трейлинг-стоп: MFE {mfe:.2f}R, стоп {old_stop:.5f} → "
                              f"{want:.5f} (дистанция {trail_dist:g}R)"),
                "features": feats,
            }
    return {"action": "pass", "reason": "position_open"}


class RuleBotPolicy(BasePolicy):
    def __init__(self, spec: dict, *, signal_cache: SignalCache | None = None,
                 bars_sig: str = ""):
        super().__init__(spec)
        self.signal_cache = signal_cache
        self.bars_sig = bars_sig
        self.trades_taken = 0

    def reset(self, seed: int) -> None:
        super().reset(seed)
        self.trades_taken = 0

    def _signal(self, obs: dict) -> dict | None:
        visible = obs["visible"]
        symbol, tf = obs["symbol"], obs["tf"]
        rule_id = str(self.spec.get("rule_id") or "")
        bar_ts = int(visible[-1]["time"])
        if self.signal_cache is not None:
            return self.signal_cache.get(rule_id, symbol, tf, bar_ts, visible,
                                         self.bars_sig)
        return replay.bot_signal(rule_id, visible, symbol, tf)

    def act(self, obs: dict) -> dict:
        if obs.get("positions"):
            return _manage_position(self.spec, obs)
        limit = int(self.spec.get("max_trades_per_session") or 0)
        if limit and self.trades_taken >= limit:
            return {"action": "pass", "reason": "max_trades"}
        sig = self._signal(obs)
        if not sig:
            return {"action": "pass", "reason": "no_signal"}
        feats = obs.get("features") or {}
        close = feats.get("close")
        if not close:
            return {"action": "pass", "reason": "no_features"}
        side = 1 if sig.get("side") == "long" else -1
        risk0 = (close - float(sig["stop"])) * side
        if risk0 <= 0:
            return {"action": "pass", "reason": "bad_stop"}
        risk = risk0 * float(self.spec.get("stop_mult") or 1.0)
        stop = close - side * risk
        tp_r = float(self.spec.get("tp_r") or sig.get("tp_r") or 2.0)
        window_bars = int(sig.get("window_bars") or self.spec.get("window_bars") or 32)
        act = _entry_action(self.spec, side, feats, stop, tp_r, window_bars,
                            obs["symbol"], close, rule_id=str(sig.get("rule_id")),
                            signal_level=sig.get("level"))
        if act.get("action") == "enter":
            self.trades_taken += 1
        return act


class ParamPolicy(BasePolicy):
    """Параметризованная политика: тренд EMA + вход + ATR-стоп + цель R."""

    def __init__(self, spec: dict):
        super().__init__(spec)
        self.trades_taken = 0

    def reset(self, seed: int) -> None:
        super().reset(seed)
        self.trades_taken = 0

    def _raw_side(self, obs: dict) -> tuple[int, str | None]:
        feats = obs.get("features") or {}
        kind = str(self.spec.get("kind") or "breakout")
        close = float(feats.get("close") or 0.0)
        trend = int(feats.get("trend") or 0)
        if kind == "breakout":
            lb = int(self.spec.get("lookback") or 20)
            hi = feats.get(f"prior_high_{lb}")
            lo = feats.get(f"prior_low_{lb}")
            if hi is None or lo is None:
                return 0, "no_range"
            if close > float(hi):
                return 1, None
            if close < float(lo):
                return -1, None
            return 0, "no_signal"
        if kind == "pullback":
            ema = float(feats.get("ema_fast") or 0.0)
            op = float(feats.get("open") or 0.0)
            low = float(feats.get("low") or 0.0)
            high = float(feats.get("high") or 0.0)
            if ema <= 0:
                return 0, "no_ema"
            if trend > 0 and low <= ema and close > ema and close > op:
                return 1, None
            if trend < 0 and high >= ema and close < ema and close < op:
                return -1, None
            return 0, "no_signal"
        if kind == "meanrev":
            ema = float(feats.get("ema_slow") or close)
            rsi = float(feats.get("rsi2") if feats.get("rsi2") is not None else 50.0)
            if rsi <= float(self.spec.get("rsi_low") or 10.0) and close > ema:
                return 1, None
            if rsi >= float(self.spec.get("rsi_high") or 90.0) and close < ema:
                return -1, None
            return 0, "no_signal"
        return 0, "unknown_kind"

    def act(self, obs: dict) -> dict:
        if obs.get("positions"):
            return _manage_position(self.spec, obs)
        limit = int(self.spec.get("max_trades_per_session") or 0)
        if limit and self.trades_taken >= limit:
            return {"action": "pass", "reason": "max_trades"}
        feats = obs.get("features") or {}
        close = feats.get("close")
        atr = feats.get("atr14")
        if not close or not atr:
            return {"action": "pass", "reason": "no_features"}
        side, why = self._raw_side(obs)
        if side == 0:
            return {"action": "pass", "reason": why or "no_signal"}
        risk = float(self.spec.get("stop_atr") or 1.5) * float(atr)
        if risk <= 0:
            return {"action": "pass", "reason": "no_atr"}
        stop = close - side * risk
        tp_r = float(self.spec.get("tp_r") or 2.0)
        window_bars = int(self.spec.get("window_bars") or 32)
        act = _entry_action(self.spec, side, feats, stop, tp_r, window_bars,
                            obs["symbol"], close)
        if act.get("action") == "enter":
            self.trades_taken += 1
        return act


def build_policy(spec: dict, *, signal_cache: SignalCache | None = None,
                 bars_sig: str = "") -> BasePolicy:
    kind = str(spec.get("kind") or "pass")
    if kind == "pass":
        return PassPolicy(spec)
    if kind == "random":
        return RandomPolicy(spec)
    if kind == "rule":
        return RuleBotPolicy(spec, signal_cache=signal_cache, bars_sig=bars_sig)
    if kind in ("breakout", "pullback", "meanrev"):
        return ParamPolicy(spec)
    raise ValueError(f"неизвестный тип политики: {kind!r}")


# ── тренажёрный зал ──────────────────────────────────────────────────────────

def build_observation(session: dict, bars: list[dict], cursor: int) -> dict:
    """Видимое состояние для политики: только bars[:cursor+1] и позиции."""
    visible = bars[:cursor + 1]
    last = visible[-1]
    positions = [dict(t) for t in replay.positions(session)]
    closed = [t for t in session.get("trades", [])
              if t.get("status") == "closed" and _finite(t.get("r"))]
    realized_r = sum(float(t["r"]) for t in closed)
    settings = session.get("settings") or {}
    start_equity = float(settings.get("start_equity") or 1000.0)
    risk_pct = float(settings.get("risk_pct") or 0.5)
    equity = start_equity + sum(float(t["r"]) * start_equity * risk_pct / 100.0
                                for t in closed)
    return {
        "symbol": session.get("symbol"),
        "tf": session.get("tf"),
        "cursor": int(cursor),
        "bar": replay.fmt_bar(last),
        "bar_time": int(last["time"]),
        "visible": visible,
        "visible_len": len(visible),
        "features": compute_features(visible),
        "positions": positions,
        "open_positions": len(positions),
        "realized_r": round(realized_r, 4),
        "equity": round(equity, 4),
        "start_equity": start_equity,
        "settings": dict(settings),
        "closed_trades": len(closed),
    }


def _journal_record(session_key: str, split: str, policy: BasePolicy, cursor: int,
                    bar_ts: int, action: dict, obs: dict) -> dict:
    return {
        "ts_utc": iso_utc(int(bar_ts)),
        "cursor": int(cursor),
        "session_id": session_key,
        "split": split,
        "policy_id": policy.id,
        "symbol": obs.get("symbol"),
        "tf": obs.get("tf"),
        "action": action.get("action"),
        "reason": action.get("reason"),
        "rationale": action.get("rationale") or action.get("reason"),
        "side": action.get("side"),
        "order_type": action.get("type"),
        "stop": action.get("stop"),
        "target": action.get("target"),
        "window_bars": action.get("window_bars"),
        "rule_id": action.get("rule_id"),
        "risk_pct": action.get("risk_pct"),
        "cost_est_r": action.get("cost_est_r"),
        "trade_id": action.get("trade_id"),
        "modify": action.get("modify"),
        "features": _feature_snapshot(obs.get("features")),
    }


def _apply_action(session: dict, policy: BasePolicy, action: dict, obs: dict,
                  session_key: str, split: str, bar_now: datetime,
                  journal: list[dict], meta_by_trade: dict, state: dict) -> dict:
    kind = str(action.get("action") or "pass")
    visible = obs["visible"]
    cursor = int(obs["cursor"])
    bar_ts = int(obs["bar_time"])
    if kind == "pass":
        reason = str(action.get("reason") or "pass")
        state["pass_reasons"][reason] = state["pass_reasons"].get(reason, 0) + 1
        return {"applied": False}
    if kind == "skip":
        state["skips"] += 1
        journal.append(_journal_record(session_key, split, policy, cursor, bar_ts,
                                       action, obs))
        return {"applied": False}
    if kind == "enter":
        side = str(action.get("side") or "").lower()
        order_type = str(action.get("type") or "market").lower()
        close = float(obs["features"].get("close") or 0.0)
        entry = close if order_type == "market" else action.get("entry")
        stop = action.get("stop")
        target = action.get("target")
        if (target is None or not _finite(target)) and action.get("rr") is not None:
            if _finite(entry) and _finite(stop) and float(stop) > 0:
                risk = abs(float(entry) - float(stop))
                sign = 1 if side == "long" else -1
                target = float(entry) + sign * float(action["rr"]) * risk
        if not _finite(stop) or not _finite(target) or not _finite(entry):
            state["skips"] += 1
            rej = {**action, "action": "skip", "reason": "bad_entry_fields"}
            journal.append(_journal_record(session_key, split, policy, cursor, bar_ts,
                                           rej, obs))
            return {"applied": False}
        size_r = action.get("size_r")
        if size_r is None and _finite(action.get("risk_pct")):
            base_risk = float(obs["settings"].get("risk_pct") or 0.5)
            size_r = float(action["risk_pct"]) / base_risk if base_risk > 0 else 1.0
        size_r = float(size_r if size_r is not None else 1.0)
        size_r = max(0.25, min(10.0, size_r))
        req = {
            "side": side, "type": order_type,
            "stop": round(float(stop), 8), "target": round(float(target), 8),
            "size_r": size_r,
            "expires_bars": int(action.get("expires_bars") or 1),
            "note": f"agent:{policy.id}",
        }
        if order_type != "market":
            req["entry"] = round(float(entry), 8)
        try:
            res = replay.place_order(session, req, visible, now=bar_now)
        except replay.ReplayError as exc:
            state["skips"] += 1
            rej = {**action, "action": "skip", "reason": f"engine_reject:{exc.code}"}
            journal.append(_journal_record(session_key, split, policy, cursor, bar_ts,
                                           rej, obs))
            return {"applied": False}
        trade = res.get("trade") or {}
        tid = trade.get("id")
        if tid:
            meta_by_trade[str(tid)] = {
                "features": obs.get("features"),
                "cost_est_r": action.get("cost_est_r"),
                "rationale": action.get("rationale"),
                "rule_id": action.get("rule_id"),
            }
        state["orders"] += 1
        rec = {**action, "trade_id": tid}
        journal.append(_journal_record(session_key, split, policy, cursor, bar_ts,
                                       rec, obs))
        return {"applied": True, "trade_id": tid}
    if kind == "modify":
        positions = obs.get("positions") or []
        tid = action.get("trade_id") or (positions[0].get("id") if positions else None)
        if not tid:
            state["skips"] += 1
            rej = {**action, "action": "skip", "reason": "no_position"}
            journal.append(_journal_record(session_key, split, policy, cursor, bar_ts,
                                           rej, obs))
            return {"applied": False}
        try:
            replay.modify_trade(session, str(tid), str(action.get("modify") or ""),
                                visible, stop=action.get("stop"),
                                target=action.get("target"), now=bar_now)
        except replay.ReplayError as exc:
            state["skips"] += 1
            rej = {**action, "action": "skip", "reason": f"engine_reject:{exc.code}"}
            journal.append(_journal_record(session_key, split, policy, cursor, bar_ts,
                                           rej, obs))
            return {"applied": False}
        state["modifies"] += 1
        journal.append(_journal_record(session_key, split, policy, cursor, bar_ts,
                                       action, obs))
        return {"applied": True}
    return {"applied": False}


def _trade_record(session_key: str, split: str, policy_id: str, desc_symbol: str,
                  desc_tf: str, trade: dict, meta: dict | None, start_ts: int) -> dict:
    exit_info = trade.get("exit") or {}
    created_ts = _ts_of(trade.get("created_bar_utc")) or int(start_ts)
    fill_ts = _ts_of(trade.get("fill_bar_utc")) or created_ts
    exit_ts = _ts_of(exit_info.get("bar_utc")) or _ts_of(trade.get("closed_at_utc")) or fill_ts
    reason = str(trade.get("close_reason") or "unknown")
    if reason == "manual":
        reason = "session_end"
    meta = meta or {}
    return {
        "policy_id": policy_id,
        "session_id": session_key,
        "symbol": desc_symbol,
        "tf": desc_tf,
        "split": split,
        "side": trade.get("side"),
        "rule_id": (meta.get("rule_id") or trade.get("rule_id")),
        "entry": _round(trade.get("entry_fill"), 8),
        "initial_stop": _round(trade.get("initial_stop"), 8),
        "r_net": _round(trade.get("r")),
        "r_gross": _round(trade.get("r_gross")),
        "cost_r": _round(trade.get("cost_r")),
        "exit_reason": reason,
        "mfe_r": _round(trade.get("mfe_r")),
        "mae_r": _round(trade.get("mae_r")),
        "bars_held": int(trade.get("bars_held") or 0),
        "window_bars": trade.get("window_bars"),
        "created_ts": int(created_ts),
        "fill_ts": int(fill_ts),
        "exit_ts": int(exit_ts),
        "signal_bar_utc": trade.get("created_bar_utc"),
        "fill_utc": iso_utc(int(fill_ts)),
        "exit_utc": iso_utc(int(exit_ts)),
        "cost_est_r": meta.get("cost_est_r"),
        "rationale": meta.get("rationale"),
        "features": _feature_snapshot(meta.get("features")),
    }


def _session_stats(trades: list[dict]) -> dict:
    closed = [t for t in trades if _finite(t.get("r_net"))]
    nets = [float(t["r_net"]) for t in closed]
    gross = [float(t["r_gross"]) for t in closed if _finite(t.get("r_gross"))]
    wins = sum(1 for r in nets if r > 0)
    equity = peak = dd = 0.0
    for r in nets:
        equity += r
        peak = max(peak, equity)
        dd = min(dd, equity - peak)
    exits: dict[str, int] = {}
    for t in closed:
        key = str(t.get("exit_reason") or "unknown")
        exits[key] = exits.get(key, 0) + 1
    return {
        "n": len(closed),
        "hit_rate": round(wins / len(closed), 4) if closed else None,
        "avg_r_net": round(sum(nets) / len(nets), 4) if nets else None,
        "avg_r_gross": round(sum(gross) / len(gross), 4) if gross else None,
        "sum_r_net": round(sum(nets), 4) if nets else 0.0,
        "max_dd_r": round(dd, 4),
        "exit_reasons": exits,
    }


def run_session(policy: BasePolicy | dict, symbol: str, tf: str, *,
                start_at_utc: str | None = None, random_start: bool = False,
                warmup_bars: int = replay.DEFAULT_WARMUP, max_bars: int = 64,
                seed: int | None = None, bars: list[dict] | None = None,
                bars_loader: Callable[[str, str], list[dict]] | None = None,
                signal_cache: SignalCache | None = None, journal: list[dict] | None = None,
                split: str = "play", session_id: str | None = None) -> dict:
    """Gym: пройти сессию тренажёра по барам, политика видит только прошлое."""
    sym, tf_norm = str(symbol).upper(), str(tf).lower()
    if bars is None:
        loader = bars_loader or _default_bars_loader
        bars = loader(sym, tf_norm)
    if not bars:
        raise ValueError(f"нет баров для {sym} {tf_norm}")
    bars_sig = f"{len(bars)}:{int(bars[0]['time'])}:{int(bars[-1]['time'])}"
    if not isinstance(policy, BasePolicy):
        policy = build_policy(policy, signal_cache=signal_cache, bars_sig=bars_sig)
    if seed is None:
        seed = DEFAULT_SEED if not random_start else random.randint(0, 2 ** 31 - 1)
    seed = int(seed)
    policy.reset(seed)
    fixed_now = datetime(2027, 1, 1, tzinfo=timezone.utc)
    session = replay.create_session(
        sym, tf_norm, bars, start_at_utc=start_at_utc, random_start=random_start,
        warmup_bars=int(warmup_bars), seed=seed, source="cache", now=fixed_now)
    start_cursor = int(session["data"]["cursor"])
    start_ts = int(bars[start_cursor]["time"])
    key = session_id or f"{tf_norm}_{sym}_{start_cursor}"
    state: dict[str, Any] = {"pass_reasons": {}, "orders": 0, "skips": 0,
                             "modifies": 0, "bars_evaluated": 0}
    decisions: list[dict] = []
    meta_by_trade: dict[str, dict] = {}
    bars_stepped = 0
    skip_loop = isinstance(policy, PassPolicy)
    for _ in range(0 if skip_loop else max(0, int(max_bars))):
        cursor = int(session["data"]["cursor"])
        if cursor >= len(bars) - 1:
            break
        obs = build_observation(session, bars, cursor)
        bar_now = datetime.fromtimestamp(int(bars[cursor]["time"]), timezone.utc)
        state["bars_evaluated"] += 1
        action = policy.act(obs)
        if not isinstance(action, dict):
            action = {"action": "pass", "reason": "invalid_action"}
        applied = _apply_action(session, policy, action, obs, key, split, bar_now,
                                decisions, meta_by_trade, state)
        if applied.get("applied") and action.get("action") == "enter":
            # вход поставлен на close курсора; исполнение — на следующем баре
            pass
        next_ts = int(bars[cursor + 1]["time"])
        replay.step_session(session, bars, 1,
                            now=datetime.fromtimestamp(next_ts, timezone.utc))
        bars_stepped += 1
    end_cursor = int(session["data"]["cursor"])
    end_ts = int(bars[end_cursor]["time"])
    replay.finish_session(session, bars,
                          now=datetime.fromtimestamp(end_ts, timezone.utc))
    trades: list[dict] = []
    for trade in session.get("trades", []):
        if trade.get("status") != "closed":
            continue
        meta = meta_by_trade.get(str(trade.get("id")))
        trades.append(_trade_record(key, split, policy.id, sym, tf_norm, trade,
                                    meta, start_ts))
    stats = _session_stats(trades)
    summary = {
        "action": "session_end", "policy_id": policy.id, "session_id": key,
        "symbol": sym, "tf": tf_norm, "split": split, "skipped_engine": skip_loop,
        "start_bar_utc": iso_utc(start_ts), "end_bar_utc": iso_utc(end_ts),
        "start_index": start_cursor, "bars_stepped": bars_stepped,
        "bars_evaluated": state["bars_evaluated"], "orders": state["orders"],
        "modifies": state["modifies"], "skips": state["skips"],
        "pass_reasons": state["pass_reasons"], "closed_trades": len(trades),
        "stats": stats,
    }
    if journal is not None:
        journal.extend(decisions)
        journal.append(summary)
    return {
        "session_id": key, "symbol": sym, "tf": tf_norm, "policy_id": policy.id,
        "start_bar_utc": iso_utc(start_ts), "end_bar_utc": iso_utc(end_ts),
        "bars_stepped": bars_stepped, "trades": trades, "decisions": decisions,
        "summary": summary, "stats": stats,
    }


# ── планирование сессий ──────────────────────────────────────────────────────

def _session_starts(total_bars: int, horizon: int, warmup: int, count: int) -> list[int]:
    if count <= 0:
        return []
    lo = int(warmup)
    hi = int(total_bars) - int(horizon) - 1
    if hi <= lo:
        return []
    if count == 1:
        return [(lo + hi) // 2]
    step = (hi - lo) / float(count - 1)
    starts = sorted(set(int(round(lo + step * i)) for i in range(count)))
    return [s for s in starts if lo <= s <= hi]


def _history_offset(bars: list[dict], tf: str) -> int:
    days = TF_HISTORY_DAYS.get(tf)
    if days:
        cutoff = int(bars[-1]["time"]) - int(float(days) * 86400)
        times = [int(b["time"]) for b in bars]
        return bisect.bisect_left(times, cutoff)
    tail = TF_HISTORY_TAIL.get(tf)
    return max(0, len(bars) - int(tail)) if tail else 0


def build_sessions(bars_by_key: dict[tuple[str, str], list[dict]], symbols: list[str],
                   tfs: list[str], *, train_per_tf: int = DEFAULT_TRAIN_PER_TF,
                   oos_per_tf: int = DEFAULT_OOS_PER_TF,
                   horizon_by_tf: dict[str, int] | None = None,
                   warmup_by_tf: dict[str, int] | None = None,
                   seed: int = DEFAULT_SEED) -> dict:
    """Хронологическое расписание: ранние даты — train, поздние — held-out OOS.

    Все ТФ ограничиваются общим окном последних TF_HISTORY_DAYS дней, затем
    выбирается единая дата-граница: max(start train) <= cutoff < min(start OOS)
    по всем ТФ сразу (если данных не хватает — split по каждому ТФ отдельно).
    """
    horizon_by_tf = {**TF_HORIZON, **(horizon_by_tf or {})}
    warmup_by_tf = {**TF_WARMUP, **(warmup_by_tf or {})}
    train: list[dict] = []
    oos: list[dict] = []
    warnings: list[str] = []
    per_tf: dict[str, list[dict]] = {}
    for tf in tfs:
        horizon = int(horizon_by_tf.get(tf, 64))
        warmup = int(warmup_by_tf.get(tf, 200))
        total_needed = int(train_per_tf) + int(oos_per_tf)
        if total_needed <= 0:
            per_tf[tf] = []
            continue
        per_symbol = max(1, int(math.ceil(total_needed / max(1, len(symbols)))))
        candidates: list[dict] = []
        for sym in symbols:
            bars = bars_by_key.get((sym, tf)) or []
            if len(bars) < warmup + horizon + 2:
                continue
            offset = _history_offset(bars, tf)
            sub = bars[offset:]
            starts = _session_starts(len(sub), horizon, warmup, per_symbol)
            for idx in starts:
                real_idx = idx + offset
                if real_idx < warmup or real_idx + horizon >= len(bars):
                    continue
                ts = int(bars[real_idx]["time"])
                candidates.append({
                    "id": f"{tf}_{sym}_{real_idx}",
                    "symbol": sym, "tf": tf, "start_idx": real_idx,
                    "start_ts": ts, "start_utc": iso_utc(ts),
                    "horizon": horizon, "warmup": warmup,
                })
        candidates.sort(key=lambda d: (d["start_ts"], d["symbol"], d["start_idx"]))
        per_tf[tf] = candidates

    boundary_ts: int | None = None
    active_tfs = [tf for tf in tfs if per_tf.get(tf)]
    if len(active_tfs) > 1:
        all_ts = sorted({c["start_ts"] for tf in active_tfs for c in per_tf[tf]})
        total_candidates = sum(len(per_tf[tf]) for tf in active_tfs)
        slack = total_candidates - (int(train_per_tf) + int(oos_per_tf)) * len(active_tfs)
        target_before = int(train_per_tf) * len(active_tfs) + max(0, slack) / 2.0
        feasible: list[tuple[float, int]] = []
        for ts in all_ts:
            ok = True
            before_total = 0
            for tf in active_tfs:
                cands = per_tf[tf]
                nb = sum(1 for c in cands if c["start_ts"] <= ts)
                if nb < int(train_per_tf) or len(cands) - nb < int(oos_per_tf):
                    ok = False
                    break
                before_total += nb
            if ok:
                feasible.append((abs(before_total - target_before), ts))
        if feasible:
            feasible.sort()
            boundary_ts = feasible[0][1]
        else:
            warnings.append(
                "не удалось выбрать общую дату-границу train/OOS по всем ТФ — "
                "split выполнен по каждому ТФ отдельно")

    counter = 0
    for tf in tfs:
        cands = per_tf.get(tf) or []
        if boundary_ts is not None:
            tr_sel = [c for c in cands if c["start_ts"] <= boundary_ts][:int(train_per_tf)]
            oo_sel = [c for c in cands if c["start_ts"] > boundary_ts][-int(oos_per_tf):] \
                if oos_per_tf else []
        else:
            total_needed = int(train_per_tf) + int(oos_per_tf)
            if len(cands) < total_needed:
                n_train = max(1, int(round(len(cands) * train_per_tf /
                                           max(1, total_needed)))) if cands else 0
            else:
                n_train = int(train_per_tf)
            split_at = max(0, min(len(cands), n_train))
            while 0 < split_at < len(cands) and \
                    cands[split_at - 1]["start_ts"] >= cands[split_at]["start_ts"]:
                split_at += 1
            tr_sel = cands[:split_at][:int(train_per_tf)] if train_per_tf else []
            oo_sel = [c for c in cands[split_at:] if c not in tr_sel][:int(oos_per_tf)]
        for desc in tr_sel:
            desc["split"] = "train"
            desc["seed"] = int(seed) + counter
            counter += 1
            train.append(desc)
        for desc in oo_sel:
            desc["split"] = "oos"
            desc["seed"] = int(seed) + 1_000_003 + counter
            counter += 1
            oos.append(desc)
    train.sort(key=lambda d: (d["start_ts"], d["symbol"]))
    oos.sort(key=lambda d: (d["start_ts"], d["symbol"]))
    return {"train": train, "oos": oos, "cutoff_ts": boundary_ts,
            "warnings": warnings}


def _bars_sig(bars: list[dict]) -> str:
    return f"{len(bars)}:{int(bars[0]['time'])}:{int(bars[-1]['time'])}"


def _result_key(policy: dict, sessions: list[dict], bars_sigs: dict[str, str],
                seed: int, resamples: int) -> str:
    tf_needed = policy.get("tf") or "any"
    payload = {
        "policy": policy,
        "sessions": [[d["id"], int(d["start_ts"]), int(d["horizon"]),
                      int(d["seed"])] for d in sessions
                     if tf_needed in ("any", d["tf"])],
        "bars_sigs": {f"{d['symbol']}|{d['tf']}": bars_sigs.get(f"{d['symbol']}|{d['tf']}")
                      for d in sessions if tf_needed in ("any", d["tf"])},
        "seed": int(seed), "resamples": int(resamples),
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _cache_file(out: Path, split: str, pid: str) -> Path:
    return out / "results_cache" / f"{split}_{pid}.json"


def _load_result_cache(out: Path, split: str, pid: str, key: str) -> dict | None:
    path = _cache_file(out, split, pid)
    if not path.is_file():
        return None
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(blob, dict) or blob.get("key") != key:
        return None
    return blob


def _save_result_cache(out: Path, split: str, pid: str, key: str,
                       payload: dict) -> None:
    path = _cache_file(out, split, pid)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"key": key, **payload}, ensure_ascii=False),
                   encoding="utf-8")
    os.replace(tmp, path)


def _run_policy_on_sessions(policy_spec: dict, sessions: list[dict],
                            bars_by_key: dict[tuple[str, str], list[dict]],
                            *, signal_cache: SignalCache | None = None,
                            journal: list[dict] | None = None) -> dict:
    tf_needed = policy_spec.get("tf") or "any"
    trades: list[dict] = []
    run_sessions = 0
    for desc in sessions:
        if tf_needed != "any" and desc["tf"] != tf_needed:
            continue
        bars = bars_by_key.get((desc["symbol"], desc["tf"])) or []
        if not bars:
            continue
        sig = _bars_sig(bars)
        policy = build_policy(policy_spec, signal_cache=signal_cache, bars_sig=sig)
        res = run_session(policy, desc["symbol"], desc["tf"],
                          start_at_utc=desc["start_utc"],
                          warmup_bars=int(desc["warmup"]),
                          max_bars=int(desc["horizon"]), seed=int(desc["seed"]),
                          bars=bars, signal_cache=signal_cache, journal=journal,
                          split=desc["split"], session_id=desc["id"])
        trades.extend(res["trades"])
        run_sessions += 1
    return {"policy_id": policy_spec["id"], "trades": trades,
            "sessions": run_sessions}


# ── метрики, анализ ошибок, множественные сравнения ─────────────────────────

def compute_policy_metrics(trades: list[dict], *, resamples: int = DEFAULT_RESAMPLES,
                           seed: int = DEFAULT_SEED,
                           sessions_count: int | None = None) -> dict:
    closed = [t for t in trades if _finite(t.get("r_net"))]
    n = len(closed)
    out: dict[str, Any] = {
        "n": n, "n_sessions": int(sessions_count or 0),
        "avg_r_net": None, "avg_r_gross": None, "cost_r_avg": None,
        "hit_rate": None, "breakeven_hit_rate": None, "sum_r_net": 0.0,
        "max_dd_r": 0.0, "avg_win_r": None, "avg_loss_r": None,
        "ci_low": None, "ci_high": None, "p_value": 1.0,
        "mfe_avg_r": None, "mae_avg_r": None,
        "exit_reasons": {}, "per_symbol": {}, "per_hour": {},
        "preliminary": n < 30,
    }
    if n == 0:
        return out
    ordered = sorted(closed, key=lambda t: (int(t["exit_ts"]), int(t["fill_ts"])))
    nets = [float(t["r_net"]) for t in ordered]
    gross = [float(t["r_gross"]) for t in ordered if _finite(t.get("r_gross"))]
    costs = [float(t["cost_r"]) for t in ordered if _finite(t.get("cost_r"))]
    boot = hyp.bootstrap_mean(nets, resamples=resamples, seed=seed)
    equity = peak = dd = 0.0
    for r in nets:
        equity += r
        peak = max(peak, equity)
        dd = min(dd, equity - peak)
    wins = [r for r in nets if r > 0]
    losses = [r for r in nets if r <= 0]
    avg_win = _mean(wins)
    avg_loss = _mean(losses)
    be_hit = None
    if avg_win is not None and avg_loss is not None and avg_win > 0 and avg_loss < 0:
        be_hit = abs(avg_loss) / (avg_win + abs(avg_loss))
    exits: dict[str, dict] = {}
    for t in ordered:
        key = str(t.get("exit_reason") or "unknown")
        bucket = exits.setdefault(key, {"n": 0, "sum_r": 0.0})
        bucket["n"] += 1
        bucket["sum_r"] = round(bucket["sum_r"] + float(t["r_net"]), 4)
    by_symbol: dict[str, list[float]] = {}
    by_hour: dict[str, list[float]] = {}
    for t in ordered:
        by_symbol.setdefault(str(t["symbol"]), []).append(float(t["r_net"]))
        hour = (t.get("features") or {}).get("hour")
        if hour is not None:
            by_hour.setdefault(str(hour), []).append(float(t["r_net"]))
    per_symbol = {
        sym: {"n": len(rs), "avg_r_net": _round(_mean(rs)),
              "hit_rate": _round(sum(1 for r in rs if r > 0) / len(rs)),
              "sum_r_net": _round(sum(rs))}
        for sym, rs in sorted(by_symbol.items())
    }
    per_hour = {
        hr: {"n": len(rs), "avg_r_net": _round(_mean(rs))}
        for hr, rs in sorted(by_hour.items(), key=lambda kv: int(kv[0]))
    }
    mfe = [float(t["mfe_r"]) for t in ordered if _finite(t.get("mfe_r"))]
    mae = [float(t["mae_r"]) for t in ordered if _finite(t.get("mae_r"))]
    out.update({
        "avg_r_net": _round(_mean(nets)),
        "avg_r_gross": _round(_mean(gross)),
        "cost_r_avg": _round(_mean(costs)),
        "hit_rate": _round(len(wins) / n),
        "breakeven_hit_rate": _round(be_hit),
        "sum_r_net": _round(sum(nets)),
        "max_dd_r": _round(dd),
        "avg_win_r": _round(avg_win),
        "avg_loss_r": _round(avg_loss),
        "ci_low": _round(boot.get("ci_low")),
        "ci_high": _round(boot.get("ci_high")),
        "p_value": _round(boot.get("p_value"), 6) if _finite(boot.get("p_value")) else 1.0,
        "mfe_avg_r": _round(_mean(mfe)),
        "mae_avg_r": _round(_mean(mae)),
        "exit_reasons": exits,
        "per_symbol": per_symbol,
        "per_hour": per_hour,
        "preliminary": n < 30,
    })
    return out


def analyze_errors(trades: list[dict]) -> dict:
    """Анализ ошибок на train-сделках: где теряют R (издержки, выход, режимы)."""
    closed = [t for t in trades if _finite(t.get("r_net"))]
    if not closed:
        return {"n": 0, "findings": ["Нет закрытых сделок для анализа ошибок."]}

    def _bucket(key_fn: Callable[[dict], str]) -> dict:
        acc: dict[str, list[dict]] = {}
        for t in closed:
            acc.setdefault(str(key_fn(t)), []).append(t)
        return {
            k: {"n": len(items),
                "avg_r_net": _round(_mean([float(x["r_net"]) for x in items])),
                "sum_r_net": _round(sum(float(x["r_net"]) for x in items))}
            for k, items in sorted(acc.items())
        }

    by_exit = _bucket(lambda t: str(t.get("exit_reason") or "unknown"))
    by_side = _bucket(lambda t: str(t.get("side") or "?"))
    by_symbol = _bucket(lambda t: str(t.get("symbol") or "?"))
    by_hour = _bucket(lambda t: str((t.get("features") or {}).get("hour", "?")))
    by_trend = _bucket(lambda t: (
        "aligned" if ((t.get("features") or {}).get("trend") or 0) *
        (1 if t.get("side") == "long" else -1) > 0 else "counter"))
    by_vol = _bucket(lambda t: (
        "high" if float((t.get("features") or {}).get("vol_rank") or 0.5) >= 0.5
        else "low"))
    by_cost = _bucket(lambda t: (
        "cost<0.1" if float(t.get("cost_r") or 0.0) < 0.1 else
        ("cost0.1-0.3" if float(t.get("cost_r") or 0.0) <= 0.3 else "cost>0.3")))
    nets = [float(t["r_net"]) for t in closed]
    costs = [float(t["cost_r"]) for t in closed if _finite(t.get("cost_r"))]
    gross = [float(t["r_gross"]) for t in closed if _finite(t.get("r_gross"))]
    mfe = [float(t["mfe_r"]) for t in closed if _finite(t.get("mfe_r"))]
    stopped_with_mfe1 = sum(1 for t in closed
                            if t.get("exit_reason") in ("sl", "be")
                            and float(t.get("mfe_r") or 0.0) >= 1.0)
    findings: list[str] = []
    avg_cost = _mean(costs)
    if avg_cost is not None:
        share = sum(1 for c in costs if c > 0.3) / max(1, len(costs))
        findings.append(
            f"Издержки: средний cost_r {avg_cost:.3f}R, доля сделок с cost_r>0.3R "
            f"{share * 100:.1f}% (n={len(costs)}); gross {_round(_mean(gross))}R vs "
            f"net {_round(_mean(nets))}R.")
    if by_exit:
        worst = min(by_exit.items(), key=lambda kv: kv[1]["sum_r_net"] or 0.0)
        findings.append(
            f"Худший выход: {worst[0]} — n={worst[1]['n']}, "
            f"avg {worst[1]['avg_r_net']}R, сумма {worst[1]['sum_r_net']}R.")
    if by_cost:
        high = by_cost.get("cost>0.3")
        if high and high["n"] >= 5:
            findings.append(
                f"Дорогие сделки (cost_r>0.3R): n={high['n']}, avg {high['avg_r_net']}R, "
                f"сумма {high['sum_r_net']}R.")
    if by_trend:
        al, co = by_trend.get("aligned"), by_trend.get("counter")
        if al and co:
            findings.append(
                f"По тренду: n={al['n']} avg {al['avg_r_net']}R; против тренда: "
                f"n={co['n']} avg {co['avg_r_net']}R.")
    if by_vol:
        hi, lo = by_vol.get("high"), by_vol.get("low")
        if hi and lo:
            findings.append(
                f"Волатильность: высокая n={hi['n']} avg {hi['avg_r_net']}R; низкая "
                f"n={lo['n']} avg {lo['avg_r_net']}R.")
    hours_bad = [(h, b) for h, b in by_hour.items()
                 if b["n"] >= 5 and (b["avg_r_net"] or 0.0) < 0]
    if hours_bad:
        hours_bad.sort(key=lambda kv: kv[1]["avg_r_net"] or 0.0)
        h, b = hours_bad[0]
        findings.append(f"Худший час входа (UTC): {h} — n={b['n']}, avg {b['avg_r_net']}R.")
    if mfe:
        findings.append(
            f"MFE/MAE: средний MFE {_round(_mean(mfe))}R; стопов/БУ с MFE≥1R: "
            f"{stopped_with_mfe1} из {len(closed)}.")
    return {
        "n": len(closed),
        "avg_r_net": _round(_mean(nets)),
        "avg_cost_r": _round(avg_cost),
        "stopped_with_mfe1": stopped_with_mfe1,
        "by_exit": by_exit, "by_side": by_side, "by_symbol": by_symbol,
        "by_hour": by_hour, "by_trend": by_trend, "by_vol": by_vol,
        "by_cost": by_cost, "findings": findings,
    }


def _skew_kurt_local(x: np.ndarray) -> tuple[float, float]:
    x = np.asarray(x, dtype=float)
    if len(x) < 4:
        return 0.0, 3.0
    m = float(np.mean(x))
    d = x - m
    m2 = float(np.mean(d ** 2))
    if m2 <= 0:
        return 0.0, 3.0
    return float(np.mean(d ** 3) / m2 ** 1.5), float(np.mean(d ** 4) / m2 ** 2)


def build_session_matrix(trades_by_id: dict[str, list[dict]],
                         session_ids: list[str]) -> tuple[np.ndarray, list[str]]:
    cols = [hid for hid in trades_by_id]
    pos = {sid: i for i, sid in enumerate(session_ids)}
    mat = np.zeros((len(session_ids), len(cols)), dtype=float)
    for j, hid in enumerate(cols):
        for t in trades_by_id.get(hid) or []:
            i = pos.get(str(t.get("session_id")))
            if i is not None and _finite(t.get("r_net")):
                mat[i, j] += float(t["r_net"])
    return mat, cols


def trade_sharpe_stats(trades: list[dict]) -> dict | None:
    nets = [float(t["r_net"]) for t in trades if _finite(t.get("r_net"))]
    if len(nets) < 4:
        return None
    arr = np.array(nets, dtype=float)
    sd = float(arr.std(ddof=1))
    sr = float(arr.mean() / sd) if sd > 0 else 0.0
    skew, kurt = _skew_kurt_local(arr)
    return {"sr": sr, "skew": skew, "kurt": kurt, "T": len(nets)}


def multiple_testing(metrics_by_id: dict[str, dict],
                     trades_by_id: dict[str, list[dict]],
                     session_matrix: np.ndarray, *, n_trials: int | None = None,
                     blocks: int = 16) -> dict:
    """BH-FDR по p-value, DSR (trade-level, N испытаний), PBO (CSCV)."""
    p_values = {}
    for hid, m in metrics_by_id.items():
        p = m.get("p_value")
        p_values[hid] = float(p) if _finite(p) and m.get("n") else 1.0
    q_values = hyp.bh_fdr(p_values)
    stats: dict[str, dict] = {}
    for hid, trades in trades_by_id.items():
        st = trade_sharpe_stats(trades)
        if st:
            stats[hid] = st
    N = int(n_trials if n_trials is not None else len(metrics_by_id))
    sr_var = float(np.var([s["sr"] for s in stats.values()], ddof=1)) \
        if len(stats) > 1 else None
    dsr: dict[str, float | None] = {}
    for hid, st in stats.items():
        v = sr_var if sr_var and sr_var > 0 else 1.0 / max(1, st["T"] - 1)
        dsr[hid] = _round(hyp.deflated_sharpe(st["sr"], st["T"], st["skew"],
                                              st["kurt"], max(1, N), v))
    pbo = hyp.pbo_cscv(session_matrix, blocks=blocks)
    return {
        "n_trials": N,
        "fdr_q": q_values,
        "dsr": dsr,
        "dsr_note": "trade-level Sharpe; N = число испытанных гипотез",
        "sr_var": _round(sr_var, 8),
        "sr_var_source": "measured across hypotheses" if sr_var and sr_var > 0
        else "independent-noise 1/(T-1)",
        "pbo": pbo,
    }


def deflated_sharpe_for(trades: list[dict], *, n_trials: int,
                        sr_var: float | None) -> float | None:
    st = trade_sharpe_stats(trades)
    if not st:
        return None
    v = sr_var if sr_var and sr_var > 0 else 1.0 / max(1, st["T"] - 1)
    return _round(hyp.deflated_sharpe(st["sr"], st["T"], st["skew"], st["kurt"],
                                      max(1, int(n_trials)), v))


# ── уточнения и вердикт ──────────────────────────────────────────────────────

def _policy_signature(pol: dict) -> tuple:
    keys = ("kind", "tf", "rule_id", "entry_type", "lookback", "trend_filter",
            "hour_start", "hour_end", "vol_filter", "max_cost_r", "stop_atr",
            "tp_r", "stop_mult", "window_bars", "side_mode", "be_at",
            "trail_after", "trail_dist", "max_trades_per_session")
    return tuple(pol.get(k) for k in keys)


def propose_refinements(best: dict, best_metrics: dict, best_trades: list[dict],
                        tested: list[dict], *, max_new: int = 2) -> list[dict]:
    """Уточнения итерации 2 от лучшей train-гипотезы и разбора её сделок."""
    existing = {_policy_signature(p) for p in tested}
    out: list[dict] = []
    closed = [t for t in best_trades if _finite(t.get("r_net"))]
    n_tr = len(closed)
    avg_cost = float(best_metrics.get("cost_r_avg") or 0.0)
    stopped_mfe = sum(1 for t in closed
                      if t.get("exit_reason") in ("sl", "be")
                      and float(t.get("mfe_r") or 0.0) >= 1.0)
    candidates: list[tuple[str, dict]] = []
    if avg_cost > 0.12 and float(best.get("max_cost_r") or DEFAULT_COST_MAX_R) > 0.3:
        candidates.append(("cost", {"max_cost_r": 0.3}))
    if (best.get("trend_filter") or "none") == "none":
        candidates.append(("trend", {"trend_filter": "with"}))
    if best.get("be_at") is None and n_tr > 0 and stopped_mfe / max(1, n_tr) > 0.15:
        candidates.append(("be", {"be_at": 1.0}))
    if (int(best.get("hour_start", 0)), int(best.get("hour_end", 24))) == (0, 24):
        candidates.append(("hours", {"hour_start": 7, "hour_end": 17}))
    if (best.get("vol_filter") or "any") == "any":
        candidates.append(("vol", {"vol_filter": "high"}))
    if float(best.get("tp_r") or 2.0) != 1.5 and best.get("kind") in ("rule", "breakout"):
        candidates.append(("tp15", {"tp_r": 1.5}))
    for tag, patch in candidates:
        if len(out) >= max_new:
            break
        new_pol = {**best, **patch}
        new_pol["id"] = f"{best['id']}_r{len(out) + 1}"
        new_pol["title"] = f"{best['title']} + уточнение ({tag})"
        sig = _policy_signature(new_pol)
        if sig in existing:
            continue
        existing.add(sig)
        out.append(new_pol)
    return out


def evaluate_gates(candidate_train: dict, candidate_oos: dict, *,
                   q_value: float | None, dsr_value: float | None,
                   pbo_value: float | None, baselines_oos: dict[str, dict],
                   baseline_ids: list[str], oos_sessions: int,
                   halves: dict | None = None) -> dict:
    gates: dict[str, dict] = {}

    def add(name: str, value: Any, threshold: Any, ok: bool) -> None:
        gates[name] = {"value": value, "threshold": threshold, "ok": bool(ok)}

    train_n = int(candidate_train.get("n") or 0)
    oos_n = int(candidate_oos.get("n") or 0)
    train_avg = candidate_train.get("avg_r_net")
    oos_avg = candidate_oos.get("avg_r_net")
    add("train_n", train_n, GATES["min_train_n"], train_n >= GATES["min_train_n"])
    add("oos_n", oos_n, GATES["min_oos_n"], oos_n >= GATES["min_oos_n"])
    add("oos_sessions", int(oos_sessions), GATES["min_oos_sessions"],
        int(oos_sessions) >= GATES["min_oos_sessions"])
    add("train_avg_r_net", train_avg, GATES["min_avg_r_net"],
        _finite(train_avg) and float(train_avg) > GATES["min_avg_r_net"])
    add("oos_avg_r_net", oos_avg, GATES["min_avg_r_net"],
        _finite(oos_avg) and float(oos_avg) > GATES["min_avg_r_net"])
    ci_low = candidate_oos.get("ci_low")
    add("oos_ci_low", ci_low, 0.0, _finite(ci_low) and float(ci_low) > 0.0)
    add("train_fdr_q", q_value, GATES["fdr_q"],
        _finite(q_value) and float(q_value) < GATES["fdr_q"])
    add("oos_dsr", dsr_value, GATES["dsr_min"],
        _finite(dsr_value) and float(dsr_value) >= GATES["dsr_min"])
    add("train_pbo", pbo_value, GATES["pbo_max"],
        _finite(pbo_value) and float(pbo_value) < GATES["pbo_max"])
    symbols_pos = sum(1 for s in (candidate_oos.get("per_symbol") or {}).values()
                      if (s.get("avg_r_net") or 0.0) > 0 and (s.get("n") or 0) > 0)
    add("symbols_positive", symbols_pos, GATES["min_symbols_positive"],
        symbols_pos >= GATES["min_symbols_positive"])
    base_vals = []
    for bid in baseline_ids:
        bm = baselines_oos.get(bid) or {}
        if bm.get("n") and _finite(bm.get("avg_r_net")):
            base_vals.append((bid, float(bm["avg_r_net"])))
    best_base = max((v for _, v in base_vals), default=None)
    beat_ok = (_finite(oos_avg) and (best_base is None or float(oos_avg) > best_base))
    add("beats_baselines", {"candidate": oos_avg, "baselines": dict(base_vals)},
        "candidate_oos_avg_r_net > max(baseline_oos_avg_r_net)", beat_ok)
    if halves is not None:
        h1 = (halves.get("first_half") or {}).get("avg_r_net")
        h2 = (halves.get("second_half") or {}).get("avg_r_net")
        ok_h = (_finite(h1) and float(h1) > 0 and _finite(h2) and float(h2) > 0)
        add("oos_halves_positive", {"first": h1, "second": h2}, "> 0 оба полупериода", ok_h)
    return gates


def decide_verdict(candidate_id: str | None, gates: dict[str, dict],
                   candidate_train: dict, candidate_oos: dict) -> dict:
    if not candidate_id:
        return {
            "edge_found": False, "status": "insufficient_data",
            "failed_gates": ["no_candidate"],
            "text": ("Край не подтверждён: ни одна гипотеза не набрала достаточной "
                     "выборки на train."),
        }
    failed = [name for name, g in gates.items() if not g.get("ok")]
    train_n = int(candidate_train.get("n") or 0)
    oos_n = int(candidate_oos.get("n") or 0)
    if not failed:
        text = (f"Край подтверждён на held-out OOS: {candidate_id}, "
                f"OOS n={oos_n}, avg_r_net={candidate_oos.get('avg_r_net')}R, "
                f"CI [{candidate_oos.get('ci_low')}, {candidate_oos.get('ci_high')}], "
                "все гейты пройдены. Это кандидат для форварда, не гарантия.")
        return {"edge_found": True, "status": "candidate", "failed_gates": [],
                "text": text}
    if train_n < GATES["min_train_n"] or oos_n < GATES["min_oos_n"]:
        status = "insufficient_data"
        head = "Мало данных: край не проверен"
    else:
        status = "no_edge"
        head = "Край на невиданных сессиях не подтверждён"
    parts = []
    for name in failed:
        g = gates[name]
        parts.append(f"{name}={g.get('value')} (порог {g.get('threshold')})")
    text = f"{head}: лучшая по train гипотеза {candidate_id} не прошла гейты: " \
           + "; ".join(parts) + "."
    return {"edge_found": False, "status": status, "failed_gates": failed,
            "text": text}


# ── запись артефактов ────────────────────────────────────────────────────────

def _fmt(v: Any, nd: int = 3) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "да" if v else "нет"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if not math.isfinite(float(v)):
            return "—"
        return f"{float(v):.{nd}f}"
    return str(v)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def _metrics_row(pid: str, m: dict, *, q: float | None = None,
                 dsr: float | None = None) -> str:
    return (f"| {pid} | {m.get('n', 0)} | {_fmt(m.get('avg_r_net'))} | "
            f"{_fmt(m.get('avg_r_gross'))} | {_fmt(m.get('cost_r_avg'))} | "
            f"{_fmt(m.get('hit_rate'), 2)} | {_fmt(m.get('sum_r_net'))} | "
            f"{_fmt(m.get('max_dd_r'))} | {_fmt(m.get('ci_low'))}.."
            f"{_fmt(m.get('ci_high'))} | {_fmt(m.get('p_value'), 4)} | "
            f"{_fmt(q, 4)} | {_fmt(dsr)} |")


def render_diary(report: dict) -> str:
    lines: list[str] = []
    meta = report.get("meta") or {}
    train = report.get("train") or {}
    validation = report.get("validation") or {}
    lines.append("# Дневник обучения тренажёра (replay_agent)")
    lines.append("")
    lines.append(f"- Сформирован: {meta.get('generated_at_utc')}")
    lines.append(f"- Символы: {', '.join(meta.get('symbols') or [])}")
    lines.append(f"- ТФ: {', '.join(meta.get('tfs') or [])}")
    lines.append(f"- Сессии train: {meta.get('train_sessions')} · "
                 f"OOS (held-out): {meta.get('oos_sessions')}")
    lines.append(f"- Окно train: {meta.get('train_window')} · "
                 f"окно OOS: {meta.get('oos_window')}")
    lines.append(f"- Горизонт: {meta.get('horizon')} · warmup: {meta.get('warmup')} · "
                 f"seed: {meta.get('seed')}")
    lines.append(f"- Время: всего {meta.get('elapsed_sec')} c "
                 f"(загрузка {meta.get('load_sec')} c, train {meta.get('train_sec')} c, "
                 f"OOS {meta.get('oos_sec')} c)")
    lines.append("")
    lines.append("Политика видит только бары до курсора (bars[:cursor+1]); вход — open "
                 "следующего бара, SL/TP stop-first, издержки core.costs.")
    lines.append("")
    lines.append("## Итерация 1. Базовые политики на train")
    lines.append("")
    lines.append("| политика | n | avg_r_net | gross | cost_r | hit | total_r | "
                 "maxDD | CI95 | p | — | — |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for pid, m in (train.get("baselines") or {}).items():
        lines.append(_metrics_row(pid, m))
    lines.append("")
    lines.append("## Анализ ошибок (train, правила бота)")
    lines.append("")
    err = train.get("error_analysis") or {}
    for finding in err.get("findings") or []:
        lines.append(f"- {finding}")
    if not (err.get("findings") or []):
        lines.append("- Нет данных.")
    lines.append("")
    lines.append("## Итерация 2. Гипотезы на train")
    lines.append("")
    lines.append("| гипотеза | n | avg_r_net | gross | cost_r | hit | total_r | "
                 "maxDD | CI95 | p | q | DSR |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    tmt = train.get("multiple_testing") or {}
    q_map = tmt.get("fdr_q") or {}
    dsr_map = tmt.get("dsr") or {}
    for hid, m in (train.get("hypotheses") or {}).items():
        lines.append(_metrics_row(hid, m, q=q_map.get(hid), dsr=dsr_map.get(hid)))
    refinements = train.get("refinements") or []
    if refinements:
        lines.append("")
        lines.append("Уточнения итерации 2 (от лучшей train-гипотезы): "
                     + ", ".join(refinements))
    lines.append("")
    pbo = tmt.get("pbo") or {}
    lines.append(f"Train множественные сравнения: испытаний N={tmt.get('n_trials')}, "
                 f"PBO={_fmt(pbo.get('pbo'))} (CSCV, блоков {pbo.get('blocks')}, "
                 f"разбиений {pbo.get('n_splits')}, T={pbo.get('T')}, "
                 f"N={pbo.get('N')}); DSR — {tmt.get('dsr_note')}; "
                 f"v_source={tmt.get('sr_var_source')}.")
    lines.append("")
    lines.append(f"Кандидат (выбран по train до просмотра OOS): **{train.get('candidate_id')}**")
    lines.append("")
    if validation:
        lines.append("## Held-out OOS (один финальный прогон)")
        lines.append("")
        cm = validation.get("candidate_metrics") or {}
        lines.append(f"Кандидат: {validation.get('candidate_id')} · "
                     f"OOS сессий: {validation.get('sessions')} · "
                     f"DSR (N={validation.get('n_trials')}): {_fmt(validation.get('dsr'))}")
        lines.append("")
        lines.append("| политика | n | avg_r_net | gross | cost_r | hit | total_r | "
                     "maxDD | CI95 | p | — | — |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
        lines.append(_metrics_row(str(validation.get("candidate_id")), cm))
        for pid, m in (validation.get("baselines") or {}).items():
            lines.append(_metrics_row(pid, m))
        lines.append("")
        halves = validation.get("halves") or {}
        if halves:
            lines.append("Полупериоды OOS: первая половина "
                         f"n={(halves.get('first_half') or {}).get('n')} avg="
                         f"{_fmt((halves.get('first_half') or {}).get('avg_r_net'))}R; "
                         f"вторая n={(halves.get('second_half') or {}).get('n')} avg="
                         f"{_fmt((halves.get('second_half') or {}).get('avg_r_net'))}R.")
            lines.append("")
        syms = cm.get("per_symbol") or {}
        if syms:
            lines.append("По символам (OOS): " + ", ".join(
                f"{s}: n={v.get('n')} avg={_fmt(v.get('avg_r_net'))}R"
                for s, v in syms.items()))
            lines.append("")
        lines.append("## Вердикт")
        lines.append("")
        verdict = report.get("verdict") or {}
        lines.append(f"- Статус: **{verdict.get('status')}** · edge_found: "
                     f"{_fmt(verdict.get('edge_found'))}")
        lines.append(f"- {verdict.get('text')}")
        lines.append("")
        gates = report.get("gates") or {}
        if gates:
            lines.append("| гейт | значение | порог | ок |")
            lines.append("|---|---|---|---|")
            for name, g in gates.items():
                val = g.get("value")
                if isinstance(val, (dict, list)):
                    val = json.dumps(val, ensure_ascii=False)
                lines.append(f"| {name} | {val} | {g.get('threshold')} | "
                             f"{_fmt(g.get('ok'))} |")
            lines.append("")
    else:
        lines.append("## Held-out OOS")
        lines.append("")
        lines.append("Ещё не проводился (запустите --validate).")
        lines.append("")
    caveats = report.get("caveats") or []
    if caveats:
        lines.append("Оговорки:")
        for c in caveats:
            lines.append(f"- {c}")
        lines.append("")
    return "\n".join(lines) + "\n"


# ── фазы обучения ────────────────────────────────────────────────────────────

def _default_bars_loader(symbol: str, tf: str) -> list[dict]:
    return hyp.load_hyp_bars(symbol, tf, allow_network=False)


def _tf_counts(sessions: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for d in sessions:
        counts[d["tf"]] = counts.get(d["tf"], 0) + 1
    return counts


def _window(sessions: list[dict]) -> str:
    if not sessions:
        return "—"
    return f"{sessions[0]['start_utc']} .. {sessions[-1]['start_utc']}"


def _out_path(out_dir: str | Path | None) -> Path:
    if out_dir:
        return Path(out_dir)
    return Path(os.environ.get(ENV_OUT_DIR, "").strip() or DEFAULT_OUT_DIR)


def _load_bars(symbols: list[str], tfs: list[str],
               loader: Callable[[str, str], list[dict]], log: Callable[[str], None]
               ) -> tuple[dict[tuple[str, str], list[dict]], dict[str, str]]:
    bars_by_key: dict[tuple[str, str], list[dict]] = {}
    sigs: dict[str, str] = {}
    for tf in tfs:
        for sym in symbols:
            try:
                bars = loader(sym, tf)
            except Exception as exc:
                log(f"бары {sym} {tf}: ошибка загрузки: {exc}")
                bars = []
            if bars:
                bars_by_key[(sym, tf)] = bars
                sigs[f"{sym}|{tf}"] = _bars_sig(bars)
    return bars_by_key, sigs


def _train_phase_impl(*, symbols=None, tfs=None, train_per_tf=DEFAULT_TRAIN_PER_TF,
                      oos_per_tf=DEFAULT_OOS_PER_TF, horizon_by_tf=None,
                      warmup_by_tf=None, out_dir=None, seed=DEFAULT_SEED,
                      resamples=DEFAULT_RESAMPLES, hypotheses=None, baselines=None,
                      bars_loader=None, signal_cache=None, persist_cache=True,
                      max_refinements=2, log_print=True,
                      log_lines: list[str] | None = None) -> dict:
    t_start = time.time()
    symbols = [str(s).upper() for s in (symbols or DEFAULT_SYMBOLS)]
    tfs = [str(t).lower() for t in (tfs or DEFAULT_TFS)]
    out = _out_path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    log_lines = log_lines if log_lines is not None else []

    def log(msg: str) -> None:
        line = f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] {msg}"
        log_lines.append(line)
        if log_print:
            print(line, flush=True)

    loader = bars_loader or _default_bars_loader
    hyp_list = [dict(p) for p in (hypotheses if hypotheses is not None else HYPOTHESES)]
    base_list = [dict(p) for p in (baselines if baselines is not None else DEFAULT_BASELINES)]
    horizon_by_tf = {**TF_HORIZON, **(horizon_by_tf or {})}
    warmup_by_tf = {**TF_WARMUP, **(warmup_by_tf or {})}

    log(f"train старт: symbols={len(symbols)} tfs={tfs} train/tf={train_per_tf} "
        f"oos/tf={oos_per_tf} seed={seed} out={out}")
    t_load = time.time()
    bars_by_key, bars_sigs = _load_bars(symbols, tfs, loader, log)
    load_sec = round(time.time() - t_load, 2)
    log(f"бары загружены: {len(bars_by_key)} серий за {load_sec} c")
    plan = build_sessions(bars_by_key, symbols, tfs, train_per_tf=train_per_tf,
                          oos_per_tf=oos_per_tf, horizon_by_tf=horizon_by_tf,
                          warmup_by_tf=warmup_by_tf, seed=seed)
    train_sessions, oos_sessions = plan["train"], plan["oos"]
    log(f"сессии: train={len(train_sessions)} ({dict(_tf_counts(train_sessions))}) "
        f"oos={len(oos_sessions)} ({dict(_tf_counts(oos_sessions))})")
    cache = signal_cache or SignalCache(out / "signal_cache.json", persist=persist_cache)
    journal: list[dict] = []
    t_train = time.time()

    def _run(pol: dict, sessions: list[dict], split_name: str = "train") -> dict:
        key = _result_key(pol, sessions, bars_sigs, seed, resamples)
        cached = _load_result_cache(out, split_name, pol["id"], key)
        if cached is not None:
            journal.extend(cached.get("journal") or [])
            return {"policy_id": pol["id"], "trades": cached.get("trades") or [],
                    "metrics": cached.get("metrics") or {},
                    "sessions": int(cached.get("sessions") or 0), "cached": True}
        pol_journal: list[dict] = []
        res = _run_policy_on_sessions(pol, sessions, bars_by_key,
                                      signal_cache=cache, journal=pol_journal)
        journal.extend(pol_journal)
        res["metrics"] = compute_policy_metrics(res["trades"], resamples=resamples,
                                                seed=seed, sessions_count=res["sessions"])
        _save_result_cache(out, split_name, pol["id"], key, {
            "trades": res["trades"], "metrics": res["metrics"],
            "sessions": res["sessions"], "journal": pol_journal,
        })
        return res

    baselines_train: dict[str, dict] = {}
    baselines_trades: dict[str, list[dict]] = {}
    for pol in base_list:
        t0 = time.time()
        res = _run(pol, train_sessions)
        baselines_train[pol["id"]] = res["metrics"]
        baselines_trades[pol["id"]] = res["trades"]
        log(f"train baseline {pol['id']}: n={res['metrics']['n']} "
            f"avg={res['metrics']['avg_r_net']} за {round(time.time() - t0, 2)} c"
            + (" (кэш)" if res.get("cached") else ""))

    rule_trades: list[dict] = []
    for pol in base_list:
        if pol.get("kind") == "rule":
            rule_trades.extend(baselines_trades.get(pol["id"]) or [])
    if not rule_trades:
        for pol in base_list:
            if pol.get("kind") != "pass":
                rule_trades.extend(baselines_trades.get(pol["id"]) or [])
    error_analysis = analyze_errors(rule_trades)
    log(f"анализ ошибок: сделок {error_analysis.get('n')}, "
        f"выводов {len(error_analysis.get('findings') or [])}")

    train_results: dict[str, dict] = {}
    tested: list[dict] = []
    for pol in hyp_list:
        t0 = time.time()
        res = _run(pol, train_sessions)
        train_results[pol["id"]] = res
        tested.append(pol)
        log(f"train гипотеза {pol['id']}: n={res['metrics']['n']} "
            f"avg={res['metrics']['avg_r_net']} за {round(time.time() - t0, 2)} c"
            + (" (кэш)" if res.get("cached") else ""))

    def _best_train_id() -> str | None:
        ranked = []
        for pid, res in train_results.items():
            m = res["metrics"]
            if m.get("n") and _finite(m.get("avg_r_net")):
                ranked.append((int(m["n"]), float(m["avg_r_net"]), pid))
        qualified = [r for r in ranked if r[0] >= GATES["min_train_n"]]
        pool = qualified or [r for r in ranked if r[0] >= 10] or ranked
        if not pool:
            return None
        pool.sort(key=lambda r: (-r[1], r[2]))
        return pool[0][2]

    best_id = _best_train_id()
    refinements: list[dict] = []
    if best_id and max_refinements > 0:
        best_pol = next(p for p in tested if p["id"] == best_id)
        refinements = propose_refinements(
            best_pol, train_results[best_id]["metrics"],
            train_results[best_id]["trades"], tested, max_new=max_refinements)
        for pol in refinements:
            t0 = time.time()
            res = _run(pol, train_sessions)
            train_results[pol["id"]] = res
            tested.append(pol)
            log(f"train уточнение {pol['id']}: n={res['metrics']['n']} "
                f"avg={res['metrics']['avg_r_net']} за {round(time.time() - t0, 2)} c"
                + (" (кэш)" if res.get("cached") else ""))
    best_id = _best_train_id()

    train_metrics = {pid: res["metrics"] for pid, res in train_results.items()}
    train_trades = {pid: res["trades"] for pid, res in train_results.items()}
    session_ids = [d["id"] for d in sorted(train_sessions, key=lambda d: d["start_ts"])]
    matrix, _ = build_session_matrix(train_trades, session_ids)
    mt = multiple_testing(train_metrics, train_trades, matrix,
                          n_trials=len(tested))
    train_sec = round(time.time() - t_train, 2)
    elapsed = round(time.time() - t_start, 2)
    log(f"train завершён за {train_sec} c; лучшая гипотеза: {best_id}; "
        f"PBO={((mt.get('pbo') or {}).get('pbo'))}")

    state = {
        "schema_version": STATE_VERSION,
        "created_at_utc": iso_utc(datetime.now(timezone.utc)),
        "config": {
            "symbols": symbols, "tfs": tfs,
            "train_per_tf": int(train_per_tf), "oos_per_tf": int(oos_per_tf),
            "horizon_by_tf": horizon_by_tf, "warmup_by_tf": warmup_by_tf,
            "seed": int(seed), "resamples": int(resamples),
        },
        "tested_policies": tested,
        "baseline_policies": base_list,
        "candidate_id": best_id,
        "n_trials": len(tested),
        "train_sessions": train_sessions,
        "oos_sessions": oos_sessions,
        "split_cutoff_ts": plan.get("cutoff_ts"),
        "split_cutoff_utc": iso_utc(plan["cutoff_ts"]) if plan.get("cutoff_ts") else None,
        "split_warnings": plan.get("warnings") or [],
        "bars_sigs": bars_sigs,
        "train_metrics": train_metrics,
        "train_baselines": baselines_train,
        "train_multiple_testing": mt,
        "error_analysis": error_analysis,
        "refinements": [p["id"] for p in refinements],
        "timing": {"load_sec": load_sec, "train_sec": train_sec, "elapsed_sec": elapsed},
        "signal_cache": {"hits": cache.hits, "misses": cache.misses,
                         "entries": len(cache.entries)},
        "journal_records": len(journal),
    }
    _write_json(out / "state.json", state)
    _write_jsonl(out / "decisions_train.jsonl", journal)
    cache.save()
    train_report = {
        "schema_version": SCHEMA_VERSION,
        "meta": {
            "generated_at_utc": iso_utc(datetime.now(timezone.utc)),
            "symbols": symbols, "tfs": tfs,
            "train_sessions": len(train_sessions),
            "oos_sessions": len(oos_sessions),
            "train_sessions_by_tf": dict(_tf_counts(train_sessions)),
            "oos_sessions_by_tf": dict(_tf_counts(oos_sessions)),
            "train_window": _window(train_sessions),
            "oos_window": _window(oos_sessions),
            "split_cutoff_utc": state.get("split_cutoff_utc"),
            "split_warnings": state.get("split_warnings") or [],
            "horizon": horizon_by_tf, "warmup": warmup_by_tf, "seed": int(seed),
            "train_per_tf": int(train_per_tf), "oos_per_tf": int(oos_per_tf),
            "elapsed_sec": elapsed, "load_sec": load_sec,
            "train_sec": train_sec, "oos_sec": 0.0,
            "signal_cache": state["signal_cache"],
            "journal_records": len(journal),
            "gates_config": dict(GATES),
        },
        "train": {
            "baselines": baselines_train, "error_analysis": error_analysis,
            "hypotheses": train_metrics, "refinements": state["refinements"],
            "candidate_id": best_id, "tested": [p["id"] for p in tested],
            "multiple_testing": mt,
        },
        "caveats": _base_caveats(),
    }
    _write_json(out / "train_report.json", train_report)
    (out / "diary_train.md").write_text(render_diary(train_report), encoding="utf-8")
    with (out / "run.log").open("a", encoding="utf-8") as fh:
        fh.write("\n".join(log_lines) + "\n")
    log(f"state: {out / 'state.json'} ({len(tested)} испытаний, кандидат {best_id})")
    train_report["_log"] = log_lines
    train_report["_state"] = state
    return train_report


class AlreadyValidatedError(RuntimeError):
    pass


def _base_caveats() -> list[str]:
    return [
        "Сессии — окна исторических баров из офлайн-кэша; train и OOS разделены "
        "хронологически (OOS — более поздние окна).",
        "Издержки — core.costs (assumption, measured=false), если не задан "
        "валидированный файл измеренных издержек.",
        "DSR считается по доходностям сделок (trade-level) с N = число испытанных "
        "на train гипотез; PBO — CSCV по train-сессиям.",
        "Тренажёр на истории не доказывает край; пройденные гейты — кандидат для "
        "проспективного форварда.",
    ]


def _validate_phase_impl(state: dict, *, out_dir=None, bars_loader=None,
                         resamples: int | None = None, force: bool = False,
                         log_print: bool = True,
                         log_lines: list[str] | None = None) -> dict:
    t_start = time.time()
    out = _out_path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    log_lines = log_lines if log_lines is not None else []

    def log(msg: str) -> None:
        line = f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] {msg}"
        log_lines.append(line)
        if log_print:
            print(line, flush=True)

    val_path = out / "validation.json"
    if val_path.is_file() and not force:
        raise AlreadyValidatedError(
            f"валидация уже выполнена ({val_path}); для нового прогона нужна новая "
            "версия политики/новый OOS-период или --force")
    cfg = state["config"]
    symbols = list(cfg["symbols"])
    tfs = list(cfg["tfs"])
    seed = int(cfg["seed"])
    resamples = int(resamples if resamples is not None else cfg["resamples"])
    loader = bars_loader or _default_bars_loader
    candidate_id = state.get("candidate_id")
    tested = state.get("tested_policies") or []
    base_list = state.get("baseline_policies") or []
    oos_sessions = state.get("oos_sessions") or []
    log(f"validate старт: кандидат={candidate_id} OOS-сессий={len(oos_sessions)} "
        f"N испытаний={state.get('n_trials')}")
    t_load = time.time()
    bars_by_key, bars_sigs = _load_bars(symbols, tfs, loader, log)
    load_sec = round(time.time() - t_load, 2)
    saved_sigs = state.get("bars_sigs") or {}
    changed = [k for k in sorted(set(saved_sigs) | set(bars_sigs))
               if saved_sigs.get(k) != bars_sigs.get(k)]
    if changed:
        raise RuntimeError(
            "данные изменились с момента train (отпечатки баров не совпали): "
            + ", ".join(changed[:5]))
    cache = SignalCache(out / "signal_cache.json", persist=True)
    journal: list[dict] = []
    t_oos = time.time()
    candidate_spec = next((p for p in tested if p.get("id") == candidate_id), None)
    if candidate_spec is None:
        candidate_spec = next((p for p in tested if p.get("id") == "pass"), None)
    oos_metrics: dict[str, dict] = {}
    oos_trades: dict[str, list[dict]] = {}
    candidate_sessions = 0

    def _run_oos(pol: dict) -> dict:
        key = _result_key(pol, oos_sessions, bars_sigs, seed, resamples)
        cached = _load_result_cache(out, "oos", pol["id"], key)
        if cached is not None:
            journal.extend(cached.get("journal") or [])
            return {"policy_id": pol["id"], "trades": cached.get("trades") or [],
                    "metrics": cached.get("metrics") or {},
                    "sessions": int(cached.get("sessions") or 0), "cached": True}
        pol_journal: list[dict] = []
        res = _run_policy_on_sessions(pol, oos_sessions, bars_by_key,
                                      signal_cache=cache, journal=pol_journal)
        journal.extend(pol_journal)
        res["metrics"] = compute_policy_metrics(res["trades"], resamples=resamples,
                                                seed=seed, sessions_count=res["sessions"])
        _save_result_cache(out, "oos", pol["id"], key, {
            "trades": res["trades"], "metrics": res["metrics"],
            "sessions": res["sessions"], "journal": pol_journal,
        })
        return res

    if candidate_spec is not None:
        t0 = time.time()
        res = _run_oos(candidate_spec)
        cand_metrics = res["metrics"]
        oos_metrics[candidate_spec["id"]] = cand_metrics
        oos_trades[candidate_spec["id"]] = res["trades"]
        candidate_sessions = res["sessions"]
        log(f"oos кандидат {candidate_spec['id']}: n={cand_metrics['n']} "
            f"avg={cand_metrics['avg_r_net']} за {round(time.time() - t0, 2)} c"
            + (" (кэш)" if res.get("cached") else ""))
    else:
        cand_metrics = compute_policy_metrics([], sessions_count=0)
    baselines_oos: dict[str, dict] = {}
    for pol in base_list:
        res = _run_oos(pol)
        baselines_oos[pol["id"]] = res["metrics"]
    oos_sec = round(time.time() - t_oos, 2)
    cache.save()

    cand_trades = oos_trades.get(str(candidate_id)) or []
    ordered = sorted(cand_trades, key=lambda t: (int(t["exit_ts"]), int(t["fill_ts"])))
    mid = len(ordered) // 2
    halves = {
        "first_half": compute_policy_metrics(ordered[:mid], resamples=resamples, seed=seed),
        "second_half": compute_policy_metrics(ordered[mid:], resamples=resamples, seed=seed),
    }
    train_mt = state.get("train_multiple_testing") or {}
    n_trials = int(state.get("n_trials") or 0)
    dsr_oos = deflated_sharpe_for(cand_trades, n_trials=n_trials,
                                  sr_var=train_mt.get("sr_var"))
    q_train = (train_mt.get("fdr_q") or {}).get(str(candidate_id))
    pbo_val = (train_mt.get("pbo") or {}).get("pbo")
    cand_tf = (candidate_spec or {}).get("tf") or "any"
    baseline_ids = ["random"]
    if cand_tf == "15m":
        baseline_ids.append("orb_m15")
    elif cand_tf == "1d":
        baseline_ids.append("d1_breakout")
    train_metrics = state.get("train_metrics") or {}
    candidate_train = train_metrics.get(str(candidate_id)) or {}
    gates = evaluate_gates(
        candidate_train, cand_metrics, q_value=q_train, dsr_value=dsr_oos,
        pbo_value=pbo_val, baselines_oos=baselines_oos, baseline_ids=baseline_ids,
        oos_sessions=candidate_sessions, halves=halves) if candidate_id else {}
    verdict = decide_verdict(candidate_id, gates, candidate_train, cand_metrics)
    oos_sec = round(time.time() - t_oos, 2)
    elapsed = round(time.time() - t_start, 2)
    caveats = _base_caveats()
    if len(oos_sessions) < GATES["min_oos_sessions"]:
        caveats.append(f"OOS-сессий {len(oos_sessions)} < {GATES['min_oos_sessions']} — "
                       "мало данных.")
    validation = {
        "candidate_id": candidate_id,
        "sessions": candidate_sessions,
        "oos_sessions_total": len(oos_sessions),
        "candidate_metrics": cand_metrics,
        "baselines": baselines_oos,
        "halves": halves,
        "dsr": dsr_oos,
        "n_trials": n_trials,
        "single_run": True,
        "generated_at_utc": iso_utc(datetime.now(timezone.utc)),
        "elapsed_sec": elapsed, "load_sec": load_sec, "oos_sec": oos_sec,
    }
    meta = {
        "generated_at_utc": iso_utc(datetime.now(timezone.utc)),
        "symbols": symbols, "tfs": tfs,
        "train_sessions": len(state.get("train_sessions") or []),
        "oos_sessions": len(oos_sessions),
        "train_sessions_by_tf": dict(_tf_counts(state.get("train_sessions") or [])),
        "oos_sessions_by_tf": dict(_tf_counts(oos_sessions)),
        "train_window": _window(state.get("train_sessions") or []),
        "oos_window": _window(oos_sessions),
        "split_cutoff_utc": state.get("split_cutoff_utc"),
        "split_warnings": state.get("split_warnings") or [],
        "horizon": cfg["horizon_by_tf"], "warmup": cfg["warmup_by_tf"], "seed": seed,
        "train_per_tf": cfg["train_per_tf"], "oos_per_tf": cfg["oos_per_tf"],
        "elapsed_sec": round(elapsed + float((state.get("timing") or {}).get("elapsed_sec") or 0), 2),
        "load_sec": load_sec, "train_sec": (state.get("timing") or {}).get("train_sec"),
        "oos_sec": oos_sec,
        "signal_cache": {"hits": cache.hits, "misses": cache.misses,
                         "entries": len(cache.entries)},
        "journal_records": len(journal),
        "gates_config": dict(GATES),
    }
    report = {
        "schema_version": SCHEMA_VERSION,
        "meta": meta,
        "train": {
            "baselines": state.get("train_baselines") or {},
            "error_analysis": state.get("error_analysis") or {},
            "hypotheses": train_metrics,
            "refinements": state.get("refinements") or [],
            "candidate_id": candidate_id,
            "tested": [p["id"] for p in tested],
            "multiple_testing": train_mt,
        },
        "validation": validation,
        "multiple_testing": {
            "n_trials": n_trials,
            "train_fdr_q": q_train,
            "train_pbo": pbo_val,
            "oos_dsr": dsr_oos,
        },
        "gates": gates,
        "verdict": verdict,
        "caveats": caveats,
    }
    _write_json(val_path, validation)
    _write_json(out / "report.json", report)
    train_journal_path = out / "decisions_train.jsonl"
    train_rows: list[dict] = []
    if train_journal_path.is_file():
        try:
            for line in train_journal_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    train_rows.append(json.loads(line))
        except (OSError, ValueError):
            train_rows = []
    _write_jsonl(out / "decisions_oos.jsonl", journal)
    _write_jsonl(out / "decisions.jsonl", train_rows + journal)
    (out / "diary.md").write_text(render_diary(report), encoding="utf-8")
    log(f"validate готов: вердикт {verdict.get('status')} "
        f"(edge_found={verdict.get('edge_found')}) за {elapsed} c")
    with (out / "run.log").open("a", encoding="utf-8") as fh:
        fh.write("\n".join(log_lines) + "\n")
    report["_log"] = log_lines
    return report


def run_learning_loop(**kwargs: Any) -> dict:
    """Полный цикл: train (выбор кандидата) → validate (один прогон на OOS)."""
    out = _out_path(kwargs.get("out_dir"))
    log_lines: list[str] = []
    train_report = _train_phase_impl(log_lines=log_lines, **kwargs)
    state = train_report.pop("_state")
    val_report = _validate_phase_impl(state, out_dir=out,
                                      bars_loader=kwargs.get("bars_loader"),
                                      resamples=kwargs.get("resamples"),
                                      force=True, log_print=kwargs.get("log_print", True),
                                      log_lines=log_lines)
    val_report["train"] = train_report["train"]
    val_report["_log"] = log_lines
    return val_report


# ── CLI ──────────────────────────────────────────────────────────────────────

def _print_train_summary(report: dict) -> None:
    meta = report.get("meta") or {}
    train = report.get("train") or {}
    mt = train.get("multiple_testing") or {}
    pbo = mt.get("pbo") or {}
    print(f"train: сессии={meta.get('train_sessions')} "
          f"({meta.get('train_sessions_by_tf')}); время {meta.get('train_sec')} c "
          f"(загрузка {meta.get('load_sec')} c)")
    print(f"испытаний: {len(train.get('tested') or [])}; кандидат: "
          f"{train.get('candidate_id')}; PBO={_fmt(pbo.get('pbo'))} "
          f"(blocks={pbo.get('blocks')}, T={pbo.get('T')}, N={pbo.get('N')})")
    for hid, m in (train.get("hypotheses") or {}).items():
        q = (mt.get("fdr_q") or {}).get(hid)
        dsr = (mt.get("dsr") or {}).get(hid)
        print(f"  {hid:<28} n={m.get('n', 0):>3} avg={_fmt(m.get('avg_r_net')):>7} "
              f"ci_low={_fmt(m.get('ci_low')):>7} q={_fmt(q, 4):>7} dsr={_fmt(dsr):>6}")


def _print_validation_summary(report: dict) -> None:
    meta = report.get("meta") or {}
    val = report.get("validation") or {}
    cm = val.get("candidate_metrics") or {}
    print(f"сессии: train={meta.get('train_sessions')} oos={meta.get('oos_sessions')}; "
          f"время {meta.get('elapsed_sec')} c (load {meta.get('load_sec')} / "
          f"train {meta.get('train_sec')} / oos {meta.get('oos_sec')})")
    print(f"кандидат: {val.get('candidate_id')} · OOS сессий: {val.get('sessions')} · "
          f"N испытаний: {val.get('n_trials')} · DSR: {_fmt(val.get('dsr'))}")
    print(f"OOS кандидат: n={cm.get('n')} hit={_fmt(cm.get('hit_rate'), 2)} "
          f"avg_net={_fmt(cm.get('avg_r_net'))} avg_gross={_fmt(cm.get('avg_r_gross'))} "
          f"cost={_fmt(cm.get('cost_r_avg'))} total={_fmt(cm.get('sum_r_net'))} "
          f"maxDD={_fmt(cm.get('max_dd_r'))} CI=[{_fmt(cm.get('ci_low'))}, "
          f"{_fmt(cm.get('ci_high'))}] p={_fmt(cm.get('p_value'), 4)}")
    for pid, m in (val.get("baselines") or {}).items():
        print(f"  baseline {pid:<12} n={m.get('n', 0):>3} "
              f"avg={_fmt(m.get('avg_r_net')):>7}")
    verdict = report.get("verdict") or {}
    print(f"вердикт: {verdict.get('status')} · edge_found={verdict.get('edge_found')}")
    print(verdict.get("text"))
    gates = report.get("gates") or {}
    if gates:
        failed = [k for k, g in gates.items() if not g.get("ok")]
        print("гейты: " + ("все пройдены" if not failed else "не пройдены: "
                           + ", ".join(failed)))


def _play(policy_spec: dict, symbol: str, tf: str, *, seed: int, max_bars: int,
          start_at: str | None, bars_loader: Callable[[str, str], list[dict]] | None,
          signal_cache: SignalCache | None = None) -> dict:
    loader = bars_loader or _default_bars_loader
    bars = loader(symbol, tf)
    attempts = 0
    res = None
    used_seed = int(seed)
    for attempt in range(8):
        used_seed = int(seed) + attempt
        res = run_session(policy_spec, symbol, tf, start_at_utc=start_at,
                          random_start=start_at is None, warmup_bars=replay.DEFAULT_WARMUP,
                          max_bars=max_bars, seed=used_seed, bars=bars,
                          signal_cache=signal_cache, split="play")
        attempts += 1
        if res["trades"] or policy_spec.get("kind") == "pass":
            break
    assert res is not None
    res["attempts"] = attempts
    res["seed_used"] = used_seed
    return res


def _print_play(res: dict, policy_spec: dict) -> None:
    print(f"Сессия: {res['symbol']} {res['tf']} · политика {policy_spec['id']} "
          f"({policy_spec.get('title')})")
    print(f"Старт {res['start_bar_utc']} · конец {res['end_bar_utc']} · "
          f"шагов {res['bars_stepped']} · попыток подбора {res.get('attempts')} "
          f"(seed {res.get('seed_used')})")
    print("Решения (видимые условия → действие):")
    decisions = res["decisions"]
    if not decisions:
        print("  (действий нет; пропуски: "
              + json.dumps(res["summary"].get("pass_reasons") or {}, ensure_ascii=False)
              + ")")
    for d in decisions:
        f = d.get("features") or {}
        ctx = (f"close={f.get('close')} hour={f.get('hour')} trend={f.get('trend')} "
               f"vol_rank={f.get('vol_rank')} atr%={f.get('atr_pct')}")
        if d.get("action") == "session_end":
            continue
        print(f"  [{d['ts_utc']}] {d['action']:<6} {ctx}")
        print(f"      {d.get('rationale')}")
    print("Сделки:")
    if not res["trades"]:
        print("  (сделок нет)")
    for t in res["trades"]:
        print(f"  {t['side']} вход {t['fill_utc']} @ {t['entry']} → выход "
              f"{t['exit_utc']} @ {t['exit_reason']} · R_net={t['r_net']} "
              f"(gross {t['r_gross']}, cost {t['cost_r']}, MFE {t['mfe_r']}, "
              f"MAE {t['mae_r']})")
    st = res["stats"]
    print(f"Итог: n={st['n']} hit={st['hit_rate']} avg_r_net={st['avg_r_net']} "
          f"sum_r={st['sum_r_net']} maxDD={st['max_dd_r']} "
          f"выходы={st['exit_reasons']}")


def _parse_csv(value: str) -> list[str]:
    return [s.strip() for s in str(value or "").split(",") if s.strip()]


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("run", "show", "train", "validate", "play"):
        cmd = argv[0]
        rest = argv[1:]
        if cmd == "show":
            parser = argparse.ArgumentParser(prog="replay_agent show")
            parser.add_argument("--out-dir", default=None)
            parser.add_argument("--json", action="store_true")
            args = parser.parse_args(rest)
            out = _out_path(args.out_dir)
            path = out / "report.json"
            if not path.is_file():
                path = out / "train_report.json"
            if not path.is_file():
                print(f"отчёт не найден в {out}")
                return 1
            report = json.loads(path.read_text(encoding="utf-8"))
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            elif report.get("validation"):
                _print_validation_summary(report)
            else:
                _print_train_summary(report)
            return 0
        if cmd == "run":
            parser = argparse.ArgumentParser(prog="replay_agent run")
            parser.add_argument("--symbols", default="")
            parser.add_argument("--tfs", default=",".join(DEFAULT_TFS))
            parser.add_argument("--train-per-tf", type=int, default=DEFAULT_TRAIN_PER_TF)
            parser.add_argument("--oos-per-tf", type=int, default=DEFAULT_OOS_PER_TF)
            parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
            parser.add_argument("--resamples", type=int, default=DEFAULT_RESAMPLES)
            parser.add_argument("--out-dir", default=None)
            parser.add_argument("--cache-dir", default=None)
            parser.add_argument("--quick", action="store_true")
            parser.add_argument("--json", action="store_true")
            args = parser.parse_args(rest)
            if args.cache_dir:
                os.environ[ENV_HYP_CACHE] = str(args.cache_dir)
            symbols = [s.upper() for s in _parse_csv(args.symbols)] or None
            tfs = [t.lower() for t in _parse_csv(args.tfs)] or None
            train_n, oos_n = int(args.train_per_tf), int(args.oos_per_tf)
            horizon = None
            if args.quick:
                train_n = min(train_n, 8)
                oos_n = min(oos_n, 5)
                horizon = {"15m": 40, "1h": 30, "4h": 24, "1d": 30}
            report = run_learning_loop(
                symbols=symbols, tfs=tfs, train_per_tf=train_n, oos_per_tf=oos_n,
                horizon_by_tf=horizon, out_dir=args.out_dir, seed=int(args.seed),
                resamples=int(args.resamples))
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                _print_validation_summary(report)
            return 0
        # train / validate / play subcommand style → переиспользуем флаговый парсер
        argv = ["--" + cmd] + rest
    parser = argparse.ArgumentParser(
        prog="replay_agent", description="Headless-агент на тренажёре liquidity-desk")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--train", action="store_true",
                       help="фаза обучения: train-сессии, анализ ошибок, гипотезы, state.json")
    group.add_argument("--validate", action="store_true",
                       help="финальный прогон кандидата на held-out OOS-сессиях")
    group.add_argument("--play", nargs=2, metavar=("SYMBOL", "TF"),
                       help="показательная сессия с печатью решений")
    parser.add_argument("--symbols", default="")
    parser.add_argument("--tfs", default=",".join(DEFAULT_TFS))
    parser.add_argument("--train-per-tf", type=int, default=DEFAULT_TRAIN_PER_TF)
    parser.add_argument("--oos-per-tf", type=int, default=DEFAULT_OOS_PER_TF)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--resamples", type=int, default=DEFAULT_RESAMPLES)
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--cache-dir", default=None)
    parser.add_argument("--policy", default=None, help="id политики для --play")
    parser.add_argument("--bars", type=int, default=None, help="баров в --play")
    parser.add_argument("--start-at", default=None, help="ISO-время старта --play")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args(argv)
    if args.cache_dir:
        os.environ[ENV_HYP_CACHE] = str(args.cache_dir)
    out = _out_path(args.out_dir)
    if args.train:
        symbols = [s.upper() for s in _parse_csv(args.symbols)] or None
        tfs = [t.lower() for t in _parse_csv(args.tfs)] or None
        train_n, oos_n = int(args.train_per_tf), int(args.oos_per_tf)
        horizon = None
        if args.quick:
            train_n = min(train_n, 8)
            oos_n = min(oos_n, 5)
            horizon = {"15m": 40, "1h": 30, "4h": 24, "1d": 30}
        report = _train_phase_impl(
            symbols=symbols, tfs=tfs, train_per_tf=train_n, oos_per_tf=oos_n,
            horizon_by_tf=horizon, out_dir=out, seed=int(args.seed),
            resamples=int(args.resamples))
        report.pop("_state", None)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            _print_train_summary(report)
            print(f"state сохранён: {out / 'state.json'}; дальше: --validate")
        return 0
    if args.validate:
        state_path = out / "state.json"
        if not state_path.is_file():
            print(f"state.json не найден в {out} — сначала запустите --train")
            return 1
        state = json.loads(state_path.read_text(encoding="utf-8"))
        try:
            report = _validate_phase_impl(state, out_dir=out,
                                          resamples=int(args.resamples),
                                          force=bool(args.force))
        except AlreadyValidatedError as exc:
            print(f"ошибка: {exc}")
            return 1
        except RuntimeError as exc:
            print(f"ошибка: {exc}")
            return 1
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            _print_validation_summary(report)
        return 0
    # --play
    symbol, tf = str(args.play[0]).upper(), str(args.play[1]).lower()
    state_path = out / "state.json"
    spec = None
    if args.policy:
        specs = list(HYPOTHESES) + list(DEFAULT_BASELINES)
        if state_path.is_file():
            state = json.loads(state_path.read_text(encoding="utf-8"))
            specs = list(state.get("tested_policies") or []) + specs
        spec = next((p for p in specs if p.get("id") == args.policy), None)
        if spec is None:
            print(f"политика не найдена: {args.policy}")
            return 1
    elif state_path.is_file():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        cid = state.get("candidate_id")
        spec = next((p for p in (state.get("tested_policies") or [])
                     if p.get("id") == cid), None)
    if spec is None:
        spec = ORB_POLICY if tf == "15m" else (
            D1_POLICY if tf == "1d" else next(
                (p for p in HYPOTHESES if p.get("tf") == tf), HYPOTHESES[0]))
    max_bars = int(args.bars if args.bars is not None else TF_HORIZON.get(tf, 64))
    res = _play(spec, symbol, tf, seed=int(args.seed), max_bars=max_bars,
                start_at=args.start_at, bars_loader=None)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        _print_play(res, spec)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
