"""experiments.py — изолированный слой форвардных paper-экспериментов (A/B).

Зачем: research/entry_analysis.py (HOME-26) отклонил все гипотезы строгими
гейтами, но два структурных кандидата — orb_m15 и equal_highs_lows_sweep со
стопом ×3 и maker-исполнением (maker_both) — остались «может быть». Проверить
их можно только проспективно на новых барах, без подгонки.

Что делает модуль:
- сканирует те же закрытые M15-бары, что и форвард, и записывает сигналы
  вариантов в ОТДЕЛЬНЫЙ append-only журнал var/desk_experiments.jsonl;
- геометрия стопа/цели повторяет entry_analysis: риск = 3 × базовый риск
  (|next_open - stop_base|), стоп = entry - side*risk, цель = entry + side*tp_r*risk;
- вход — лимит (maker) на open следующего бара, фил только если бар коснулся
  лимита (без оптимистичных поблажек); цель — лимит (maker), фил только при
  касании цены цели; стоп — маркет (taker), stop-first внутри бара;
- грейдер — единый desk/grader.py (stop-first, timeout, MFE/MAE), издержки
  пересчитываются по явной модели maker_both_v1 (см. COST_MODEL_DOC) и
  записываются в каждый сигнал (cost_r, costs_source, costs_measured);
- НИЧЕГО не пишет в прод-журнал var/desk_predictions.jsonl, не участвует в
  /api/desk/signals, /api/desk/accuracy, rulebook, Telegram-алертах и дайджесте;
- lock: var/desk_experiments.lock (как у форварда, устаревший > 600 c снимается);
- CLI: python -m liquidity_desk.desk.experiments --report [--tick --offline]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from liquidity_desk.desk import context as context_mod
from liquidity_desk.desk import grader
from liquidity_desk.desk import journal as journal_mod
from liquidity_desk.desk import settings as settings_mod
from liquidity_desk.desk.models import (
    CLOSED_STATUSES, compute_known_at, finite, iso_utc, make_signal_id,
    parse_iso, utc_now,
)

HERE = Path(__file__).resolve().parents[2]
DEFAULT_PATH = HERE / "var" / "desk_experiments.jsonl"
ENV_PATH = "LD_DESK_EXPERIMENTS"
ENV_SYMBOLS = "LD_DESK_EXPERIMENTS_SYMBOLS"
SCHEMA_VERSION = "desk_experiments_v1"
LATENCY_S = 5
TF = "15m"
TF_SEC = 900
M15_WINDOW = 32
MIN_WARMUP_BARS = 60
MIN_SAMPLE = 30
STOP_MULT = 3.0
FALLBACK_COST_R = 0.05
WINDOW_BY_RULE = {
    "orb_m15": 32, "liquidity_sweep_m15": 32, "bos_fvg_retest_m15": 32,
    "ema_pullback_m15": 32, "session_extreme_raid": 20,
    "equal_highs_lows_sweep": 24, "vwap_reclaim": 24,
}

COST_MODEL = "maker_both_v1"
COST_MODEL_DOC = {
    "id": COST_MODEL,
    "formula": (
        "total_pct = 0.5*spread_pct + 0.5*commission_pct + swap_pct_per_day*days "
        "+ slippage_pct; cost_r = |entry| * total_pct / risk"
    ),
    "params_source": "core/costs.py: symbol_costs(symbol) (config/costs.json + config/costs_measured.json)",
    "assumption": (
        "Вход лимитом (maker) и цель лимитом (maker), стоп маркетом (taker). "
        "Комиссия commission_pct — roundtrip тейкера (2 стороны); в модели берём "
        "0.5*commission_pct: одна сторона платит тейкера, maker-комиссия принята 0 "
        "(для TP-выхода это консервативно — переплата против двух maker-сторон). "
        "Спред: 0.5*spread_pct (лимитный вход экономит половину спреда, стоп-выход "
        "маркетом платит спред). Своп и slippage — как в базовой модели. "
        "Формула совпадает с maker_both в research/entry_analysis.py (_variant_cost). "
        "BTCUSD: комиссия/спред measured=true (публичные тарифы Binance Spot / Kraken); "
        "FX/XAU/DAX: assumption, measured=false."
    ),
    "fill": (
        "Вход: лимит по цене open следующего бара; фил только если бар коснулся "
        "лимита (low<=limit для long / high>=limit для short). Бар открывается на "
        "цене лимита, поэтому касание выполнено на open — это допущение модели, "
        "стакан/филы не наблюдаются (fills_measured=false). Цель: лимит на цене "
        "цели, фил только при high>=target (long) / low<=target (short). Стоп: "
        "маркет, фил при касании stop-first."
    ),
    "fills_measured": False,
}
FILL_ASSUMPTION = {
    "entry": "limit_at_next_open",
    "entry_fill": "touched_limit_only",
    "target": "limit_touch_only",
    "stop": "market_stop_first",
    "fills_measured": False,
    "note": "без стакана/тиков: фил только при касании цены лимита, без проскальзывания сверх slippage_pct",
}

VARIANTS = (
    {
        "experiment_id": "exp_orb_wide_maker",
        "base_rule_id": "orb_m15",
        "stop_mult": STOP_MULT,
        "cost_model": COST_MODEL,
        "label": "ORB M15, стоп ×3, maker-вход/цель",
        "description": (
            "Кандидат HOME-26: orb_m15 со стопом в 3 раза шире базового, вход "
            "лимитом на open следующего бара, цель лимитом (R:R правила от нового "
            "риска), стоп маркетом; издержки maker_both_v1."
        ),
    },
    {
        "experiment_id": "exp_eqh_wide_maker",
        "base_rule_id": "equal_highs_lows_sweep",
        "stop_mult": STOP_MULT,
        "cost_model": COST_MODEL,
        "label": "Equal Highs/Lows Sweep M15, стоп ×3, maker-вход/цель",
        "description": (
            "Кандидат HOME-26: equal_highs_lows_sweep со стопом в 3 раза шире "
            "базового, вход лимитом на open следующего бара, цель лимитом (R:R "
            "правила от нового риска), стоп маркетом; издержки maker_both_v1."
        ),
    },
)

_LOCK = threading.RLock()
_LATEST_CACHE: dict[str, tuple[tuple[int, int], dict[str, dict]]] = {}
_IMMUTABLE_KEYS = (
    "id", "schema_version", "experiment_id", "base_rule_id", "created_at_utc",
    "known_at_utc", "expires_at_utc", "window_bars", "tf", "symbol", "direction",
    "rule_id", "rule_version", "setup_name", "entry", "invalidation", "targets",
    "rr", "risk", "risk_base", "base_stop", "stop_mult", "cost_model",
    "fill_assumption", "rationale", "context", "source", "rulebook_status",
    "bar_time", "forward_run_id", "detected_at_utc", "late", "late_sec",
)


def experiments_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_PATH, "").strip()
    return Path(env) if env else DEFAULT_PATH


def lock_path(path: str | Path | None = None) -> Path:
    return experiments_path(path).with_suffix(".lock")


def variant_by_id(experiment_id: str) -> dict | None:
    for variant in VARIANTS:
        if variant["experiment_id"] == experiment_id:
            return dict(variant)
    return None


# ── файловая блокировка ──────────────────────────────────────────────────────

def _acquire_lock(path: str | Path | None = None) -> bool:
    p = lock_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        if p.is_file() and time.time() - p.stat().st_mtime > 600:
            p.unlink()
    except OSError:
        pass
    try:
        fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        return False
    except OSError:
        return True


def _release_lock(path: str | Path | None = None) -> None:
    try:
        lock_path(path).unlink()
    except OSError:
        pass


# ── append-only хранилище ────────────────────────────────────────────────────

def _read_lines(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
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


def _stat_sig(p: Path) -> tuple[int, int]:
    try:
        st = p.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return (0, 0)


def _merge_rows(rows: list[dict]) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for row in rows:
        sid = str(row.get("id"))
        prev = latest.get(sid)
        if prev is None:
            latest[sid] = row
            continue
        merged = dict(prev)
        for key in _IMMUTABLE_KEYS:
            if merged.get(key) is None and row.get(key) is not None:
                merged[key] = row[key]
        for key, value in row.items():
            if key in _IMMUTABLE_KEYS or key in ("event", "recorded_at_utc"):
                continue
            merged[key] = value
        if prev.get("status") in CLOSED_STATUSES and prev.get("outcome") is not None:
            merged["status"] = prev.get("status")
            merged["outcome"] = prev.get("outcome")
            for key in ("cost_r", "costs_source", "costs_measured"):
                if prev.get(key) is not None:
                    merged[key] = prev.get(key)
        latest[sid] = merged
    return latest


def load_latest(path: str | Path | None = None) -> dict[str, dict]:
    """id -> последний снимок экспериментального сигнала."""
    p = experiments_path(path)
    key = str(p)
    with _LOCK:
        if not p.is_file():
            _LATEST_CACHE.pop(key, None)
            return {}
        sig = _stat_sig(p)
        entry = _LATEST_CACHE.get(key)
        if entry is not None and entry[0] == sig:
            return entry[1]
        latest = _merge_rows(_read_lines(p))
        _LATEST_CACHE[key] = (sig, latest)
        return latest


def load_signals(path: str | Path | None = None) -> list[dict]:
    """Все экспериментальные сигналы, новые сверху."""
    p = experiments_path(path)
    with _LOCK:
        latest = load_latest(p)
        signals = list(latest.values())
    signals.sort(key=lambda s: (
        str(s.get("known_at_utc") or s.get("created_at_utc") or ""),
        str(s.get("id") or ""),
    ), reverse=True)
    return signals


def _append(path: Path, event: str, record: dict, now: Any = None) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    row = dict(record)
    row["event"] = event
    row["recorded_at_utc"] = iso_utc(now) or iso_utc(time.time())
    line = json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
    with _LOCK:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line)
        key = str(path)
        entry = _LATEST_CACHE.get(key)
        if entry is not None and row.get("id"):
            latest = dict(entry[1])
            latest[str(row["id"])] = row
            _LATEST_CACHE[key] = (_stat_sig(path), latest)
        else:
            _LATEST_CACHE.pop(key, None)
    return row


def _normalize_experiment(raw: dict) -> dict:
    data = dict(raw or {})
    data.setdefault("schema_version", SCHEMA_VERSION)
    data["source"] = "experiment"
    data["rulebook_status"] = "experiment"
    data["symbol"] = str(data.get("symbol") or "").upper() or None
    data["tf"] = str(data.get("tf") or TF).lower()
    if data.get("entry") is None:
        data["entry"] = {"price": None, "zone": None}
    if data.get("invalidation") is None:
        data["invalidation"] = {"price": None, "reason": None}
    if data.get("targets") is None:
        data["targets"] = []
    data["status"] = str(data.get("status") or "triggered")
    return data


def record_signal(signal: dict, path: str | Path | None = None,
                  now: Any = None, event: str | None = None) -> dict:
    """Идемпотентная запись в отдельный журнал экспериментов.

    Новый id -> append (created). Закрытый сигнал не переписывается.
    Открытый: append перехода только если изменились status/outcome/издержки.
    """
    p = experiments_path(path)
    normalized = _normalize_experiment(signal)
    sid = str(normalized.get("id") or "")
    if not sid:
        raise ValueError("experiment signal id is required")
    with _LOCK:
        latest = load_latest(p).get(sid)
        if latest is None:
            rec = _append(p, event or "created", normalized, now=now)
            return {"id": sid, "created": True, "updated": True, "record": rec}
        if latest.get("status") in CLOSED_STATUSES and latest.get("outcome") is not None:
            return {"id": sid, "created": False, "updated": False, "record": latest}
        merged = dict(latest)
        for key in _IMMUTABLE_KEYS:
            if merged.get(key) is None and normalized.get(key) is not None:
                merged[key] = normalized[key]
        changed = False
        for key in ("status", "outcome", "cost_r", "costs_source", "costs_measured"):
            new_val = normalized.get(key)
            if new_val is not None and merged.get(key) != new_val:
                merged[key] = new_val
                changed = True
        if not changed:
            return {"id": sid, "created": False, "updated": False, "record": latest}
        rec = _append(p, event or "graded", merged, now=now)
        return {"id": sid, "created": False, "updated": True, "record": rec}


# ── геометрия и издержки (совпадают с entry_analysis) ────────────────────────

def variant_geometry(entry: float, stop_base: float, side: int, tp_r: float,
                     stop_mult: float = STOP_MULT) -> dict | None:
    """Стоп × stop_mult от базового риска, цель — tp_r нового риска.

    Точная формула entry_analysis._simulate: risk = |entry - stop_base| * stop_mult,
    stop = entry - side*risk, target = entry + side*tp_r*risk.
    """
    try:
        entry = float(entry)
        stop_base = float(stop_base)
        side = int(side)
        tp_r = float(tp_r)
        stop_mult = float(stop_mult)
    except (TypeError, ValueError):
        return None
    if side not in (1, -1):
        return None
    if not all(finite(v) for v in (entry, stop_base, tp_r, stop_mult)):
        return None
    if entry <= 0 or tp_r <= 0 or stop_mult <= 0:
        return None
    risk_base = (entry - stop_base) * side
    if risk_base <= 0:
        return None
    risk = risk_base * stop_mult
    return {
        "entry": entry, "base_stop": stop_base, "side": side,
        "risk_base": risk_base, "risk": risk, "stop_mult": stop_mult,
        "stop": entry - side * risk,
        "target": entry + side * tp_r * risk,
        "tp_r": tp_r,
    }


def cost_for_signal(symbol: str, entry: float, risk: float, days: float = 0.0) -> dict:
    """Явная модель издержек maker_both_v1 (см. COST_MODEL_DOC)."""
    try:
        from liquidity_desk.core.costs import symbol_costs
        c = symbol_costs(symbol)
        spread = float(c.get("spread_pct") or 0.0)
        commission = float(c.get("commission_pct") or 0.0)
        swap = float(c.get("swap_pct_per_day") or 0.0) * max(0.0, float(days or 0.0))
        slippage = float(c.get("slippage_pct") or 0.0)
        total_pct = max(0.0, 0.5 * spread + 0.5 * commission + swap + slippage)
        risk_f = float(risk)
        cost_r = abs(float(entry)) * total_pct / risk_f if risk_f > 0 else 0.0
        source = str(c.get("source") or "assumption")
        return {
            "cost_r": cost_r, "total_pct": total_pct,
            "measured": bool(c.get("measured")),
            "source": f"{COST_MODEL}:{source}",
            "base_source": source, "cost_model": COST_MODEL,
        }
    except Exception:
        return {
            "cost_r": FALLBACK_COST_R, "total_pct": 0.0, "measured": False,
            "source": f"{COST_MODEL}:assumption-fallback",
            "base_source": "assumption-fallback", "cost_model": COST_MODEL,
        }


def _apply_experiment_cost(sig: dict) -> dict:
    """Пересчитать outcome.r/cost_r по модели maker_both_v1 (грейдер дал gross)."""
    outcome = dict(sig.get("outcome") or {})
    gross = float(outcome.get("gross_r") or 0.0)
    exit_dt = parse_iso(outcome.get("exit_at_utc"))
    bar_time = int(sig.get("bar_time") or 0)
    days = 0.0
    if exit_dt is not None:
        days = max(0.0, (exit_dt.timestamp() - (bar_time + TF_SEC)) / 86400.0)
    risk = float(sig.get("risk") or 0.0)
    entry_raw = sig.get("entry")
    entry = float(entry_raw.get("price")) if isinstance(entry_raw, dict) \
        else float(entry_raw or 0.0)
    cost = cost_for_signal(str(sig.get("symbol") or ""), entry, risk, days)
    outcome["gross_r"] = round(gross, 4)
    outcome["cost_r"] = round(cost["cost_r"], 4)
    outcome["r"] = round(gross - cost["cost_r"], 4)
    outcome["costs_measured"] = bool(cost["measured"])
    outcome["costs_source"] = cost["source"]
    outcome["cost_model"] = COST_MODEL
    outcome["hold_days"] = round(days, 6)
    sig["outcome"] = outcome
    sig["cost_r"] = round(cost["cost_r"], 4)
    sig["costs_source"] = cost["source"]
    sig["costs_measured"] = bool(cost["measured"])
    return sig


# ── сканирование и грейдинг ──────────────────────────────────────────────────

def _closed_m15(bars: list[dict], now_ts: float) -> list[dict]:
    out = []
    for b in bars:
        try:
            t = int(b["time"])
            if t + TF_SEC <= now_ts - LATENCY_S:
                out.append({
                    "time": t, "open": float(b["open"]), "high": float(b["high"]),
                    "low": float(b["low"]), "close": float(b["close"]),
                    "volume": float(b.get("volume") or 0.0),
                })
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _next_bar(bars: list[dict], bar_time: int) -> dict | None:
    target = int(bar_time) + TF_SEC
    for b in bars:
        try:
            if int(b["time"]) == target:
                return b
        except (KeyError, TypeError, ValueError):
            continue
    return None


def _symbols(override: list[str] | None = None) -> list[str]:
    if override:
        return [str(s).upper() for s in override if s]
    env = os.environ.get(ENV_SYMBOLS, "").strip()
    if env:
        return [s.strip().upper() for s in env.split(",") if s.strip()]
    watch = settings_mod.load_settings().get("watchlist") or []
    out = []
    for item in watch:
        sym = item.get("symbol") if isinstance(item, dict) else str(item)
        if sym:
            out.append(str(sym).upper())
    return out


def _build_signal(variant: dict, symbol: str, side: int, entry: float,
                  stop_base: float, tp_r: float, window: int, bar_time: int,
                  now_dt: datetime, run_id: str) -> dict | None:
    geo = variant_geometry(entry, stop_base, side, tp_r, variant["stop_mult"])
    if geo is None:
        return None
    known_at = compute_known_at(bar_time, TF, LATENCY_S)
    known_dt = parse_iso(known_at)
    bar_close_ts = float(bar_time) + TF_SEC
    late_sec = round(max(0.0, now_dt.timestamp() - bar_close_ts), 1)
    late = bool(now_dt.timestamp() - bar_close_ts > TF_SEC)
    exp_id = variant["experiment_id"]
    direction = "long" if side == 1 else "short"
    sid = make_signal_id(known_at, symbol, exp_id, TF)
    entry_cost = cost_for_signal(symbol, geo["entry"], geo["risk"], 0.0)
    stop_mult = geo["stop_mult"]
    facts = [
        {"label": "Эксперимент", "value": exp_id},
        {"label": "Базовое правило", "value": variant["base_rule_id"]},
        {"label": "Бар сигнала", "value": iso_utc(bar_time)},
        {"label": "Вход (лимит на open след. бара)", "value": f"{geo['entry']:.6g}"},
        {"label": f"Стоп (×{stop_mult:g} от базового риска)", "value": f"{geo['stop']:.6g}"},
        {"label": "Цель (лимит)", "value": f"{geo['target']:.6g}"},
        {"label": "Риск (1R)", "value": f"{geo['risk']:.6g}"},
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "id": sid,
        "experiment_id": exp_id,
        "base_rule_id": variant["base_rule_id"],
        "rule_id": exp_id,
        "rule_version": "exp1",
        "setup_name": variant["label"],
        "tf": TF,
        "symbol": symbol.upper(),
        "direction": direction,
        "status": "triggered",
        "created_at_utc": iso_utc(now_dt),
        "known_at_utc": known_at,
        "expires_at_utc": iso_utc(known_dt.timestamp() + window * TF_SEC) if known_dt else None,
        "window_bars": int(window),
        "bar_time": int(bar_time),
        "entry": {"price": round(geo["entry"], 8), "zone": None},
        "invalidation": {
            "price": round(geo["stop"], 8),
            "reason": f"стоп ×{stop_mult:g} от базового риска",
        },
        "targets": [{"price": round(geo["target"], 8), "label": "TP1",
                     "r": round(geo["tp_r"], 2)}],
        "rr": round(geo["tp_r"], 2),
        "risk": round(geo["risk"], 8),
        "risk_base": round(geo["risk_base"], 8),
        "base_stop": round(float(stop_base), 8),
        "stop_mult": stop_mult,
        "cost_model": COST_MODEL,
        "cost_r": round(entry_cost["cost_r"], 4),
        "costs_source": entry_cost["source"],
        "costs_measured": bool(entry_cost["measured"]),
        "fill_assumption": dict(FILL_ASSUMPTION),
        "rationale": {
            "facts": facts,
            "mechanism": variant["description"],
            "rule_summary": variant["label"],
            "invalidation_text": (
                f"касание {round(geo['stop'], 8)} или истечение {window} баров"
            ),
        },
        "context": {
            "late": late, "late_sec": late_sec,
            "detected_at_utc": iso_utc(now_dt),
            "forward_run_id": run_id,
            "experiment_id": exp_id,
            "base_rule_id": variant["base_rule_id"],
            "base_stop": round(float(stop_base), 8),
            "risk_base": round(geo["risk_base"], 8),
            "risk": round(geo["risk"], 8),
            "stop_mult": stop_mult,
            "cost_model": COST_MODEL,
            "fill_assumption": dict(FILL_ASSUMPTION),
        },
        "outcome": None,
        "source": "experiment",
        "rulebook_status": "experiment",
        "forward_run_id": run_id,
        "detected_at_utc": iso_utc(now_dt),
        "late": late,
        "late_sec": late_sec,
    }


def _detect_from_closed(base_rule_id: str, rows: list[dict],
                        next_bar: dict) -> dict | None:
    """Детектор правила на последнем закрытом баре без будущих данных.

    Детектору нужен факт существования следующего бара (orb_m15: j < n-1;
    entry_bar = j+1). Передаём плейсхолдер с временем следующего бара и
    ТОЛЬКО его open (high=low=close=open), без high/low/close формирующегося
    бара — так детекция совпадает с backfill/entry_analysis и не подглядывает
    в будущее.
    """
    from liquidity_desk.research import m15_strategies as m15
    detectors = {
        "orb_m15": m15.orb_m15,
        "liquidity_sweep_m15": m15.liquidity_sweep_m15,
        "bos_fvg_retest_m15": m15.bos_fvg_retest_m15,
        "ema_pullback_m15": m15.ema_pullback_m15,
        "session_extreme_raid": m15.session_extreme_raid,
        "equal_highs_lows_sweep": m15.equal_highs_lows_sweep,
        "vwap_reclaim": m15.vwap_reclaim,
    }
    fn = detectors.get(base_rule_id)
    if fn is None:
        return None
    nxt = {"time": int(next_bar["time"]), "open": float(next_bar["open"]),
           "high": float(next_bar["open"]), "low": float(next_bar["open"]),
           "close": float(next_bar["open"]), "volume": 0.0}
    try:
        events = fn(list(rows) + [nxt])
    except Exception:
        return None
    last_idx = len(rows) - 1
    ev = next((e for e in reversed(events)
               if int(e.get("signal_bar", -1)) == last_idx), None)
    if not ev:
        return None
    side = int(ev.get("side") or 0)
    if side not in (1, -1):
        return None
    try:
        stop = float(ev["stop"])
        tp_r = float(ev.get("tp_r") or 2.0)
    except (KeyError, TypeError, ValueError):
        return None
    window = int(ev.get("window_bars") or WINDOW_BY_RULE.get(base_rule_id, M15_WINDOW))
    return {"side": "long" if side == 1 else "short", "stop": stop,
            "tp_r": tp_r, "window_bars": window}


def scan_symbol(symbol: str, now_dt: datetime, run_id: str,
                latest: dict[str, dict] | None = None) -> tuple[list[dict], dict]:
    """Найти сигналы вариантов на последнем закрытом M15-баре символа."""
    out: list[dict] = []
    skipped = {"rule_no_signal": 0, "next_open_missing": 0,
               "fill_not_touched": 0, "invalid_geometry": 0, "duplicate": 0}
    latest = latest if latest is not None else {}
    now_ts = now_dt.timestamp()
    bars = context_mod.load_bars(symbol, TF, allow_network=False,
                                 now=now_dt).get("bars") or []
    rows = _closed_m15(bars, now_ts)
    if len(rows) < MIN_WARMUP_BARS:
        return out, skipped
    bar_time = int(rows[-1]["time"])
    next_bar = _next_bar(bars, bar_time)
    for variant in VARIANTS:
        if next_bar is None:
            skipped["next_open_missing"] += 1
            continue
        try:
            sig = _detect_from_closed(variant["base_rule_id"], rows, next_bar)
        except Exception:
            sig = None
        if not sig:
            skipped["rule_no_signal"] += 1
            continue
        side = 1 if sig.get("side") == "long" else -1
        stop_base = float(sig.get("stop") or 0.0)
        tp_r = float(sig.get("tp_r") or 2.0)
        window = int(sig.get("window_bars") or M15_WINDOW)
        try:
            limit = float(next_bar.get("open"))
            nb_low = float(next_bar.get("low"))
            nb_high = float(next_bar.get("high"))
        except (KeyError, TypeError, ValueError):
            skipped["next_open_missing"] += 1
            continue
        if not finite(limit) or limit <= 0:
            skipped["next_open_missing"] += 1
            continue
        touched = (nb_low <= limit) if side == 1 else (nb_high >= limit)
        if not touched:
            skipped["fill_not_touched"] += 1
            continue
        exp_sig = _build_signal(variant, symbol, side, limit, stop_base, tp_r,
                                window, bar_time, now_dt, run_id)
        if exp_sig is None:
            skipped["invalid_geometry"] += 1
            continue
        if exp_sig["id"] in latest:
            skipped["duplicate"] += 1
            continue
        out.append(exp_sig)
    return out, skipped


def grade_open(now: Any = None, *, allow_network: bool = False,
               path: str | Path | None = None) -> dict:
    """Перегрейдить открытые экспериментальные сигналы единым грейдером."""
    now_dt = utc_now(now)
    latest = load_latest(path)
    open_sigs = [s for s in latest.values()
                 if s.get("status") not in CLOSED_STATUSES]
    if not open_sigs:
        return {"checked": 0, "graded": 0, "written": 0, "pending": 0}
    bars_by_symbol: dict[str, list[dict] | None] = {}
    for sym in sorted({str(s.get("symbol") or "") for s in open_sigs}):
        try:
            bars_by_symbol[sym] = context_mod.get_bars_for_grading(
                sym, TF, allow_network=allow_network, now=now_dt)
        except Exception:
            bars_by_symbol[sym] = None
    graded = written = pending = 0
    for sig in open_sigs:
        bars = bars_by_symbol.get(str(sig.get("symbol") or ""))
        try:
            g = grader.grade_signal(sig, bars, now=now_dt, latency_s=LATENCY_S)
        except Exception:
            g = None
        if g is None:
            pending += 1
            continue
        if g.get("status") == sig.get("status") and g.get("outcome") == sig.get("outcome"):
            pending += 1
            continue
        _apply_experiment_cost(g)
        res = record_signal(g, path=path, now=now_dt, event="graded")
        graded += 1
        if res.get("updated"):
            written += 1
    return {"checked": len(open_sigs), "graded": graded,
            "written": written, "pending": pending}


def tick(now: Any = None, *, allow_network: bool = True,
         symbols: list[str] | None = None, run_id: str | None = None,
         refresh: bool = True, grade_allow_network: bool | None = None,
         path: str | Path | None = None) -> dict:
    """Один проход: (refresh) -> scan последних закрытых баров -> grade открытых."""
    now_dt = utc_now(now)
    if not _acquire_lock(path):
        return {"ran_at_utc": iso_utc(now_dt), "skipped": "locked",
                "scanned": 0, "created": 0, "graded": 0, "open": 0,
                "skipped_reasons": {}, "errors": []}
    errors: list[str] = []
    try:
        syms = _symbols(symbols)
        if run_id is None:
            run_id = f"exp_{now_dt.strftime('%Y%m%dT%H%M%SZ')}"
        if refresh and allow_network:
            for sym in syms:
                try:
                    context_mod.refresh_symbol(sym, timeframes=(TF,), now=now_dt)
                except Exception as exc:
                    errors.append(f"{sym}: refresh {type(exc).__name__}: {exc}")
        latest = load_latest(path)
        created = 0
        scanned = 0
        skipped_reasons: dict[str, int] = {}
        for sym in syms:
            scanned += 1
            try:
                sigs, skipped = scan_symbol(sym, now_dt, run_id, latest)
            except Exception as exc:
                errors.append(f"{sym}: scan {type(exc).__name__}: {exc}")
                continue
            for key, val in skipped.items():
                skipped_reasons[key] = skipped_reasons.get(key, 0) + int(val)
            for sig in sigs:
                try:
                    res = record_signal(sig, path=path, now=now_dt, event="created")
                    if res.get("created"):
                        created += 1
                        latest[str(sig["id"])] = res.get("record") or sig
                except Exception as exc:
                    errors.append(f"{sym}: record {type(exc).__name__}: {exc}")
        if grade_allow_network is None:
            grade_allow_network = allow_network
        grade_res = {"checked": 0, "graded": 0, "written": 0, "pending": 0}
        try:
            grade_res = grade_open(now_dt, allow_network=bool(grade_allow_network),
                                   path=path)
        except Exception as exc:
            errors.append(f"grade {type(exc).__name__}: {exc}")
        after = load_latest(path)
        open_n = sum(1 for s in after.values()
                     if s.get("status") not in CLOSED_STATUSES)
        return {
            "ran_at_utc": iso_utc(now_dt), "scanned": scanned,
            "created": created, "graded": int(grade_res.get("graded") or 0),
            "open": open_n, "skipped_reasons": skipped_reasons, "errors": errors,
        }
    finally:
        _release_lock(path)


# ── отчётность ───────────────────────────────────────────────────────────────

def _wilson(hits: int, n: int, z: float = 1.96) -> list[float] | None:
    if n <= 0:
        return None
    p = hits / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def _closed_metrics(signals: list[dict]) -> dict:
    closed = [s for s in signals
              if s.get("status") in CLOSED_STATUSES
              and isinstance(s.get("outcome"), dict)
              and finite((s.get("outcome") or {}).get("r"))]
    n = len(closed)
    hits = sum(1 for s in closed if (s.get("outcome") or {}).get("reason") == "tp")
    rs = [float(s["outcome"]["r"]) for s in closed]
    ordered = sorted(closed, key=lambda s: str((s.get("outcome") or {}).get("exit_at_utc") or ""))
    equity = peak = dd = 0.0
    for s in ordered:
        equity += float(s["outcome"]["r"])
        peak = max(peak, equity)
        dd = min(dd, equity - peak)
    return {
        "closed": closed, "n": n, "hit": hits,
        "hit_rate": round(hits / n, 4) if n else None,
        "hit_rate_ci": _wilson(hits, n),
        "avg_r_net": round(sum(rs) / n, 4) if n else None,
        "total_r": round(sum(rs), 4) if n else None,
        "max_dd_r": round(dd, 4) if n else None,
    }


def _base_stats(base_forward: list[dict], rule_id: str, *,
                include_late: bool) -> tuple[dict, dict[tuple[str, int], dict]]:
    items = [s for s in base_forward if str(s.get("rule_id") or "") == rule_id]
    pool = items if include_late else [s for s in items if not s.get("late")]
    metrics = _closed_metrics(pool)
    closed = metrics.pop("closed")
    index: dict[tuple[str, int], dict] = {}
    for s in closed:
        bt = s.get("bar_time")
        if finite(bt):
            index[(str(s.get("symbol") or "").upper(), int(bt))] = s
    note = ("базовое правило в форвард-журнале: обычный стоп, обычная модель издержек"
            if metrics["n"] > 0 else
            "базовых закрытых форвард-сигналов правила пока нет — сравнение недоступно")
    block = {
        "rule_id": rule_id,
        "source": "forward journal (var/desk_predictions.jsonl)",
        "note": note,
        **metrics,
    }
    return block, index


def report(now: Any = None, *, include_late: bool = False,
           path: str | Path | None = None,
           journal_path: str | Path | None = None) -> dict:
    """Сводка по вариантам: n, open, closed, hit, avg_r_net, total_r, база."""
    now_dt = utc_now(now)
    signals = load_signals(path)
    try:
        base_signals = journal_mod.load_signals(journal_path)
    except Exception:
        base_signals = []
    base_forward = [s for s in base_signals
                    if str(s.get("source") or "") == "forward"
                    and str(s.get("tf") or "").lower() == TF]
    variants_out = []
    for variant in VARIANTS:
        exp_id = variant["experiment_id"]
        items = [s for s in signals
                 if str(s.get("experiment_id") or "") == exp_id]
        late_items = [s for s in items if s.get("late")]
        pool = items if include_late else [s for s in items if not s.get("late")]
        open_n = sum(1 for s in pool if s.get("status") not in CLOSED_STATUSES)
        metrics = _closed_metrics(pool)
        closed = metrics.pop("closed")
        n = metrics["n"]
        gross = [float(s["outcome"]["gross_r"]) for s in closed
                 if finite((s.get("outcome") or {}).get("gross_r"))]
        costs = [float(s["outcome"]["cost_r"]) for s in closed
                 if finite((s.get("outcome") or {}).get("cost_r"))]
        measured = [bool((s.get("outcome") or {}).get("costs_measured"))
                    for s in closed]
        sources = sorted({str((s.get("outcome") or {}).get("costs_source"))
                          for s in closed
                          if (s.get("outcome") or {}).get("costs_source")})
        by_symbol: dict[str, dict] = {}
        for sym in sorted({str(s.get("symbol") or "") for s in pool}):
            sym_closed = [s for s in closed
                          if str(s.get("symbol") or "") == sym]
            sym_open = sum(1 for s in pool
                           if str(s.get("symbol") or "") == sym
                           and s.get("status") not in CLOSED_STATUSES)
            sym_rs = [float(s["outcome"]["r"]) for s in sym_closed]
            sym_hits = sum(1 for s in sym_closed
                           if (s.get("outcome") or {}).get("reason") == "tp")
            by_symbol[sym] = {
                "n": len(sym_closed), "open": sym_open, "hit": sym_hits,
                "hit_rate": round(sym_hits / len(sym_closed), 4) if sym_closed else None,
                "avg_r_net": round(sum(sym_rs) / len(sym_rs), 4) if sym_rs else None,
                "total_r": round(sum(sym_rs), 4) if sym_rs else None,
            }
        base_block, base_index = _base_stats(
            base_forward, variant["base_rule_id"], include_late=include_late)
        deltas = []
        exp_pair_rs = []
        base_pair_rs = []
        for s in closed:
            bt = s.get("bar_time")
            if not finite(bt):
                continue
            key = (str(s.get("symbol") or "").upper(), int(bt))
            base_sig = base_index.get(key)
            if base_sig is None:
                continue
            base_r = float(base_sig["outcome"]["r"])
            exp_r = float(s["outcome"]["r"])
            deltas.append(exp_r - base_r)
            exp_pair_rs.append(exp_r)
            base_pair_rs.append(base_r)
        base_block["paired"] = {
            "n": len(deltas),
            "avg_delta_r": round(sum(deltas) / len(deltas), 4) if deltas else None,
            "experiment_avg_r": round(sum(exp_pair_rs) / len(exp_pair_rs), 4)
            if exp_pair_rs else None,
            "base_avg_r": round(sum(base_pair_rs) / len(base_pair_rs), 4)
            if base_pair_rs else None,
            "note": "пары по (symbol, bar_time) с закрытыми форвард-сигналами базового правила",
        }
        small = n < MIN_SAMPLE
        caveat = (f"эксперимент, выборка мала (n={n} < {MIN_SAMPLE})" if small
                  else f"эксперимент: n={n}, сравнение с базой предварительное (paper)")
        variants_out.append({
            "experiment_id": exp_id,
            "base_rule_id": variant["base_rule_id"],
            "label": variant["label"],
            "description": variant["description"],
            "stop_mult": variant["stop_mult"],
            "cost_model": variant["cost_model"],
            "experiment": True,
            "n": n,
            "open": open_n,
            "closed": n,
            "hit": metrics["hit"],
            "hit_rate": metrics["hit_rate"],
            "hit_rate_ci": metrics["hit_rate_ci"],
            "avg_r_net": metrics["avg_r_net"],
            "total_r": metrics["total_r"],
            "avg_gross_r": round(sum(gross) / len(gross), 4) if gross else None,
            "avg_cost_r": round(sum(costs) / len(costs), 4) if costs else None,
            "max_dd_r": metrics["max_dd_r"],
            "by_symbol": by_symbol,
            "costs_measured": bool(measured) and all(measured) if measured else False,
            "costs_sources": sources,
            "late": len(late_items),
            "late_excluded": not include_late,
            "small_sample": small,
            "caveat": caveat,
            "base_rule": base_block,
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": iso_utc(now_dt),
        "source": str(experiments_path(path)),
        "experiment": True,
        "affects_production": False,
        "isolation": {
            "journal": "var/desk_predictions.jsonl не изменяется",
            "signals_api": "не входит в /api/desk/signals",
            "accuracy_rulebook": "не входит в accuracy/rulebook",
            "alerts_digest": "не отправляется в Telegram и дайджест",
        },
        "include_late": bool(include_late),
        "cost_model": {"id": COST_MODEL, "doc": COST_MODEL_DOC},
        "variants": variants_out,
        "caveat": ("Эксперименты — paper A/B, не сигналы к торговле; "
                   f"при n<{MIN_SAMPLE} вывод не делается."),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Forward paper experiments (isolated A/B)")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--tick", action="store_true")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--symbols", default="")
    parser.add_argument("--include-late", action="store_true")
    args = parser.parse_args(argv)
    allow_net = not args.offline and os.environ.get("LD_DESK_NETWORK", "1").strip() != "0"
    out: dict[str, Any] = {}
    if args.tick:
        syms = [s.strip().upper() for s in args.symbols.split(",") if s.strip()] or None
        out["tick"] = tick(allow_network=allow_net, symbols=syms)
    if args.report or not args.tick:
        out["report"] = report(include_late=args.include_late)
    if args.tick and not args.report:
        print(json.dumps(out["tick"], ensure_ascii=False))
    else:
        print(json.dumps(out["report"] if not args.tick else out,
                         ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
