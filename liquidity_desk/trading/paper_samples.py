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
import os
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


def samples_path() -> Path:
    return DEFAULT_PATH
