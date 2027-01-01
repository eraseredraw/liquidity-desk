"""Append-only sample journal for the autonomous paper loop.

One JSONL line per paper tick: an immutable observation of data quality,
signal attempts, the paper ledger (orders/signals/recent events) and
equity/margin/stats. Never modifies ``var/paper_state.json``, never invents
bars or outcomes, makes no network calls — purely additive to the existing
paper ledger so a growing, auditable sample survives restarts.

``LD_PAPER_SAMPLES`` overrides the default ``var/paper_samples.jsonl`` path.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
SAMPLES_ENV = "LD_PAPER_SAMPLES"
DEFAULT_PATH = Path(os.environ.get(
    SAMPLES_ENV, str(HERE / "var" / "paper_samples.jsonl")))
LOCK = threading.Lock()
MAX_EVENTS = 40
MAX_LIMIT = 200


def _finite_number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))

_STATE = {"path": None, "seq": 0}


def _compact_quality(quality: dict) -> dict:
    out = {}
    for symbol, item in (quality or {}).items():
        if not isinstance(item, dict):
            continue
        out[symbol] = {k: item.get(k) for k in (
            "ok", "reason", "provider", "source_symbol", "instrument_fidelity",
            "bar_time", "bar_age_s", "price", "fetched_at", "integrity")
            if k in item}
    return out


def build_record(result: dict, *, seq: int) -> dict:
    """Build one self-contained, deterministic observation from a tick result."""
    snap = result.get("snapshot") or {}
    auto = result.get("auto_lifecycle") or {}
    mark = {k: v for k, v in (result or {}).items()
            if k in ("touched", "filled", "expired", "equity", "open",
                     "equity_updated", "accounts")}
    return {
        "seq": seq,
        "ticked_at": result.get("ticked_at"),
        "auto_enabled": bool(auto.get("enabled")),
        "account": auto.get("account"),
        "mark": mark,
        "quality": _compact_quality(result.get("data_quality")),
        "auto_results": auto.get("results") or [],
        "auto_skipped": auto.get("skipped") or [],
        "equity": snap.get("equity"),
        "cash": snap.get("cash"),
        "margin": snap.get("margin"),
        "stats": snap.get("stats"),
        "orders": snap.get("orders") or [],
        "signals": snap.get("signals") or [],
        "events": list(reversed(snap.get("events") or []))[-MAX_EVENTS:],
    }


def _last_seq(path: Path) -> int:
    try:
        with path.open("r", encoding="utf-8") as fh:
            last = ""
            for line in fh:
                if line.strip():
                    last = line
            if last:
                return int(json.loads(last).get("seq") or 0)
    except (OSError, ValueError, TypeError):
        pass
    return 0


def append_tick(result: dict, *, path: Path | str | None = None) -> dict:
    """Append one tick observation; returns the record written."""
    target = Path(path) if path is not None else DEFAULT_PATH
    with LOCK:
        if _STATE["path"] != target:
            _STATE["path"] = target
            _STATE["seq"] = _last_seq(target)
        _STATE["seq"] += 1
        record = build_record(result, seq=_STATE["seq"])
        target.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"),
                          default=str) + "\n"
        with target.open("a", encoding="utf-8") as fh:
            fh.write(line)
    return record


def count_samples(*, path: Path | str | None = None) -> int:
    """Fast line count of the sample journal."""
    target = Path(path) if path is not None else DEFAULT_PATH
    try:
        with target.open("r", encoding="utf-8") as fh:
            return sum(1 for line in fh if line.strip())
    except OSError:
        return 0


def read_samples(*, path: Path | str | None = None, limit: int = 20) -> dict:
    """Return sample count and the last `limit` observations (newest first)."""
    target = Path(path) if path is not None else DEFAULT_PATH
    count = 0
    records = deque(maxlen=max(1, min(int(limit or 20), MAX_LIMIT)))
    try:
        with target.open("r", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                count += 1
                records.append(line)
    except FileNotFoundError:
        return {"path": str(target), "count": 0, "records": []}
    return {
        "path": str(target),
        "count": count,
        "records": [json.loads(line) for line in reversed(records)],
    }


_ENTRY_FEATURE_KEYS = (
    "signal", "tradable", "gate_mode", "confluence",
    "trend_h1", "trend_h4", "trend_d1", "trend_w1",
    "last_price", "h1_ema200", "h4_ema50", "atr_h1", "rsi_h1", "volume_z_d1",
    "liquidity_pool_below", "liquidity_pool_above",
    "nearest_support", "nearest_resistance", "equilibrium", "d1_source",
)


def _entry_point(ticked_at, symbol: str, state: str, reason,
                 features) -> dict:
    point = {
        "ticked_at": ticked_at,
        "symbol": symbol,
        "state": state,
        "reason": str(reason or "")[:240],
    }
    if isinstance(features, dict):
        for key in _ENTRY_FEATURE_KEYS:
            if key in features:
                point[key] = features[key]
    return point


def summary(*, path: Path | str | None = None) -> dict:
    """Aggregate the accumulated sample without modifying it.

    Deduplicates signals and orders by id (latest observation wins), so
    repeated per-tick ledger snapshots never inflate counts.
    """
    target = Path(path) if path is not None else DEFAULT_PATH
    exists = target.is_file()
    out = {
        "path": str(target), "exists": exists, "ticks": 0,
        "first_ticked_at": None, "last_ticked_at": None,
        "quality_ok": 0, "quality_rejected": 0,
        "auto_attempts": 0, "auto_wait": 0, "auto_blocked_by_quality": 0,
        "d1_sources": {},
        "auto_wait_by_symbol": {},
        "latest_entry_points": {},
        "quality_reject_reasons": {},
        "signals": {}, "orders": {}, "closed_trades": 0,
        "net_pnl_usd": 0.0, "equity_first": None, "equity_last": None,
        "equity_min": None, "equity_max": None,
        "integrity": {"ok": True, "seq_ok": True, "missing": not exists,
                      "issues": [], "issue_count": 0},
        "note": ("Виртуальный paper-журнал, издержки measured=false; "
                 "малая выборка не является статистическим доказательством."),
    }
    closed_pnl = {}
    seq_expected = 1
    issues = []
    try:
        with target.open("r", encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                try:
                    r = json.loads(line)
                except ValueError as exc:
                    issues.append(f"line {lineno}: invalid JSON: {exc}")
                    continue
                if not isinstance(r, dict):
                    issues.append(f"line {lineno}: record is not an object")
                    continue
                seq = r.get("seq")
                if seq != seq_expected:
                    issues.append(f"line {lineno}: seq {seq!r}, expected {seq_expected}")
                seq_expected = (seq + 1) if isinstance(seq, int) else seq_expected + 1
                for key in ("ticked_at", "quality", "mark", "equity",
                            "auto_results", "auto_skipped"):
                    if key not in r:
                        issues.append(f"line {lineno}: missing {key}")
                out["ticks"] += 1
                if out["first_ticked_at"] is None:
                    out["first_ticked_at"] = r.get("ticked_at")
                    out["equity_first"] = r.get("equity")
                out["last_ticked_at"] = r.get("ticked_at")
                eq = r.get("equity")
                if _finite_number(eq):
                    eq = float(eq)
                    out["equity_last"] = eq
                    out["equity_min"] = eq if out["equity_min"] is None else min(out["equity_min"], eq)
                    out["equity_max"] = eq if out["equity_max"] is None else max(out["equity_max"], eq)
                quality = r.get("quality")
                if quality is None:
                    quality = {}
                elif not isinstance(quality, dict):
                    issues.append(f"line {lineno}: quality is not an object")
                    quality = {}
                for sym, q in quality.items():
                    if not isinstance(q, dict):
                        continue
                    if q.get("ok") is True:
                        out["quality_ok"] += 1
                    else:
                        out["quality_rejected"] += 1
                        reason = re.sub(r"\(\d+ с\)", "(N с)", str(q.get("reason") or "нет"))
                        bucket = out["quality_reject_reasons"].setdefault(reason, {})
                        bucket[sym] = bucket.get(sym, 0) + 1
                auto_results = r.get("auto_results")
                if auto_results is None:
                    auto_results = []
                elif not isinstance(auto_results, list):
                    issues.append(f"line {lineno}: auto_results is not an array")
                    auto_results = []
                out["auto_attempts"] += len(auto_results)
                ticked_at = r.get("ticked_at")
                for item in auto_results:
                    if not isinstance(item, dict):
                        continue
                    src = item.get("d1_source")
                    if src:
                        out["d1_sources"][src] = out["d1_sources"].get(src, 0) + 1
                    sym = str(item.get("symbol") or "")
                    if sym:
                        ok = item.get("ok") is True or item.get("opened") is True
                        state = "signal" if ok else "signal_rejected"
                        reason = item.get("reason") or item.get("status") or ""
                        out["latest_entry_points"][sym] = _entry_point(
                            ticked_at, sym, state, reason, item.get("features"))
                auto_skipped = r.get("auto_skipped")
                if auto_skipped is None:
                    auto_skipped = []
                elif not isinstance(auto_skipped, list):
                    issues.append(f"line {lineno}: auto_skipped is not an array")
                    auto_skipped = []
                for item in auto_skipped:
                    if not isinstance(item, dict):
                        continue
                    reason = str(item.get("reason") or "")
                    if "WAIT/NO TRADE" in reason:
                        out["auto_wait"] += 1
                        sym = str(item.get("symbol") or "")
                        if sym:
                            out["auto_wait_by_symbol"][sym] = (
                                out["auto_wait_by_symbol"].get(sym, 0) + 1)
                    elif "качество данных" in reason:
                        out["auto_blocked_by_quality"] += 1
                    features = item.get("features")
                    src = features.get("d1_source") if isinstance(features, dict) else None
                    if src:
                        out["d1_sources"][src] = out["d1_sources"].get(src, 0) + 1
                    sym = str(item.get("symbol") or "")
                    if sym:
                        if "WAIT/NO TRADE" in reason:
                            state = "wait"
                        elif "качество данных" in reason:
                            state = "quality_blocked"
                        else:
                            state = "skipped"
                        out["latest_entry_points"][sym] = _entry_point(
                            ticked_at, sym, state, reason, features)
                signals = r.get("signals")
                if signals is None:
                    signals = []
                elif not isinstance(signals, list):
                    issues.append(f"line {lineno}: signals is not an array")
                    signals = []
                for sig in signals:
                    if isinstance(sig, dict) and sig.get("signal_id"):
                        out["signals"][sig["signal_id"]] = sig.get("status")
                orders = r.get("orders")
                if orders is None:
                    orders = []
                elif not isinstance(orders, list):
                    issues.append(f"line {lineno}: orders is not an array")
                    orders = []
                for order in orders:
                    if isinstance(order, dict) and order.get("id"):
                        out["orders"][order["id"]] = order.get("status")
                        if order.get("status") == "closed" and _finite_number(
                                order.get("pnl_usd")):
                            closed_pnl[order["id"]] = float(order["pnl_usd"])
    except FileNotFoundError:
        out["integrity"]["missing"] = True
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        issues.append(f"read error: {type(exc).__name__}: {exc}")
    issue_count = len(issues)
    out["integrity"]["issues"] = issues[:20]
    out["integrity"]["issue_count"] = issue_count
    out["integrity"]["seq_ok"] = not any("seq " in i for i in issues)
    out["integrity"]["ok"] = issue_count == 0
    out["auto_wait_by_symbol"] = dict(sorted(out["auto_wait_by_symbol"].items()))
    out["latest_entry_points"] = dict(sorted(out["latest_entry_points"].items()))
    out["quality_reject_reasons"] = dict(sorted(
        out["quality_reject_reasons"].items(),
        key=lambda kv: -sum(kv[1].values())))
    out["net_pnl_usd"] = round(sum(closed_pnl.values()), 2)
    statuses = {}
    for status in out["signals"].values():
        statuses[status] = statuses.get(status, 0) + 1
    order_statuses = {}
    for status in out["orders"].values():
        order_statuses[status] = order_statuses.get(status, 0) + 1
    out["signals"] = {"total": len(out["signals"]), "by_status": statuses}
    out["orders"] = {"total": len(out["orders"]), "by_status": order_statuses}
    out["closed_trades"] = order_statuses.get("closed", 0)
    return out


def samples_path() -> Path:
    return DEFAULT_PATH
