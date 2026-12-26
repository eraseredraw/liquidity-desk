"""shadow_mode.py — observation-only signal outcomes (no orders, no capital).

Shadow Mode records eligible canonical signals as immutable observations and
later evaluates their MFE/MAE/barrier/horizon outcomes from *subsequent closed
bars*. It is built on the same immutable snapshot contract as
``core/signal_registry.py`` so observation records are directly joinable by
``signal_id`` + ``snapshot_hash``.

Hard invariants:
  * no orders, no virtual fills, no equity/margin/capital reservation;
  * never reads or writes ``var/paper_state.json`` or any risk state;
  * never relaxes data-quality or signal gates; never fabricates bars;
  * costs/slippage are NOT modeled (``measured=False``) — outcomes are
    gross price-path diagnostics, not trading performance;
  * append-only JSONL (``var/shadow_mode.jsonl``, override ``LD_SHADOW_MODE``),
    survives restarts; corrupt lines fail loudly; duplicate events idempotent.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import statistics
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from liquidity_desk.core.signal_registry import (
    normalize_candidate, strategy_version_fallback,
)

HERE = Path(__file__).resolve().parents[2]
SHADOW_ENV = "LD_SHADOW_MODE"
ENABLE_ENV = "LD_SHADOW_MODE_ENABLE"
DEFAULT_PATH = Path(os.environ.get(
    SHADOW_ENV, str(HERE / "var" / "shadow_mode.jsonl")))
MIN_SAMPLE = 30
_LOCK = threading.RLock()
CAVEATS = (
    "observation_only_no_orders",
    "no_capital_reservation",
    "no_fill_no_slippage_no_costs",
    "costs_measured_false",
    "gross_price_path_advisory_only",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _path(path: Path | str | None) -> Path:
    return Path(path) if path is not None else DEFAULT_PATH


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def _sha(value) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()[:24]


def _finite(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def session_of(timestamp) -> str | None:
    """UTC session bucket of an integer epoch or ISO-8601 timestamp."""
    if timestamp is None:
        return None
    hour = None
    if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool):
        if math.isfinite(float(timestamp)):
            hour = datetime.fromtimestamp(float(timestamp), timezone.utc).hour
    elif isinstance(timestamp, str):
        try:
            hour = datetime.fromisoformat(timestamp.replace("Z", "+00:00")).hour
        except ValueError:
            return None
    if hour is None:
        return None
    if 0 <= hour < 6:
        return "asia"
    if 6 <= hour < 12:
        return "europe"
    if 12 <= hour < 16:
        return "europe_us_overlap"
    if 16 <= hour < 21:
        return "us"
    return "rolling"


def normalize_observation(signal: dict) -> dict:
    """Adapt canonical/built signals to the immutable registry snapshot."""
    if not isinstance(signal, dict):
        raise ValueError("shadow observation must be a dict")
    payload = dict(signal)
    if not payload.get("source_timestamp") and payload.get("bar_time") is not None:
        payload["source_timestamp"] = payload["bar_time"]
    if not payload.get("strategy_version"):
        payload["strategy_version"] = strategy_version_fallback(
            payload.get("strategy"))
    if not payload.get("params_fingerprint") and isinstance(payload.get("params"), dict):
        from liquidity_desk.core.signal_registry import _sha as reg_sha
        payload["params_fingerprint"] = reg_sha(payload["params"])
    snap = normalize_candidate(payload)
    if session_of(snap.get("source_timestamp")) and "session" not in snap:
        snap["session"] = session_of(snap["source_timestamp"])
    return snap


def _append_event(event: dict, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(_canonical(event) + "\n")


def load_events(*, path: Path | str | None = None) -> list[dict]:
    """Read append-only shadow events; corrupt lines or bad schema raise."""
    target = _path(path)
    events: list[dict] = []
    seen: set[str] = set()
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
                for key in ("event_id", "seq", "at", "type", "signal_id"):
                    if key not in event:
                        raise ValueError(f"{target}:{lineno}: missing {key}")
                if event["type"] not in ("OBSERVE", "OUTCOME"):
                    raise ValueError(f"{target}:{lineno}: unknown type {event['type']!r}")
                eid = str(event["event_id"])
                if eid in seen:
                    continue
                seen.add(eid)
                events.append(event)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise ValueError(f"{target}: cannot read shadow journal: {exc}") from exc
    return events


def record_observation(signal: dict, *, path: Path | str | None = None,
                       at: str | None = None,
                       note: str = "") -> dict:
    """Append one immutable OBSERVE event; idempotent on identical snapshot."""
    snap = normalize_observation(signal)
    snap_hash = _sha(snap)
    sid = snap["signal_id"]
    target = _path(path)
    stamp = at or _now()
    event_id = "obs:" + _sha({"signal_id": sid, "snapshot_hash": snap_hash})
    with _LOCK:
        events = load_events(path=target)
        for event in events:
            if event["event_id"] == event_id:
                return load_observations(path=target)[sid]
            if event["type"] == "OBSERVE" and event["signal_id"] == sid \
                    and event.get("snapshot_hash") != snap_hash:
                raise ValueError(
                    f"signal_id {sid} already observed with a different immutable snapshot")
        event = {
            "event_id": event_id,
            "seq": len(events) + 1,
            "at": stamp,
            "type": "OBSERVE",
            "signal_id": sid,
            "snapshot_hash": snap_hash,
            "snapshot": snap,
            "note": str(note),
            "measured": False,
            "orders_created": 0,
        }
        _append_event(event, target)
        return load_observations(path=target)[sid]


def evaluate_bars(signal: dict, subsequent_bars: list[dict], *,
                  horizon_bars: int | None = None) -> dict:
    """Pure gross-price-path MFE/MAE/barrier evaluation; no state mutation."""
    snap = normalize_observation(signal)
    entry, stop, tp = (float(snap[k]) for k in ("entry", "stop", "tp"))
    side = snap["side"]
    risk = abs(entry - stop)
    if not (risk > 0 and _finite(risk)):
        raise ValueError("entry/stop distance must be positive finite")
    target_r = abs(tp - entry) / risk
    if not (horizon_bars is None or (isinstance(horizon_bars, int) and horizon_bars > 0)):
        raise ValueError("horizon_bars must be a positive integer or None")
    if not isinstance(subsequent_bars, list):
        raise ValueError("subsequent_bars must be a list")
    cleaned = []
    prev_time = None
    for bar in subsequent_bars:
        if not isinstance(bar, dict):
            raise ValueError("each bar must be a dict")
        try:
            ts = float(bar["time"])
            high, low, close = (float(bar[k]) for k in ("high", "low", "close"))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"invalid bar: {exc}") from exc
        if not all(_finite(v) for v in (ts, high, low, close)):
            raise ValueError("bar values must be finite")
        if low > high or close <= 0 or low <= 0:
            raise ValueError("invalid OHLC geometry")
        if prev_time is not None and ts <= prev_time:
            raise ValueError("subsequent_bars must be strictly chronological")
        prev_time = ts
        cleaned.append({"time": bar["time"], "high": high, "low": low, "close": close})
    planned = len(cleaned) if horizon_bars is None else min(horizon_bars, len(cleaned))
    mfe_r = mae_r = 0.0
    first_barrier = None
    bars_to_barrier = None
    same_bar_ambiguous = False
    final_close_r = 0.0
    evaluated = 0
    for idx, bar in enumerate(cleaned[:planned], 1):
        evaluated = idx
        if side == "buy":
            fav = (bar["high"] - entry) / risk
            adv = (entry - bar["low"]) / risk
            close_r = (bar["close"] - entry) / risk
        else:
            fav = (entry - bar["low"]) / risk
            adv = (bar["high"] - entry) / risk
            close_r = (entry - bar["close"]) / risk
        mfe_r = max(mfe_r, fav)
        mae_r = max(mae_r, adv)
        final_close_r = close_r
        hit_sl = adv >= 1.0
        hit_tp = fav >= target_r
        if hit_sl and hit_tp:
            # Conservative tie-break: adverse barrier wins inside one bar.
            first_barrier = "sl"
            same_bar_ambiguous = True
            bars_to_barrier = idx
            break
        if hit_sl:
            first_barrier = "sl"
            bars_to_barrier = idx
            break
        if hit_tp:
            first_barrier = "tp"
            bars_to_barrier = idx
            break
    if first_barrier is not None:
        outcome = "tp_hit" if first_barrier == "tp" else "sl_hit"
    elif horizon_bars is not None and len(cleaned) < horizon_bars:
        outcome = "insufficient_bars"
    else:
        outcome = "horizon_expired"
    return {
        "outcome": outcome,
        "first_barrier": first_barrier,
        "bars_to_barrier": bars_to_barrier,
        "same_bar_ambiguous": same_bar_ambiguous,
        "bars_evaluated": evaluated,
        "horizon_bars": horizon_bars,
        "bars_available": len(cleaned),
        "target_r": round(target_r, 6),
        "mfe_r": round(mfe_r, 6),
        "mae_r": round(mae_r, 6),
        "mfe_pct": round(mfe_r * risk / entry * 100.0, 6),
        "mae_pct": round(mae_r * risk / entry * 100.0, 6),
        "final_close_r": round(final_close_r, 6),
        "measured": False,
        "costs_included": False,
        "advisory_only": True,
    }


def evaluate_outcome(signal_id: str, subsequent_bars: list[dict], *,
                     horizon_bars: int | None = None,
                     path: Path | str | None = None,
                     at: str | None = None,
                     note: str = "") -> dict:
    """Evaluate and append one immutable OUTCOME event for an observed signal."""
    sid = str(signal_id).strip()
    target = _path(path)
    with _LOCK:
        observations = load_observations(path=target)
        if sid not in observations:
            raise ValueError(f"unknown shadow signal_id: {sid}")
        if observations[sid].get("outcome") is not None:
            raise ValueError(f"outcome already recorded for {sid}; append-only ledger")
        outcome = evaluate_bars(observations[sid]["snapshot"], subsequent_bars,
                                horizon_bars=horizon_bars)
        events = load_events(path=target)
        outcome_hash = _sha({"snapshot_hash": observations[sid]["snapshot_hash"],
                             "outcome": outcome})
        event = {
            "event_id": "out:" + _sha({"signal_id": sid,
                                       "outcome_hash": outcome_hash}),
            "seq": len(events) + 1,
            "at": at or _now(),
            "type": "OUTCOME",
            "signal_id": sid,
            "snapshot_hash": observations[sid]["snapshot_hash"],
            "outcome_hash": outcome_hash,
            "outcome": outcome,
            "note": str(note),
        }
        _append_event(event, target)
        return load_observations(path=target)[sid]


def load_observations(*, path: Path | str | None = None) -> dict[str, dict]:
    """Replay events into joined immutable observations + optional outcomes."""
    observations: dict[str, dict] = {}
    for event in load_events(path=path):
        sid = event["signal_id"]
        if event["type"] == "OBSERVE":
            if sid in observations:
                continue
            snap = event.get("snapshot")
            if not isinstance(snap, dict):
                raise ValueError(f"{sid}: OBSERVE event missing snapshot")
            observations[sid] = {
                "signal_id": sid,
                "snapshot": snap,
                "snapshot_hash": event.get("snapshot_hash"),
                "observed_at": event["at"],
                "note": event.get("note", ""),
                "status": "OBSERVED",
                "outcome": None,
            }
            continue
        rec = observations.get(sid)
        if rec is None:
            raise ValueError(f"{sid}: OUTCOME before OBSERVE")
        if rec.get("outcome") is not None:
            continue
        outcome = event.get("outcome")
        if not isinstance(outcome, dict):
            raise ValueError(f"{sid}: OUTCOME event missing outcome payload")
        rec["outcome"] = outcome
        rec["status"] = "EVALUATED"
    return observations


def summary(*, path: Path | str | None = None) -> dict:
    """Aggregate observation diagnostics with honest sample-size caveats."""
    observations = load_observations(path=path)
    outcomes = [r["outcome"] for r in observations.values() if r["outcome"]]
    by_outcome = dict(sorted(Counter(o["outcome"] for o in outcomes).items()))
    by_strategy = dict(sorted(Counter(
        r["snapshot"]["strategy"] for r in observations.values()).items()))
    by_session = dict(sorted(Counter(
        r["snapshot"].get("session") or "unknown"
        for r in observations.values()).items()))
    mfe = [o["mfe_r"] for o in outcomes]
    mae = [o["mae_r"] for o in outcomes]
    closes = [o["final_close_r"] for o in outcomes]
    return {
        "events": len(load_events(path=path)),
        "observations": len(observations),
        "evaluated": len(outcomes),
        "by_outcome": by_outcome,
        "by_strategy": by_strategy,
        "by_session": by_session,
        "median_mfe_r": round(statistics.median(mfe), 4) if mfe else None,
        "median_mae_r": round(statistics.median(mae), 4) if mae else None,
        "mean_close_r": round(statistics.fmean(closes), 4) if closes else None,
        "min_sample": MIN_SAMPLE,
        "sufficient_sample": len(outcomes) >= MIN_SAMPLE,
        "caveats": list(CAVEATS),
        "path": str(_path(path)),
    }


def enabled() -> bool:
    """Opt-in adapter gate; core APIs remain usable explicitly in tests."""
    return os.environ.get(ENABLE_ENV, "").strip().lower() in ("1", "true", "yes", "on")
