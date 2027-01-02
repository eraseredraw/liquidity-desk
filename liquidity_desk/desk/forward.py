"""forward.py — форвард (виртуальная торговля ботом в реальном времени).

Идемпотентный тик: refresh → scan (запись до исхода) → grade (единый грейдер)
→ daily report → heartbeat. Сигналы пишутся в var/desk_predictions.jsonl с
source='forward', late=false|true, detected_at_utc, snapshot_hash.

CLI: python -m liquidity_desk.desk.forward --tick|--loop|--report-date YYYY-MM-DD
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from liquidity_desk.core.progress import (
    CycleTimeout, Progress, hard_timeout, resolve_timeout,
)
from liquidity_desk.desk import accuracy as accuracy_mod
from liquidity_desk.desk import context as context_mod
from liquidity_desk.desk import experiments as experiments_mod
from liquidity_desk.desk import grader, honesty, journal, notify as notify_mod
from liquidity_desk.desk import settings as settings_mod
from liquidity_desk.desk import sync as sync_mod
from liquidity_desk.desk.models import (
    CLOSED_STATUSES, compute_known_at, finite, iso_utc, make_signal_id,
    normalize_signal, parse_iso, tf_seconds, utc_now,
)

HERE = Path(__file__).resolve().parents[2]
DEFAULT_STATE = HERE / "var" / "desk_forward.json"
DEFAULT_DAILY = HERE / "var" / "desk_forward_daily.json"
ENV_STATE = "LD_DESK_FORWARD_STATE"
ENV_DAILY = "LD_DESK_FORWARD_DAILY"
ENV_INTERVAL = "LD_DESK_FORWARD_INTERVAL_SEC"
ENV_SYMBOLS = "LD_DESK_FORWARD_SYMBOLS"
DEFAULT_INTERVAL = 300.0
LATENCY_S = 5
MIN_RISK_FRACTION = 0.0005
MAX_COST_R = 0.5
M15_WINDOW = 32
D1_WINDOW = 20
M15_RULES = ("orb_m15", "liquidity_sweep_m15", "bos_fvg_retest_m15",
             "ema_pullback_m15", "session_extreme_raid",
             "equal_highs_lows_sweep", "vwap_reclaim")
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
RULE_SUMMARIES = {
    "orb_m15": "M15 ORB 07:00 UTC: пробой opening range, стоп за противоположной стороной.",
    "liquidity_sweep_m15": "M15 Liquidity Sweep: снятие экстремума и возврат в диапазон.",
    "bos_fvg_retest_m15": "M15 BOS + FVG Retest: пробой структуры и ретест имбаланса.",
    "ema_pullback_m15": "M15 EMA Pullback: откат к EMA в тренде.",
    "session_extreme_raid": "M15 Session Extreme Raid: рейд хая/лоя азиатского диапазона 00:00–07:00 UTC в окне 07:00–10:00 UTC с возвратом закрытия внутрь, цель 1.5R.",
    "equal_highs_lows_sweep": "M15 Equal Highs/Lows Sweep: ≥2 подтверждённых свинга в пределах 0.1×ATR(14), снятие уровня и возврат закрытием, цель 1.5R.",
    "vwap_reclaim": "M15 VWAP Reclaim: прокол сессионного VWAP (сброс 07:00 UTC) и возврат закрытием, только инструменты с объёмом, цель 1.5R.",
    "d1_breakout": "D1 Donchian-20: закрытие выше 20D high / ниже 20D low.",
}
MECHANISMS = {
    "orb_m15": "Пробой opening range после 07:00 UTC снимает ликвидность на открытии Лондона и запускает momentum.",
    "session_extreme_raid": "На открытии Лондона снимают стопы за экстремумом азиатского диапазона; возврат закрытия внутрь разворачивает цену обратно.",
    "equal_highs_lows_sweep": "Равные хаи/лои — скопление стопов; снятие уровня и возврат закрытием выбивает поздних покупателей/продавцов и разворачивает цену.",
    "vwap_reclaim": "Прокол сессионного VWAP и возврат закрытием за него показывает, что отклонение от средневзвешенной цены выкупается — возврат к VWAP.",
    "d1_breakout": "Пробой 20-дневного экстремума выбивает стопы и привлекает momentum-поток.",
}


def state_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_STATE, "").strip()
    return Path(env) if env else DEFAULT_STATE


def daily_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_DAILY, "").strip()
    return Path(env) if env else DEFAULT_DAILY


def lock_path() -> Path:
    return state_path().with_suffix(".lock")


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def load_state() -> dict:
    blob = _load_json(state_path(), {})
    if not isinstance(blob, dict):
        blob = {}
    blob.setdefault("started_at_utc", None)
    blob.setdefault("last_tick_utc", None)
    blob.setdefault("last_scan_utc", None)
    blob.setdefault("last_grade_utc", None)
    blob.setdefault("next_tick_utc", None)
    blob.setdefault("runs", 0)
    blob.setdefault("runs_today", 0)
    blob.setdefault("runs_day", None)
    blob.setdefault("last_error", None)
    blob.setdefault("last_report_date", None)
    blob.setdefault("interval_sec", _interval())
    blob.setdefault("signals_total", 0)
    return blob


def _interval() -> float:
    try:
        val = float(os.environ.get(ENV_INTERVAL, str(DEFAULT_INTERVAL)) or DEFAULT_INTERVAL)
        return val if val > 0 else DEFAULT_INTERVAL
    except ValueError:
        return DEFAULT_INTERVAL


def _symbols(override: list[str] | None = None) -> list[str]:
    if override:
        return [s.upper() for s in override if s]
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


def _lock_for(state_file: str | Path | None = None) -> Path:
    if state_file is not None:
        return Path(state_file).with_suffix(".lock")
    return lock_path()


def _acquire_lock(state_file: str | Path | None = None) -> bool:
    p = _lock_for(state_file)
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


def _release_lock(state_file: str | Path | None = None) -> None:
    try:
        _lock_for(state_file).unlink()
    except OSError:
        pass


def _closed_m15(bars: list[dict], now_ts: float) -> list[dict]:
    out = []
    for b in bars:
        if int(b["time"]) + 900 <= now_ts - LATENCY_S:
            out.append({"time": int(b["time"]), "open": float(b["open"]),
                        "high": float(b["high"]), "low": float(b["low"]),
                        "close": float(b["close"]),
                        "volume": float(b.get("volume") or 0.0)})
    return out


def _closed_d1(bars: list[dict], now_ts: float) -> list[dict]:
    out = []
    for b in bars:
        if int(b["time"]) + 86400 <= now_ts - LATENCY_S:
            out.append(b)
    return out


def _signal_filter_reason(symbol: str, entry: float, stop: float,
                          risk: float) -> str | None:
    """Тот же фильтр, что в backfill._degenerate_reason: риск < 0.05% цены
    или cost_r (core.costs.cost_r, days=0) > 0.5R — сигнал вырожденный."""
    if not finite(entry) or entry <= 0:
        return "invalid_entry"
    if not finite(risk) or risk <= 0:
        return "invalid_risk"
    if risk / entry < MIN_RISK_FRACTION:
        return "risk_distance_below_0.05pct"
    try:
        from liquidity_desk.core import costs as costs_mod
        cost = float(costs_mod.cost_r(symbol, entry, stop).get("cost_r") or 0.0)
        if cost > MAX_COST_R:
            return "cost_r_above_0.5R"
    except Exception:
        pass
    return None


def _freshness_reason(bar_time: int, tf: str, window: int,
                      now_dt: datetime) -> str | None:
    """late_skip, если now - bar_close > tf; expired, если срок сигнала истёк."""
    tf_sec = tf_seconds(tf)
    bar_close_ts = float(bar_time) + tf_sec
    now_ts = now_dt.timestamp()
    if now_ts - bar_close_ts > tf_sec:
        return "late_skip"
    known_dt = parse_iso(compute_known_at(bar_time, tf, LATENCY_S))
    if known_dt is not None and int(window or 0) > 0:
        expires_ts = known_dt.timestamp() + int(window) * tf_sec
        if expires_ts <= now_ts:
            return "expired"
    return None


def _forward_signal(symbol: str, tf: str, rule_id: str, direction: str,
                    entry: float, stop: float, target: float, tp_r: float,
                    bar_time: int, window: int, *, now_dt: datetime,
                    run_id: str, facts: list[dict], rule_summary: str) -> dict:
    known_at = compute_known_at(bar_time, tf, LATENCY_S)
    known_dt = parse_iso(known_at)
    tf_sec = tf_seconds(tf)
    bar_close_ts = float(bar_time) + tf_sec
    late_sec = round(max(0.0, now_dt.timestamp() - bar_close_ts), 1)
    late = bool(now_dt.timestamp() - bar_close_ts > tf_sec)
    sig = normalize_signal({
        "id": make_signal_id(known_at, symbol, rule_id, tf),
        "created_at_utc": iso_utc(now_dt),
        "known_at_utc": known_at,
        "expires_at_utc": iso_utc(known_dt.timestamp() + window * (900 if tf == "15m" else 86400))
        if known_dt else None,
        "window_bars": window, "tf": tf, "symbol": symbol,
        "direction": direction, "rule_id": rule_id, "rule_version": "1",
        "setup_name": SETUP_NAMES.get(rule_id, rule_id),
        "status": "triggered",
        "entry": {"price": round(float(entry), 8), "zone": None},
        "invalidation": {"price": round(float(stop), 8),
                         "reason": "стоп правила"},
        "targets": [{"price": round(float(target), 8), "label": "TP1",
                     "r": round(float(tp_r), 2)}],
        "rr": round(float(tp_r), 2),
        "rationale": {
            "facts": facts,
            "mechanism": MECHANISMS.get(rule_id),
            "rule_summary": rule_summary,
            "invalidation_text": f"касание {round(float(stop), 8)} или истечение {window} баров",
        },
        "stats": None,
        "context": {"late": late, "late_sec": late_sec,
                    "detected_at_utc": iso_utc(now_dt),
                    "forward_run_id": run_id},
        "outcome": None, "source": "forward", "rulebook_status": "probation",
        "bar_time": int(bar_time), "strategy_version": "1",
        "forward_run_id": run_id, "detected_at_utc": iso_utc(now_dt),
        "late": late, "late_sec": late_sec,
    })
    canonical = {k: sig.get(k) for k in (
        "id", "known_at_utc", "symbol", "tf", "direction", "rule_id",
        "rule_version", "entry", "invalidation", "targets", "window_bars")}
    sig["snapshot_hash"] = "sha256:" + hashlib.sha256(
        json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return sig


def _next_open(bars: list[dict], bar_time: int, tf: str,
               fallback: float) -> float:
    """Вход форварда по open следующего бара (не по close сигнального)."""
    target = int(bar_time) + tf_seconds(tf)
    for b in bars:
        try:
            if int(b["time"]) == target:
                val = float(b.get("open"))
                if finite(val) and val > 0:
                    return val
        except (KeyError, TypeError, ValueError):
            continue
    return float(fallback)


def _scan_symbol(symbol: str, now_dt: datetime, run_id: str, *,
                 reasons: list[str] | None = None) -> list[dict]:
    def skip(reason: str) -> None:
        if reasons is not None:
            reasons.append(reason)

    out = []
    now_ts = now_dt.timestamp()
    bars15 = context_mod.load_bars(symbol, "15m", allow_network=False,
                                   now=now_dt).get("bars") or []
    rows = _closed_m15(bars15, now_ts)
    if len(rows) >= 60:
        bar_time = int(rows[-1]["time"])
        if now_ts - (bar_time + 900) > 900:
            skip("late_skip")
        else:
            from liquidity_desk.desk import replay_engine as replay_mod
            for rule_id in M15_RULES:
                try:
                    sig = replay_mod.bot_signal(rule_id, rows, symbol, "15m")
                except Exception:
                    sig = None
                if not sig:
                    continue
                side = 1 if sig.get("side") == "long" else -1
                stop = float(sig.get("stop") or 0)
                tp_r = float(sig.get("tp_r") or 2.0)
                close = float(sig.get("entry") or 0)
                entry = _next_open(bars15, bar_time, "15m", close)
                risk = (entry - stop) * side
                if entry <= 0 or risk <= 0 or tp_r <= 0:
                    skip("invalid_geometry")
                    continue
                window = int(sig.get("window_bars") or M15_WINDOW)
                fresh = _freshness_reason(bar_time, "15m", window, now_dt)
                if fresh:
                    skip(fresh)
                    continue
                filt = _signal_filter_reason(symbol, entry, stop, risk)
                if filt:
                    skip(filt)
                    continue
                target = entry + side * tp_r * risk
                facts = [{"label": "Модель", "value": rule_id},
                         {"label": "Бар сигнала", "value": iso_utc(bar_time)},
                         {"label": "Вход (open след. бара)", "value": f"{entry:.6g}"},
                         {"label": "Стоп", "value": f"{stop:.6g}"},
                         {"label": "Цель", "value": f"{target:.6g}"}]
                out.append(_forward_signal(
                    symbol, "15m", rule_id, "long" if side == 1 else "short",
                    entry, stop, target, tp_r, bar_time, window,
                    now_dt=now_dt, run_id=run_id, facts=facts,
                    rule_summary=RULE_SUMMARIES.get(rule_id, rule_id)))
    bars1d = context_mod.load_bars(symbol, "1d", allow_network=False,
                                   now=now_dt).get("bars") or []
    closed_d1 = _closed_d1(bars1d, now_ts)
    if len(closed_d1) >= 25:
        last_d1_time = int(closed_d1[-1]["time"])
        if now_ts - (last_d1_time + 86400) > 86400:
            skip("late_skip")
        else:
            try:
                import pandas as pd
                from liquidity_desk.trading import d1_breakout
                df = pd.DataFrame([{
                    "ts": pd.to_datetime(int(b["time"]), unit="s", utc=True),
                    "open": float(b["open"]), "high": float(b["high"]),
                    "low": float(b["low"]), "close": float(b["close"]),
                    "volume": float(b.get("volume") or 0.0),
                } for b in closed_d1]).set_index("ts").sort_index()
                sig = d1_breakout.compute_signal(df, symbol, now=now_dt)
            except Exception:
                sig = None
            if sig and int(sig.get("bar_time") or 0) == last_d1_time:
                side = 1 if sig.get("dir") == "buy" else -1
                bar_time = int(sig["bar_time"])
                close = float(sig["entry"])
                stop = float(sig["sl"])
                tp_r = float(sig.get("rr") or 4.0)
                entry = _next_open(bars1d, bar_time, "1d", close)
                risk = (entry - stop) * side
                if entry > 0 and risk > 0 and tp_r > 0:
                    fresh = _freshness_reason(bar_time, "1d", D1_WINDOW, now_dt)
                    if fresh:
                        skip(fresh)
                    else:
                        filt = _signal_filter_reason(symbol, entry, stop, risk)
                        if filt:
                            skip(filt)
                        else:
                            target = entry + side * tp_r * risk
                            extra = sig.get("extra") if isinstance(sig.get("extra"), dict) else {}
                            facts = [{"label": "Стратегия", "value": "d1_breakout"},
                                     {"label": "Бар сигнала", "value": iso_utc(bar_time)},
                                     {"label": "Close сигнала", "value": f"{close:.6g}"},
                                     {"label": "Вход (open след. бара)", "value": f"{entry:.6g}"}]
                            for key, label in (("prior_high", "20D high"),
                                               ("prior_low", "20D low"),
                                               ("atr", "ATR(14)")):
                                if finite(extra.get(key)):
                                    facts.append({"label": label,
                                                  "value": f"{float(extra[key]):.6g}"})
                            out.append(_forward_signal(
                                symbol, "1d", "d1_breakout",
                                "long" if side == 1 else "short",
                                entry, stop, target, tp_r, bar_time, D1_WINDOW,
                                now_dt=now_dt, run_id=run_id, facts=facts,
                                rule_summary=RULE_SUMMARIES["d1_breakout"]))
    return out


def _build_daily_report(day: str, signals: list[dict], now_dt: datetime) -> dict:
    created = []
    closed = []
    for sig in signals:
        if str(sig.get("source") or "") == "backtest":
            continue
        known = parse_iso(sig.get("known_at_utc"))
        created_date = known.strftime("%Y-%m-%d") if known else None
        if created_date == day:
            created.append(sig)
        if sig.get("status") in CLOSED_STATUSES:
            ex = (sig.get("outcome") or {}).get("exit_at_utc")
            ex_dt = parse_iso(ex)
            if ex_dt and ex_dt.strftime("%Y-%m-%d") == day:
                closed.append(sig)
    rs = [float((s.get("outcome") or {}).get("r")) for s in closed
          if finite((s.get("outcome") or {}).get("r"))]
    hits = sum(1 for s in closed if (s.get("outcome") or {}).get("reason") == "tp")
    equity = peak = 0.0
    dd = 0.0
    for r in rs:
        equity += r
        peak = max(peak, equity)
        dd = min(dd, equity - peak)
    by_rule = {}
    for s in created:
        rid = str(s.get("rule_id") or "")
        by_rule[rid] = by_rule.get(rid, 0) + 1
    open_now = sum(1 for s in signals if str(s.get("source") or "") != "backtest"
                   and s.get("status") not in CLOSED_STATUSES)
    measured = [bool((s.get("outcome") or {}).get("costs_measured")) for s in closed]
    return {
        "date_utc": day,
        "msk_date": (datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
                     + timedelta(hours=3)).strftime("%Y-%m-%d"),
        "signals_created": len(created),
        "closed": len(closed),
        "hit_rate": round(hits / len(closed), 4) if closed else None,
        "avg_r": round(sum(rs) / len(rs), 4) if rs else None,
        "sum_r": round(sum(rs), 4) if rs else None,
        "open": open_now,
        "late": sum(1 for s in created if s.get("late")),
        "max_dd_r": round(dd, 4) if rs else None,
        "by_rule": by_rule,
        "costs_measured": bool(measured) and all(measured) if measured else False,
        "generated_at_utc": iso_utc(now_dt),
    }


def _closed_bar_snapshot(syms: list[str], now_dt: datetime) -> dict:
    now_ts = now_dt.timestamp()
    out: dict[str, dict] = {}
    for sym in syms:
        bars15 = context_mod.load_bars(sym, "15m", allow_network=False,
                                       now=now_dt).get("bars") or []
        bars1d = context_mod.load_bars(sym, "1d", allow_network=False,
                                       now=now_dt).get("bars") or []
        c15 = _closed_m15(bars15, now_ts)
        c1d = _closed_d1(bars1d, now_ts)
        out[sym] = {
            "15m": int(c15[-1]["time"]) if c15 else None,
            "1d": int(c1d[-1]["time"]) if c1d else None,
        }
    return out


def _new_bar_possible(snap: dict, now_ts: float) -> bool:
    for vals in (snap or {}).values():
        for tf, t in vals.items():
            if t is None:
                return True
            step = 900 if tf == "15m" else 86400
            if now_ts >= int(t) + 2 * step + LATENCY_S:
                return True
    return False


def _sources_sig() -> list:
    out = []
    try:
        for kind in ("d1", "mtf", "signals_log", "paper"):
            path = sync_mod.source_path(kind)
            try:
                st = path.stat()
                out.append([kind, str(path), int(st.st_mtime_ns), int(st.st_size)])
            except OSError:
                out.append([kind, str(path), 0, 0])
    except Exception:
        return []
    return out


def tick(now: Any = None, *, allow_network: bool = True,
         symbols: list[str] | None = None, progress=None) -> dict:
    now_dt = utc_now(now)
    if not _acquire_lock():
        return {"ran_at_utc": iso_utc(now_dt), "skipped": "locked",
                "scanned": 0, "created": 0, "graded": 0,
                "report_date": None, "errors": [], "skipped_reasons": {}}
    errors: list[str] = []
    try:
        state = load_state()
        interval = _interval()
        run_id = f"fwd_{now_dt.strftime('%Y%m%dT%H%M%SZ')}_{int(state.get('runs') or 0) + 1}"
        if not state.get("started_at_utc"):
            state["started_at_utc"] = iso_utc(now_dt)
        syms = _symbols(symbols)
        total_steps = 2 * len(syms) + 8
        step = 0

        def _prog(label: str, *, advance: bool = True, message: str = "") -> None:
            nonlocal step
            if advance:
                step += 1
            if progress is not None:
                try:
                    progress.update(label, done=min(step, total_steps),
                                    total=total_steps, message=message)
                except Exception:
                    pass

        _prog("load_state")
        now_ts = now_dt.timestamp()
        sources_sig = _sources_sig()
        sources_changed = state.get("sources_sig") != sources_sig
        snap = _closed_bar_snapshot(syms, now_dt)
        prev_snap = state.get("last_closed_bars")
        last_scan = parse_iso(state.get("last_scan_utc"))
        next_check = parse_iso(state.get("next_bar_check_utc"))
        first_or_changed = (prev_snap != snap or sources_changed
                            or not state.get("last_scan_utc"))
        due_refresh = bool(
            allow_network and (
                not prev_snap or sources_changed or first_or_changed
                or (next_check is not None and now_ts >= next_check.timestamp())
                or _new_bar_possible(snap, now_ts)))
        _prog("snapshot")
        if due_refresh:
            for sym in syms:
                _prog(f"refresh {sym}")
                try:
                    context_mod.refresh_symbol(sym, timeframes=("15m", "1d"), now=now_dt)
                except Exception as exc:
                    errors.append(f"{sym}: refresh {type(exc).__name__}: {exc}")
            try:
                from liquidity_desk.data import bar_archive
                bar_archive.archive_from_caches()
            except Exception:
                pass
            snap = _closed_bar_snapshot(syms, now_dt)
            first_or_changed = (prev_snap != snap or sources_changed
                                or not state.get("last_scan_utc"))
        else:
            total_steps = len(syms) + 8
        scanned = 0
        created = 0
        graded = 0
        skipped_reasons: dict[str, int] = {}
        experiments_res: dict = {"scanned": 0, "created": 0, "graded": 0,
                                 "open": 0, "skipped_reasons": {}, "errors": []}
        hypotheses_res: dict = {"promoted": 0, "scanned": 0, "created": 0,
                                "updated": 0, "graded": 0, "n_open": 0,
                                "n_closed": 0, "stats": {}, "errors": []}
        noop = not first_or_changed
        if not noop:
            for sym in syms:
                _prog(f"scan {sym}")
                scanned += 1
                reasons: list[str] = []
                try:
                    sigs = _scan_symbol(sym, now_dt, run_id, reasons=reasons)
                except Exception as exc:
                    errors.append(f"{sym}: scan {type(exc).__name__}: {exc}")
                    continue
                for reason in reasons:
                    skipped_reasons[reason] = skipped_reasons.get(reason, 0) + 1
                for sig in sigs:
                    try:
                        res = journal.record_signal(sig, now=now_dt)
                        if res.get("created"):
                            created += 1
                    except Exception as exc:
                        errors.append(f"{sym}: record {type(exc).__name__}: {exc}")
            state["last_scan_utc"] = iso_utc(now_dt)
            _prog("grade")
            try:
                sync_mod.sync_all(now=now_dt)
                grade_res = sync_mod.grade_open(allow_network=False, now=now_dt)
                graded = int(grade_res.get("graded") or 0)
            except Exception as exc:
                errors.append(f"grade {type(exc).__name__}: {exc}")
            state["last_grade_utc"] = iso_utc(now_dt)
            _prog("experiments")
            try:
                experiments_res = experiments_mod.tick(
                    now_dt, allow_network=allow_network, symbols=syms,
                    run_id=run_id, refresh=False, grade_allow_network=False)
            except Exception as exc:
                errors.append(f"experiments {type(exc).__name__}: {exc}")
            _prog("hypotheses")
            try:
                from liquidity_desk.desk import hypotheses as hypotheses_mod
                hypotheses_res = hypotheses_mod.tick_forward(
                    now_dt, allow_network=allow_network, symbols=syms)
            except Exception as exc:
                errors.append(f"hypotheses {type(exc).__name__}: {exc}")
            state["last_closed_bars"] = snap
            state["sources_sig"] = sources_sig
            state["next_bar_check_utc"] = None
            try:
                state["signals_total"] = sum(
                    1 for s in journal.load_signals()
                    if s.get("source") == "forward")
            except Exception:
                pass
        else:
            if next_check is None or now_ts >= next_check.timestamp():
                state["next_bar_check_utc"] = iso_utc(now_ts + 900.0)
        report_date = None
        _prog("daily")
        try:
            daily = _load_json(daily_path(), {})
            if not isinstance(daily, dict):
                daily = {}
            last_report = state.get("last_report_date")
            prev_day = (now_dt - timedelta(days=1)).strftime("%Y-%m-%d")
            if now_dt.hour > 0 or now_dt.minute >= 5:
                if last_report is None or str(now_dt.date()) > str(last_report):
                    signals = journal.load_signals()
                    if prev_day not in daily:
                        daily[prev_day] = _build_daily_report(prev_day, signals, now_dt)
                    if len(daily) > 180:
                        for old in sorted(daily)[:-180]:
                            daily.pop(old, None)
                    _save_json(daily_path(), daily)
                    state["last_report_date"] = str(now_dt.date())
                    report_date = prev_day
        except Exception as exc:
            errors.append(f"daily {type(exc).__name__}: {exc}")
        alerts_res = {"sent": 0, "dry_run": 0, "closed": 0, "failed": 0, "skipped": 0}
        _prog("alerts")
        try:
            alerts_res = notify_mod.process_signals(
                journal.load_signals(), state, now=now_dt)
        except Exception as exc:
            errors.append(f"alerts {type(exc).__name__}: {exc}")
        today = str(now_dt.date())
        if state.get("runs_day") != today:
            state["runs_day"] = today
            state["runs_today"] = 0
        state["runs"] = int(state.get("runs") or 0) + 1
        state["runs_today"] = int(state.get("runs_today") or 0) + 1
        state["interval_sec"] = interval
        state["last_tick_utc"] = iso_utc(now_dt)
        state["next_tick_utc"] = iso_utc(now_dt.timestamp() + interval)
        state["last_error"] = "; ".join(errors[:3]) if errors else None
        _save_json(state_path(), state)
        _prog("save")
        try:
            from liquidity_desk.core import heartbeat
            heartbeat.beat("forward", interval_s=interval, meta={
                "last_scan_utc": state.get("last_scan_utc"),
                "last_grade_utc": state.get("last_grade_utc"),
                "signals_total": state.get("signals_total"),
                "last_error": state.get("last_error"),
            }, now=now_dt.timestamp())
        except Exception:
            pass
        result = {"ran_at_utc": iso_utc(now_dt), "scanned": scanned,
                  "created": created, "graded": graded,
                  "report_date": report_date, "errors": errors,
                  "skipped_reasons": skipped_reasons,
                  "alerts": alerts_res, "experiments": experiments_res,
                  "hypotheses": hypotheses_res}
        if noop:
            result["skipped"] = "no_new_bar"
        return result
    finally:
        _release_lock()


def _stats_from_signals(signals: list[dict]) -> dict:
    closed = [s for s in signals if s.get("status") in CLOSED_STATUSES
              and isinstance(s.get("outcome"), dict)
              and finite((s.get("outcome") or {}).get("r"))]
    n = len(closed)
    if not n:
        return {"n": 0, "hit_rate": None, "hit_rate_ci": None, "avg_r": None,
                "expectancy_r": None, "sum_r": None, "max_dd_r": None,
                "max_losing_streak": 0, "avg_time_to_target_bars": None,
                "mfe_avg_r": None, "mae_avg_r": None,
                "costs_measured": False, "costs_source": None}
    ordered = sorted(closed, key=lambda s: str((s.get("outcome") or {}).get("exit_at_utc") or ""))
    hits = sum(1 for s in ordered if (s.get("outcome") or {}).get("reason") == "tp")
    rs = [float((s.get("outcome") or {}).get("r")) for s in ordered]
    lo, hi = accuracy_mod.wilson(hits, n)
    equity = peak = 0.0
    dd = 0.0
    streak = best = 0
    for s, r in zip(ordered, rs):
        equity += r
        peak = max(peak, equity)
        dd = min(dd, equity - peak)
        if (s.get("outcome") or {}).get("reason") == "tp":
            streak = 0
        else:
            streak += 1
            best = max(best, streak)
    tt = [float((s.get("outcome") or {}).get("bars_to_target")) for s in ordered
          if finite((s.get("outcome") or {}).get("bars_to_target"))]
    mfe = [float((s.get("outcome") or {}).get("mfe_r")) for s in ordered
           if finite((s.get("outcome") or {}).get("mfe_r"))]
    mae = [float((s.get("outcome") or {}).get("mae_r")) for s in ordered
           if finite((s.get("outcome") or {}).get("mae_r"))]
    measured = [bool((s.get("outcome") or {}).get("costs_measured")) for s in ordered]
    sources = [(s.get("outcome") or {}).get("costs_source") for s in ordered
               if (s.get("outcome") or {}).get("costs_source")]
    avg_r = round(sum(rs) / n, 4)
    return {
        "n": n, "hit_rate": round(hits / n, 4),
        "hit_rate_ci": [round(lo, 4), round(hi, 4)],
        "avg_r": avg_r, "expectancy_r": avg_r, "sum_r": round(sum(rs), 4),
        "max_dd_r": round(dd, 4), "max_losing_streak": best,
        "avg_time_to_target_bars": round(sum(tt) / len(tt), 2) if tt else None,
        "mfe_avg_r": round(sum(mfe) / len(mfe), 4) if mfe else None,
        "mae_avg_r": round(sum(mae) / len(mae), 4) if mae else None,
        "costs_measured": all(measured) if measured else False,
        "costs_source": sources[0] if sources else None,
    }


def forward_status(*, period: str = "30d", symbol: str | None = None,
                   rule_id: str | None = None, include_late: bool = False,
                   now: Any = None) -> dict:
    now_dt = utc_now(now)
    state = load_state()
    interval = float(state.get("interval_sec") or _interval())
    last_tick = parse_iso(state.get("last_tick_utc"))
    age_sec = round(max(0.0, now_dt.timestamp() - last_tick.timestamp()), 1) if last_tick else None
    alive = bool(last_tick and age_sec is not None
                 and age_sec <= max(180.0, 3.0 * interval))
    next_tick = iso_utc(last_tick.timestamp() + interval) if last_tick else None
    period_days = {"7d": 7, "30d": 30, "all": None}.get(str(period or "30d").lower(), 30)
    signals = [s for s in journal.load_signals()
               if str(s.get("source") or "") != "backtest"]
    if symbol:
        signals = [s for s in signals if str(s.get("symbol") or "").upper() == symbol.upper()]
    if rule_id:
        signals = [s for s in signals if str(s.get("rule_id") or "") == rule_id]
    if period_days:
        cutoff = now_dt.timestamp() - period_days * 86400
        signals = [s for s in signals
                   if (parse_iso(s.get("known_at_utc")) or now_dt).timestamp() >= cutoff]
    live = [s for s in signals if not s.get("late")]
    late = [s for s in signals if s.get("late")]
    pool = signals if include_late else live
    closed_live = [s for s in pool if s.get("status") in CLOSED_STATUSES]
    open_sigs = [s for s in pool if s.get("status") not in CLOSED_STATUSES]
    started = parse_iso(state.get("started_at_utc"))
    days = max(0, (now_dt.date() - started.date()).days) if started else 0
    summary = _stats_from_signals(pool)
    by_rule = []
    groups: dict[tuple, list[dict]] = {}
    for s in pool:
        key = (str(s.get("rule_id") or ""), str(s.get("rule_version") or "1"),
               str(s.get("symbol") or "").upper(), str(s.get("tf") or "").lower())
        groups.setdefault(key, []).append(s)
    for key in sorted(groups):
        rid, rver, sym, tf = key
        items = groups[key]
        closed_items = [x for x in items if x.get("status") in CLOSED_STATUSES]
        st = accuracy_mod.group_stats(closed_items) if closed_items else None
        by_rule.append({
            "rule_id": rid, "rule_version": rver, "symbol": sym, "tf": tf,
            "n": len(closed_items),
            "open": sum(1 for x in items if x.get("status") not in CLOSED_STATUSES),
            "hit_rate": st["hit_rate"] if st else None,
            "avg_r": st["avg_r"] if st else None,
            "verdict": st["verdict"] if st else "insufficient",
            "caveat": (st["caveat"] if st else
                       f"n={len(closed_items)} < 30 — предварительно"),
        })
    open_positions = []
    for s in open_sigs:
        bt = s.get("bar_time")
        tf_s = 900 if s.get("tf") == "15m" else 86400
        bars_open = int(max(0, (now_dt.timestamp() - float(bt)) // tf_s)) if finite(bt) else None
        open_positions.append({
            "id": s.get("id"), "symbol": s.get("symbol"), "tf": s.get("tf"),
            "rule_id": s.get("rule_id"), "direction": s.get("direction"),
            "known_at_utc": s.get("known_at_utc"), "entry": s.get("entry"),
            "invalidation": s.get("invalidation"), "targets": s.get("targets"),
            "mfe_r": (s.get("outcome") or {}).get("mfe_r") if isinstance(s.get("outcome"), dict) else None,
            "mae_r": (s.get("outcome") or {}).get("mae_r") if isinstance(s.get("outcome"), dict) else None,
            "bars_open": bars_open, "source": s.get("source"),
        })
    ordered = sorted(closed_live, key=lambda s: str((s.get("outcome") or {}).get("exit_at_utc") or ""))
    points = []
    cum = 0.0
    for s in ordered:
        r = float((s.get("outcome") or {}).get("r") or 0.0)
        cum += r
        points.append({"at_utc": (s.get("outcome") or {}).get("exit_at_utc"),
                       "signal_id": s.get("id"), "r": round(r, 4),
                       "cum_r": round(cum, 4)})
    vs_backtest = []
    seen_rules = sorted({str(s.get("rule_id") or "") for s in pool if s.get("rule_id")})
    for rid in seen_rules:
        grp = [x for x in pool if x.get("rule_id") == rid]
        fwd = _stats_from_signals(grp)
        bt = honesty._report_backtest(HERE / "reports", rid)
        if bt is None:
            bt_block = {"n": None, "hit_rate": None, "avg_r": None,
                        "period": None, "source": None}
            note = "нет отчёта бэктеста"
        else:
            bt_block = {"n": bt["trades"], "hit_rate": bt["hit_rate"],
                        "avg_r": bt["avg_r"], "period": bt.get("period"),
                        "source": ("reports/d1_validation.json" if rid == "d1_breakout"
                                   else "reports/mtf_validation.json")}
            note = (f"выборка форварда {fwd['n']} сделок — сравнение предварительное"
                    if fwd["n"] < 30 else "сравнение на ограниченной выборке")
        vs_backtest.append({
            "rule_id": rid, "symbol": None,
            "forward": {"n": fwd["n"], "hit_rate": fwd["hit_rate"],
                        "avg_r": fwd["avg_r"]},
            "backtest": bt_block, "diff_note": note,
        })
    daily = _load_json(daily_path(), {})
    daily_reports = []
    if isinstance(daily, dict):
        for day in sorted(daily, reverse=True)[:14]:
            if isinstance(daily[day], dict):
                daily_reports.append(daily[day])
    n_live_closed = summary["n"]
    preliminary = bool(n_live_closed < 30 or days < 30)
    caveats = []
    if not signals and n_live_closed == 0:
        caveats.append("Сигналов ещё нет — форвард только запущен")
    else:
        caveats.append(f"Выборка форварда {days} дней, n={n_live_closed}; "
                       "по правилам n<30 — предварительно")
    caveats.append("Издержки оценочные (measured=false): 0.05R на сделку"
                   if not summary.get("costs_measured") else "Издержки измерены")
    if late:
        if include_late:
            caveats.append(f"{len(late)} сигналов записаны с опозданием (late) "
                           "и включены в выборку по запросу include_late=true")
        else:
            caveats.append(f"{len(late)} сигналов записаны с опозданием (late) "
                           "и не входят в живую выборку")
    caveats.append("Форвард — не доказательство края; выборка мала")
    return {
        "server_time_utc": iso_utc(now_dt),
        "status": {
            "alive": alive, "last_tick_utc": state.get("last_tick_utc"),
            "age_sec": age_sec, "next_tick_utc": next_tick,
            "interval_sec": interval, "last_scan_utc": state.get("last_scan_utc"),
            "last_grade_utc": state.get("last_grade_utc"),
            "last_error": state.get("last_error"),
            "runs_today": int(state.get("runs_today") or 0),
        },
        "sample": {
            "started_at_utc": state.get("started_at_utc"), "days": days,
            "n_signals": len(signals), "n_open": len(open_sigs),
            "n_closed": n_live_closed, "n_live": len(live),
            "n_late": len(late), "n_paper_orders": 0,
            "rules": sorted({str(s.get("rule_id") or "") for s in signals}),
        },
        "summary": summary,
        "by_rule": by_rule,
        "open_positions": open_positions,
        "equity_curve": {"points": points, "max_dd_r": summary["max_dd_r"]},
        "vs_backtest": vs_backtest,
        "daily_reports": daily_reports,
        "preliminary": preliminary,
        "caveats": caveats,
    }


def _prune_signal_reason(sig: dict, now_dt: datetime) -> str | None:
    """Причина удаления ошибочного forward-сигнала (None = валиден).

    late-сигналы 15m удаляются; late 1d остаётся, пока не истёк expires
    (дневной сигнал может быть записан после рестарта/выходного и остаётся
    валидным по окну). cost_r/risk — тот же фильтр, что в backfill.
    """
    tf = str(sig.get("tf") or "15m").lower()
    symbol = str(sig.get("symbol") or "").upper()
    direction = str(sig.get("direction") or "").lower()
    entry_raw = sig.get("entry")
    inv_raw = sig.get("invalidation")
    entry = entry_raw.get("price") if isinstance(entry_raw, dict) else entry_raw
    stop = inv_raw.get("price") if isinstance(inv_raw, dict) else inv_raw
    if direction not in ("long", "short") or not finite(entry) or not finite(stop):
        return "invalid_geometry"
    side = 1 if direction == "long" else -1
    risk = (float(entry) - float(stop)) * side
    if risk <= 0:
        return "invalid_geometry"
    late = sig.get("late")
    if late is None:
        bar_time = sig.get("bar_time")
        created = parse_iso(sig.get("detected_at_utc") or sig.get("created_at_utc"))
        if finite(bar_time) and created is not None:
            tf_sec = tf_seconds(tf)
            late = (created.timestamp() - (float(bar_time) + tf_sec)) > tf_sec
    if late and tf != "1d":
        return "late_skip"
    exp_dt = parse_iso(sig.get("expires_at_utc"))
    if exp_dt is None:
        known_dt = parse_iso(sig.get("known_at_utc"))
        window = sig.get("window_bars")
        if known_dt is not None and finite(window):
            exp_dt = known_dt + timedelta(seconds=int(window) * tf_seconds(tf))
    if exp_dt is not None and exp_dt.timestamp() <= now_dt.timestamp():
        return "expired"
    return _signal_filter_reason(symbol, float(entry), float(stop), risk)


def prune_invalid(*, dry_run: bool = False, now: Any = None,
                  journal_file: str | Path | None = None,
                  state_file: str | Path | None = None) -> dict:
    """Удалить из append-only журнала ошибочные forward-сигналы и их alerts.

    Backtest-строки и остальные forward-сигналы не трогаются (строки
    сохраняются байт-в-байт). Перед изменением — резервная копия журнала и
    состояния. dry_run=True только показывает, что было бы удалено.
    """
    now_dt = utc_now(now)
    jpath = journal.journal_path(journal_file)
    spath = Path(state_file) if state_file is not None else state_path()
    if not _acquire_lock(state_file):
        return {"skipped": "locked", "dry_run": bool(dry_run),
                "removed": [], "removed_n": 0, "alerts_removed": []}
    try:
        lines: list[str] = []
        if jpath.is_file():
            with jpath.open("r", encoding="utf-8") as fh:
                lines = fh.readlines()
        remove_reasons: dict[str, str] = {}
        if jpath.is_file():
            latest_all = journal.load_latest(jpath)
            for sid, sig in latest_all.items():
                if str(sig.get("source") or "") != "forward":
                    continue
                reason = _prune_signal_reason(sig, now_dt)
                if reason:
                    remove_reasons[str(sid)] = reason
        kept_lines: list[str] = []
        kept_forward_ids: set[str] = set()
        kept_backtest_lines = 0
        removed_lines = 0
        for line in lines:
            text = line.strip()
            if not text:
                kept_lines.append(line)
                continue
            try:
                obj = json.loads(text)
            except (ValueError, TypeError):
                kept_lines.append(line)
                continue
            sid = str(obj.get("id") or "")
            source = str(obj.get("source") or "")
            if source == "forward" and sid in remove_reasons:
                removed_lines += 1
                continue
            kept_lines.append(line)
            if source == "forward" and sid:
                kept_forward_ids.add(sid)
            elif source == "backtest":
                kept_backtest_lines += 1
        alerts_removed: list[str] = []
        state_blob = _load_json(spath, {}) if spath.is_file() else {}
        state_changed = False
        if isinstance(state_blob, dict):
            alerts = state_blob.get("alerts")
            if isinstance(alerts, dict):
                for sid in list(alerts):
                    if sid in remove_reasons:
                        alerts_removed.append(sid)
                        alerts.pop(sid, None)
                        state_changed = True
            if state_blob.get("signals_total") is not None:
                if int(state_blob.get("signals_total") or 0) != len(kept_forward_ids):
                    state_blob["signals_total"] = len(kept_forward_ids)
                    state_changed = True
        result = {
            "dry_run": bool(dry_run),
            "now_utc": iso_utc(now_dt),
            "journal": str(jpath),
            "state": str(spath),
            "lines_before": len(lines),
            "lines_after": len(kept_lines),
            "removed_lines": removed_lines,
            "removed": [{"id": sid, "reason": reason}
                        for sid, reason in sorted(remove_reasons.items())],
            "removed_n": len(remove_reasons),
            "kept_forward": len(kept_forward_ids),
            "kept_backtest_lines": kept_backtest_lines,
            "alerts_removed": sorted(alerts_removed),
            "backup": None,
            "state_backup": None,
        }
        if not dry_run and (remove_reasons or state_changed):
            stamp = now_dt.strftime("%Y%m%dT%H%M%SZ")
            if jpath.is_file():
                backup_j = jpath.with_name(f"{jpath.name}.pre_prune-{stamp}")
                shutil.copy2(jpath, backup_j)
                result["backup"] = str(backup_j)
                tmp = jpath.with_suffix(f".tmp-prune-{os.getpid()}-{time.time_ns()}")
                tmp.write_text("".join(kept_lines), encoding="utf-8")
                os.replace(tmp, jpath)
            if state_changed and spath.is_file():
                backup_s = spath.with_name(f"{spath.name}.pre_prune-{stamp}")
                shutil.copy2(spath, backup_s)
                result["state_backup"] = str(backup_s)
                _save_json(spath, state_blob)
        return result
    finally:
        _release_lock(state_file)


def get_report(date: str, *, daily_file: str | Path | None = None) -> dict | None:
    daily = _load_json(daily_path(daily_file), {})
    if isinstance(daily, dict) and isinstance(daily.get(date), dict):
        return daily[date]
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Desk forward paper bot")
    parser.add_argument("--tick", action="store_true")
    parser.add_argument("--loop", action="store_true")
    parser.add_argument("--report-date", default="")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--prune-invalid", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--timeout", type=float, default=None,
                        help="жёсткий таймаут одного тика/цикла, сек "
                             "(env LD_FORWARD_TICK_TIMEOUT_SEC / LD_RUN_TIMEOUT_SEC)")
    args = parser.parse_args(argv)
    if args.prune_invalid:
        res = prune_invalid(dry_run=args.dry_run)
        print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
        return 0
    if args.report_date:
        print(json.dumps(get_report(args.report_date) or {"error": "not_found"},
                         ensure_ascii=False, indent=2), flush=True)
        return 0
    allow_net = not args.offline and os.environ.get("LD_DESK_NETWORK", "1").strip() != "0"
    timeout = resolve_timeout(args.timeout, 180.0,
                              env_names=("LD_FORWARD_TICK_TIMEOUT_SEC",))
    while True:
        prog = Progress("forward.tick", stream=sys.stderr)
        try:
            with prog, hard_timeout(timeout, label="forward.tick"):
                res = tick(allow_network=allow_net, progress=prog)
        except CycleTimeout as exc:
            prog.log(f"[TIMEOUT] {exc}")
            payload = {"error": "timeout", "message": str(exc)}
            print(json.dumps(payload, ensure_ascii=False), flush=True)
            if not args.loop:
                return 124
        else:
            print(json.dumps(res, ensure_ascii=False), flush=True)
        if not args.loop:
            return 0
        time.sleep(_interval())


if __name__ == "__main__":
    raise SystemExit(main())
