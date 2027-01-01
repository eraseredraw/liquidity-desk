"""analytics_cache.py — общий кэш тяжёлой аналитики desk (память + var/desk_cache/*.json).

Один расчёт accuracy/rulebook/validation/options на версию журнала (path+mtime+size)
и TTL, переиспользуется между эндпоинтами. Диск — атомарные JSON в каталоге
кэша контекста (`analytics_*.json`), чтобы после рестарта не пересчитывать.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from liquidity_desk.desk import context as context_mod
from liquidity_desk.desk import journal as journal_mod
from liquidity_desk.desk.models import iso_utc, utc_now

DEFAULT_TTL = 300.0
ENV_TTL = "LD_DESK_ANALYTICS_TTL"
_MEM: dict[str, tuple[Any, float, dict]] = {}
_LOCK = threading.RLock()


def ttl_seconds() -> float:
    try:
        val = float(os.environ.get(ENV_TTL, "") or DEFAULT_TTL)
        return val if val > 0 else DEFAULT_TTL
    except ValueError:
        return DEFAULT_TTL


def _cache_path(name: str) -> Path:
    return context_mod.cache_dir() / f"analytics_{name}.json"


def _disk_read(name: str) -> tuple[Any, float, dict | None]:
    path = _cache_path(name)
    if not path.is_file():
        return None, 0.0, None
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, 0.0, None
    if not isinstance(blob, dict):
        return None, 0.0, None
    payload = blob.get("payload")
    if not isinstance(payload, dict):
        return None, 0.0, None
    return blob.get("key"), float(blob.get("generated_at") or 0.0), payload


def _disk_write(name: str, key: Any, ts: float, payload: dict) -> None:
    path = _cache_path(name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
        tmp.write_text(json.dumps({
            "key": key, "generated_at": ts, "payload": payload,
        }, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def cached_payload(name: str, builder: Callable[[], dict], *,
                   key_extra: Any = None, ttl: float | None = None,
                   now: Any = None, disk: bool = True) -> dict:
    ttl_val = ttl_seconds() if ttl is None else float(ttl)
    jver = journal_mod.journal_version()
    key = [jver, key_extra]
    cache_key = (f"{name}|{context_mod.cache_dir()}|{jver[0]}|"
                 f"{json.dumps(key_extra, sort_keys=True, ensure_ascii=False)}")
    now_ts = utc_now(now).timestamp()
    with _LOCK:
        mem = _MEM.get(cache_key)
    if mem is not None and mem[0] == key and now_ts - mem[1] <= ttl_val:
        return mem[2]
    if disk:
        dkey, dgen, dval = _disk_read(name)
        if dval is not None and dkey == key and now_ts - dgen <= ttl_val:
            with _LOCK:
                _MEM[cache_key] = (key, dgen, dval)
            return dval
    value = builder()
    ts = time.time()
    with _LOCK:
        _MEM[cache_key] = (key, ts, value)
    if disk:
        _disk_write(name, key, ts, value)
    return value


def invalidate(name: str | None = None) -> None:
    with _LOCK:
        if name is None:
            _MEM.clear()
        else:
            for key in [k for k in _MEM if k.startswith(f"{name}|")]:
                _MEM.pop(key, None)


def _file_sig(path_text: str) -> list:
    if not path_text:
        return ["", 0, 0]
    try:
        st = Path(path_text).stat()
        return [path_text, int(st.st_mtime_ns), int(st.st_size)]
    except OSError:
        return [path_text, 0, 0]


def _validation_sources_sig() -> list:
    keys = ("LD_DESK_JOURNAL", "LD_PAPER_STATE", "LD_SIGNALS_LOG",
            "LD_D1_SIGNALS", "LD_MTF_SIGNALS", "LD_AGENT_EVENTS")
    return [_file_sig(os.environ.get(k, "")) for k in keys]


def accuracy_base(*, source: str = "backtest", now: Any = None) -> dict:
    from liquidity_desk.desk import accuracy as accuracy_mod
    src = "backtest" if str(source or "backtest") == "backtest" else "forward"

    def build():
        return accuracy_mod.build_accuracy(journal_mod.load_signals(),
                                           source=src, now=utc_now(now))
    name = "accuracy" if src == "backtest" else "accuracy_forward"
    version_key = {"schema": accuracy_mod.SCHEMA_VERSION,
                   "slices": accuracy_mod.SLICES_VERSION}
    return cached_payload(name, build, key_extra=version_key, now=now)


def accuracy_payload(*, rule_id: str | None = None, symbol: str | None = None,
                     tf: str | None = None, source: str = "backtest",
                     now: Any = None) -> dict:
    src = "backtest" if str(source or "backtest") == "backtest" else "forward"
    base = accuracy_base(source=src, now=now)
    groups = base.get("groups") or []
    calibration = base.get("calibration") or []
    if rule_id:
        groups = [g for g in groups if g.get("rule_id") == rule_id]
        calibration = [c for c in calibration if c.get("rule_id") == rule_id]
    if symbol:
        sym = str(symbol).upper()
        groups = [g for g in groups if str(g.get("symbol") or "").upper() == sym]
        calibration = [c for c in calibration
                       if str(c.get("symbol") or "").upper() == sym]
    if tf:
        tfl = str(tf).lower()
        groups = [g for g in groups if str(g.get("tf") or "").lower() == tfl]
        calibration = [c for c in calibration
                       if str(c.get("tf") or "").lower() == tfl]
    from liquidity_desk.desk import accuracy as accuracy_mod
    return {
        "schema_version": accuracy_mod.SCHEMA_VERSION,
        "generated_at_utc": iso_utc(now or utc_now()),
        "source": src,
        "groups": groups,
        "calibration": calibration,
    }


def rulebook_payload(*, ramp_stats: dict | None = None, now: Any = None) -> dict:
    rs = ramp_stats if isinstance(ramp_stats, dict) else {}
    rs_sig = [rs.get("closed"), rs.get("n"), rs.get("verdict"),
              bool(rs.get("warming"))]

    def build():
        from liquidity_desk.desk import rulebook as rulebook_mod
        return rulebook_mod.get_rulebook(journal_mod.load_signals(),
                                         now=utc_now(now), ramp_stats=ramp_stats)
    return cached_payload("rulebook", build, key_extra=rs_sig, now=now)


def honesty_payload(*, now: Any = None) -> dict:
    def build():
        from liquidity_desk.desk import honesty as honesty_mod
        return honesty_mod.build_honesty(journal_mod.load_signals(),
                                         now=utc_now(now))
    return cached_payload("validation", build,
                          key_extra=_validation_sources_sig(), now=now)


def enriched_signals(*, now: Any = None) -> list[dict]:
    """Сигналы + актуальные stats/rulebook_status из общего кэша."""
    from liquidity_desk.desk import accuracy as accuracy_mod
    from liquidity_desk.desk import rulebook as rulebook_mod

    def build():
        signals = journal_mod.load_signals()
        acc = accuracy_base(now=now)
        acc_map = {(g["rule_id"], g["symbol"], g["tf"]): g
                   for g in acc.get("groups") or []}
        book = rulebook_mod.get_rulebook(signals, now=utc_now(now))
        rb_map = {r["id"]: r["status"] for r in book.get("rules") or []}
        out = []
        for sig in signals:
            item = dict(sig)
            key = (str(sig.get("rule_id") or ""),
                   str(sig.get("symbol") or "").upper(),
                   str(sig.get("tf") or "").lower())
            group = acc_map.get(key)
            if group:
                item["stats"] = {
                    "n": group["n"],
                    "hit_rate": group["hit_rate"],
                    "hit_rate_ci": group["hit_rate_ci"],
                    "oos_hit_rate": group["oos_hit_rate"],
                    "avg_r": group["avg_r"],
                    "caveat": group["caveat"],
                }
            elif not isinstance(item.get("stats"), dict):
                item["stats"] = {
                    "n": 0, "hit_rate": None, "hit_rate_ci": [0.0, 1.0],
                    "oos_hit_rate": None, "avg_r": None,
                    "caveat": "нет закрытых сигналов по этому правилу/инструменту",
                }
            item["rulebook_status"] = rb_map.get(
                str(sig.get("rule_id") or ""), "probation")
            out.append(item)
        return {"items": out}

    payload = cached_payload("enriched", build, now=now, disk=False)
    return list(payload.get("items") or [])
