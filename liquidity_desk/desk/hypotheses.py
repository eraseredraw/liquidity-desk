"""hypotheses.py — конвейер заранее объявленных гипотез: реестр → бэктест → гейты → вердикт.

Реестр — JSON-файлы hypotheses/<id>.json (схема hypotheses_v1). Движок
детерминированный и point-in-time: сигнал считается по закрытому бару t
(индикаторы/фильтры только по барам <= t), вход — по open бара t+1, грейдинг
stop-first (в одном баре стоп и цель → стоп; гэп за стоп/цель → цена open),
таймаут hold_bars — выход по close последнего удерживаемого бара. Исключение —
лимитные входы no_wick_retest: заявка ставится на open сигнального бара и
живёт window_hours (по умолчанию 24ч); исполнение по цене лимита при касании
(low <= limit для long, high >= limit для short), без улучшения на гэпе.
Новые примитивы видео-методов: входы no_wick_retest (свеча без тени на ведущей
стороне) и poc_retest (возврат к POC фиксированного окна [i-lookback, i-1] по
volume или TPO), стоп candle_extreme (экстремум сигнальной свечи + buffer_atr),
цель liquidity_extreme (прошлый экстремум за lookback баров до сигнала).
Claim-check «9 из 10 возврат к свече за сутки» — nowick_return_stats() /
claim_check_nowick() и CLI `claim-check`. Издержки:
execution=market — core.costs.cost_r (через desk.hypothesis_data, если модуль
есть, иначе core.costs напрямую); execution=maker_both — модель maker_both_v1
как в desk/experiments.py (0.5*spread + 0.5*commission + swap + slippage).

Метрики и гейты (единые для всего реестра):
- OOS — хронологический хвост 30% сделок гипотезы по времени сигнала;
- bootstrap 95% CI среднего net R (percentile, 2000 ресэмплов, фикс. seed);
- one-sided bootstrap p-value на avg_r_net > 0; BH-FDR q-value по всему реестру;
- DSR (Deflated Sharpe Ratio, Bailey & López de Prado 2014) по дневной матрице
  доходностей гипотез (net R по дню выхода, общие даты, нули в дни без сделок),
  N = число гипотез в реестре, V[SR] — дисперсия per-period Sharpe по столбцам;
- PBO — CSCV (Bailey et al. 2017) по той же матрице, S блоков (<=16), все
  гипотезы реестра как «испытания» (включая нулевые столбцы);
- устойчивость: число символов вселенной (10) с положительным суммарным net R
  (порог 6/10) и доля лет с положительным суммарным net R (порог >= 50% лет,
  в которых были сделки).

Вердикты: insufficient (n<30 или n_oos<20), candidate (n>=30, n_oos>=20,
avg_r_net>0, avg_r_net_oos>0, hit_rate>0, ci_low>0, q<=0.05, DSR>=0.95,
PBO<0.5, >=6/10 символов, >=50% лет), rejected (иначе).

Хранилище: var/desk_hypotheses.json (schema hypotheses_v1, атомарная запись).
Продвижение: promote(id) только для candidate → var/desk_hyp_forward.json;
форвардный paper-трекинг tick_forward() пишет сигналы/грейды в ОТДЕЛЬНЫЙ
var/desk_hyp_forward.jsonl (одна JSON-строка на уникальный сигнал, атомарная
перезапись, закрытые записи не перегрейдятся; прод-журнал
var/desk_predictions.jsonl, rulebook, accuracy, Telegram-алерты и дайджест не
затрагиваются).

CLI: python -m liquidity_desk.desk.hypotheses run [--registry hypotheses]
     [--symbols EURUSD,BTCUSD] [--json] [--offline] [--refresh]
     python -m liquidity_desk.desk.hypotheses claim-check [--tf 15m,1h]
     [--window-hours 24] [--json] [--offline]
     python -m liquidity_desk.desk.hypotheses list|show <id>|promote <id>|tick-forward
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
from typing import Any, Callable

import numpy as np
import pandas as pd

from liquidity_desk.desk.models import (
    TF_SECONDS, compute_known_at, finite, iso_utc, parse_iso, utc_now,
)

HERE = Path(__file__).resolve().parents[2]
DEFAULT_REGISTRY_DIR = HERE / "hypotheses"
DEFAULT_STORE = HERE / "var" / "desk_hypotheses.json"
DEFAULT_FORWARD = HERE / "var" / "desk_hyp_forward.json"
DEFAULT_FORWARD_JOURNAL = HERE / "var" / "desk_hyp_forward.jsonl"

ENV_REGISTRY_DIR = "LD_DESK_HYPOTHESES_DIR"
ENV_STORE = "LD_DESK_HYPOTHESES"
ENV_FORWARD = "LD_DESK_HYP_FORWARD"
ENV_FORWARD_JOURNAL = "LD_DESK_HYP_FORWARD_JOURNAL"
ENV_FORWARD_LOG_ALIAS = "LD_DESK_HYP_FORWARD_LOG"

SCHEMA_VERSION = "hypotheses_v1"
FORWARD_SCHEMA_VERSION = "hyp_forward_v1"

ID_RE = re.compile(r"^[a-z0-9_]{3,48}$")
FAMILIES = ("breakout", "pullback", "momentum", "compression",
            "vwap", "mean_reversion", "funding", "other")
HORIZONS = ("intraday", "swing")
TIMEFRAMES = ("15m", "1h", "4h", "1d")
DIRECTIONS = ("long", "short", "both")
EXECUTIONS = ("market", "maker_both")
ENTRY_TYPES = ("donchian_breakout", "ema_pullback", "momentum_continuation",
               "compression_breakout", "rsi_mean_reversion", "vwap_reclaim",
               "funding_extreme", "no_wick_retest", "poc_retest",
               "breakout_retest", "orb_breakout", "choch_fvg_fade",
               "sweep_continuation", "tsmom")
STOP_TYPES = ("atr_multiple", "swing_extreme", "fixed_pct", "candle_extreme")
TARGET_TYPES = ("r_multiple", "band_opposite", "liquidity_extreme", "none")
POC_METHODS = ("volume", "tpo")
SWEEP_REFS = ("asia_range", "prior_day")
LIMIT_ENTRY_TYPES = ("no_wick_retest", "breakout_retest", "choch_fvg_fade")
VOL_BUCKETS = ("low", "mid", "high")
TREND_FILTERS = ("with", "against")
SESSION_WINDOWS = {
    "london_setup": (2, 5), "london": (7, 10), "ny_overlap": (12, 15), "ny": (15, 17),
    "asia": (0, 7), "tokyo": (0, 7), "new_york": (13, 21), "pacific": (21, 24),
}

OOS_FRACTION = 0.3
MIN_N = 30
MIN_OOS_N = 20
FDR_Q = 0.05
DSR_MIN = 0.95
PBO_MAX = 0.5
PBO_BLOCKS = 16
SYMBOLS_POSITIVE_MIN = 6
YEARS_POSITIVE_MIN = 0.5
DEFAULT_RESAMPLES = 2000
DEFAULT_SEED = 20270101
EQUITY_MAX_POINTS = 200
EQUITY_SUMMARY_POINTS = 60
TRADES_STORED = 50
LATENCY_S = 5
FALLBACK_COST_R = 0.05
ANNUALIZATION_DAYS = 365

_N01 = NormalDist()
EULER_GAMMA = 0.5772156649015329

_FALLBACK_SYMBOLS = (
    "XAUUSD", "GBPUSD", "EURUSD", "GBPJPY", "DAX",
    "BTCUSD", "USDJPY", "AUDUSD", "EURJPY", "USDCHF",
)


def _universe() -> list[str]:
    try:
        from liquidity_desk.core.symbols import SYMBOLS
        if isinstance(SYMBOLS, dict) and SYMBOLS:
            return list(SYMBOLS.keys())
    except Exception:
        pass
    return list(_FALLBACK_SYMBOLS)


ALL_SYMBOLS = _universe()


class HypothesisRegistryError(ValueError):
    """Ошибка загрузки/валидации реестра гипотез (со списком проблем)."""

    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


# ── пути ─────────────────────────────────────────────────────────────────────

def _env_path(env_name: str, default: Path) -> Path:
    val = os.environ.get(env_name, "").strip()
    return Path(val) if val else default


def registry_dir(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    return _env_path(ENV_REGISTRY_DIR, DEFAULT_REGISTRY_DIR)


def store_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    return _env_path(ENV_STORE, DEFAULT_STORE)


def forward_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    return _env_path(ENV_FORWARD, DEFAULT_FORWARD)


def forward_journal_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    val = os.environ.get(ENV_FORWARD_JOURNAL, "").strip()
    if not val:
        val = os.environ.get(ENV_FORWARD_LOG_ALIAS, "").strip()
    return Path(val) if val else DEFAULT_FORWARD_JOURNAL


# ── реестр: валидация и нормализация ────────────────────────────────────────

def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _validate_params(kind: str, spec: dict, prefix: str, errors: list[str],
                     tf: str | None = None) -> None:
    if not isinstance(spec, dict):
        errors.append(f"{prefix}: должен быть объектом")
        return
    if kind == "entry":
        etype = spec.get("type")
        if etype not in ENTRY_TYPES:
            errors.append(f"{prefix}.type: неизвестный тип {etype!r} (допустимо: {', '.join(ENTRY_TYPES)})")
            return
        if etype == "donchian_breakout":
            lb = spec.get("lookback")
            if not _is_int(lb) or lb < 2:
                errors.append(f"{prefix}.lookback: нужно целое >= 2")
        elif etype == "ema_pullback":
            fast = spec.get("fast", 50)
            slow = spec.get("slow", 200)
            rsi_period = spec.get("rsi_period", 2)
            rsi_max = spec.get("rsi_max", 10)
            touch = spec.get("touch_ema", 20)
            for name, val, lo in (("fast", fast, 2), ("slow", slow, 2),
                                  ("rsi_period", rsi_period, 2), ("touch_ema", touch, 2)):
                if not _is_int(val) or val < lo:
                    errors.append(f"{prefix}.{name}: нужно целое >= {lo}")
            if _is_int(fast) and _is_int(slow) and fast >= slow:
                errors.append(f"{prefix}.fast: должен быть меньше slow")
            if not _is_num(rsi_max) or not (0 < float(rsi_max) <= 50):
                errors.append(f"{prefix}.rsi_max: нужно число в (0, 50]")
        elif etype == "momentum_continuation":
            lb = spec.get("lookback")
            if not _is_int(lb) or lb < 2:
                errors.append(f"{prefix}.lookback: нужно целое >= 2")
        elif etype == "tsmom":
            lb = spec.get("lookback")
            if not _is_int(lb) or not (2 <= lb <= 500):
                errors.append(f"{prefix}.lookback: нужно целое 2..500")
        elif etype == "compression_breakout":
            rb = spec.get("range_bars", 7)
            am = spec.get("atr_pctile_max", 25)
            lb = spec.get("lookback", 252)
            if not _is_int(rb) or rb < 2:
                errors.append(f"{prefix}.range_bars: нужно целое >= 2")
            if not _is_num(am) or not (0 < float(am) <= 100):
                errors.append(f"{prefix}.atr_pctile_max: нужно число в (0, 100]")
            if not _is_int(lb) or lb < 10:
                errors.append(f"{prefix}.lookback: нужно целое >= 10")
        elif etype == "rsi_mean_reversion":
            period = spec.get("period", 2)
            low = spec.get("low", 5)
            high = spec.get("high", 95)
            if not _is_int(period) or period < 2:
                errors.append(f"{prefix}.period: нужно целое >= 2")
            if not _is_num(low) or not _is_num(high) or not (0 < float(low) < float(high) < 100):
                errors.append(f"{prefix}.low/high: нужны числа 0 < low < high < 100")
        elif etype == "vwap_reclaim":
            anchor = spec.get("anchor_utc", "07:00")
            mvr = spec.get("min_volume_ratio", 0.8)
            if not isinstance(anchor, str) or not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", anchor):
                errors.append(f"{prefix}.anchor_utc: нужен формат HH:MM")
            if not _is_num(mvr) or not (0 <= float(mvr) <= 1):
                errors.append(f"{prefix}.min_volume_ratio: нужно число в [0, 1]")
            if tf is not None and tf not in ("15m", "1h"):
                errors.append(f"{prefix}: vwap_reclaim поддерживается только для tf 15m/1h")
        elif etype == "funding_extreme":
            wd = spec.get("window_days", 3)
            th = spec.get("threshold_pct", 0.05)
            if not _is_int(wd) or wd < 1:
                errors.append(f"{prefix}.window_days: нужно целое >= 1")
            if not _is_num(th) or float(th) <= 0:
                errors.append(f"{prefix}.threshold_pct: нужно число > 0")
        elif etype == "no_wick_retest":
            wh = spec.get("window_hours", 24)
            mwf = spec.get("max_wick_frac", 0.0)
            mba = spec.get("min_body_atr", 0.0)
            if not _is_int(wh) or not (1 <= wh <= 72):
                errors.append(f"{prefix}.window_hours: нужно целое 1..72")
            if not _is_num(mwf) or not (0.0 <= float(mwf) <= 0.5):
                errors.append(f"{prefix}.max_wick_frac: нужно число в [0, 0.5]")
            if not _is_num(mba) or not (0.0 <= float(mba) <= 5.0):
                errors.append(f"{prefix}.min_body_atr: нужно число в [0, 5]")
        elif etype == "poc_retest":
            method = spec.get("method", "volume")
            lb = spec.get("lookback", 20)
            bins = spec.get("bins", 50)
            if method not in POC_METHODS:
                errors.append(f"{prefix}.method: одно из {', '.join(POC_METHODS)}")
            if not _is_int(lb) or not (5 <= lb <= 200):
                errors.append(f"{prefix}.lookback: нужно целое 5..200")
            if not _is_int(bins) or not (10 <= bins <= 200):
                errors.append(f"{prefix}.bins: нужно целое 10..200")
        elif etype == "breakout_retest":
            lb = spec.get("lookback")
            wh = spec.get("window_hours", 12)
            if not _is_int(lb) or lb < 2:
                errors.append(f"{prefix}.lookback: нужно целое >= 2")
            if not _is_int(wh) or not (1 <= wh <= 72):
                errors.append(f"{prefix}.window_hours: нужно целое 1..72")
        elif etype == "orb_breakout":
            so = spec.get("session_open_utc", "07:00")
            or_bars = spec.get("or_bars", 4)
            nr_days = spec.get("nr_days", 4)
            if not isinstance(so, str) or not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", so):
                errors.append(f"{prefix}.session_open_utc: нужен формат HH:MM")
            if not _is_int(or_bars) or not (2 <= or_bars <= 12):
                errors.append(f"{prefix}.or_bars: нужно целое 2..12")
            if not _is_int(nr_days) or not (nr_days == 0 or 2 <= nr_days <= 30):
                errors.append(f"{prefix}.nr_days: нужно целое 0 или 2..30")
            if tf is not None and tf != "15m":
                errors.append(f"{prefix}: orb_breakout поддерживается только для tf 15m")
        elif etype == "choch_fvg_fade":
            pl = spec.get("pivot_left", 2)
            pr = spec.get("pivot_right", 2)
            mw = spec.get("max_wait_bars", 8)
            wh = spec.get("window_hours", 12)
            for name, val, lo, hi in (("pivot_left", pl, 1, 10), ("pivot_right", pr, 1, 10),
                                      ("max_wait_bars", mw, 1, 50), ("window_hours", wh, 1, 72)):
                if not _is_int(val) or not (lo <= val <= hi):
                    errors.append(f"{prefix}.{name}: нужно целое {lo}..{hi}")
            if tf is not None and tf not in ("15m", "1h"):
                errors.append(f"{prefix}: choch_fvg_fade поддерживается только для tf 15m/1h")
        elif etype == "sweep_continuation":
            ref = spec.get("ref", "asia_range")
            a_start = spec.get("asia_start", "00:00")
            a_end = spec.get("asia_end", "07:00")
            if ref not in SWEEP_REFS:
                errors.append(f"{prefix}.ref: одно из {', '.join(SWEEP_REFS)}")
            for name, val in (("asia_start", a_start), ("asia_end", a_end)):
                if not isinstance(val, str) or not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", val):
                    errors.append(f"{prefix}.{name}: нужен формат HH:MM")
            if isinstance(a_start, str) and isinstance(a_end, str) \
                    and re.match(r"^([01]\d|2[0-3]):[0-5]\d$", a_start) \
                    and re.match(r"^([01]\d|2[0-3]):[0-5]\d$", a_end) \
                    and _parse_hhmm(a_start) >= _parse_hhmm(a_end):
                errors.append(f"{prefix}: asia_start должен быть меньше asia_end")
            if tf is not None and tf not in ("15m", "1h"):
                errors.append(f"{prefix}: sweep_continuation поддерживается только для tf 15m/1h")
    elif kind == "stop":
        stype = spec.get("type")
        if stype not in STOP_TYPES:
            errors.append(f"{prefix}.type: неизвестный тип {stype!r} (допустимо: {', '.join(STOP_TYPES)})")
            return
        if stype == "atr_multiple":
            k = spec.get("k")
            period = spec.get("atr_period", 14)
            if not _is_num(k) or float(k) <= 0:
                errors.append(f"{prefix}.k: нужно число > 0")
            if not _is_int(period) or period < 2:
                errors.append(f"{prefix}.atr_period: нужно целое >= 2")
        elif stype == "swing_extreme":
            lb = spec.get("lookback")
            buf = spec.get("buffer_atr", 0.1)
            if not _is_int(lb) or lb < 2:
                errors.append(f"{prefix}.lookback: нужно целое >= 2")
            if not _is_num(buf) or float(buf) < 0:
                errors.append(f"{prefix}.buffer_atr: нужно число >= 0")
        elif stype == "fixed_pct":
            pct = spec.get("pct")
            if not _is_num(pct) or not (0 < float(pct) < 1):
                errors.append(f"{prefix}.pct: нужно число в (0, 1) — доля цены, 0.05 = 5%")
        elif stype == "candle_extreme":
            buf = spec.get("buffer_atr", 0.5)
            if not _is_num(buf) or not (0 < float(buf) <= 5.0):
                errors.append(f"{prefix}.buffer_atr: нужно число в (0, 5]")
    elif kind == "target":
        ttype = spec.get("type")
        if ttype not in TARGET_TYPES:
            errors.append(f"{prefix}.type: неизвестный тип {ttype!r} (допустимо: {', '.join(TARGET_TYPES)})")
            return
        if ttype == "r_multiple":
            r = spec.get("r")
            if not _is_num(r) or float(r) <= 0:
                errors.append(f"{prefix}.r: нужно число > 0")
        elif ttype == "band_opposite":
            lb = spec.get("lookback")
            if not _is_int(lb) or lb < 2:
                errors.append(f"{prefix}.lookback: нужно целое >= 2")
        elif ttype == "liquidity_extreme":
            lb = spec.get("lookback", 20)
            if not _is_int(lb) or not (2 <= lb <= 200):
                errors.append(f"{prefix}.lookback: нужно целое 2..200")
        elif ttype == "none":
            pass


def validate_hypothesis(raw: Any, filename: str | None = None) -> list[str]:
    """Список понятных ошибок схемы (пустой список = валидно)."""
    errors: list[str] = []
    if not isinstance(raw, dict):
        return ["определение гипотезы должно быть JSON-объектом"]
    hid = raw.get("id")
    if not isinstance(hid, str) or not ID_RE.match(hid):
        errors.append(f"id: {hid!r} не подходит под [a-z0-9_]{{3,48}}")
    elif filename is not None:
        stem = Path(filename).stem
        if hid != stem:
            errors.append(f"id: {hid!r} не совпадает с именем файла {stem!r}")
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        errors.append("title: непустая строка")
    if raw.get("family") not in FAMILIES:
        errors.append(f"family: одно из {', '.join(FAMILIES)}")
    if raw.get("horizon") not in HORIZONS:
        errors.append(f"horizon: одно из {', '.join(HORIZONS)}")
    tf = raw.get("tf")
    if tf not in TIMEFRAMES:
        errors.append(f"tf: одно из {', '.join(TIMEFRAMES)}")
    symbols = raw.get("symbols")
    if not isinstance(symbols, list) or not symbols:
        errors.append("symbols: непустой список или [\"ALL\"]")
    else:
        if not all(isinstance(s, str) and s.strip() for s in symbols):
            errors.append("symbols: только непустые строки")
        else:
            norm = [s.strip().upper() for s in symbols]
            if "ALL" in norm:
                if norm != ["ALL"]:
                    errors.append("symbols: \"ALL\" должен быть единственным элементом")
            else:
                unknown = sorted(set(norm) - set(ALL_SYMBOLS))
                if unknown:
                    errors.append(f"symbols: неизвестные символы {', '.join(unknown)}")
                if len(set(norm)) != len(norm):
                    errors.append("symbols: дубликаты")
    if raw.get("direction") not in DIRECTIONS:
        errors.append(f"direction: одно из {', '.join(DIRECTIONS)}")
    for key, kind in (("entry", "entry"), ("stop", "stop"), ("target", "target")):
        if key not in raw:
            errors.append(f"{key}: обязательное поле")
        else:
            _validate_params(kind, raw.get(key), key, errors,
                             tf=tf if isinstance(tf, str) else None)
    entry_raw = raw.get("entry") if isinstance(raw.get("entry"), dict) else {}
    etype_raw = entry_raw.get("type")
    vs = raw.get("vol_scaling")
    if etype_raw == "tsmom" and vs is None:
        errors.append("vol_scaling: обязательное поле для entry.type=tsmom")
    if vs is not None:
        if not isinstance(vs, dict):
            errors.append("vol_scaling: объект или null")
        else:
            extra_vs = sorted(set(vs) - {"vol_target", "ewma_com", "cap"})
            if extra_vs:
                errors.append(f"vol_scaling: неизвестные ключи {', '.join(extra_vs)}")
            vt = vs.get("vol_target")
            com = vs.get("ewma_com")
            cap = vs.get("cap")
            if not _is_num(vt) or not (0 < float(vt) <= 1):
                errors.append("vol_scaling.vol_target: нужно число в (0, 1]")
            if not _is_int(com) or not (2 <= com <= 1000):
                errors.append("vol_scaling.ewma_com: нужно целое 2..1000")
            if not _is_num(cap) or not (0 < float(cap) <= 10):
                errors.append("vol_scaling.cap: нужно число в (0, 10]")
            if etype_raw != "tsmom":
                errors.append("vol_scaling: поддерживается только для entry.type=tsmom")
    hold = raw.get("hold_bars")
    if not _is_int(hold) or hold < 1:
        errors.append("hold_bars: целое >= 1")
    execution = raw.get("execution", "market")
    if execution not in EXECUTIONS:
        errors.append(f"execution: одно из {', '.join(EXECUTIONS)}")
    filters = raw.get("filters")
    if filters is not None:
        if not isinstance(filters, dict):
            errors.append("filters: объект или null")
        else:
            allowed = {"session", "vol_bucket", "trend", "hour_utc", "dow"}
            extra = sorted(set(filters) - allowed)
            if extra:
                errors.append(f"filters: неизвестные ключи {', '.join(extra)}")
            sess = filters.get("session")
            if sess is not None:
                if not isinstance(sess, list) or not sess or not all(
                        isinstance(x, str) and x in SESSION_WINDOWS for x in sess):
                    errors.append(
                        "filters.session: список из " + ", ".join(sorted(SESSION_WINDOWS)))
            vb = filters.get("vol_bucket")
            if vb is not None and vb not in VOL_BUCKETS:
                errors.append(f"filters.vol_bucket: одно из {', '.join(VOL_BUCKETS)}")
            tr = filters.get("trend")
            if tr is not None and tr not in TREND_FILTERS:
                errors.append(f"filters.trend: одно из {', '.join(TREND_FILTERS)}")
            hours = filters.get("hour_utc")
            if hours is not None:
                if not isinstance(hours, list) or not all(
                        _is_int(h) and 0 <= h <= 23 for h in hours):
                    errors.append("filters.hour_utc: список целых 0..23")
            dow = filters.get("dow")
            if dow is not None:
                if not isinstance(dow, list) or not all(
                        _is_int(d) and 1 <= d <= 7 for d in dow):
                    errors.append("filters.dow: список целых 1..7 (1=Пн)")
    be = raw.get("breakeven")
    if be is not None:
        if not isinstance(be, dict):
            errors.append("breakeven: объект или null")
        else:
            extra = sorted(set(be) - {"at_r", "offset_r"})
            if extra:
                errors.append(f"breakeven: неизвестные ключи {', '.join(extra)}")
            at_r = be.get("at_r", 0.5)
            off = be.get("offset_r", 0.0)
            if not _is_num(at_r) or not (0.05 <= float(at_r) <= 10.0):
                errors.append("breakeven.at_r: нужно число в [0.05, 10]")
            if not _is_num(off) or not (0.0 <= float(off) <= 5.0):
                errors.append("breakeven.offset_r: нужно число в [0, 5]")
            if _is_num(at_r) and _is_num(off) and float(off) >= float(at_r):
                errors.append("breakeven.offset_r: должен быть меньше at_r")
    notes = raw.get("notes")
    if notes is not None and not isinstance(notes, str):
        errors.append("notes: строка")
    reg = raw.get("registered_at")
    if reg is not None:
        if not isinstance(reg, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", reg):
            errors.append("registered_at: формат YYYY-MM-DD")
    return errors


def _normalize_definition(raw: dict) -> dict:
    """Копия определения с применёнными дефолтами (движок видит полную схему)."""
    out = json.loads(json.dumps(raw, ensure_ascii=False))
    out["symbols"] = [str(s).strip().upper() for s in out["symbols"]]
    out.setdefault("execution", "market")
    out.setdefault("notes", "")
    out.setdefault("breakeven", None)
    out.setdefault("vol_scaling", None)
    filters = dict(out.get("filters") or {})
    for key in ("session", "vol_bucket", "trend", "hour_utc", "dow"):
        filters.setdefault(key, None)
    out["filters"] = filters
    entry = out["entry"]
    etype = entry["type"]
    defaults = {
        "ema_pullback": {"fast": 50, "slow": 200, "rsi_period": 2,
                         "rsi_max": 10, "touch_ema": 20},
        "compression_breakout": {"range_bars": 7, "atr_pctile_max": 25, "lookback": 252},
        "rsi_mean_reversion": {"period": 2, "low": 5, "high": 95},
        "vwap_reclaim": {"anchor_utc": "07:00", "min_volume_ratio": 0.8},
        "funding_extreme": {"window_days": 3, "threshold_pct": 0.05},
        "no_wick_retest": {"window_hours": 24, "max_wick_frac": 0.0, "min_body_atr": 0.0},
        "poc_retest": {"method": "volume", "lookback": 20, "bins": 50},
        "breakout_retest": {"lookback": 20, "window_hours": 12},
        "orb_breakout": {"session_open_utc": "07:00", "or_bars": 4, "nr_days": 4},
        "choch_fvg_fade": {"pivot_left": 2, "pivot_right": 2,
                           "max_wait_bars": 8, "window_hours": 12},
        "sweep_continuation": {"ref": "asia_range", "asia_start": "00:00",
                               "asia_end": "07:00"},
    }.get(etype, {})
    for k, v in defaults.items():
        entry.setdefault(k, v)
    stop = out["stop"]
    if stop["type"] == "atr_multiple":
        stop.setdefault("atr_period", 14)
    elif stop["type"] == "swing_extreme":
        stop.setdefault("buffer_atr", 0.1)
    elif stop["type"] == "candle_extreme":
        stop.setdefault("buffer_atr", 0.5)
    target = out["target"]
    if target["type"] == "liquidity_extreme":
        target.setdefault("lookback", 20)
    return out


def load_registry(path: str | Path | None = None, *, strict: bool = True) -> list[dict]:
    """Загрузить и провалидировать все hypotheses/*.json (каталога нет → [])."""
    root = registry_dir(path)
    if not root.is_dir():
        return []
    files = sorted(p for p in root.glob("*.json") if p.is_file())
    errors: list[str] = []
    defs: list[dict] = []
    for file in files:
        try:
            raw = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            errors.append(f"{file.name}: не удалось прочитать JSON: {exc}")
            continue
        problems = validate_hypothesis(raw, filename=file.name)
        if problems:
            errors.extend(f"{file.name}: {p}" for p in problems)
            continue
        defs.append(_normalize_definition(raw))
    if errors and strict:
        raise HypothesisRegistryError(errors)
    defs.sort(key=lambda d: str(d["id"]))
    return defs


def registry_hash(defs: list[dict]) -> str:
    canonical = json.dumps(
        sorted(defs, key=lambda d: str(d["id"])),
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ── данные: ленивый слой desk.hypothesis_data + фолбэк ──────────────────────

def _hypothesis_data_module():
    try:
        from liquidity_desk.desk import hypothesis_data as hd
        return hd
    except Exception:
        return None


def _normalize_bars(rows: Any, tf: str, *, now: Any = None) -> list[dict]:
    """Гигиена баров: UTC-секунды, сортировка, дубли, OHLC, только закрытые."""
    tf_l = str(tf or "").lower()
    tf_sec = TF_SECONDS.get(tf_l, 900)
    now_ts = None
    if now is not None:
        dt = utc_now(now)
        now_ts = dt.timestamp() - LATENCY_S
    by_time: dict[int, dict] = {}
    if not isinstance(rows, (list, tuple)):
        return []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            t = row.get("time", row.get("ts"))
            if isinstance(t, str):
                dt = parse_iso(t)
                t = dt.timestamp() if dt else None
            t = float(t)
            if not math.isfinite(t):
                continue
            if t > 1e11:  # миллисекунды
                t = t / 1000.0
            ti = int(round(t))
            o = float(row["open"]); h = float(row["high"])
            l = float(row["low"]); c = float(row["close"])
            v = float(row.get("volume") or 0.0)
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(x) for x in (o, h, l, c, v)):
            continue
        if o <= 0 or h <= 0 or l <= 0 or c <= 0:
            continue
        if h < max(o, c) or l > min(o, c) or h < l:
            continue
        if now_ts is not None and ti + tf_sec > now_ts:
            continue
        by_time[ti] = {"time": ti, "open": o, "high": h, "low": l,
                       "close": c, "volume": max(0.0, v)}
    return [by_time[t] for t in sorted(by_time)]


def _aggregate_h4(h1_bars: list[dict]) -> list[dict]:
    buckets: dict[int, dict] = {}
    for b in h1_bars:
        t = int(b["time"])
        bt = (t // 14400) * 14400
        cur = buckets.get(bt)
        if cur is None:
            buckets[bt] = {"time": bt, "open": b["open"], "high": b["high"],
                           "low": b["low"], "close": b["close"], "volume": b["volume"]}
        else:
            cur["high"] = max(cur["high"], b["high"])
            cur["low"] = min(cur["low"], b["low"])
            cur["close"] = b["close"]
            cur["volume"] += b["volume"]
    return [buckets[t] for t in sorted(buckets)]


def load_hyp_bars(symbol: str, tf: str, *, allow_network: bool = False,
                  refresh: bool = False, now: Any = None) -> list[dict]:
    """Бары для движка: hypothesis_data.load_bars (если есть), иначе context/кэш."""
    sym = str(symbol).upper()
    tf_l = str(tf).lower()
    hd = _hypothesis_data_module()
    if hd is not None and callable(getattr(hd, "load_bars", None)):
        try:
            kwargs: dict[str, Any] = {"allow_network": allow_network, "refresh": refresh}
            if now is not None:
                kwargs["now"] = now
            try:
                rows = hd.load_bars(sym, tf_l, **kwargs)
            except TypeError:
                rows = hd.load_bars(sym, tf_l, allow_network=allow_network,
                                    refresh=refresh)
            bars = _normalize_bars(rows, tf_l, now=now)
            if bars:
                return bars
        except Exception:
            pass
    try:
        from liquidity_desk.desk import context as context_mod
        if tf_l == "4h":
            h1 = context_mod.load_bars(sym, "1h", allow_network=allow_network,
                                       now=now).get("bars") or []
            return _normalize_bars(_aggregate_h4(_normalize_bars(h1, "1h")), tf_l, now=now)
        rows = context_mod.load_bars(sym, tf_l, allow_network=allow_network,
                                     now=now).get("bars") or []
        return _normalize_bars(rows, tf_l, now=now)
    except Exception:
        return []


def load_funding(symbol: str, *, allow_network: bool = True) -> list[dict]:
    hd = _hypothesis_data_module()
    if hd is not None and callable(getattr(hd, "funding_history", None)):
        try:
            try:
                rows = hd.funding_history(str(symbol).upper(), days=365,
                                          allow_network=allow_network)
            except TypeError:
                rows = hd.funding_history(str(symbol).upper(), days=365)
            out = []
            for row in rows or []:
                try:
                    out.append({"time": float(row["time"]), "rate": float(row["rate"])})
                except (KeyError, TypeError, ValueError):
                    continue
            out.sort(key=lambda r: r["time"])
            return out
        except Exception:
            return []
    return []


def default_trade_cost(symbol: str, entry: float, stop: float, days: float,
                       execution: str = "market", *, cost_fn=None) -> dict:
    """Издержки сделки в R: market (core.costs) или maker_both (maker_both_v1)."""
    if cost_fn is not None:
        res = cost_fn(symbol, entry, stop, days, execution)
        if isinstance(res, dict):
            out = dict(res)
            out["cost_r"] = float(out.get("cost_r") or 0.0)
            out.setdefault("cost_model", "custom")
            out.setdefault("measured", bool(out.get("measured")))
            out.setdefault("source", str(out.get("source") or "custom"))
            return out
        return {"cost_r": float(res), "cost_model": "custom", "measured": False,
                "source": "custom", "total_pct": None}
    risk = abs(float(entry) - float(stop))
    days_f = max(0.0, float(days or 0.0))
    if execution == "maker_both":
        try:
            from liquidity_desk.core.costs import symbol_costs
            c = symbol_costs(symbol)
            spread = float(c.get("spread_pct") or 0.0)
            commission = float(c.get("commission_pct") or 0.0)
            swap = float(c.get("swap_pct_per_day") or 0.0) * days_f
            slippage = float(c.get("slippage_pct") or 0.0)
            total_pct = max(0.0, 0.5 * spread + 0.5 * commission + swap + slippage)
            cost_r = abs(float(entry)) * total_pct / risk if risk > 0 else 0.0
            source = str(c.get("source") or "assumption")
            return {"cost_r": cost_r, "total_pct": total_pct,
                    "measured": bool(c.get("measured")),
                    "source": f"maker_both_v1:{source}", "cost_model": "maker_both_v1"}
        except Exception:
            return {"cost_r": FALLBACK_COST_R, "total_pct": 0.0, "measured": False,
                    "source": "maker_both_v1:assumption-fallback",
                    "cost_model": "maker_both_v1"}
    hd = _hypothesis_data_module()
    if hd is not None and callable(getattr(hd, "hypothesis_cost_r", None)):
        try:
            res = hd.hypothesis_cost_r(symbol, entry, stop, days=days_f)
            return {"cost_r": float(res["cost_r"]), "total_pct": res.get("total_pct"),
                    "measured": bool(res.get("measured")),
                    "source": f"market:{res.get('source', 'assumption')}",
                    "cost_model": "market"}
        except Exception:
            pass
    try:
        from liquidity_desk.core.costs import cost_r as core_cost_r
        res = core_cost_r(symbol, entry, stop, days=days_f)
        return {"cost_r": float(res["cost_r"]), "total_pct": res.get("total_pct"),
                "measured": bool(res.get("measured")),
                "source": f"market:{res.get('source', 'assumption')}",
                "cost_model": "market"}
    except Exception:
        return {"cost_r": FALLBACK_COST_R, "total_pct": 0.0, "measured": False,
                "source": "market:assumption-fallback", "cost_model": "market"}


# ── индикаторы (все причинные: только бары <= t) ────────────────────────────

def _atr_wilder(high: pd.Series, low: pd.Series, close: pd.Series,
                period: int = 14) -> np.ndarray:
    prev_c = close.shift(1)
    tr = pd.concat([high - low, (high - prev_c).abs(), (low - prev_c).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean().to_numpy(dtype=float)


def _ema_series(close: pd.Series, span: int) -> np.ndarray:
    return close.ewm(span=span, adjust=False, min_periods=span).mean().to_numpy(dtype=float)


def _rsi_wilder(close: pd.Series, period: int = 2) -> np.ndarray:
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
    return rsi.to_numpy(dtype=float)


def prepare_bars(bars: list[dict], tf: str) -> dict:
    """Массивы баров + базовые индикаторы; кэш производных в prep['cache']."""
    tf_l = str(tf).lower()
    tf_sec = TF_SECONDS.get(tf_l, 900)
    clean = _normalize_bars(bars, tf_l)
    n = len(clean)
    prep: dict[str, Any] = {
        "tf": tf_l, "tf_sec": tf_sec, "n": n, "cache": {},
        "times": np.array([b["time"] for b in clean], dtype=np.int64) if n else np.zeros(0, dtype=np.int64),
        "o": np.array([b["open"] for b in clean], dtype=float) if n else np.zeros(0),
        "h": np.array([b["high"] for b in clean], dtype=float) if n else np.zeros(0),
        "l": np.array([b["low"] for b in clean], dtype=float) if n else np.zeros(0),
        "c": np.array([b["close"] for b in clean], dtype=float) if n else np.zeros(0),
        "v": np.array([b["volume"] for b in clean], dtype=float) if n else np.zeros(0),
    }
    if n:
        close_s = pd.Series(prep["c"])
        high_s = pd.Series(prep["h"])
        low_s = pd.Series(prep["l"])
        prep["close_s"] = close_s
        prep["high_s"] = high_s
        prep["low_s"] = low_s
        prep["range_s"] = high_s - low_s
        prep["atr14"] = _atr_wilder(high_s, low_s, close_s, 14)
        prep["ema20"] = _ema_series(close_s, 20)
        prep["ema50"] = _ema_series(close_s, 50)
        prep["ema200"] = _ema_series(close_s, 200)
        prep["rsi2"] = _rsi_wilder(close_s, 2)
        with np.errstate(divide="ignore", invalid="ignore"):
            atr_pct = prep["atr14"] / prep["c"]
        prep["atr_pct_rank"] = pd.Series(atr_pct).rolling(252, min_periods=60).rank(
            pct=True).to_numpy(dtype=float)
    return prep


def _cached(prep: dict, key: tuple, fn: Callable[[], Any]) -> Any:
    cache = prep["cache"]
    if key not in cache:
        cache[key] = fn()
    return cache[key]


def _get_ema(prep: dict, span: int) -> np.ndarray:
    span = int(span)
    if span == 20:
        return prep["ema20"]
    if span == 50:
        return prep["ema50"]
    if span == 200:
        return prep["ema200"]
    return _cached(prep, ("ema", span),
                   lambda: _ema_series(prep["close_s"], span))


def _get_rsi(prep: dict, period: int) -> np.ndarray:
    period = int(period)
    if period == 2:
        return prep["rsi2"]
    return _cached(prep, ("rsi", period),
                   lambda: _rsi_wilder(prep["close_s"], period))


def _get_atr(prep: dict, period: int) -> np.ndarray:
    period = int(period)
    if period == 14:
        return prep["atr14"]
    return _cached(prep, ("atr", period),
                   lambda: _atr_wilder(prep["high_s"], prep["low_s"], prep["close_s"], period))


def _prior_high(prep: dict, lookback: int) -> np.ndarray:
    lb = int(lookback)
    return _cached(prep, ("prior_high", lb), lambda: prep["high_s"].shift(1).rolling(
        lb, min_periods=lb).max().to_numpy(dtype=float))


def _prior_low(prep: dict, lookback: int) -> np.ndarray:
    lb = int(lookback)
    return _cached(prep, ("prior_low", lb), lambda: prep["low_s"].shift(1).rolling(
        lb, min_periods=lb).min().to_numpy(dtype=float))


def _roll_high(prep: dict, lookback: int) -> np.ndarray:
    lb = int(lookback)
    return _cached(prep, ("roll_high", lb), lambda: prep["high_s"].rolling(
        lb, min_periods=lb).max().to_numpy(dtype=float))


def _roll_low(prep: dict, lookback: int) -> np.ndarray:
    lb = int(lookback)
    return _cached(prep, ("roll_low", lb), lambda: prep["low_s"].rolling(
        lb, min_periods=lb).min().to_numpy(dtype=float))


def _range_min_prev(prep: dict, range_bars: int) -> np.ndarray:
    rb = int(range_bars)
    def _calc():
        shifted = prep["range_s"].shift(1)
        return shifted.rolling(rb, min_periods=rb).min().to_numpy(dtype=float)
    return _cached(prep, ("range_min_prev", rb), _calc)


def _atr_pct_rank(prep: dict, lookback: int) -> np.ndarray:
    lb = int(lookback)
    if lb == 252:
        return prep["atr_pct_rank"]
    def _calc():
        with np.errstate(divide="ignore", invalid="ignore"):
            atr_pct = prep["atr14"] / prep["c"]
        minp = max(20, min(lb, 60))
        return pd.Series(atr_pct).rolling(lb, min_periods=minp).rank(
            pct=True).to_numpy(dtype=float)
    return _cached(prep, ("atr_pct_rank", lb), _calc)


def _vol_scale_series(prep: dict, defn: dict) -> np.ndarray | None:
    """Vol-target weight per bar: min(target_vol / EWMA_vol_ann, cap), point-in-time.

    EWMA of squared log returns with center-of-mass ``ewma_com`` (min_periods =
    com), annualized by calendar bars (365 * 86400 / tf_sec, e.g. 8760 for H1).
    Returns None when the definition has no ``vol_scaling``.
    """
    vs = defn.get("vol_scaling")
    if not isinstance(vs, dict):
        return None
    target = float(vs.get("vol_target", 0.10))
    com = int(vs.get("ewma_com", 60))
    cap = float(vs.get("cap", 2.0))
    key = ("vol_scale", target, com, cap)

    def _calc() -> np.ndarray:
        n = int(prep["n"])
        if n == 0:
            return np.zeros(0, dtype=float)
        c = prep["c"]
        with np.errstate(divide="ignore", invalid="ignore"):
            lr = np.log(c[1:] / c[:-1])
        sq = pd.Series(np.concatenate([[np.nan], lr ** 2]))
        var = sq.ewm(com=com, adjust=False, min_periods=com).mean().to_numpy(dtype=float)
        ppy = 365.0 * 86400.0 / float(prep["tf_sec"])
        vol = np.sqrt(var * ppy)
        w = np.zeros(n, dtype=float)
        ok = np.isfinite(vol) & (vol > 0)
        if target > 0 and cap > 0:
            w[ok] = np.minimum(target / vol[ok], cap)
        return w

    return _cached(prep, key, _calc)


def _parse_hhmm(text: str) -> int:
    hh, mm = str(text).split(":")
    return int(hh) * 3600 + int(mm) * 60


def _get_vwap(prep: dict, anchor_sec: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Сессионный VWAP от anchor_utc (сброс раз в сутки), покрытие объёма, бары сессии."""
    def _calc():
        n = prep["n"]
        times = prep["times"]
        h, l, c, v = prep["h"], prep["l"], prep["c"], prep["v"]
        vwap = np.full(n, np.nan)
        coverage = np.zeros(n)
        session_bars = np.zeros(n, dtype=np.int64)
        cum_pv = cum_v = 0.0
        session_start = None
        sb = 0
        nz = 0
        for i in range(n):
            t = int(times[i])
            day, tod = divmod(t, 86400)
            start = (day * 86400 + anchor_sec) if tod >= anchor_sec else ((day - 1) * 86400 + anchor_sec)
            if session_start != start:
                session_start = start
                cum_pv = cum_v = 0.0
                sb = 0
            vol = float(v[i]) if np.isfinite(v[i]) and v[i] > 0 else 0.0
            if vol > 0:
                nz += 1
            typical = (float(h[i]) + float(l[i]) + float(c[i])) / 3.0
            cum_pv += typical * vol
            cum_v += vol
            sb += 1
            session_bars[i] = sb
            coverage[i] = nz / (i + 1)
            if sb >= 4 and cum_v > 0:
                vwap[i] = cum_pv / cum_v
        return vwap, coverage, session_bars
    return _cached(prep, ("vwap", int(anchor_sec)), _calc)


def _poc_series(prep: dict, method: str, lookback: int, bins: int = 50) -> np.ndarray:
    """POC фиксированного окна [i-lookback, i-1] для каждого бара i (point-in-time).

    method="volume" — профиль по объёму (бары с volume<=0 не участвуют; окно без
    объёма → NaN, без подмены на TPO). method="tpo" — time-price opportunity:
    каждый бар окна даёт 1 единицу времени, равномерно распределённую по бинам,
    которые пересекает его диапазон [low, high]. POC — центр бина с максимумом;
    при равенстве выбирается бин ближе к середине диапазона окна.
    """
    method = str(method)
    lb = int(lookback)
    nb = int(bins)

    def _calc():
        n = prep["n"]
        h = prep["h"]
        l = prep["l"]
        v = prep["v"]
        out = np.full(n, np.nan)
        for i in range(lb, n):
            lo = l[i - lb:i]
            hi = h[i - lb:i]
            pmin = float(lo.min())
            pmax = float(hi.max())
            if not (np.isfinite(pmin) and np.isfinite(pmax) and pmax > pmin):
                continue
            if method == "volume":
                vols = v[i - lb:i]
                if not np.any(np.isfinite(vols) & (vols > 0)):
                    continue
                weights = np.where(np.isfinite(vols) & (vols > 0), vols, 0.0)
            else:
                weights = np.ones(lb, dtype=float)
            width = (pmax - pmin) / nb
            profile = np.zeros(nb, dtype=float)
            for k in range(lb):
                w = float(weights[k])
                if w <= 0:
                    continue
                b0 = int((float(lo[k]) - pmin) / width)
                b1 = int((float(hi[k]) - pmin) / width)
                b0 = min(max(b0, 0), nb - 1)
                b1 = min(max(b1, 0), nb - 1)
                if b1 < b0:
                    b0, b1 = b1, b0
                profile[b0:b1 + 1] += w / (b1 - b0 + 1)
            mx = float(profile.max())
            if mx <= 0:
                continue
            best = np.flatnonzero(profile >= mx * (1.0 - 1e-12))
            mid = (nb - 1) / 2.0
            j = int(best[np.argmin(np.abs(best - mid))])
            out[i] = pmin + (j + 0.5) * width
        return out

    return _cached(prep, ("poc", method, lb, nb), _calc)


# ── MQL/ICT-примитивы: дневные диапазоны, ORB, CHoCH+FVG, sweep ─────────────

def _day_range_map(prep: dict) -> dict[int, tuple[float, float, float]]:
    """Дневные high/low/range по UTC-дням (используются только завершённые дни)."""
    def _calc():
        times = prep["times"]
        h = prep["h"]
        l = prep["l"]
        out: dict[int, tuple[float, float, float]] = {}
        for i in range(prep["n"]):
            d = int(times[i]) // 86400
            hi = float(h[i])
            lo = float(l[i])
            if d not in out:
                out[d] = (hi, lo, hi - lo)
            else:
                ph, pl, _ = out[d]
                nh = hi if hi > ph else ph
                nl = lo if lo < pl else pl
                out[d] = (nh, nl, nh - nl)
        return out
    return _cached(prep, ("day_range_map",), _calc)


def _prior_day_ids(prep: dict, day: int, count: int) -> list[int]:
    days = sorted(d for d in _day_range_map(prep) if d < day)
    return days[-count:] if count > 0 else []


def _nr_day_ok(prep: dict, day: int, nr_days: int) -> bool:
    """NR-N: диапазон предыдущего торгового дня — минимальный из последних N."""
    if nr_days <= 1:
        return True
    days = _prior_day_ids(prep, day, nr_days)
    if len(days) < nr_days:
        return False
    ranges = _day_range_map(prep)
    last = ranges[days[-1]][2]
    others = [ranges[d][2] for d in days[:-1]]
    return last <= min(others)


def _orb_signal_arrays(prep: dict, entry: dict) -> np.ndarray:
    """ORB M15: opening range = первые or_bars баров после session_open_utc;
    первый close за границей ORB даёт сигнал (с фильтром NR-N по прошлым дням)."""
    def _calc():
        n = prep["n"]
        times = prep["times"]
        h = prep["h"]
        l = prep["l"]
        c = prep["c"]
        side = np.zeros(n, dtype=int)
        tf_sec = int(prep["tf_sec"])
        if n == 0 or tf_sec <= 0:
            return side
        open_sec = _parse_hhmm(entry.get("session_open_utc", "07:00"))
        or_bars = int(entry.get("or_bars", 4))
        nr_days = int(entry.get("nr_days", 0))
        time_to_idx = {int(times[i]): i for i in range(n)}
        for d in sorted(_day_range_map(prep)):
            if not _nr_day_ok(prep, d, nr_days):
                continue
            s_time = d * 86400 + open_sec
            s = time_to_idx.get(s_time)
            if s is None:
                continue
            ok = True
            for k in range(or_bars):
                if s + k >= n or int(times[s + k]) != s_time + k * tf_sec:
                    ok = False
                    break
            if not ok:
                continue
            or_high = float(np.max(h[s:s + or_bars]))
            or_low = float(np.min(l[s:s + or_bars]))
            for j in range(s + or_bars, n):
                if int(times[j]) // 86400 != d:
                    break
                if float(c[j]) > or_high:
                    side[j] = 1
                    break
                if float(c[j]) < or_low:
                    side[j] = -1
                    break
        return side
    key = ("orb", str(entry.get("session_open_utc", "07:00")),
           int(entry.get("or_bars", 4)), int(entry.get("nr_days", 0)))
    return _cached(prep, key, _calc)


def _sweep_signal_arrays(prep: dict, entry: dict) -> np.ndarray:
    """Sweep continuation: снятие экстремума (Asia range или прошлый день) и
    закрытие за ним в сторону снятия; первый такой бар дня."""
    def _calc():
        n = prep["n"]
        times = prep["times"]
        h = prep["h"]
        l = prep["l"]
        c = prep["c"]
        side = np.zeros(n, dtype=int)
        ref = str(entry.get("ref", "asia_range"))
        asia_start = _parse_hhmm(entry.get("asia_start", "00:00"))
        asia_end = _parse_hhmm(entry.get("asia_end", "07:00"))
        ranges = _day_range_map(prep)
        days = sorted(ranges)
        asia_cache: dict[int, tuple[float, float] | None] = {}
        fired: set[int] = set()
        for i in range(n):
            if i < 1:
                continue
            d = int(times[i]) // 86400
            t_sec = int(times[i]) % 86400
            if d in fired:
                continue
            if ref == "asia_range":
                if t_sec < asia_end:
                    continue
                if d not in asia_cache:
                    hi = -np.inf
                    lo = np.inf
                    found = False
                    for j in range(i - 1, -1, -1):
                        if int(times[j]) // 86400 != d:
                            break
                        ts = int(times[j]) % 86400
                        if ts < asia_start:
                            break
                        if ts < asia_end:
                            hi = max(hi, float(h[j]))
                            lo = min(lo, float(l[j]))
                            found = True
                    asia_cache[d] = (hi, lo) if found else None
                val = asia_cache[d]
                if val is None:
                    continue
                ref_high, ref_low = val
            else:
                prev = [x for x in days if x < d]
                if not prev:
                    continue
                ref_high, ref_low, _ = ranges[prev[-1]]
            prev_c = float(c[i - 1])
            if float(h[i]) > ref_high and float(c[i]) > ref_high and prev_c <= ref_high:
                side[i] = 1
                fired.add(d)
            elif float(l[i]) < ref_low and float(c[i]) < ref_low and prev_c >= ref_low:
                side[i] = -1
                fired.add(d)
        return side
    key = ("sweep", str(entry.get("ref", "asia_range")),
           str(entry.get("asia_start", "00:00")), str(entry.get("asia_end", "07:00")))
    return _cached(prep, key, _calc)


def _choch_fvg_arrays(prep: dict, entry: dict) -> tuple[np.ndarray, np.ndarray]:
    """CHoCH + FVG fade (point-in-time): swing-пивоты fractal pl/pr
    подтверждаются через pr баров; CHoCH — пробой последнего подтверждённого
    swing-экстремума; после CHoCH ищем первый FVG в ту же сторону и ставим
    лимит на ближнюю к цене границу гэпа (low[f] для long, high[f] для short)."""
    def _calc():
        n = prep["n"]
        h = prep["h"]
        l = prep["l"]
        c = prep["c"]
        side = np.zeros(n, dtype=int)
        limit = np.full(n, np.nan)
        pl = int(entry.get("pivot_left", 2))
        pr = int(entry.get("pivot_right", 2))
        max_wait = int(entry.get("max_wait_bars", 8))
        last_sh = float("nan")
        last_sl = float("nan")
        bias = 0
        choch_bar = -10**9
        fvg_done = False
        for i in range(n):
            if i >= 1 and np.isfinite(last_sh) and c[i] > last_sh and c[i - 1] <= last_sh:
                bias = 1
                choch_bar = i
                fvg_done = False
            elif i >= 1 and np.isfinite(last_sl) and c[i] < last_sl and c[i - 1] >= last_sl:
                bias = -1
                choch_bar = i
                fvg_done = False
            if bias != 0 and not fvg_done and (i - choch_bar) <= max_wait and i >= 2:
                if bias == 1 and l[i] > h[i - 2]:
                    side[i] = 1
                    limit[i] = float(l[i])
                    fvg_done = True
                elif bias == -1 and h[i] < l[i - 2]:
                    side[i] = -1
                    limit[i] = float(h[i])
                    fvg_done = True
            j = i - pr
            if j >= pl:
                hi_ok = all(h[j] > h[j - k] for k in range(1, pl + 1)) and \
                    all(h[j] > h[j + k] for k in range(1, pr + 1))
                if hi_ok:
                    last_sh = float(h[j])
                lo_ok = all(l[j] < l[j - k] for k in range(1, pl + 1)) and \
                    all(l[j] < l[j + k] for k in range(1, pr + 1))
                if lo_ok:
                    last_sl = float(l[j])
        return side, limit
    key = ("choch_fvg", int(entry.get("pivot_left", 2)),
           int(entry.get("pivot_right", 2)), int(entry.get("max_wait_bars", 8)))
    return _cached(prep, key, _calc)


def _limit_price_at(prep: dict, defn: dict, i: int, side: int) -> float | None:
    """Цена лимитной заявки для limit-входов (известна на закрытии бара i)."""
    entry = defn["entry"]
    etype = entry.get("type")
    if etype == "breakout_retest":
        lb = int(entry["lookback"])
        val = _prior_high(prep, lb)[i] if side == 1 else _prior_low(prep, lb)[i]
        return float(val) if np.isfinite(val) else None
    if etype == "choch_fvg_fade":
        _, lim = _choch_fvg_arrays(prep, entry)
        val = lim[i]
        return float(val) if np.isfinite(val) else None
    return float(prep["o"][i])


def _nowick_side_at(prep: dict, i: int, max_wick_frac: float = 0.0,
                    min_body_atr: float = 0.0) -> int:
    """Свеча без тени на ведущей стороне: +1 бычья (low≈open, close>open),
    -1 медвежья (high≈open, close<open); иначе 0. Только бар i."""
    o = prep["o"]
    h = prep["h"]
    l = prep["l"]
    c = prep["c"]
    rng = float(h[i] - l[i])
    body = float(c[i] - o[i])
    if not (np.isfinite(rng) and rng > 0 and np.isfinite(body) and body != 0):
        return 0
    if min_body_atr > 0:
        atr = prep["atr14"][i]
        if not (np.isfinite(atr) and atr > 0 and abs(body) >= min_body_atr * atr):
            return 0
    if body > 0:
        wick = (float(o[i]) - float(l[i])) / rng
        return 1 if wick <= max_wick_frac + 1e-9 else 0
    wick = (float(h[i]) - float(o[i])) / rng
    return -1 if wick <= max_wick_frac + 1e-9 else 0


def _wilson_ci(hits: int, n: int, z: float = 1.959963984540054) -> tuple[float | None, float | None]:
    """95% доверительный интервал Уилсона для доли hits/n (None при n=0)."""
    if n <= 0:
        return None, None
    p = hits / n
    den = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / den
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / den
    return max(0.0, center - half), min(1.0, center + half)


def nowick_return_stats(prep: dict, *, window_hours: float = 24.0,
                        max_wick_frac: float = 0.0, min_body_atr: float = 0.0) -> dict:
    """Claim-check «цена вернулась к свече без теней за window_hours».

    Для каждой свечи без тени на ведущей стороне (та же детекция, что в
    no_wick_retest) проверяется, коснулась ли цена её open (лимита) в течение
    window_hours после закрытия сигнального бара. Сигналы с неполным окном
    (упирающиеся в конец данных) в знаменатель не входят — считаются отдельно
    как censored, чтобы не занижать долю.
    """
    n = prep["n"]
    tf_sec = int(prep["tf_sec"])
    window_bars = max(1, int(round(float(window_hours) * 3600.0 / tf_sec)))
    o = prep["o"]
    h = prep["h"]
    l = prep["l"]
    signals = hits = 0
    bull = bull_hits = bear = bear_hits = censored = 0
    base_n = base_hits = 0
    c = prep["c"]
    for i in range(1, n):
        if i + window_bars > n - 1:
            # сигналы у конца данных не входят в знаменатель; базовая частота
            # считается по тем же полным окнам, что и сигналы
            side_c = _nowick_side_at(prep, i, float(max_wick_frac), float(min_body_atr))
            if side_c != 0:
                censored += 1
            continue
        lim = float(o[i])
        body = float(c[i] - o[i])
        if body != 0:
            base_n += 1
            if body > 0:
                base_hit = bool(np.any(l[i + 1:i + window_bars + 1] <= lim))
            else:
                base_hit = bool(np.any(h[i + 1:i + window_bars + 1] >= lim))
            if base_hit:
                base_hits += 1
        side = _nowick_side_at(prep, i, float(max_wick_frac), float(min_body_atr))
        if side == 0:
            continue
        signals += 1
        if side == 1:
            bull += 1
            hit = bool(np.any(l[i + 1:i + window_bars + 1] <= lim))
            if hit:
                bull_hits += 1
        else:
            bear += 1
            hit = bool(np.any(h[i + 1:i + window_bars + 1] >= lim))
            if hit:
                bear_hits += 1
        if hit:
            hits += 1
    lo, hi = _wilson_ci(hits, signals)
    blo, bhi = _wilson_ci(base_hits, base_n)
    return {
        "n": signals,
        "hits": hits,
        "hit_rate": round(hits / signals, 4) if signals else None,
        "ci_low": round(lo, 4) if lo is not None else None,
        "ci_high": round(hi, 4) if hi is not None else None,
        "bull_n": bull, "bull_hits": bull_hits,
        "bear_n": bear, "bear_hits": bear_hits,
        "censored": censored,
        "baseline_n": base_n,
        "baseline_hits": base_hits,
        "baseline_rate": round(base_hits / base_n, 4) if base_n else None,
        "baseline_ci_low": round(blo, 4) if blo is not None else None,
        "baseline_ci_high": round(bhi, 4) if bhi is not None else None,
        "window_hours": float(window_hours),
        "window_bars": window_bars,
        "max_wick_frac": float(max_wick_frac),
        "min_body_atr": float(min_body_atr),
    }


def claim_check_nowick(bars_provider: Callable[[str, str], list[dict]] | None = None, *,
                       tf: str = "15m", symbols: list[str] | None = None,
                       window_hours: float = 24.0, max_wick_frac: float = 0.0,
                       min_body_atr: float = 0.0, allow_network: bool = False,
                       refresh: bool = False) -> dict:
    """Claim-check «9 из 10 возврат к свече за сутки» по символам и пулу."""
    syms = [str(s).strip().upper() for s in (symbols or ALL_SYMBOLS)]
    if bars_provider is None:
        def bars_provider(symbol: str, tf_: str) -> list[dict]:
            return load_hyp_bars(symbol, tf_, allow_network=allow_network, refresh=refresh)
    keys = ("n", "hits", "bull_n", "bull_hits", "bear_n", "bear_hits", "censored",
            "baseline_n", "baseline_hits")
    per_symbol: dict[str, dict] = {}
    total = {k: 0 for k in keys}
    for sym in syms:
        try:
            bars = bars_provider(sym, tf) or []
        except Exception:
            bars = []
        prep = prepare_bars(bars, tf)
        st = nowick_return_stats(prep, window_hours=window_hours,
                                 max_wick_frac=max_wick_frac, min_body_atr=min_body_atr)
        per_symbol[sym] = st
        for k in keys:
            total[k] += int(st.get(k) or 0)
    lo, hi = _wilson_ci(total["hits"], total["n"])
    blo, bhi = _wilson_ci(total["baseline_hits"], total["baseline_n"])
    pooled = {
        **total,
        "hit_rate": round(total["hits"] / total["n"], 4) if total["n"] else None,
        "ci_low": round(lo, 4) if lo is not None else None,
        "ci_high": round(hi, 4) if hi is not None else None,
        "baseline_rate": (round(total["baseline_hits"] / total["baseline_n"], 4)
                          if total["baseline_n"] else None),
        "baseline_ci_low": round(blo, 4) if blo is not None else None,
        "baseline_ci_high": round(bhi, 4) if bhi is not None else None,
        "window_hours": float(window_hours),
        "window_bars": per_symbol[syms[0]]["window_bars"] if syms else None,
    }
    return {
        "tf": tf,
        "window_hours": float(window_hours),
        "max_wick_frac": float(max_wick_frac),
        "min_body_atr": float(min_body_atr),
        "pooled": pooled,
        "per_symbol": per_symbol,
    }


# ── фильтры и сигналы ────────────────────────────────────────────────────────

def _session_match(name: str, hour: int) -> bool:
    win = SESSION_WINDOWS.get(str(name))
    if not win:
        return False
    start, end = win
    return start <= hour < end


def filters_pass(prep: dict, defn: dict, i: int, side: int) -> bool:
    """Point-in-time фильтры на закрытом баре i (все условия AND)."""
    filters = defn.get("filters") or {}
    t = int(prep["times"][i])
    hour = (t // 3600) % 24
    sess = filters.get("session")
    if sess:
        if not any(_session_match(name, hour) for name in sess):
            return False
    vb = filters.get("vol_bucket")
    if vb:
        rank = prep["atr_pct_rank"][i]
        if not np.isfinite(rank):
            return False
        if vb == "low" and not (rank <= 1.0 / 3.0):
            return False
        if vb == "high" and not (rank >= 2.0 / 3.0):
            return False
        if vb == "mid" and not (1.0 / 3.0 < rank < 2.0 / 3.0):
            return False
    trend = filters.get("trend")
    if trend:
        ef = prep["ema50"][i]
        es = prep["ema200"][i]
        if not (np.isfinite(ef) and np.isfinite(es)) or ef == es:
            return False
        aligned = (side == 1 and ef > es) or (side == -1 and ef < es)
        if trend == "with" and not aligned:
            return False
        if trend == "against" and aligned:
            return False
    hours = filters.get("hour_utc")
    if hours is not None and hour not in set(hours):
        return False
    dow = filters.get("dow")
    if dow is not None:
        weekday = ((t // 86400) + 3) % 7 + 1  # 1970-01-01 = четверг (4)
        if weekday not in set(dow):
            return False
    return True


def _funding_window_pct(funding: list[dict], times: np.ndarray, tf_sec: int,
                        window_days: int) -> np.ndarray:
    """Сумма ставок фандинга в % за окно (t_close - window, t_close] для каждого бара."""
    n = len(times)
    out = np.full(n, np.nan)
    if not funding or n == 0:
        return out
    items: list[tuple[float, float]] = []
    for row in funding:
        try:
            t = float(row["time"])
            r = float(row["rate"])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(t) and math.isfinite(r):
            items.append((t, r))
    if not items:
        return out
    items.sort(key=lambda x: x[0])
    ft = np.array([x[0] for x in items], dtype=float)
    fr = np.array([x[1] for x in items], dtype=float)
    prefix = np.concatenate([[0.0], np.cumsum(fr)])
    tc = times.astype(float) + float(tf_sec)
    window_sec = float(window_days) * 86400.0
    hi = np.searchsorted(ft, tc, side="right")
    lo = np.searchsorted(ft, tc - window_sec, side="right")
    mask = hi > lo
    if np.any(mask):
        out[mask] = (prefix[hi[mask]] - prefix[lo[mask]]) * 100.0
    return out


def signal_at(prep: dict, defn: dict, i: int, *, funding_sums: np.ndarray | None = None) -> int:
    """Сигнал на закрытом баре i: +1 long, -1 short, 0 нет (только бары <= i)."""
    n = prep["n"]
    if i < 1 or i >= n:
        return 0
    entry = defn["entry"]
    etype = entry["type"]
    o = prep["o"]; h = prep["h"]; l = prep["l"]; c = prep["c"]
    side = 0
    if etype == "donchian_breakout":
        lb = int(entry["lookback"])
        ph = _prior_high(prep, lb)[i]
        pl = _prior_low(prep, lb)[i]
        if np.isfinite(ph) and c[i] > ph:
            side = 1
        elif np.isfinite(pl) and c[i] < pl:
            side = -1
    elif etype == "ema_pullback":
        fast = int(entry.get("fast", 50))
        slow = int(entry.get("slow", 200))
        rsi_period = int(entry.get("rsi_period", 2))
        rsi_max = float(entry.get("rsi_max", 10))
        touch = int(entry.get("touch_ema", 20))
        ef = _get_ema(prep, fast); es = _get_ema(prep, slow)
        et = _get_ema(prep, touch)
        rsi = _get_rsi(prep, rsi_period)
        if not (np.isfinite(ef[i]) and np.isfinite(es[i]) and np.isfinite(et[i])
                and np.isfinite(rsi[i]) and np.isfinite(rsi[i - 1])):
            return 0
        rp = rsi[i - 1]
        rc = rsi[i]
        if ef[i] > es[i] and rp <= rsi_max and rc > rp and l[i] <= et[i] \
                and c[i] > et[i] and c[i] > o[i]:
            side = 1
        elif ef[i] < es[i] and rp >= (100.0 - rsi_max) and rc < rp and h[i] >= et[i] \
                and c[i] < et[i] and c[i] < o[i]:
            side = -1
    elif etype == "momentum_continuation":
        lb = int(entry["lookback"])
        if i >= lb:
            ef = prep["ema50"][i]; es = prep["ema200"][i]
            prev = c[i - lb]
            if np.isfinite(ef) and np.isfinite(es) and prev > 0:
                ret = c[i] / prev - 1.0
                if ef > es and ret > 0:
                    side = 1
                elif ef < es and ret < 0:
                    side = -1
    elif etype == "tsmom":
        lb = int(entry["lookback"])
        if i >= lb and c[i - lb] > 0:
            ret = c[i] / c[i - lb] - 1.0
            w = _vol_scale_series(prep, defn)
            if w is not None and np.isfinite(w[i]) and w[i] > 0:
                if ret > 0:
                    side = 1
                elif ret < 0:
                    side = -1
    elif etype == "compression_breakout":
        rb = int(entry.get("range_bars", 7))
        atr_max = float(entry.get("atr_pctile_max", 25))
        lb = int(entry.get("lookback", 252))
        if i >= rb:
            rmin = _range_min_prev(prep, rb)[i]
            rank = _atr_pct_rank(prep, lb)[i - 1]
            compressed = (np.isfinite(rmin) and prep["range_s"].iloc[i - 1] <= rmin
                          and np.isfinite(rank) and rank <= atr_max / 100.0)
            if compressed:
                if c[i] > h[i - 1]:
                    side = 1
                elif c[i] < l[i - 1]:
                    side = -1
    elif etype == "rsi_mean_reversion":
        period = int(entry.get("period", 2))
        low = float(entry.get("low", 5))
        high = float(entry.get("high", 95))
        rsi = _get_rsi(prep, period)
        if np.isfinite(rsi[i]) and np.isfinite(rsi[i - 1]):
            rp = rsi[i - 1]; rc = rsi[i]
            if rp <= low and rc > rp:
                side = 1
            elif rp >= high and rc < rp:
                side = -1
    elif etype == "vwap_reclaim":
        anchor_sec = _parse_hhmm(entry.get("anchor_utc", "07:00"))
        mvr = float(entry.get("min_volume_ratio", 0.8))
        vwap, coverage, sb = _get_vwap(prep, anchor_sec)
        if coverage[i] >= mvr and sb[i] >= 4 and np.isfinite(vwap[i]):
            if l[i] < vwap[i] and c[i] > vwap[i]:
                side = 1
            elif h[i] > vwap[i] and c[i] < vwap[i]:
                side = -1
    elif etype == "funding_extreme":
        threshold = float(entry.get("threshold_pct", 0.05))
        if funding_sums is not None and i < len(funding_sums) and np.isfinite(funding_sums[i]):
            s = float(funding_sums[i])
            if s >= threshold:
                side = -1
            elif s <= -threshold:
                side = 1
    elif etype == "no_wick_retest":
        side = _nowick_side_at(
            prep, i, float(entry.get("max_wick_frac", 0.0)),
            float(entry.get("min_body_atr", 0.0)))
    elif etype == "poc_retest":
        method = str(entry.get("method", "volume"))
        poc = _poc_series(prep, method, int(entry.get("lookback", 20)),
                          int(entry.get("bins", 50)))[i]
        if np.isfinite(poc) and i >= 1:
            prev_c = float(c[i - 1])
            if prev_c > poc and float(l[i]) <= poc and float(c[i]) > poc:
                side = 1
            elif prev_c < poc and float(h[i]) >= poc and float(c[i]) < poc:
                side = -1
    elif etype == "breakout_retest":
        lb = int(entry["lookback"])
        ph = _prior_high(prep, lb)[i]
        pl = _prior_low(prep, lb)[i]
        if np.isfinite(ph) and c[i] > ph:
            side = 1
        elif np.isfinite(pl) and c[i] < pl:
            side = -1
    elif etype == "orb_breakout":
        side = int(_orb_signal_arrays(prep, entry)[i])
    elif etype == "choch_fvg_fade":
        side = int(_choch_fvg_arrays(prep, entry)[0][i])
    elif etype == "sweep_continuation":
        side = int(_sweep_signal_arrays(prep, entry)[i])
    if side == 0:
        return 0
    direction = defn.get("direction", "both")
    if direction == "long" and side != 1:
        return 0
    if direction == "short" and side != -1:
        return 0
    if not filters_pass(prep, defn, i, side):
        return 0
    return side


def compute_geometry(prep: dict, defn: dict, i: int, side: int, entry: float) -> dict | None:
    """Стоп и цель от цены входа entry по значением индикаторов на баре i."""
    if not (np.isfinite(entry) and entry > 0):
        return None
    stop_spec = defn["stop"]
    target_spec = defn["target"]
    atr14 = prep["atr14"][i] if prep["n"] else float("nan")
    stype = stop_spec["type"]
    if stype == "atr_multiple":
        k = float(stop_spec["k"])
        a = _get_atr(prep, int(stop_spec.get("atr_period", 14)))[i]
        if not (np.isfinite(a) and a > 0):
            return None
        risk_dist = k * a
        stop = entry - side * risk_dist
    elif stype == "swing_extreme":
        lb = int(stop_spec["lookback"])
        buf = float(stop_spec.get("buffer_atr", 0.1))
        if not (np.isfinite(atr14) and atr14 > 0):
            return None
        if side == 1:
            sw = _roll_low(prep, lb)[i]
            if not np.isfinite(sw):
                return None
            stop = sw - buf * atr14
        else:
            sw = _roll_high(prep, lb)[i]
            if not np.isfinite(sw):
                return None
            stop = sw + buf * atr14
        risk_dist = (entry - stop) * side
    elif stype == "fixed_pct":
        pct = float(stop_spec["pct"])
        stop = entry * (1.0 - side * pct)
        risk_dist = (entry - stop) * side
    elif stype == "candle_extreme":
        buf = float(stop_spec.get("buffer_atr", 0.5))
        if not (np.isfinite(atr14) and atr14 > 0):
            return None
        if side == 1:
            stop = float(prep["l"][i]) - buf * atr14
        else:
            stop = float(prep["h"][i]) + buf * atr14
        risk_dist = (entry - stop) * side
    else:
        return None
    if not (np.isfinite(stop) and np.isfinite(risk_dist) and risk_dist > 0):
        return None
    if (side == 1 and stop >= entry) or (side == -1 and stop <= entry):
        return None
    ttype = target_spec["type"]
    if ttype == "r_multiple":
        r = float(target_spec["r"])
        if not (np.isfinite(r) and r > 0):
            return None
        target = entry + side * r * risk_dist
    elif ttype == "band_opposite":
        lb = int(target_spec["lookback"])
        target = _roll_high(prep, lb)[i] if side == 1 else _roll_low(prep, lb)[i]
        if not np.isfinite(target) or (target - entry) * side <= 0:
            return None
    elif ttype == "liquidity_extreme":
        lb = int(target_spec.get("lookback", 20))
        target = _prior_high(prep, lb)[i] if side == 1 else _prior_low(prep, lb)[i]
        if not np.isfinite(target) or (target - entry) * side <= 0:
            return None
    elif ttype == "none":
        target = entry + side * 1e9 * risk_dist
    else:
        return None
    if not np.isfinite(target):
        return None
    return {"entry": float(entry), "stop": float(stop), "target": float(target),
            "risk_dist": float(risk_dist), "side": int(side)}


# ── бэктест: next-open вход, stop-first, таймаут hold_bars ───────────────────

def _simulate_exit(prep: dict, side: int, stop: float, target: float,
                   entry_idx: int, hold_bars: int, *, limit_fill: bool = False,
                   entry: float | None = None, breakeven: dict | None = None) -> dict:
    n = prep["n"]
    o, h, l, c = prep["o"], prep["h"], prep["l"], prep["c"]
    last_k = min(entry_idx + hold_bars - 1, n - 1)
    timeout_k = entry_idx + hold_bars - 1
    be_at_r = None
    be_offset_r = 0.0
    if breakeven and entry is not None:
        be_at_r = float(breakeven.get("at_r", 0.5))
        be_offset_r = float(breakeven.get("offset_r", 0.0))
    orig_stop = float(stop)
    risk_dist = abs(float(entry) - orig_stop) if entry is not None else 0.0
    be_active = False
    be_stop = orig_stop
    for k in range(entry_idx, last_k + 1):
        bo, bh, bl, bc = float(o[k]), float(h[k]), float(l[k]), float(c[k])
        if limit_fill and k == entry_idx:
            # лимитный вход исполняется внутри бара k: open бара был до входа,
            # поэтому гэп-логика к нему не применяется, а цель в баре входа не
            # засчитывается (могла быть до касания лимита) — только стоп и таймаут
            if side == 1 and bl <= stop:
                return {"exit_index": k, "exit_price": stop, "reason": "stop"}
            if side == -1 and bh >= stop:
                return {"exit_index": k, "exit_price": stop, "reason": "stop"}
            if k == timeout_k:
                return {"exit_index": k, "exit_price": bc, "reason": "timeout"}
            continue
        if side == 1:
            if bo <= stop:
                return {"exit_index": k, "exit_price": bo,
                        "reason": "be_stop" if be_active else "gap_stop"}
            if bo >= target:
                return {"exit_index": k, "exit_price": bo, "reason": "gap_target"}
            if bl <= stop:
                return {"exit_index": k, "exit_price": stop,
                        "reason": "be_stop" if be_active else "stop"}
            if bh >= target:
                return {"exit_index": k, "exit_price": target, "reason": "target"}
            if be_at_r is not None and not be_active and entry is not None \
                    and risk_dist > 0 and (bh - float(entry)) >= be_at_r * risk_dist:
                be_active = True
                be_stop = float(entry) + be_offset_r * risk_dist
                stop = max(stop, be_stop) if side == 1 else stop
        else:
            if bo >= stop:
                return {"exit_index": k, "exit_price": bo,
                        "reason": "be_stop" if be_active else "gap_stop"}
            if bo <= target:
                return {"exit_index": k, "exit_price": bo, "reason": "gap_target"}
            if bh >= stop:
                return {"exit_index": k, "exit_price": stop,
                        "reason": "be_stop" if be_active else "stop"}
            if bl <= target:
                return {"exit_index": k, "exit_price": target, "reason": "target"}
            if be_at_r is not None and not be_active and entry is not None \
                    and risk_dist > 0 and (float(entry) - bl) >= be_at_r * risk_dist:
                be_active = True
                be_stop = float(entry) - be_offset_r * risk_dist
                stop = min(stop, be_stop) if side == -1 else stop
        if k == timeout_k:
            return {"exit_index": k, "exit_price": bc, "reason": "timeout"}
    return {"exit_index": last_k, "exit_price": float(c[last_k]), "reason": "open"}


def _base_trade_fields(defn: dict, symbol: str, prep: dict, sig_idx: int,
                       side: int, geo: dict | None) -> dict:
    tf_sec = prep["tf_sec"]
    times = prep["times"]
    sig_time = int(times[sig_idx])
    out = {
        "hypothesis_id": defn["id"],
        "symbol": symbol,
        "tf": prep["tf"],
        "direction": "long" if side == 1 else "short",
        "side": int(side),
        "execution": defn.get("execution", "market"),
        "signal_bar_time": sig_time,
        "signal_utc": iso_utc(sig_time),
        "known_at_utc": iso_utc(sig_time + tf_sec),
        "entry_bar_time": None,
        "entry_utc": None,
        "entry": None,
        "stop": None,
        "target": None,
        "risk_dist": None,
        "exit_bar_time": None,
        "exit_time": None,
        "exit_utc": None,
        "exit_price": None,
        "exit_reason": None,
        "bars_held": 0,
        "hold_days": None,
        "gross_r": None,
        "cost_r": None,
        "net_r": None,
        "cost_model": None,
        "costs_measured": None,
        "costs_source": None,
        "status": "open",
    }
    if geo is not None:
        out.update({
            "entry": round(geo["entry"], 8),
            "stop": round(geo["stop"], 8),
            "target": round(geo["target"], 8),
            "risk_dist": round(geo["risk_dist"], 8),
        })
    return out


def _trade_record(defn: dict, symbol: str, prep: dict, sig_idx: int, geo: dict,
                  ex: dict, *, cost_fn=None, entry_idx: int | None = None) -> dict:
    tf_sec = prep["tf_sec"]
    times = prep["times"]
    entry_idx = sig_idx + 1 if entry_idx is None else int(entry_idx)
    entry_time = int(times[entry_idx])
    exit_bar_time = int(times[ex["exit_index"]])
    exit_time_close = exit_bar_time + tf_sec
    hold_days = max(0.0, (exit_time_close - entry_time) / 86400.0)
    side = geo["side"]
    entry = geo["entry"]
    risk_dist = geo["risk_dist"]
    exit_price = float(ex["exit_price"])
    gross_r = (exit_price - entry) * side / risk_dist
    cost = default_trade_cost(symbol, entry, geo["stop"], hold_days,
                              defn.get("execution", "market"), cost_fn=cost_fn)
    cost_r = float(cost["cost_r"])
    net_r = gross_r - cost_r
    w_series = _vol_scale_series(prep, defn)
    if w_series is not None:
        w = float(w_series[sig_idx]) if sig_idx < len(w_series) else 0.0
        w = w if (np.isfinite(w) and w > 0) else 0.0
        gross_r *= w
        cost_r *= w
        net_r *= w
    rec = _base_trade_fields(defn, symbol, prep, sig_idx, side, geo)
    rec.update({
        "entry_bar_time": entry_time,
        "entry_utc": iso_utc(entry_time),
        "exit_bar_time": exit_bar_time,
        "exit_time": exit_bar_time,
        "exit_utc": iso_utc(exit_time_close),
        "exit_price": round(exit_price, 8),
        "exit_reason": ex["reason"],
        "bars_held": int(ex["exit_index"] - entry_idx + 1),
        "hold_days": round(hold_days, 6),
        "gross_r": round(gross_r, 4),
        "cost_r": round(cost_r, 4),
        "net_r": round(net_r, 4),
        "cost_model": cost.get("cost_model"),
        "costs_measured": bool(cost.get("measured")),
        "costs_source": cost.get("source"),
        "status": "closed",
    })
    return rec


def _open_record(defn: dict, symbol: str, prep: dict, sig_idx: int, geo: dict,
                 ex: dict, *, entry_idx: int | None = None) -> dict:
    tf_sec = prep["tf_sec"]
    times = prep["times"]
    entry_idx = sig_idx + 1 if entry_idx is None else int(entry_idx)
    entry_time = int(times[entry_idx])
    last_idx = ex["exit_index"]
    rec = _base_trade_fields(defn, symbol, prep, sig_idx, geo["side"], geo)
    rec.update({
        "entry_bar_time": entry_time,
        "entry_utc": iso_utc(entry_time),
        "bars_held": int(last_idx - entry_idx + 1),
        "hold_days": round(max(0.0, (int(times[last_idx]) + tf_sec - entry_time) / 86400.0), 6),
        "status": "open",
    })
    return rec


def run_symbol(defn: dict, symbol: str, prep: dict, *, funding: list[dict] | None = None,
               cost_fn=None, allow_last: bool = False,
               min_signal_ts: float | None = None, close_at_end: bool = True) -> dict:
    """Прогон гипотезы по одному символу (детерминированно, без look-ahead).

    allow_last=True: сигнал на последнем закрытом баре без следующего бара
    возвращается в pending (вход по open t+1 ещё не известен).
    close_at_end=True: незакрытая сделка у конца данных закрывается по close
    последнего бара (reason=end_of_data) — режим бэктеста.
    """
    n = prep["n"]
    if n < 2:
        return {"trades": [], "open": [], "pending": []}
    tf_sec = prep["tf_sec"]
    hold = int(defn["hold_bars"])
    times = prep["times"]
    funding_sums = None
    if defn["entry"].get("type") == "funding_extreme":
        funding_sums = _funding_window_pct(
            funding or [], times, tf_sec, int(defn["entry"].get("window_days", 3)))
    trades: list[dict] = []
    open_positions: list[dict] = []
    pending: list[dict] = []
    is_limit = defn["entry"].get("type") in LIMIT_ENTRY_TYPES
    i = 1
    while i < n:
        side = signal_at(prep, defn, i, funding_sums=funding_sums)
        if side == 0:
            i += 1
            continue
        if min_signal_ts is not None and (int(times[i]) + tf_sec) <= float(min_signal_ts):
            i += 1
            continue
        if i + 1 >= n:
            if allow_last:
                pending.append(_base_trade_fields(defn, symbol, prep, i, side, None))
            break
        if is_limit:
            limit_price = _limit_price_at(prep, defn, i, side)
            if limit_price is None:
                i += 1
                continue
            window_hours = float(defn["entry"].get("window_hours", 24))
            window_bars = max(1, int(round(window_hours * 3600.0 / tf_sec)))
            end_k = min(i + window_bars, n - 1)
            fill_idx = None
            for k in range(i + 1, end_k + 1):
                if side == 1 and float(prep["l"][k]) <= limit_price:
                    fill_idx = k
                    break
                if side == -1 and float(prep["h"][k]) >= limit_price:
                    fill_idx = k
                    break
            if fill_idx is None:
                if allow_last and (i + window_bars) >= n:
                    pending.append(_base_trade_fields(defn, symbol, prep, i, side, None))
                i += 1
                continue
            entry_idx = fill_idx
            entry = limit_price
        else:
            entry_idx = i + 1
            entry = float(prep["o"][entry_idx])
        geo = compute_geometry(prep, defn, i, side, entry)
        if geo is None:
            i += 1
            continue
        ex = _simulate_exit(prep, geo["side"], geo["stop"], geo["target"], entry_idx, hold,
                            limit_fill=is_limit, entry=entry,
                            breakeven=defn.get("breakeven"))
        if ex["reason"] == "open" and close_at_end:
            ex = {**ex, "reason": "end_of_data"}
        if ex["reason"] == "open":
            open_positions.append(_open_record(defn, symbol, prep, i, geo, ex,
                                               entry_idx=entry_idx))
            break
        trades.append(_trade_record(defn, symbol, prep, i, geo, ex, cost_fn=cost_fn,
                                    entry_idx=entry_idx))
        i = ex["exit_index"]
    return {"trades": trades, "open": open_positions, "pending": pending}


def backtest_hypothesis(defn: dict, bars_by_symbol: dict[str, list[dict]], *,
                        funding_by_symbol: dict[str, list[dict]] | None = None,
                        cost_fn=None, allow_last: bool = False,
                        min_signal_ts: float | None = None) -> list[dict]:
    """Прогон гипотезы по словарю symbol -> бары; возвращает закрытые сделки."""
    trades: list[dict] = []
    funding_by_symbol = funding_by_symbol or {}
    for symbol in sorted(bars_by_symbol):
        bars = bars_by_symbol.get(symbol) or []
        prep = bars if isinstance(bars, dict) and "n" in bars else prepare_bars(bars, defn["tf"])
        res = run_symbol(defn, symbol, prep,
                         funding=funding_by_symbol.get(symbol),
                         cost_fn=cost_fn, allow_last=allow_last,
                         min_signal_ts=min_signal_ts, close_at_end=True)
        trades.extend(res["trades"])
    trades.sort(key=lambda t: (int(t["signal_bar_time"]), str(t["symbol"]), int(t["entry_bar_time"])))
    return trades


# ── метрики ──────────────────────────────────────────────────────────────────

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


def _mean(values: list[float]) -> float | None:
    return float(sum(values) / len(values)) if values else None


def bootstrap_mean(values: list[float], *, resamples: int = DEFAULT_RESAMPLES,
                   seed: int = DEFAULT_SEED, alpha: float = 0.05) -> dict:
    """Percentile bootstrap среднего: 95% CI и one-sided p-value на mean > 0."""
    arr = np.asarray([float(v) for v in values if finite(v)], dtype=float)
    n = len(arr)
    if n == 0:
        return {"ci_low": None, "ci_high": None, "p_value": 1.0, "resamples": 0}
    B = max(1, int(resamples))
    rng = np.random.default_rng(int(seed))
    idx = rng.integers(0, n, size=(B, n))
    means = arr[idx].mean(axis=1)
    return {
        "ci_low": float(np.quantile(means, alpha / 2.0)),
        "ci_high": float(np.quantile(means, 1.0 - alpha / 2.0)),
        "p_value": float((1 + int(np.sum(means <= 0.0))) / (B + 1)),
        "resamples": B,
        "mean": float(arr.mean()),
    }


def _downsample(points: list[dict], max_points: int) -> list[dict]:
    if max_points <= 0:
        return []
    if len(points) <= max_points:
        return list(points)
    idx = sorted(set(int(round(x)) for x in np.linspace(0, len(points) - 1, max_points)))
    return [points[i] for i in idx]


def _max_dd_from_equity(equity: list[dict]) -> float:
    peak = 0.0
    mdd = 0.0
    for pt in equity:
        val = float(pt.get("r") or 0.0)
        peak = max(peak, val)
        mdd = min(mdd, val - peak)
    return mdd


def _year_of(trade: dict) -> str:
    ts = int(trade.get("signal_bar_time") or 0)
    return str(datetime.fromtimestamp(ts, timezone.utc).year)


def compute_trade_metrics(trades: list[dict], *, resamples: int = DEFAULT_RESAMPLES,
                          seed: int = DEFAULT_SEED) -> dict:
    """Метрики гипотезы по закрытым сделкам: OOS-хвост 30%, CI, DD, equity."""
    n = len(trades)
    if n == 0:
        return {
            "n": 0, "n_oos": 0, "hit_rate": None, "avg_r_gross": None,
            "avg_r_net": None, "avg_r_net_oos": None, "ci_low": None,
            "ci_high": None, "p_value": 1.0, "total_r_net": 0.0,
            "max_dd_r": 0.0, "cost_r_avg": None, "per_symbol": {},
            "per_year": {}, "equity": [],
        }
    ordered_sig = sorted(trades, key=lambda t: (
        int(t["signal_bar_time"]), str(t["symbol"]), int(t["entry_bar_time"] or 0)))
    nets = [float(t["net_r"]) for t in ordered_sig]
    gross = [float(t["gross_r"]) for t in ordered_sig]
    costs = [float(t["cost_r"]) for t in ordered_sig]
    n_oos = max(1, n - int((1.0 - OOS_FRACTION) * n))
    oos = ordered_sig[-n_oos:]
    oos_nets = [float(t["net_r"]) for t in oos]
    boot = bootstrap_mean(nets, resamples=resamples, seed=seed)
    hits = sum(1 for r in nets if r > 0)

    ordered_exit = sorted(trades, key=lambda t: (
        int(t["exit_time"] or t["signal_bar_time"]), int(t["signal_bar_time"]),
        str(t["symbol"])))
    cum = 0.0
    equity_full: list[dict] = []
    for tr in ordered_exit:
        cum += float(tr["net_r"])
        equity_full.append({
            "t": tr.get("exit_utc") or iso_utc(int(tr["exit_time"])),
            "r": round(cum, 4),
        })
    equity = _downsample(equity_full, EQUITY_MAX_POINTS)
    max_dd = _max_dd_from_equity(equity_full)

    by_symbol: dict[str, list[dict]] = {}
    by_year: dict[str, list[dict]] = {}
    for tr in ordered_sig:
        by_symbol.setdefault(str(tr["symbol"]), []).append(tr)
        by_year.setdefault(_year_of(tr), []).append(tr)

    per_symbol = {}
    for sym in sorted(by_symbol):
        items = by_symbol[sym]
        sn = [float(x["net_r"]) for x in items]
        per_symbol[sym] = {
            "n": len(items),
            "hit_rate": _round(sum(1 for r in sn if r > 0) / len(items)),
            "avg_r_gross": _round(_mean([float(x["gross_r"]) for x in items])),
            "avg_r_net": _round(_mean(sn)),
            "total_r_net": _round(sum(sn)),
            "cost_r_avg": _round(_mean([float(x["cost_r"]) for x in items])),
        }
    per_year = {}
    for year in sorted(by_year):
        items = by_year[year]
        yn = [float(x["net_r"]) for x in items]
        per_year[year] = {
            "n": len(items),
            "hit_rate": _round(sum(1 for r in yn if r > 0) / len(items)),
            "avg_r_net": _round(_mean(yn)),
            "total_r_net": _round(sum(yn)),
        }
    return {
        "n": n,
        "n_oos": len(oos),
        "hit_rate": _round(hits / n),
        "avg_r_gross": _round(_mean(gross)),
        "avg_r_net": _round(_mean(nets)),
        "avg_r_net_oos": _round(_mean(oos_nets)),
        "ci_low": _round(boot["ci_low"]),
        "ci_high": _round(boot["ci_high"]),
        "p_value": _round(boot["p_value"], 6),
        "total_r_net": _round(sum(nets)),
        "max_dd_r": _round(max_dd),
        "cost_r_avg": _round(_mean(costs)),
        "per_symbol": per_symbol,
        "per_year": per_year,
        "equity": equity,
    }


# ── multiple testing: BH-FDR, DSR, PBO (CSCV) ───────────────────────────────

def bh_fdr(p_values: dict[str, float]) -> dict[str, float]:
    """Benjamini-Hochberg q-values по всему реестру (q_i = min_{j>=i} p_j*m/j)."""
    items = [(str(k), float(v)) for k, v in p_values.items() if v is not None]
    m = len(items)
    if m == 0:
        return {}
    ordered = sorted(items, key=lambda kv: (kv[1], kv[0]))
    q_sorted = [0.0] * m
    running = 1.0
    for idx in range(m - 1, -1, -1):
        p = ordered[idx][1]
        val = p * m / (idx + 1)
        running = min(running, val)
        q_sorted[idx] = min(1.0, max(0.0, running))
    return {ordered[i][0]: q_sorted[i] for i in range(m)}


def psr(sr: float, T: int, skew: float = 0.0, kurt: float = 3.0,
        sr_star: float = 0.0) -> float:
    """Probabilistic Sharpe Ratio (Bailey & López de Prado 2012), per-period sr."""
    if T < 2:
        return 0.0
    v = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr ** 2
    if v <= 0:
        return 0.0
    return float(_N01.cdf((sr - sr_star) * math.sqrt(T - 1) / math.sqrt(v)))


def expected_max_sr(n_trials: int, sr_var: float) -> float:
    """SR0 — ожидаемый максимум Sharpe N испытаний без навыка (DSR 2014, eq. 2)."""
    if n_trials < 2 or sr_var <= 0:
        return 0.0
    return math.sqrt(sr_var) * (
        (1.0 - EULER_GAMMA) * _N01.inv_cdf(1.0 - 1.0 / n_trials)
        + EULER_GAMMA * _N01.inv_cdf(1.0 - 1.0 / (n_trials * math.e))
    )


def deflated_sharpe(sr: float, T: int, skew: float, kurt: float,
                    n_trials: int, sr_var: float) -> float:
    """Deflated Sharpe Ratio = PSR против SR0 (Bailey & López de Prado 2014)."""
    if T < 2:
        return 0.0
    sr0 = expected_max_sr(n_trials, sr_var)
    v = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr ** 2
    if v <= 0:
        return 0.0
    return float(_N01.cdf((sr - sr0) * math.sqrt(T - 1) / math.sqrt(v)))


def _sharpe_per_period(x: np.ndarray) -> float:
    if len(x) < 2:
        return 0.0
    sd = float(np.std(x, ddof=1))
    if not (sd > 0) or not math.isfinite(sd):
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


def build_daily_matrix(trades_by_id: dict[str, list[dict]], order: list[str]) -> tuple[np.ndarray, list[int]]:
    """T x N матрица дневных net R на общем календаре дней (нули в дни без сделок)."""
    days_by_id: dict[str, dict[int, float]] = {}
    all_days: set[int] = set()
    for hid in order:
        agg: dict[int, float] = {}
        for tr in trades_by_id.get(hid) or []:
            if tr.get("net_r") is None:
                continue
            day = int(tr["exit_time"]) // 86400
            agg[day] = agg.get(day, 0.0) + float(tr["net_r"])
            all_days.add(day)
        days_by_id[hid] = agg
    if not all_days or not order:
        return np.zeros((0, len(order))), []
    days = list(range(min(all_days), max(all_days) + 1))
    pos = {d: i for i, d in enumerate(days)}
    mat = np.zeros((len(days), len(order)), dtype=float)
    for j, hid in enumerate(order):
        for day, val in days_by_id.get(hid, {}).items():
            mat[pos[day], j] = val
    return mat, days


def deflated_sharpe_matrix(matrix: np.ndarray, *, n_trials: int | None = None,
                           columns: list[str] | None = None) -> dict:
    """DSR по каждому столбцу T x N матрицы per-period доходностей.

    N = n_trials (число гипотез реестра; по умолчанию число столбцов);
    V[SR] — дисперсия per-period Sharpe по столбцам (при N=1 — 1/(T-1));
    skew/kurt — raw моменты столбца; SR0 — ожидаемый максимум N испытаний.
    """
    mat = np.asarray(matrix, dtype=float)
    if mat.ndim != 2:
        mat = mat.reshape(len(mat), 1)
    T, N_cols = mat.shape
    cols = list(columns) if columns is not None else [str(j) for j in range(N_cols)]
    N = int(n_trials if n_trials is not None else N_cols)
    if T < 4 or N_cols == 0:
        return {"n_trials": N, "T": int(T), "sr0": 0.0, "v_sr": None,
                "v_source": None, "per_column": {c: {"dsr": None, "sharpe": None}
                                                 for c in cols}}
    srs = np.array([_sharpe_per_period(mat[:, j]) for j in range(N_cols)])
    if N_cols > 1:
        v_sr = float(np.var(srs, ddof=1))
        v_source = "measured across registry columns"
    else:
        v_sr = 1.0 / max(1, T - 1)
        v_source = "independent-noise assumption 1/(T-1)"
    sr0 = expected_max_sr(max(1, N), v_sr)
    per_column = {}
    for j, col in enumerate(cols):
        skew, kurt = _skew_kurt(mat[:, j])
        dsr = deflated_sharpe(float(srs[j]), int(T), skew, kurt, max(1, N), v_sr)
        per_column[col] = {
            "sharpe_per_period": _round(float(srs[j]), 6),
            "sharpe_annual": _round(float(srs[j]) * math.sqrt(ANNUALIZATION_DAYS), 4),
            "skew": _round(skew, 4),
            "kurt_raw": _round(kurt, 4),
            "dsr": _round(dsr, 4),
        }
    return {"n_trials": N, "T": int(T), "sr0": _round(sr0, 6),
            "sr0_annual": _round(sr0 * math.sqrt(ANNUALIZATION_DAYS), 4),
            "v_sr": _round(v_sr, 8), "v_source": v_source,
            "per_column": per_column}


def pbo_cscv(matrix: np.ndarray, *, blocks: int = PBO_BLOCKS) -> dict:
    """PBO по CSCV (Bailey et al. 2017): S блоков, все C(S, S/2) разбиений.

    В in-sample выбирается лучший по per-period Sharpe столбец, в out-of-sample
    считается его ранг; PBO — доля разбиений, где ранг <= медианы (logit <= 0).
    """
    mat = np.asarray(matrix, dtype=float)
    if mat.ndim != 2:
        return {"pbo": None, "n_splits": 0, "blocks": 0, "N": 0, "T": int(len(mat))}
    T, N = mat.shape
    if T < 8 or N < 2:
        return {"pbo": None, "n_splits": 0, "blocks": 0, "N": int(N), "T": int(T)}
    S = int(blocks)
    if S < 2 or S % 2:
        S = max(2, S - (S % 2))
    S = min(S, max(2, T // 5))
    if S % 2:
        S -= 1
    if S < 2:
        return {"pbo": None, "n_splits": 0, "blocks": 0, "N": int(N), "T": int(T)}
    usable = T - (T % S)
    trimmed = mat[T - usable:] if usable != T else mat
    block_rows = np.split(trimmed, S)
    b_n = np.array([len(b) for b in block_rows], dtype=float)
    b_sum = np.stack([b.sum(axis=0) for b in block_rows])
    b_sq = np.stack([(b ** 2).sum(axis=0) for b in block_rows])
    total_sum = b_sum.sum(axis=0)
    total_sq = b_sq.sum(axis=0)
    total_n = float(b_n.sum())

    def _sr(s: np.ndarray, sq: np.ndarray, n: float) -> np.ndarray:
        if n < 2:
            return np.zeros_like(s)
        mean = s / n
        var = (sq - s * s / n) / (n - 1.0)
        out = np.zeros_like(s)
        ok = var > 0
        out[ok] = mean[ok] / np.sqrt(var[ok])
        return out

    from itertools import combinations
    half = S // 2
    combs = list(combinations(range(S), half))
    below = 0
    logits: list[float] = []
    for comb in combs:
        sel = list(comb)
        is_sum = b_sum[sel].sum(axis=0)
        is_sq = b_sq[sel].sum(axis=0)
        is_n = float(b_n[sel].sum())
        oos_sum = total_sum - is_sum
        oos_sq = total_sq - is_sq
        oos_n = total_n - is_n
        sr_is = _sr(is_sum, is_sq, is_n)
        sr_oos = _sr(oos_sum, oos_sq, oos_n)
        best = int(np.argmax(sr_is))
        best_oos = float(sr_oos[best])
        less = float(np.sum(sr_oos < best_oos))
        equal = float(np.sum(sr_oos == best_oos))
        rank = max(1.0, min(float(N), 0.5 + less + 0.5 * equal))
        lam = rank / (N + 1.0)
        logits.append(math.log(lam / (1.0 - lam)) if 0 < lam < 1 else 0.0)
        if lam <= 0.5:
            below += 1
    return {
        "pbo": _round(below / len(combs), 4),
        "n_splits": len(combs),
        "blocks": S,
        "N": int(N),
        "T": int(T),
        "rows_used": int(usable),
        "median_logit": _round(float(np.median(logits)), 4),
    }


# ── гейты и вердикты ─────────────────────────────────────────────────────────

def _evaluate_hypothesis(defn: dict, metrics: dict, *, q_value: float | None,
                         dsr_value: float | None, pbo_value: float | None,
                         symbols_total: int = len(ALL_SYMBOLS)) -> tuple[str, dict, list[str]]:
    n = int(metrics.get("n") or 0)
    n_oos = int(metrics.get("n_oos") or 0)
    avg_net = metrics.get("avg_r_net")
    avg_oos = metrics.get("avg_r_net_oos")
    hit = metrics.get("hit_rate")
    ci_low = metrics.get("ci_low")
    per_symbol = metrics.get("per_symbol") or {}
    per_year = metrics.get("per_year") or {}
    sym_pos_count = sum(1 for v in per_symbol.values()
                        if (v.get("total_r_net") or 0.0) > 0)
    years = [v for v in per_year.values() if (v.get("n") or 0) > 0]
    years_pos = sum(1 for v in years if (v.get("total_r_net") or 0.0) > 0)
    years_share = (years_pos / len(years)) if years else 0.0

    gates = {
        "fdr_q": _round(q_value, 6) if q_value is not None else None,
        "fdr_threshold": FDR_Q,
        "fdr_ok": bool(q_value is not None and q_value <= FDR_Q),
        "p_value": metrics.get("p_value"),
        "dsr": _round(dsr_value, 4) if dsr_value is not None else None,
        "dsr_ok": bool(dsr_value is not None and dsr_value >= DSR_MIN),
        "pbo": _round(pbo_value, 4) if pbo_value is not None else None,
        "pbo_ok": bool(pbo_value is not None and pbo_value < PBO_MAX),
        "ci_positive": bool(ci_low is not None and ci_low > 0),
        "symbols_positive": bool(sym_pos_count >= SYMBOLS_POSITIVE_MIN),
        "symbols_positive_count": int(sym_pos_count),
        "symbols_total": int(symbols_total),
        "years_positive": bool(years_share >= YEARS_POSITIVE_MIN and len(years) > 0),
        "years_positive_share": _round(years_share, 4),
        "years_n": len(years),
        "n_ok": bool(n >= MIN_N),
        "oos_n_ok": bool(n_oos >= MIN_OOS_N),
        "avg_r_net_positive": bool(avg_net is not None and avg_net > 0),
        "avg_r_net_oos_positive": bool(avg_oos is not None and avg_oos > 0),
        "hit_positive": bool(hit is not None and hit > 0),
    }
    reasons: list[str] = []
    if n < MIN_N:
        reasons.append(f"n_lt_{MIN_N}")
    if n_oos < MIN_OOS_N:
        reasons.append(f"oos_n_lt_{MIN_OOS_N}")
    if n < MIN_N or n_oos < MIN_OOS_N:
        return "insufficient", gates, reasons
    if not (avg_net is not None and avg_net > 0):
        reasons.append("avg_r_net_le_0")
    if not (avg_oos is not None and avg_oos > 0):
        reasons.append("avg_r_net_oos_le_0")
    if not (hit is not None and hit > 0):
        reasons.append("hit_rate_le_0")
    if not (ci_low is not None and ci_low > 0):
        reasons.append("ci_low_le_0")
    if not gates["fdr_ok"]:
        reasons.append(f"fdr_q_gt_{FDR_Q}")
    if not gates["dsr_ok"]:
        reasons.append(f"dsr_lt_{DSR_MIN}")
    if not gates["pbo_ok"]:
        reasons.append(f"pbo_ge_{PBO_MAX}_or_na")
    if not gates["symbols_positive"]:
        reasons.append(f"symbols_positive_lt_{SYMBOLS_POSITIVE_MIN}")
    if not gates["years_positive"]:
        reasons.append("years_positive_lt_50pct")
    status = "candidate" if not reasons else "rejected"
    return status, gates, reasons


# ── хранилище ────────────────────────────────────────────────────────────────

def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{time.time_ns()}")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def load_store(path: str | Path | None = None) -> dict:
    p = store_path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_store(store: dict, path: str | Path | None = None) -> Path:
    p = store_path(path)
    _atomic_write_json(p, store)
    return p


def _load_forward_state(path: str | Path | None = None) -> dict:
    p = forward_path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("schema_version", FORWARD_SCHEMA_VERSION)
    data.setdefault("updated_at_utc", None)
    data.setdefault("last_tick_utc", None)
    data.setdefault("promoted", {})
    data.setdefault("stats", {})
    if not isinstance(data["promoted"], dict):
        data["promoted"] = {}
    if not isinstance(data["stats"], dict):
        data["stats"] = {}
    return data


def _save_forward_state(state: dict, path: str | Path | None = None) -> Path:
    p = forward_path(path)
    _atomic_write_json(p, state)
    return p


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out: list[dict] = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                text = line.strip()
                if not text:
                    continue
                try:
                    obj = json.loads(text)
                except (ValueError, TypeError):
                    continue
                if isinstance(obj, dict) and obj.get("id"):
                    out.append(obj)
    except OSError:
        return []
    return out


def _write_forward_journal(path: Path, records: dict[str, dict]) -> None:
    """Атомарно записать журнал: одна JSON-строка на уникальный сигнал.

    Снимок (а не event-log) — так API и статистика считают n_open/n_closed
    по строкам; закрытые записи не перегрейдятся (tick их не меняет).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(records.values(), key=lambda r: (
        int(r.get("signal_bar_time") or 0), str(r.get("id") or "")))
    text = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n"
                   for r in ordered)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{time.time_ns()}")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


_FORWARD_IMMUTABLE = (
    "id", "schema_version", "hypothesis_id", "symbol", "tf", "direction", "side",
    "execution", "signal_bar_time", "signal_utc", "known_at_utc", "entry_bar_time",
    "entry_utc", "entry", "stop", "target", "risk_dist", "source",
)


def _merge_forward_rows(rows: list[dict]) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for row in rows:
        sid = str(row.get("id"))
        prev = latest.get(sid)
        if prev is None:
            latest[sid] = row
            continue
        merged = dict(prev)
        for key in _FORWARD_IMMUTABLE:
            if merged.get(key) is None and row.get(key) is not None:
                merged[key] = row[key]
        for key, value in row.items():
            if key in _FORWARD_IMMUTABLE or key in ("event", "recorded_at_utc"):
                continue
            merged[key] = value
        if prev.get("status") == "closed":
            merged["status"] = "closed"
            for key in ("exit_bar_time", "exit_time", "exit_utc", "exit_price",
                        "exit_reason", "bars_held", "hold_days", "gross_r",
                        "cost_r", "net_r", "cost_model", "costs_measured",
                        "costs_source"):
                if prev.get(key) is not None:
                    merged[key] = prev.get(key)
        latest[sid] = merged
    return latest


def load_forward_journal(path: str | Path | None = None) -> dict[str, dict]:
    """id -> последний снимок форвардного paper-сигнала гипотез."""
    p = forward_journal_path(path)
    return _merge_forward_rows(_read_jsonl(p))


def _forward_stats_from_rows(rows: list[dict]) -> dict:
    open_rows = [r for r in rows if r.get("status") != "closed"]
    closed = [r for r in rows if r.get("status") == "closed" and finite(r.get("net_r"))]
    nets = [float(r["net_r"]) for r in closed]
    hits = sum(1 for r in closed if (r.get("net_r") or 0.0) > 0)
    return {
        "n_open": len(open_rows),
        "n_closed": len(closed),
        "n_pending": sum(1 for r in open_rows if r.get("entry") is None),
        "avg_r_net": _round(_mean(nets)),
        "total_r_net": _round(sum(nets)) if nets else 0.0,
        "hit_rate": _round(hits / len(closed)) if closed else None,
    }


def _forward_paper_for(hypothesis_id: str, *, fpath: str | Path | None = None,
                       jpath: str | Path | None = None) -> dict:
    state = _load_forward_state(fpath)
    promoted = state.get("promoted") or {}
    is_promoted = str(hypothesis_id) in promoted
    journal = load_forward_journal(jpath)
    rows = [r for r in journal.values() if str(r.get("hypothesis_id")) == str(hypothesis_id)]
    stats = _forward_stats_from_rows(rows)
    return {
        "promoted": is_promoted,
        "n_open": stats["n_open"],
        "n_closed": stats["n_closed"],
        "n_pending": stats["n_pending"],
        "avg_r_net": stats["avg_r_net"],
        "total_r_net": stats["total_r_net"],
        "hit_rate": stats["hit_rate"],
        "promoted_at_utc": (promoted.get(str(hypothesis_id)) or {}).get("promoted_at_utc")
        if is_promoted else None,
    }


def forward_status(hypothesis_id: str | None = None, *, forward_path: str | Path | None = None,
                   journal_path: str | Path | None = None) -> dict:
    """Статус форвардного paper-трекинга гипотез (для API/CLI)."""
    state = _load_forward_state(forward_path)
    journal = load_forward_journal(journal_path)
    promoted = state.get("promoted") or {}
    by_hyp: dict[str, list[dict]] = {}
    for row in journal.values():
        by_hyp.setdefault(str(row.get("hypothesis_id")), []).append(row)
    stats = {}
    for hid in sorted(set(promoted) | set(by_hyp)):
        st = _forward_stats_from_rows(by_hyp.get(hid, []))
        meta = promoted.get(hid) or {}
        stats[hid] = {
            "promoted": hid in promoted,
            "promoted_at_utc": meta.get("promoted_at_utc"),
            "status": meta.get("status"),
            **st,
        }
    if hypothesis_id is not None:
        if str(hypothesis_id) not in stats:
            return {"promoted": False, "n_open": 0, "n_closed": 0,
                    "n_pending": 0, "avg_r_net": None, "total_r_net": 0.0,
                    "hit_rate": None}
        return stats[str(hypothesis_id)]
    return {
        "schema_version": FORWARD_SCHEMA_VERSION,
        "updated_at_utc": state.get("updated_at_utc"),
        "last_tick_utc": state.get("last_tick_utc"),
        "promoted": stats,
    }


# ── прогон реестра ───────────────────────────────────────────────────────────

def run_registry(registry: str | Path | None = None, *, symbols: list[str] | None = None,
                 allow_network: bool = False, refresh: bool = False,
                 bars_provider: Callable[[str, str], list[dict]] | None = None,
                 funding_provider: Callable[[str], list[dict]] | None = None,
                 cost_fn=None, now: Any = None,
                 store_file: str | Path | None = None,
                 forward_file: str | Path | None = None,
                 resamples: int = DEFAULT_RESAMPLES, seed: int = DEFAULT_SEED,
                 write: bool = True) -> dict:
    """Полный прогон реестра: бэктест → метрики → гейты → хранилище."""
    started = time.time()
    defs = load_registry(registry)
    now_dt = utc_now(now) if now is not None else None
    cli_symbols = None
    if symbols:
        cli_symbols = {str(s).strip().upper() for s in symbols if str(s).strip()}
    if bars_provider is None:
        def _bars(symbol: str, tf: str) -> list[dict]:
            return load_hyp_bars(symbol, tf, allow_network=allow_network,
                                 refresh=refresh, now=now_dt)
        bars_provider = _bars
    if funding_provider is None:
        def _funding(symbol: str) -> list[dict]:
            return load_funding(symbol, allow_network=allow_network)
        funding_provider = _funding

    prep_cache: dict[tuple[str, str], dict] = {}
    funding_cache: dict[str, list[dict]] = {}

    def _prep(symbol: str, tf: str) -> dict | None:
        key = (symbol, tf)
        if key not in prep_cache:
            try:
                bars = bars_provider(symbol, tf)
            except Exception:
                bars = []
            bars = bars or []
            if now_dt is not None:
                bars = _normalize_bars(bars, tf, now=now_dt)
            prep_cache[key] = prepare_bars(bars, tf)
        prep = prep_cache[key]
        return prep if prep["n"] >= 2 else None

    def _funding_for(symbol: str) -> list[dict]:
        if symbol not in funding_cache:
            try:
                funding_cache[symbol] = funding_provider(symbol) or []
            except Exception:
                funding_cache[symbol] = []
        return funding_cache[symbol]

    trades_by_id: dict[str, list[dict]] = {}
    notes_by_id: dict[str, list[str]] = {}
    for defn in defs:
        hid = str(defn["id"])
        raw_symbols = defn["symbols"]
        target = list(ALL_SYMBOLS) if raw_symbols == ["ALL"] else list(raw_symbols)
        if cli_symbols is not None:
            target = [s for s in target if s in cli_symbols]
        trades: list[dict] = []
        notes: list[str] = []
        is_funding = defn["entry"].get("type") == "funding_extreme"
        funding_any = False
        for symbol in target:
            prep = _prep(symbol, defn["tf"])
            if prep is None:
                continue
            funding = None
            if is_funding:
                funding = _funding_for(symbol)
                if funding:
                    funding_any = True
            res = run_symbol(defn, symbol, prep, funding=funding,
                             cost_fn=cost_fn, allow_last=False, close_at_end=True)
            trades.extend(res["trades"])
        trades.sort(key=lambda t: (int(t["signal_bar_time"]), str(t["symbol"]),
                                   int(t["entry_bar_time"] or 0)))
        trades_by_id[hid] = trades
        if is_funding and not funding_any:
            notes.append("funding_data_unavailable")
        notes_by_id[hid] = notes

    order = [str(d["id"]) for d in defs]
    metrics_by_id: dict[str, dict] = {}
    p_values: dict[str, float] = {}
    for hid in order:
        m = compute_trade_metrics(trades_by_id.get(hid, []), resamples=resamples, seed=seed)
        metrics_by_id[hid] = m
        p_values[hid] = float(m.get("p_value")) if m.get("p_value") is not None else 1.0
    q_values = bh_fdr(p_values)

    matrix, days = build_daily_matrix(trades_by_id, order)
    dsr_info = deflated_sharpe_matrix(matrix, n_trials=len(order), columns=order) if len(order) else {
        "per_column": {}, "T": 0, "sr0": 0.0, "n_trials": 0}
    pbo_info = pbo_cscv(matrix, blocks=PBO_BLOCKS) if len(order) >= 2 else {
        "pbo": None, "n_splits": 0, "blocks": 0, "N": len(order), "T": len(days)}
    pbo_value = pbo_info.get("pbo")

    forward_state = _load_forward_state(forward_file)
    promoted_ids = set((forward_state.get("promoted") or {}).keys())

    records: list[dict] = []
    for defn in defs:
        hid = str(defn["id"])
        metrics = metrics_by_id[hid]
        dsr_col = (dsr_info.get("per_column") or {}).get(hid) or {}
        dsr_value = dsr_col.get("dsr")
        status, gates, reasons = _evaluate_hypothesis(
            defn, metrics, q_value=q_values.get(hid), dsr_value=dsr_value,
            pbo_value=pbo_value)
        reasons = list(reasons) + list(notes_by_id.get(hid, []))
        if notes_by_id.get(hid) and status == "rejected":
            status = "insufficient"
        trades = trades_by_id.get(hid, [])
        stored_trades = []
        for tr in trades[-TRADES_STORED:]:
            stored_trades.append({
                "symbol": tr.get("symbol"), "tf": tr.get("tf"),
                "direction": tr.get("direction"),
                "signal_utc": tr.get("signal_utc"), "entry_utc": tr.get("entry_utc"),
                "exit_utc": tr.get("exit_utc"), "entry": tr.get("entry"),
                "stop": tr.get("stop"), "target": tr.get("target"),
                "exit_price": tr.get("exit_price"), "exit_reason": tr.get("exit_reason"),
                "bars_held": tr.get("bars_held"), "gross_r": tr.get("gross_r"),
                "cost_r": tr.get("cost_r"), "net_r": tr.get("net_r"),
            })
        records.append({
            "id": hid,
            "title": defn.get("title"),
            "family": defn.get("family"),
            "horizon": defn.get("horizon"),
            "tf": defn.get("tf"),
            "status": status,
            "promoted_to_forward": bool(hid in promoted_ids),
            "status_reasons": reasons,
            "metrics": metrics,
            "gates": gates,
            "equity": metrics.get("equity") or [],
            "definition": defn,
            "trades": stored_trades,
        })

    counts = {
        "total": len(records),
        "candidate": sum(1 for r in records if r["status"] == "candidate"),
        "rejected": sum(1 for r in records if r["status"] == "rejected"),
        "insufficient": sum(1 for r in records if r["status"] == "insufficient"),
        "promoted": sum(1 for r in records if r["promoted_to_forward"]),
    }
    multiple_testing = {
        "n_tested": len(order),
        "fdr_q": FDR_Q,
        "dsr_threshold": DSR_MIN,
        "pbo_threshold": PBO_MAX,
        "bootstrap_resamples": int(resamples),
        "seed": int(seed),
        "dsr_sr0": dsr_info.get("sr0"),
        "dsr_v_sr": dsr_info.get("v_sr"),
        "dsr_T": dsr_info.get("T"),
        "pbo": pbo_value,
        "pbo_blocks": pbo_info.get("blocks"),
        "pbo_splits": pbo_info.get("n_splits"),
        "pbo_T": pbo_info.get("T"),
        "note": (
            "BH-FDR one-sided bootstrap p-value на avg_r_net>0 по всему реестру; "
            "DSR и PBO — по общей дневной матрице net R гипотез (нули в дни без сделок); "
            "N испытаний = все гипотезы реестра."
        ),
    }
    store = {
        "schema_version": SCHEMA_VERSION,
        "updated_at_utc": iso_utc(utc_now(now)) if now is not None else iso_utc(time.time()),
        "registry_hash": registry_hash(defs),
        "counts": counts,
        "multiple_testing": multiple_testing,
        "hypotheses": records,
    }
    if write:
        save_store(store, store_file)
    return {
        "store": store,
        "counts": counts,
        "multiple_testing": multiple_testing,
        "elapsed_sec": round(time.time() - started, 3),
        "elapsed": round(time.time() - started, 3),
        "store_path": str(store_path(store_file)),
        "n_hypotheses": len(records),
        "n_bars_days": len(days),
    }


# ── продвижение в форвард и paper-трекинг ────────────────────────────────────

def promote(hypothesis_id: str, *, store_file: str | Path | None = None,
            forward_file: str | Path | None = None, now: Any = None) -> dict:
    """Продвинуть candidate в форвардный paper-трекинг (идемпотентно).

    Возвращает {ok: True, promoted_to_forward: True, id, forward} или
    {ok: False, error, message, status_code} (404/409/400) — без исключений
    для ожидаемых ошибок, чтобы API/CLI могли отдать {error}.
    """
    hid = str(hypothesis_id)
    sp = store_path(store_file)
    fp = forward_path(forward_file)
    store = load_store(sp)
    hyps = store.get("hypotheses") if isinstance(store, dict) else None
    if not isinstance(hyps, list) or not hyps:
        return {"ok": False, "error": "store_missing",
                "message": "хранилище гипотез не найдено или пусто — сначала запустите run",
                "status_code": 404}
    rec = next((h for h in hyps if isinstance(h, dict) and h.get("id") == hid), None)
    if rec is None:
        return {"ok": False, "error": "not_found",
                "message": f"гипотеза не найдена: {hid}", "status_code": 404}
    status = rec.get("status")
    state = _load_forward_state(fp)
    promoted = state.get("promoted") or {}
    if status != "candidate":
        if hid in promoted and rec.get("promoted_to_forward"):
            # уже продвинута ранее: идемпотентный успех
            stats = _forward_paper_for(hid, fpath=fp)
            return {"ok": True, "promoted_to_forward": True, "id": hid,
                    "forward": stats}
        return {"ok": False, "error": "not_candidate",
                "message": f"продвигать можно только candidate; статус {hid}: {status}",
                "status": status, "status_code": 409}
    now_dt = utc_now(now)
    now_iso = iso_utc(now_dt)
    if hid not in promoted:
        promoted[hid] = {
            "id": hid,
            "title": rec.get("title"),
            "family": rec.get("family"),
            "horizon": rec.get("horizon"),
            "tf": rec.get("tf"),
            "symbols": (rec.get("definition") or {}).get("symbols"),
            "direction": (rec.get("definition") or {}).get("direction"),
            "execution": (rec.get("definition") or {}).get("execution", "market"),
            "status": "promoted",
            "promoted_at_utc": now_iso,
            "definition": rec.get("definition"),
        }
    state["promoted"] = promoted
    state["stats"] = state.get("stats") or {}
    state["stats"].setdefault(hid, {"n_open": 0, "n_closed": 0, "avg_r_net": None})
    state["updated_at_utc"] = now_iso
    _save_forward_state(state, fp)
    if not rec.get("promoted_to_forward"):
        rec["promoted_to_forward"] = True
        counts = store.get("counts") or {}
        counts["promoted"] = sum(1 for h in hyps
                                 if isinstance(h, dict) and h.get("promoted_to_forward"))
        store["counts"] = counts
        store["updated_at_utc"] = now_iso
        save_store(store, sp)
    stats = _forward_paper_for(hid, fpath=fp)
    return {"ok": True, "promoted_to_forward": True, "id": hid,
            "forward": {
                "id": hid, "status": "promoted",
                "promoted_at_utc": promoted[hid].get("promoted_at_utc"),
                "n_open": stats["n_open"], "n_closed": stats["n_closed"],
                "avg_r_net": stats["avg_r_net"], "total_r_net": stats["total_r_net"],
                "hit_rate": stats["hit_rate"],
            }}


def _forward_record_from_trade(trade: dict, *, now_dt: datetime) -> dict:
    """Преобразовать сделку/открытую позицию/ожидающий сигнал движка в запись журнала."""
    rec = {
        "schema_version": FORWARD_SCHEMA_VERSION,
        "id": f"hf_{trade['hypothesis_id']}_{trade['symbol']}_{trade['tf']}_{trade['signal_bar_time']}",
        "hypothesis_id": trade["hypothesis_id"],
        "symbol": trade["symbol"],
        "tf": trade["tf"],
        "direction": trade.get("direction"),
        "side": trade.get("side"),
        "execution": trade.get("execution"),
        "signal_bar_time": trade.get("signal_bar_time"),
        "signal_utc": trade.get("signal_utc"),
        "known_at_utc": trade.get("known_at_utc"),
        "entry_bar_time": trade.get("entry_bar_time"),
        "entry_utc": trade.get("entry_utc"),
        "entry": trade.get("entry"),
        "stop": trade.get("stop"),
        "target": trade.get("target"),
        "risk_dist": trade.get("risk_dist"),
        "exit_bar_time": trade.get("exit_bar_time"),
        "exit_time": trade.get("exit_time"),
        "exit_utc": trade.get("exit_utc"),
        "exit_price": trade.get("exit_price"),
        "exit_reason": trade.get("exit_reason"),
        "bars_held": trade.get("bars_held", 0),
        "hold_days": trade.get("hold_days"),
        "gross_r": trade.get("gross_r"),
        "cost_r": trade.get("cost_r"),
        "net_r": trade.get("net_r"),
        "cost_model": trade.get("cost_model"),
        "costs_measured": trade.get("costs_measured"),
        "costs_source": trade.get("costs_source"),
        "status": trade.get("status", "open"),
        "source": "hyp_forward",
        "recorded_at_utc": iso_utc(now_dt),
    }
    return rec


def tick_forward(now_dt: Any = None, *, allow_network: bool = True,
                 symbols: list[str] | None = None,
                 forward_file: str | Path | None = None,
                 journal_file: str | Path | None = None,
                 bars_provider: Callable[[str, str], list[dict]] | None = None,
                 funding_provider: Callable[[str], list[dict]] | None = None,
                 cost_fn=None, refresh: bool = False) -> dict:
    """Тик форвардного paper-трекинга продвинутых гипотез.

    Сканирует последний закрытый бар (движок с allow_last), пишет сигналы и
    грейды stop-first в отдельный var/desk_hyp_forward.jsonl (одна строка на
    уникальный сигнал, атомарная перезапись; закрытые записи не перегрейдятся).
    Прод-журнал/rulebook/алерты не трогает.
    """
    now = utc_now(now_dt)
    fp = forward_path(forward_file)
    jp = forward_journal_path(journal_file)
    state = _load_forward_state(fp)
    promoted = state.get("promoted") or {}
    if not promoted:
        return {"ran_at_utc": iso_utc(now), "promoted": 0, "scanned": 0,
                "created": 0, "updated": 0, "graded": 0,
                "n_open": 0, "n_closed": 0, "stats": {}, "errors": []}
    now_ts = now.timestamp()
    if bars_provider is None:
        def _bars(symbol: str, tf: str) -> list[dict]:
            return load_hyp_bars(symbol, tf, allow_network=allow_network,
                                 refresh=refresh, now=now)
        bars_provider = _bars
    if funding_provider is None:
        def _funding(symbol: str) -> list[dict]:
            return load_funding(symbol, allow_network=allow_network)
        funding_provider = _funding
    cli_symbols = {str(s).strip().upper() for s in symbols if str(s).strip()} if symbols else None
    journal = load_forward_journal(jp)
    created = updated = graded = scanned = 0
    errors: list[str] = []
    journal_changed = False

    for hid, meta in sorted(promoted.items()):
        defn = meta.get("definition")
        if not isinstance(defn, dict) or not defn.get("id"):
            errors.append(f"{hid}: нет definition в записи продвижения")
            continue
        promoted_dt = parse_iso(meta.get("promoted_at_utc"))
        promoted_ts = promoted_dt.timestamp() if promoted_dt else 0.0
        raw_symbols = defn.get("symbols") or ["ALL"]
        target = list(ALL_SYMBOLS) if raw_symbols == ["ALL"] else list(raw_symbols)
        if cli_symbols is not None:
            target = [s for s in target if s in cli_symbols]
        is_funding = defn.get("entry", {}).get("type") == "funding_extreme"
        for symbol in target:
            scanned += 1
            try:
                bars = bars_provider(symbol, defn["tf"])
            except Exception as exc:
                errors.append(f"{hid}/{symbol}: bars {type(exc).__name__}: {exc}")
                continue
            if not bars:
                continue
            bars = _normalize_bars(bars, defn["tf"], now=now)
            if not bars:
                continue
            prep = prepare_bars(bars, defn["tf"])
            if prep["n"] < 2:
                continue
            funding = None
            if is_funding:
                try:
                    funding = funding_provider(symbol)
                except Exception:
                    funding = []
            try:
                res = run_symbol(defn, symbol, prep, funding=funding, cost_fn=cost_fn,
                                 allow_last=True, min_signal_ts=promoted_ts,
                                 close_at_end=False)
            except Exception as exc:
                errors.append(f"{hid}/{symbol}: run {type(exc).__name__}: {exc}")
                continue
            items = list(res["trades"]) + list(res["open"]) + list(res["pending"])
            for item in items:
                rec = _forward_record_from_trade(item, now_dt=now)
                rid = rec["id"]
                prev = journal.get(rid)
                if prev is not None and prev.get("status") == "closed":
                    continue
                if prev is None:
                    created += 1
                    if rec.get("status") == "closed":
                        graded += 1
                    journal[rid] = rec
                    journal_changed = True
                    continue
                changed = False
                for key in ("status", "entry", "stop", "target", "exit_utc",
                            "exit_price", "exit_reason", "net_r", "gross_r",
                            "cost_r", "bars_held", "entry_utc", "exit_time"):
                    if prev.get(key) != rec.get(key):
                        changed = True
                        break
                if not changed:
                    continue
                updated += 1
                if rec.get("status") == "closed" and prev.get("status") != "closed":
                    graded += 1
                journal[rid] = rec
                journal_changed = True

    if journal_changed:
        try:
            _write_forward_journal(jp, journal)
        except OSError as exc:
            errors.append(f"journal write: {exc}")

    all_rows = list(journal.values())
    by_hyp: dict[str, list[dict]] = {}
    for row in all_rows:
        by_hyp.setdefault(str(row.get("hypothesis_id")), []).append(row)
    stats: dict[str, dict] = {}
    for hid in sorted(promoted):
        stats[hid] = _forward_stats_from_rows(by_hyp.get(hid, []))
    total_open = sum(s["n_open"] for s in stats.values())
    total_closed = sum(s["n_closed"] for s in stats.values())
    state["stats"] = stats
    state["last_tick_utc"] = iso_utc(now)
    state["updated_at_utc"] = iso_utc(now)
    _save_forward_state(state, fp)
    return {
        "ran_at_utc": iso_utc(now),
        "promoted": len(promoted),
        "scanned": scanned,
        "created": created,
        "updated": updated,
        "graded": graded,
        "n_open": total_open,
        "n_closed": total_closed,
        "stats": stats,
        "errors": errors,
    }


# ── CLI ──────────────────────────────────────────────────────────────────────

def _fmt(value: Any, nd: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, (int, float)):
        return f"{float(value):.{nd}f}"
    return str(value)


def _print_run_summary(result: dict) -> None:
    c = result.get("counts") or {}
    mt = result.get("multiple_testing") or {}
    print(f"гипотез: {c.get('total', 0)} | candidate: {c.get('candidate', 0)} | "
          f"rejected: {c.get('rejected', 0)} | insufficient: {c.get('insufficient', 0)} | "
          f"promoted: {c.get('promoted', 0)} | время: {result.get('elapsed_sec', 0):.2f} c")
    print(f"n_tested={mt.get('n_tested')} fdr_q<={mt.get('fdr_q')} "
          f"dsr>={mt.get('dsr_threshold')} pbo<{mt.get('pbo_threshold')} "
          f"pbo={_fmt(mt.get('pbo'), 3)} dsr_sr0={_fmt(mt.get('dsr_sr0'), 4)}")
    hyps = (result.get("store") or {}).get("hypotheses") or []
    if not hyps:
        print("реестр пуст или гипотез нет")
        return
    header = (f"{'ID':<30} {'СТАТУС':<13} {'N':>4} {'OOS':>4} {'AVG_R':>7} {'OOS_R':>7} "
              f"{'CI_LOW':>7} {'Q':>7} {'DSR':>6} {'PBO':>6}")
    print(header)
    print("-" * len(header))
    for rec in hyps:
        m = rec.get("metrics") or {}
        g = rec.get("gates") or {}
        print(f"{str(rec.get('id'))[:30]:<30} {str(rec.get('status')):<13} "
              f"{int(m.get('n') or 0):>4} {int(m.get('n_oos') or 0):>4} "
              f"{_fmt(m.get('avg_r_net')):>7} {_fmt(m.get('avg_r_net_oos')):>7} "
              f"{_fmt(m.get('ci_low')):>7} {_fmt(g.get('fdr_q'), 4):>7} "
              f"{_fmt(g.get('dsr'), 3):>6} {_fmt(g.get('pbo'), 3):>6}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Конвейер гипотез liquidity-desk")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="прогнать реестр и записать хранилище")
    p_run.add_argument("--registry", default=None)
    p_run.add_argument("--symbols", default="")
    p_run.add_argument("--json", action="store_true")
    p_run.add_argument("--offline", action="store_true")
    p_run.add_argument("--refresh", action="store_true")
    p_run.add_argument("--store", default=None)
    p_run.add_argument("--forward", default=None)

    p_list = sub.add_parser("list", help="список гипотез из хранилища")
    p_list.add_argument("--store", default=None)
    p_list.add_argument("--json", action="store_true")

    p_show = sub.add_parser("show", help="детали одной гипотезы")
    p_show.add_argument("id")
    p_show.add_argument("--store", default=None)
    p_show.add_argument("--forward", default=None)
    p_show.add_argument("--journal", default=None)
    p_show.add_argument("--json", action="store_true")

    p_prom = sub.add_parser("promote", help="продвинуть candidate в форвард")
    p_prom.add_argument("id")
    p_prom.add_argument("--store", default=None)
    p_prom.add_argument("--forward", default=None)
    p_prom.add_argument("--json", action="store_true")

    p_tick = sub.add_parser("tick-forward", help="тик форвардного paper-трекинга")
    p_tick.add_argument("--offline", action="store_true")
    p_tick.add_argument("--refresh", action="store_true")
    p_tick.add_argument("--forward", default=None)
    p_tick.add_argument("--journal", default=None)
    p_tick.add_argument("--json", action="store_true")

    p_claim = sub.add_parser("claim-check", help="проверка «9 из 10 возврат к свече за сутки»")
    p_claim.add_argument("--tf", default="15m,1h")
    p_claim.add_argument("--symbols", default="")
    p_claim.add_argument("--window-hours", type=float, default=24.0)
    p_claim.add_argument("--max-wick-frac", type=float, default=0.0)
    p_claim.add_argument("--min-body-atr", type=float, default=0.0)
    p_claim.add_argument("--offline", action="store_true")
    p_claim.add_argument("--refresh", action="store_true")
    p_claim.add_argument("--out", default=None)
    p_claim.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.command == "run":
        syms = [s.strip() for s in args.symbols.split(",") if s.strip()] if args.symbols else None
        try:
            result = run_registry(
                args.registry, symbols=syms, allow_network=not args.offline,
                refresh=args.refresh, now=utc_now(),
                store_file=args.store, forward_file=args.forward)
        except HypothesisRegistryError as exc:
            print("ошибка реестра:")
            for err in exc.errors:
                print(f"  - {err}")
            return 2
        if args.json:
            print(json.dumps(result.get("store") or {}, ensure_ascii=False, indent=2))
        else:
            _print_run_summary(result)
        return 0
    if args.command == "claim-check":
        tfs = [t.strip() for t in str(args.tf).split(",") if t.strip()]
        syms = [s.strip() for s in args.symbols.split(",") if s.strip()] if args.symbols else None
        results: dict[str, dict] = {}
        for tf in tfs:
            base = claim_check_nowick(
                tf=tf, symbols=syms, window_hours=args.window_hours,
                max_wick_frac=args.max_wick_frac, min_body_atr=args.min_body_atr,
                allow_network=not args.offline, refresh=args.refresh)
            strong = None
            if args.min_body_atr <= 0:
                strong = claim_check_nowick(
                    tf=tf, symbols=syms, window_hours=args.window_hours,
                    max_wick_frac=args.max_wick_frac, min_body_atr=1.0,
                    allow_network=not args.offline, refresh=args.refresh)
            results[tf] = {"all": base, "strong_1atr": strong}
        payload = {
            "window_hours": float(args.window_hours),
            "max_wick_frac": float(args.max_wick_frac),
            "min_body_atr": float(args.min_body_atr),
            "results": results,
        }
        if args.out:
            _atomic_write_json(Path(args.out), payload)
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        for tf, block in results.items():
            rows = [("все", block.get("all"))]
            if block.get("strong_1atr"):
                rows.append(("strong>=1ATR", block.get("strong_1atr")))
            for label, res in rows:
                p = (res or {}).get("pooled") or {}
                print(f"{tf} {label}: n={p.get('n')} hits={p.get('hits')} "
                      f"rate={_fmt(p.get('hit_rate'), 3)} "
                      f"CI=[{_fmt(p.get('ci_low'), 3)},{_fmt(p.get('ci_high'), 3)}] "
                      f"bull={p.get('bull_hits')}/{p.get('bull_n')} "
                      f"bear={p.get('bear_hits')}/{p.get('bear_n')} "
                      f"censored={p.get('censored')} | база={_fmt(p.get('baseline_rate'), 3)} "
                      f"[{_fmt(p.get('baseline_ci_low'), 3)},{_fmt(p.get('baseline_ci_high'), 3)}] "
                      f"(n={p.get('baseline_n')})")
                for sym, st in ((res or {}).get("per_symbol") or {}).items():
                    print(f"  {sym:<7} n={st.get('n'):>5} hits={st.get('hits'):>5} "
                          f"rate={_fmt(st.get('hit_rate'), 3)} "
                          f"CI=[{_fmt(st.get('ci_low'), 3)},{_fmt(st.get('ci_high'), 3)}]")
        return 0
    if args.command == "list":
        store = load_store(args.store)
        hyps = store.get("hypotheses") or []
        if args.json:
            print(json.dumps({
                "schema_version": store.get("schema_version"),
                "updated_at_utc": store.get("updated_at_utc"),
                "counts": store.get("counts") or {},
                "hypotheses": [{
                    "id": h.get("id"), "title": h.get("title"),
                    "status": h.get("status"),
                    "promoted_to_forward": h.get("promoted_to_forward"),
                    "metrics": h.get("metrics"), "gates": h.get("gates"),
                } for h in hyps],
            }, ensure_ascii=False, indent=2))
            return 0
        if not hyps:
            print("хранилище пусто — запустите run")
            return 0
        c = store.get("counts") or {}
        print(f"всего: {c.get('total', 0)} | candidate: {c.get('candidate', 0)} | "
              f"rejected: {c.get('rejected', 0)} | insufficient: {c.get('insufficient', 0)} | "
              f"promoted: {c.get('promoted', 0)}")
        for h in hyps:
            m = h.get("metrics") or {}
            print(f"{h.get('id'):<30} {h.get('status'):<13} n={m.get('n')} "
                  f"avg_r_net={_fmt(m.get('avg_r_net'))} oos={_fmt(m.get('avg_r_net_oos'))}")
        return 0
    if args.command == "show":
        store = load_store(args.store)
        rec = next((h for h in (store.get("hypotheses") or [])
                    if isinstance(h, dict) and h.get("id") == args.id), None)
        if rec is None:
            print(f"гипотеза не найдена: {args.id}")
            return 1
        detail = {
            "id": rec.get("id"), "title": rec.get("title"),
            "status": rec.get("status"),
            "promoted_to_forward": rec.get("promoted_to_forward"),
            "status_reasons": rec.get("status_reasons") or [],
            "definition": rec.get("definition"),
            "metrics": rec.get("metrics"), "gates": rec.get("gates"),
            "per_symbol": (rec.get("metrics") or {}).get("per_symbol"),
            "per_year": (rec.get("metrics") or {}).get("per_year"),
            "equity": rec.get("equity"),
            "trades": rec.get("trades"),
            "forward_paper": _forward_paper_for(args.id, fpath=args.forward,
                                                jpath=args.journal),
        }
        if args.json:
            print(json.dumps(detail, ensure_ascii=False, indent=2))
            return 0
        m = detail["metrics"] or {}
        g = detail["gates"] or {}
        print(f"{detail['id']} — {detail['title']}")
        print(f"статус: {detail['status']} | промоушен: {_fmt(detail['promoted_to_forward'])}")
        if detail["status_reasons"]:
            print("причины: " + ", ".join(detail["status_reasons"]))
        print(f"n={m.get('n')} oos={m.get('n_oos')} hit={_fmt(m.get('hit_rate'))} "
              f"avg_r_net={_fmt(m.get('avg_r_net'))} oos_avg={_fmt(m.get('avg_r_net_oos'))} "
              f"ci_low={_fmt(m.get('ci_low'))} total={_fmt(m.get('total_r_net'))} "
              f"max_dd={_fmt(m.get('max_dd_r'))} cost_avg={_fmt(m.get('cost_r_avg'))}")
        print(f"гейты: q={_fmt(g.get('fdr_q'), 4)} dsr={_fmt(g.get('dsr'))} "
              f"pbo={_fmt(g.get('pbo'))} ci_positive={_fmt(g.get('ci_positive'))} "
              f"symbols_positive={_fmt(g.get('symbols_positive'))} "
              f"years_positive={_fmt(g.get('years_positive'))}")
        fp = detail["forward_paper"]
        print(f"форвард: promoted={_fmt(fp.get('promoted'))} open={fp.get('n_open')} "
              f"closed={fp.get('n_closed')} avg_r_net={_fmt(fp.get('avg_r_net'))}")
        return 0
    if args.command == "promote":
        res = promote(args.id, store_file=args.store, forward_file=args.forward)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif res.get("ok"):
            fw = res.get("forward") or {}
            print(f"продвинута в форвард: {res['id']} "
                  f"(promoted_at={fw.get('promoted_at_utc')})")
        else:
            print(f"ошибка: {res.get('error')} — {res.get('message')}")
        return 0 if res.get("ok") else 1
    if args.command == "tick-forward":
        res = tick_forward(utc_now(), allow_network=not args.offline,
                           refresh=args.refresh, forward_file=args.forward,
                           journal_file=args.journal)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"promoted={res.get('promoted')} scanned={res.get('scanned')} "
                  f"created={res.get('created')} updated={res.get('updated')} "
                  f"graded={res.get('graded')} open={res.get('n_open')} "
                  f"closed={res.get('n_closed')}")
            for hid, st in sorted((res.get("stats") or {}).items()):
                print(f"  {hid}: open={st.get('n_open')} closed={st.get('n_closed')} "
                      f"avg_r_net={_fmt(st.get('avg_r_net'))}")
            for err in res.get("errors") or []:
                print(f"  ошибка: {err}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
