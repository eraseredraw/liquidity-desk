"""sync.py — идемпотентный бэкфилл реальных источников в единый журнал.

Источники: var/d1_signals.json, var/mtf_signals.json, var/signals_log.json,
var/paper_state.json. Реальные id и поля; чего нет — null. Уже закрытые
записи paper переносятся с их net R; legacy-маркеры D1/MTF/signals_log
переносятся как прогнозы и перегрейдируются единым грейдером по свечам
(их старый gross R в журнал как факт не попадает).
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from liquidity_desk.desk import journal as journal_mod
from liquidity_desk.desk.grader import grade_signals
from liquidity_desk.desk.models import (
    DEFAULT_LATENCY_S, compute_expires_at, compute_known_at, finite, iso_utc,
    normalize_signal, parse_iso, utc_now,
)

HERE = Path(__file__).resolve().parents[2]
VAR_DIR = HERE / "var"
DEFAULT_PATHS = {
    "d1": VAR_DIR / "d1_signals.json",
    "mtf": VAR_DIR / "mtf_signals.json",
    "signals_log": VAR_DIR / "signals_log.json",
    "paper": VAR_DIR / "paper_state.json",
}
ENV_PATHS = {
    "d1": "LD_D1_SIGNALS",
    "mtf": "LD_MTF_SIGNALS",
    "signals_log": "LD_SIGNALS_LOG",
    "paper": "LD_PAPER_STATE",
}


def source_path(kind: str, path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_PATHS.get(kind, ""), "").strip()
    return Path(env) if env else DEFAULT_PATHS[kind]


def _load_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _rows(blob: Any, key: str = "signals") -> list[dict]:
    if isinstance(blob, dict):
        blob = blob.get(key)
    if not isinstance(blob, list):
        return []
    return [x for x in blob if isinstance(x, dict)]


def _direction(raw: Any, side: Any = None) -> str | None:
    text = str(raw or "").strip().lower()
    if text in ("long", "buy"):
        return "long"
    if text in ("short", "sell"):
        return "short"
    text = str(side or "").strip().lower()
    if text in ("long", "buy"):
        return "long"
    if text in ("short", "sell"):
        return "short"
    return None


def _targets(entry: float, sl: float, tp: Any, rr: Any, direction: str) -> tuple[list, float | None]:
    if not finite(tp) or not finite(entry) or not finite(sl):
        return [], None
    risk = abs(float(entry) - float(sl))
    if risk <= 0:
        return [], None
    r_val = round(abs(float(tp) - float(entry)) / risk, 4)
    return ([{"price": float(tp), "label": "TP1", "r": r_val}],
            float(rr) if finite(rr) else r_val)


def _base_signal(**kw) -> dict:
    entry_price = kw.get("entry")
    invalidation_price = kw.get("invalidation")
    window = int(kw.get("window_bars") or 0) or None
    bar_time = kw.get("bar_time")
    tf = kw.get("tf")
    known_at = kw.get("known_at") or compute_known_at(bar_time, tf)
    created_at = kw.get("created_at") or known_at
    expires_at = kw.get("expires_at") or (
        compute_expires_at(bar_time, tf, window) if bar_time and window else None)
    sig = normalize_signal({
        "id": kw["id"],
        "created_at_utc": iso_utc(created_at),
        "known_at_utc": iso_utc(known_at),
        "expires_at_utc": iso_utc(expires_at),
        "window_bars": window,
        "tf": tf,
        "symbol": kw["symbol"],
        "direction": kw["direction"],
        "rule_id": kw["rule_id"],
        "rule_version": kw.get("rule_version") or "1",
        "setup_name": kw.get("setup_name"),
        "status": kw.get("status") or "triggered",
        "entry": {"price": entry_price, "zone": None},
        "invalidation": {"price": invalidation_price, "reason": kw.get("invalidation_reason")},
        "targets": kw.get("targets") or [],
        "rr": kw.get("rr"),
        "rationale": {
            "facts": kw.get("facts") or [],
            "mechanism": kw.get("mechanism"),
            "rule_summary": kw.get("rule_summary"),
            "invalidation_text": kw.get("invalidation_text"),
        },
        "stats": None,
        "context": kw.get("context"),
        "outcome": kw.get("outcome"),
        "source": kw.get("source") or "live",
        "rulebook_status": kw.get("rulebook_status") or "probation",
        "bar_time": bar_time,
        "strategy_version": kw.get("strategy_version") or "1",
        "strength": kw.get("strength"),
    })
    return sig


def signal_from_d1(marker: dict) -> dict | None:
    sym = str(marker.get("symbol") or "").upper()
    direction = _direction(marker.get("direction"), marker.get("dir"))
    entry = marker.get("entry", marker.get("price"))
    sl = marker.get("sl")
    if not sym or not direction or not finite(entry) or not finite(sl):
        return None
    tp = marker.get("tp")
    targets, rr = _targets(entry, sl, tp, marker.get("rr"), direction)
    bar_time = marker.get("bar_time", marker.get("time"))
    mid = str(marker.get("id") or marker.get("record_id") or
              f"{sym}_{bar_time}_{direction}")
    window = 20
    facts = []
    if marker.get("note"):
        facts.append({"label": "Маркер D1", "value": str(marker.get("note"))})
    return _base_signal(
        id=f"d1_{mid}", symbol=sym, direction=direction,
        rule_id="d1_breakout", rule_version="1", setup_name="D1 Donchian-20",
        tf="1d", window_bars=window, bar_time=int(bar_time) if finite(bar_time) else None,
        created_at=marker.get("forecast_at") or marker.get("ts"),
        entry=float(entry), invalidation=float(sl),
        invalidation_reason="стоп 2×ATR(14) за пробоем Donchian-20",
        targets=targets, rr=rr,
        facts=facts,
        mechanism="Пробой 20-дневного экстремума выбивает стопы и привлекает momentum-поток.",
        rule_summary="D1 Donchian-20: закрытие выше 20D high / ниже 20D low.",
        invalidation_text=f"закрытие/касание {sl} (стоп 2 ATR) или истечение 20 дней",
        status="triggered", source="live", strength=marker.get("conviction"),
        strategy_version="1",
        context={"timeframe": "1d", "conviction": marker.get("conviction"),
                 "legacy_status": marker.get("status"),
                 "legacy_outcome_r": marker.get("outcome_r")},
    )


def signal_from_mtf(marker: dict) -> dict | None:
    sym = str(marker.get("symbol") or "").upper()
    direction = _direction(marker.get("direction"), marker.get("dir"))
    entry = marker.get("entry", marker.get("price"))
    sl = marker.get("sl")
    if not sym or not direction or not finite(entry) or not finite(sl):
        return None
    tp = marker.get("tp")
    targets, rr = _targets(entry, sl, tp, marker.get("rr"), direction)
    tf = str(marker.get("timeframe") or "15m").lower()
    model = str(marker.get("model") or "orb_m15")
    bar_time = marker.get("bar_time", marker.get("time"))
    mid = str(marker.get("id") or marker.get("record_id") or
              f"{sym}_{bar_time}_{direction}_{tf}")
    window = 32
    rule_id = "orb_m15" if model == "orb_m15" else model
    setup_name = "ORB M15" if rule_id == "orb_m15" else f"MTF {model}"
    facts = []
    if marker.get("note"):
        facts.append({"label": "Маркер MTF", "value": str(marker.get("note"))})
    return _base_signal(
        id=f"mtf_{mid}", symbol=sym, direction=direction,
        rule_id=rule_id, rule_version="1", setup_name=setup_name,
        tf=tf, window_bars=window,
        bar_time=int(bar_time) if finite(bar_time) else None,
        created_at=marker.get("forecast_at") or marker.get("ts"),
        entry=float(entry), invalidation=float(sl),
        invalidation_reason="стоп за противоположной границей opening range",
        targets=targets, rr=rr, facts=facts,
        mechanism="Пробой opening range на открытии Лондона снимает ликвидность и запускает momentum.",
        rule_summary=f"M15 ORB 07:00 UTC ({model}).",
        invalidation_text=f"касание {sl} или истечение 32 баров M15",
        status="triggered", source="live", strength=marker.get("conviction"),
        strategy_version="1",
        context={"timeframe": tf, "model": model,
                 "conviction": marker.get("conviction"),
                 "legacy_status": marker.get("status"),
                 "legacy_outcome_r": marker.get("outcome_r")},
    )


def signal_from_signals_log(row: dict) -> dict | None:
    sym = str(row.get("symbol") or "").upper()
    direction = _direction(row.get("side"), row.get("direction"))
    entry, sl, tp = row.get("entry"), row.get("sl"), row.get("tp")
    if not sym or not direction or not all(finite(v) for v in (entry, sl, tp)):
        return None
    risk = abs(float(entry) - float(sl))
    if risk <= 0:
        return None
    if direction == "long" and not (float(sl) < float(entry) < float(tp)):
        return None
    if direction == "short" and not (float(tp) < float(entry) < float(sl)):
        return None
    targets, rr = _targets(entry, sl, tp, row.get("rr"), direction)
    tier = str(row.get("tier") or "c").lower()
    rule_id = f"signals_log_{tier}"
    setup_name = f"Журнал сигналов · тираж {tier.upper()}"
    ts = parse_iso(row.get("ts")) or parse_iso(row.get("graded")) or utc_now()
    bar_time = int(ts.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    rid = str(row.get("id") or f"{sym}_{bar_time}_{direction}")
    facts = [{"label": "Тираж", "value": f"{tier.upper()}: {row.get('blocking') or '—'}"}]
    if row.get("geometry_source"):
        facts.append({"label": "Геометрия", "value": str(row.get("geometry_source"))})
    if row.get("dist_atr") is not None:
        facts.append({"label": "Дистанция до зоны", "value": f"{row.get('dist_atr')} ATR"})
    return _base_signal(
        id=f"siglog_{rid}", symbol=sym, direction=direction,
        rule_id=rule_id, rule_version="1", setup_name=setup_name,
        tf="1d", window_bars=20, bar_time=bar_time,
        created_at=ts, entry=float(entry), invalidation=float(sl),
        invalidation_reason="SL геометрии записи signals_log",
        targets=targets, rr=rr, facts=facts,
        mechanism="Сигнал движка/зоны из журнала сигналов (тираж — маркировка, не фильтр входа).",
        rule_summary=f"signals_log тираж {tier.upper()}: {row.get('tier') or ''}",
        invalidation_text=f"касание {sl} или истечение 20 дневных баров",
        status="triggered", source="live", strength=row.get("conviction"),
        strategy_version="1",
        context={"tier": tier, "setup": row.get("setup"),
                 "engine_signal": row.get("engine_signal"),
                 "holdout_ok": row.get("holdout_ok"),
                 "legacy_status": row.get("status"),
                 "legacy_r": row.get("r")},
    )


_PAPER_RULE = {
    "d1_breakout": ("d1_breakout", "D1 Donchian-20", "1d", 20),
    "intraday": ("orb_m15", "ORB M15", "15m", 32),
    "lot_acceleration": ("pyramid_v1", "Разгон pyramid-v1 / E5b chain", "15m", 32),
    "single_entry": ("single_entry", "Paper single entry", "1h", 32),
}
_REASON_MAP = {
    "tp": ("tp", "closed_tp"),
    "sl": ("sl", "closed_sl"),
    "stop": ("sl", "closed_sl"),
    "timeout": ("timeout", "closed_timeout"),
    "max_hold": ("timeout", "closed_timeout"),
    "invalidated": ("invalidated", "closed_invalidated"),
    "cancelled": ("invalidated", "closed_invalidated"),
    "expired": ("invalidated", "closed_invalidated"),
}


def signal_from_paper_order(order: dict, account: str) -> dict | None:
    if not isinstance(order, dict):
        return None
    sym = str(order.get("symbol") or "").upper()
    direction = _direction(order.get("side"))
    entry, stop = order.get("entry"), order.get("stop")
    if not sym or not direction or not finite(entry) or not finite(stop):
        return None
    risk = abs(float(entry) - float(stop))
    if risk <= 0:
        return None
    tp = order.get("tp")
    targets, rr = _targets(entry, stop, tp, order.get("rr"), direction)
    rule_id, setup_name, tf_default, window_default = _PAPER_RULE.get(
        account, (account, account, "1h", 32))
    sig_obj = order.get("signal") if isinstance(order.get("signal"), dict) else {}
    tf = str(order.get("max_hold_timeframe") or sig_obj.get("timeframe") or tf_default).lower()
    window = int(order.get("max_hold_bars") or window_default)
    bar_time = order.get("max_hold_from")
    if not finite(bar_time):
        bt = sig_obj.get("bar_time")
        bar_time = int(bt) if finite(bt) else None
    opened = order.get("opened_at")
    known_at = opened or compute_known_at(bar_time, tf)
    created_at = known_at
    oid = str(order.get("id") or order.get("signal_id") or "")
    if not oid:
        return None
    status_raw = str(order.get("status") or "").lower()
    close_reason = str(order.get("close_reason") or "").lower()
    outcome = None
    if status_raw == "closed":
        mapped_reason, status = _REASON_MAP.get(close_reason, ("timeout", "closed_timeout"))
        outcome = {
            "exit_price": order.get("exit"),
            "exit_at_utc": iso_utc(order.get("closed_at")),
            "r": order.get("closed_r"),
            "mfe_r": order.get("mfe_r"),
            "mae_r": order.get("mae_r"),
            "bars_to_target": None,
            "reason": mapped_reason,
            "close_reason": close_reason or None,
            "gross_r": order.get("gross_r"),
            "cost_r": order.get("cost_r"),
            "costs_measured": order.get("costs_measured"),
            "costs_source": order.get("costs_source"),
        }
    elif status_raw == "open":
        status = "active"
    elif status_raw == "pending":
        status = "triggered"
    else:
        mapped_reason, status = _REASON_MAP.get(status_raw, ("invalidated", "closed_invalidated"))
        outcome = {
            "exit_price": None,
            "exit_at_utc": iso_utc(order.get("cancelled_at") or order.get("closed_at")),
            "r": None, "mfe_r": None, "mae_r": None, "bars_to_target": None,
            "reason": mapped_reason, "close_reason": close_reason or order.get("cancel_reason"),
            "gross_r": None, "cost_r": None, "costs_measured": None, "costs_source": None,
        }
    facts = []
    if order.get("hypothesis"):
        facts.append({"label": "Гипотеза paper", "value": str(order.get("hypothesis"))})
    if order.get("lots") is not None:
        facts.append({"label": "Лот paper", "value": str(order.get("lots"))})
    return _base_signal(
        id=f"paper_{account}_{oid}", symbol=sym, direction=direction,
        rule_id=rule_id, rule_version=str(order.get("strategy_version") or "1"),
        setup_name=setup_name, tf=tf, window_bars=window,
        bar_time=int(bar_time) if finite(bar_time) else None,
        known_at=known_at, created_at=created_at,
        expires_at=order.get("expires_at"),
        entry=float(entry), invalidation=float(stop),
        invalidation_reason="стоп paper-ордера",
        targets=targets, rr=rr, facts=facts,
        mechanism=str(order.get("hypothesis") or "Paper-исполнение сигнала."),
        rule_summary=f"paper:{account} / {order.get('strategy') or rule_id}",
        invalidation_text=f"стоп {stop} или истечение окна {window} баров",
        status=status, outcome=outcome, source="paper",
        strength=sig_obj.get("conviction"),
        strategy_version=str(order.get("strategy_version") or "1"),
        context={"account": account, "order_id": oid,
                 "lots": order.get("lots"), "risk_pct": order.get("risk_pct"),
                 "strategy": order.get("strategy")},
    )


def collect_signals(paths: dict | None = None, now: Any = None) -> dict:
    """Собрать все импортируемые сигналы из четырёх источников (без записи)."""
    p = {k: source_path(k, (paths or {}).get(k)) for k in DEFAULT_PATHS}
    out = {"d1": [], "mtf": [], "signals_log": [], "paper": [], "errors": []}

    blob = _load_json(p["d1"])
    if blob is not None:
        for marker in _rows(blob):
            sig = signal_from_d1(marker)
            if sig:
                out["d1"].append(sig)

    blob = _load_json(p["mtf"])
    if blob is not None:
        for marker in _rows(blob):
            sig = signal_from_mtf(marker)
            if sig:
                out["mtf"].append(sig)

    blob = _load_json(p["signals_log"])
    if blob is not None:
        rows = _rows(blob)
        for row in rows:
            sig = signal_from_signals_log(row)
            if sig:
                out["signals_log"].append(sig)

    blob = _load_json(p["paper"])
    if blob is not None and isinstance(blob, dict):
        accounts = blob.get("accounts") if isinstance(blob.get("accounts"), dict) else {}
        account_items = [("single_entry", blob)] + list(accounts.items())
        for account, acct in account_items:
            if not isinstance(acct, dict):
                continue
            orders = acct.get("orders") if isinstance(acct.get("orders"), list) else []
            for order in orders:
                sig = signal_from_paper_order(order, account)
                if sig:
                    out["paper"].append(sig)
    return out


_SYNC_CACHE: dict[str, dict] = {}
_GRADE_CACHE: dict[str, dict] = {}
_STATE_LOCK = threading.RLock()


def _source_sigs(paths: dict | None = None) -> list:
    p = {k: source_path(k, (paths or {}).get(k)) for k in DEFAULT_PATHS}
    out = []
    for kind in ("d1", "mtf", "signals_log", "paper"):
        try:
            st = p[kind].stat()
            out.append([kind, str(p[kind]), int(st.st_mtime_ns), int(st.st_size)])
        except OSError:
            out.append([kind, str(p[kind]), 0, 0])
    return out


def sync_all(*, journal_path: str | Path | None = None, paths: dict | None = None,
             now: Any = None) -> dict:
    """Идемпотентно дописать все источники в журнал. -> счётчики по источникам.

    Если mtime/size исходников не изменились, повторный вызов — дешёвый no-op
    без чтения/парсинга источников и без прохода по тысячам сигналов.
    """
    jpath = journal_mod.journal_path(journal_path)
    src_sig = _source_sigs(paths)
    cache_key = str(jpath)
    with _STATE_LOCK:
        prev = _SYNC_CACHE.get(cache_key)
    if prev is not None and prev.get("sig") == src_sig:
        try:
            has_journal = jpath.is_file() and jpath.stat().st_size > 0
        except OSError:
            has_journal = False
        if has_journal:
            seen = prev.get("seen") or {}
            counts = {}
            for kind in ("d1", "mtf", "signals_log", "paper"):
                n = int(seen.get(kind) or 0)
                counts[kind] = {"seen": n, "created": 0, "updated": 0,
                                "unchanged": n}
            return {
                "sources": counts, "created": 0, "updated": 0,
                "journal_signals": len(journal_mod.load_latest(jpath)),
                "journal_lines": journal_mod.count_lines(jpath),
                "generated_at_utc": iso_utc(now or datetime.now(timezone.utc)),
                "skipped": "sources_unchanged",
            }
    collected = collect_signals(paths, now=now)
    counts = {}
    total_created = total_updated = 0
    for kind in ("d1", "mtf", "signals_log", "paper"):
        created = updated = unchanged = 0
        for sig in collected[kind]:
            res = journal_mod.record_signal(sig, path=jpath, now=now)
            if res.get("created"):
                created += 1
            elif res.get("updated"):
                updated += 1
            else:
                unchanged += 1
        counts[kind] = {"seen": len(collected[kind]), "created": created,
                        "updated": updated, "unchanged": unchanged}
        total_created += created
        total_updated += updated
    with _STATE_LOCK:
        _SYNC_CACHE[cache_key] = {
            "sig": src_sig,
            "seen": {k: len(collected[k]) for k in ("d1", "mtf", "signals_log", "paper")},
        }
    return {
        "sources": counts,
        "created": total_created,
        "updated": total_updated,
        "journal_signals": len(journal_mod.load_latest(jpath)),
        "journal_lines": journal_mod.count_lines(jpath),
        "generated_at_utc": iso_utc(now or datetime.now(timezone.utc)),
    }


def grade_open(*, journal_path: str | Path | None = None,
               bars_by_key: dict | None = None, allow_network: bool = False,
               fetcher=None, now: Any = None) -> dict:
    """Перегрейдить только открытые сигналы журнала единым грейдером по свечам.

    При неизменном журнале и неизменных файлах свечей повторный вызов — no-op.
    """
    jpath = journal_mod.journal_path(journal_path)
    signals = journal_mod.load_signals(jpath)
    open_sigs = [s for s in signals if s.get("status") not in
                 ("closed_tp", "closed_sl", "closed_timeout", "closed_invalidated")]
    now_iso = iso_utc(now or datetime.now(timezone.utc))
    if not open_sigs:
        return {"checked": 0, "graded": 0, "written": 0, "pending": 0,
                "generated_at_utc": now_iso, "skipped": "no_open"}
    from liquidity_desk.desk import context as ctx
    keys = sorted({(str(s.get("symbol") or "").upper(),
                    str(s.get("tf") or "15m").lower()) for s in open_sigs})
    cache_key = str(jpath)
    bars_sig = None
    if bars_by_key is None:
        bars_sig = []
        for sym, tf in keys:
            path = ctx._cache_file(sym, tf)
            try:
                st = path.stat()
                bars_sig.append([sym, tf, str(path), int(st.st_mtime_ns), int(st.st_size)])
            except OSError:
                bars_sig.append([sym, tf, str(path), 0, 0])
        sig = [journal_mod.journal_version(jpath), bars_sig]
        with _STATE_LOCK:
            prev = _GRADE_CACHE.get(cache_key)
        if prev is not None and prev.get("key") == sig:
            return {"checked": len(open_sigs), "graded": 0, "written": 0,
                    "pending": len(open_sigs), "generated_at_utc": now_iso,
                    "skipped": "unchanged"}
        bars_by_key = {}
        for sym, tf in keys:
            try:
                bars = ctx.get_bars_for_grading(
                    sym, tf, allow_network=allow_network, fetcher=fetcher, now=now)
            except Exception:
                bars = None
            bars_by_key[(sym, tf)] = bars
    updated, changed = grade_signals(open_sigs, bars_by_key, now=now)
    written = 0
    for sig in updated:
        res = journal_mod.record_signal(sig, path=jpath, now=now, event="graded")
        if res.get("updated"):
            written += 1
    if bars_sig is not None:
        with _STATE_LOCK:
            _GRADE_CACHE[cache_key] = {
                "key": [journal_mod.journal_version(jpath), bars_sig],
            }
    return {
        "checked": len(open_sigs),
        "graded": changed,
        "written": written,
        "pending": len(open_sigs) - changed,
        "generated_at_utc": now_iso,
    }
