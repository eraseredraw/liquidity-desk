"""signal_registry.py — universal append-only signal lifecycle registry.

Additive to all existing signal paths. Every candidate signal can be recorded
once with an immutable snapshot and then advanced through explicit status
transitions:

    CANDIDATE → ANALYZING → APPROVED / REJECTED → ACTIVE → COMPLETED /
                                                          EXPIRED /
                                                          INVALIDATED /
                                                          CANCELED

The journal is append-only JSONL (``var/signal_registry.jsonl``, override with
``LD_SIGNAL_REGISTRY``). Old events are never rewritten. Re-registering an
existing ``signal_id`` with an identical immutable payload is idempotent; a
different payload raises ``ValueError`` (conflict). Corrupt lines fail loudly.

No orders are created, no capital is reserved, no risk state is mutated, and
no network calls are made.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
REGISTRY_ENV = "LD_SIGNAL_REGISTRY"
DEFAULT_PATH = Path(os.environ.get(
    REGISTRY_ENV, str(HERE / "var" / "signal_registry.jsonl")))
ENABLE_ENV = "LD_SIGNAL_REGISTRY_ENABLE"

STATES = (
    "CANDIDATE", "ANALYZING", "APPROVED", "REJECTED", "ACTIVE",
    "COMPLETED", "EXPIRED", "INVALIDATED", "CANCELED",
)
TERMINAL = frozenset(("REJECTED", "COMPLETED", "EXPIRED", "INVALIDATED", "CANCELED"))
TRANSITIONS = {
    "CANDIDATE": frozenset(("ANALYZING", "APPROVED", "REJECTED", "EXPIRED",
                            "INVALIDATED", "CANCELED")),
    "ANALYZING": frozenset(("APPROVED", "REJECTED", "EXPIRED", "INVALIDATED", "CANCELED")),
    "APPROVED": frozenset(("ACTIVE", "REJECTED", "EXPIRED", "INVALIDATED", "CANCELED")),
    "REJECTED": frozenset(),
    "ACTIVE": frozenset(("COMPLETED", "EXPIRED", "INVALIDATED", "CANCELED")),
    "COMPLETED": frozenset(),
    "EXPIRED": frozenset(),
    "INVALIDATED": frozenset(),
    "CANCELED": frozenset(),
}
IMMUTABLE_FIELDS = (
    "signal_id", "symbol", "side", "strategy", "strategy_version",
    "params_fingerprint", "entry", "stop", "tp", "source_timestamp",
)
OPTIONAL_SNAPSHOT_FIELDS = (
    "direction", "market_context", "scenario", "provider", "source_symbol",
    "instrument_fidelity", "data_quality", "risk_decision", "parameters",
    "features", "expires_at", "bar_time", "hypothesis", "setup_id",
    "paper_execution_ref", "rejection_reason", "invalidation_reason",
    "note", "tags", "params", "regime", "risk_pct", "source", "session",
)
_LOCK = threading.RLock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _path(path: Path | str | None) -> Path:
    return Path(path) if path is not None else DEFAULT_PATH


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def _sha(value) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()[:24]


def _finite_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    import math
    return math.isfinite(float(value))


def strategy_version_fallback(strategy: str | None) -> str:
    """Resolve a known strategy version without importing trading modules."""
    from liquidity_desk.trading.paper_engine import STRATEGY_VERSIONS
    return STRATEGY_VERSIONS.get(str(strategy or "").strip().lower(), "unknown")


def normalize_candidate(payload: dict) -> dict:
    """Validate and normalize the immutable signal snapshot shared by registries."""
    if not isinstance(payload, dict):
        raise ValueError("signal candidate must be a dict")
    missing = [key for key in IMMUTABLE_FIELDS
               if payload.get(key) is None or payload.get(key) == ""]
    if missing:
        raise ValueError("missing immutable signal fields: " + ", ".join(missing))
    side = str(payload["side"]).lower()
    if side not in ("buy", "sell", "none", "wait"):
        raise ValueError(f"invalid side: {side!r}")
    for key in ("entry", "stop", "tp"):
        if not _finite_number(payload[key]) or float(payload[key]) <= 0:
            raise ValueError(f"{key} must be a finite positive number")
    if side in ("buy", "sell"):
        entry, stop, tp = (float(payload[k]) for k in ("entry", "stop", "tp"))
        if side == "buy" and not (stop < entry < tp):
            raise ValueError("invalid buy geometry: stop < entry < tp required")
        if side == "sell" and not (tp < entry < stop):
            raise ValueError("invalid sell geometry: tp < entry < stop required")
    snap = {"signal_id": str(payload["signal_id"]).strip()}
    for key in IMMUTABLE_FIELDS:
        if key in snap:
            continue
        value = payload[key]
        snap[key] = float(value) if key in ("entry", "stop", "tp") else value
    snap["symbol"] = str(snap["symbol"]).upper()
    snap["side"] = side
    for key in OPTIONAL_SNAPSHOT_FIELDS:
        if key in payload and payload[key] is not None:
            snap[key] = payload[key]
    return snap


def _append_event(event: dict, target: Path) -> dict:
    target.parent.mkdir(parents=True, exist_ok=True)
    line = _canonical(event) + "\n"
    with target.open("a", encoding="utf-8") as fh:
        fh.write(line)
    return event


def load_events(*, path: Path | str | None = None) -> list[dict]:
    """Read append-only events; corrupt lines or bad schema raise ValueError."""
    target = _path(path)
    events: list[dict] = []
    seen_ids: set[str] = set()
    try:
        with target.open("r", encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"{target}:{lineno}: corrupt JSON: {exc}") from exc
                if not isinstance(event, dict):
                    raise ValueError(f"{target}:{lineno}: event must be an object")
                for key in ("event_id", "seq", "at", "signal_id", "from", "to"):
                    if key not in event:
                        raise ValueError(f"{target}:{lineno}: missing {key}")
                if event["to"] not in STATES:
                    raise ValueError(f"{target}:{lineno}: unknown state {event['to']!r}")
                event_id = str(event["event_id"])
                if event_id in seen_ids:
                    continue  # idempotent duplicate replay
                seen_ids.add(event_id)
                events.append(event)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise ValueError(f"{target}: cannot read registry: {exc}") from exc
    return events


def register_candidate(payload: dict, *, path: Path | str | None = None,
                       at: str | None = None) -> dict:
    """Create the immutable CANDIDATE event for a signal (idempotent)."""
    snap = normalize_candidate(payload)
    target = _path(path)
    stamp = at or _now()
    event_id = "cand:" + _sha({"signal_id": snap["signal_id"], "snapshot": snap})
    with _LOCK:
        events = load_events(path=target)
        for event in events:
            if event["event_id"] == event_id:
                return load_records(path=target)[snap["signal_id"]]
            if event["signal_id"] == snap["signal_id"]:
                existing = next((e for e in events
                                 if e["signal_id"] == snap["signal_id"]
                                 and e["from"] is None), None)
                if existing and existing.get("snapshot_hash") != _sha(snap):
                    raise ValueError(
                        f"signal_id {snap['signal_id']} already registered with a "
                        "different immutable snapshot")
        event = {
            "event_id": event_id,
            "seq": len(events) + 1,
            "at": stamp,
            "signal_id": snap["signal_id"],
            "from": None,
            "to": "CANDIDATE",
            "reason": "",
            "snapshot": snap,
            "snapshot_hash": _sha(snap),
        }
        _append_event(event, target)
        return load_records(path=target)[snap["signal_id"]]


def transition(signal_id: str, to: str, *, reason: str = "",
               risk_decision: dict | None = None,
               paper_execution_ref: dict | None = None,
               rejection_reason: str | None = None,
               invalidation_reason: str | None = None,
               path: Path | str | None = None,
               at: str | None = None) -> dict:
    """Append one validated status transition; never rewrite prior events."""
    if to not in STATES:
        raise ValueError(f"unknown state: {to!r}")
    sid = str(signal_id).strip()
    target = _path(path)
    stamp = at or _now()
    with _LOCK:
        events = load_events(path=target)
        records = load_records(path=target)
        record = records.get(sid)
        if record is None:
            raise ValueError(f"unknown signal_id: {sid}")
        current = record["status"]
        if to not in TRANSITIONS[current]:
            raise ValueError(f"illegal transition {current} -> {to} for {sid}")
        extra = {}
        if risk_decision is not None:
            extra["risk_decision"] = risk_decision
        if paper_execution_ref is not None:
            extra["paper_execution_ref"] = paper_execution_ref
        if rejection_reason is not None:
            extra["rejection_reason"] = rejection_reason
        if invalidation_reason is not None:
            extra["invalidation_reason"] = invalidation_reason
        event = {
            "event_id": "tr:" + _sha({
                "signal_id": sid, "seq": len(events) + 1, "from": current,
                "to": to, "reason": reason, "extra": extra, "at": stamp,
            }),
            "seq": len(events) + 1,
            "at": stamp,
            "signal_id": sid,
            "from": current,
            "to": to,
            "reason": str(reason),
            **extra,
        }
        _append_event(event, target)
        return load_records(path=target)[sid]


def load_records(*, path: Path | str | None = None) -> dict[str, dict]:
    """Replay append-only events into current immutable-base records."""
    records: dict[str, dict] = {}
    for event in load_events(path=path):
        sid = event["signal_id"]
        if event["to"] == "CANDIDATE" and event["from"] is None:
            if sid in records:
                continue
            snap = event.get("snapshot")
            if not isinstance(snap, dict):
                raise ValueError(f"{sid}: CANDIDATE event missing snapshot")
            records[sid] = {
                **snap,
                "snapshot_hash": event.get("snapshot_hash"),
                "created_at": event["at"],
                "status": "CANDIDATE",
                "status_transitions": [{"from": None, "to": "CANDIDATE",
                                        "at": event["at"], "reason": ""}],
                "risk_decision": snap.get("risk_decision"),
                "paper_execution_ref": snap.get("paper_execution_ref"),
                "rejection_reason": snap.get("rejection_reason"),
                "invalidation_reason": snap.get("invalidation_reason"),
            }
            continue
        rec = records.get(sid)
        if rec is None:
            raise ValueError(f"{sid}: transition before CANDIDATE")
        rec["status"] = event["to"]
        rec["status_transitions"].append({
            "from": event["from"], "to": event["to"],
            "at": event["at"], "reason": event.get("reason", ""),
        })
        for key in ("risk_decision", "paper_execution_ref",
                    "rejection_reason", "invalidation_reason"):
            if key in event:
                rec[key] = event[key]
    return records


def get_record(signal_id: str, *, path: Path | str | None = None) -> dict | None:
    return load_records(path=path).get(str(signal_id).strip())


def summary(*, path: Path | str | None = None) -> dict:
    events = load_events(path=path)
    records = load_records(path=path)
    seqs = [e["seq"] for e in events]
    return {
        "events": len(events),
        "signals": len(records),
        "seq_ok": seqs == list(range(1, len(seqs) + 1)),
        "by_status": dict(sorted(Counter(r["status"] for r in records.values()).items())),
        "by_strategy": dict(sorted(Counter(r["strategy"] for r in records.values()).items())),
        "terminal": sum(1 for r in records.values() if r["status"] in TERMINAL),
        "append_only": True,
        "auto_order_execution": False,
        "path": str(_path(path)),
    }


def enabled() -> bool:
    """Opt-in adapter gate; registry core APIs remain callable explicitly."""
    return os.environ.get(ENABLE_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def record_paper_signal(signal: dict, result: dict, *,
                        data_quality: dict | None = None,
                        market_context: dict | None = None,
                        scenario: dict | None = None,
                        path: Path | str | None = None,
                        at: str | None = None) -> dict | None:
    """Optional adapter: mirror a paper_engine.process_signal result into the registry.

    Never creates an order or mutates paper state. Returns the registry record,
    or ``None`` when no valid candidate can be built.
    """
    if not isinstance(signal, dict) or not isinstance(result, dict):
        return None
    sid = str(signal.get("signal_id") or result.get("signal_id") or "").strip()
    if not sid:
        return None
    candidate = dict(signal)
    candidate["signal_id"] = sid
    candidate.setdefault("symbol", "")
    candidate.setdefault("strategy", "single_entry")
    candidate.setdefault("strategy_version", "")
    candidate.setdefault("params_fingerprint", "")
    candidate.setdefault("source_timestamp", signal.get("bar_time") or at or _now())
    if data_quality is not None:
        candidate["data_quality"] = data_quality
    if market_context is not None:
        candidate["market_context"] = market_context
    if scenario is not None:
        candidate["scenario"] = scenario
    try:
        record = register_candidate(candidate, path=path, at=at)
    except ValueError:
        return None
    status = str(result.get("status") or "").lower()
    reason = str(result.get("reason") or "")
    risk_decision = result.get("guard") if isinstance(result.get("guard"), dict) else None
    order = result.get("order") if isinstance(result.get("order"), dict) else None
    ref = ({"order_id": order.get("id"), "account": result.get("account"),
            "status": status}
           if order is not None else None)
    if status == "opened":
        if record["status"] == "CANDIDATE":
            record = transition(sid, "ANALYZING", reason="paper risk pass", path=path, at=at)
        if record["status"] == "ANALYZING":
            record = transition(sid, "APPROVED", reason="paper risk pass",
                                risk_decision=risk_decision, path=path, at=at)
        if record["status"] == "APPROVED":
            record = transition(sid, "ACTIVE", reason="paper order opened",
                                paper_execution_ref=ref, path=path, at=at)
    elif status in ("rejected", "expired", "missed") and record["status"] not in TERMINAL:
        target = "EXPIRED" if status == "expired" else "REJECTED"
        transition(sid, target, reason=reason or status,
                   risk_decision=risk_decision,
                   rejection_reason=reason or status, path=path, at=at)
    return get_record(sid, path=path)
