"""chain.py — E5b/E5c chain zero-risk hedging (positive lock).

E5c is a CANDIDATE GENERATOR, not an auto-executor (D2):
  - the engine never opens legs, never writes to journal.json;
  - it only emits ``chain_candidate`` events to ``var/agent_events.jsonl``;
  - journal.json is updated manually by the user via
    ``liquidity_desk.core.journal.record_chain_leg`` (planned-vs-actual).

D1 — scope of E5b p.7 inside a chain:
  E5b p.7 ("one active hedge per position, cycle ends after leg A closes")
  applies to a SINGLE hedge outside a chain. Inside E5c there is still at
  most one active hedge per leg, but a BE exit of leg k does NOT end the
  chain: leg k+1 becomes the new leg A and the chain continues. A stop-out
  of leg k+1 (SL) ends the chain; a manual close of leg k also ends it.

D3 — Brier gate is optional and OFF by default:
  ``risk_guard.json`` -> ``chain_brier_gate: false``. When enabled, the
  latest Brier score from verdict_journal must be <= 0.5, otherwise the
  candidate is emitted as ``chain_candidate_blocked`` with reason
  ``"brier>0.5"``.

SL formula:
  The exact zero-P&L solution from contract note 10a is used for the
  emitted candidate:
      d_A*(SL-E_A)*L_A + d_B*(SL-E_B)*L_B = costs_A + costs_B
  where d=+1 for buy, -1 for sell. This gives P&L(chain) ~= 0 at SL,
  including assumption costs from costs.py. The approximate E5b p.2
  formula is kept in ``e5b_approx_sl`` for comparison/tests.
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from liquidity_desk.core import costs as cost_model
from liquidity_desk.core import sizing

HERE = Path(__file__).resolve().parents[2]
RISK_FILE = HERE / "config" / "risk_guard.json"
JOURNAL_FILE = HERE / "var" / "journal.json"
AGENT_EVENTS = HERE / "var" / "agent_events.jsonl"
CHAIN_TAG = "hedge_risk_zero"

CHAIN_DEFAULTS = {
    "chain_max_depth": 10,
    "growth_cap": 1.25,
    "chain_margin_reserve": 0.25,
    "chain_brier_gate": False,
}

EXPIRY_REASONS = (
    "expires_ts passed",
    "leg_k closed",
    "M5-BOS cancelled",
    "user rejected",
)


def _val(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _set(obj: Any, key: str, value: Any) -> None:
    if isinstance(obj, dict):
        obj[key] = value
    else:
        setattr(obj, key, value)


def _normalize_side(side: Any) -> str:
    s = str(side or "").strip().lower()
    if s in ("long", "buy"):
        return "buy"
    if s in ("short", "sell"):
        return "sell"
    return s


def load_chain_config(force: bool = False) -> dict:
    """Read chain keys from risk_guard.json, additive defaults preserved."""
    cfg = dict(CHAIN_DEFAULTS)
    if RISK_FILE.is_file():
        try:
            raw = json.loads(RISK_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key in CHAIN_DEFAULTS:
                    if key in raw:
                        cfg[key] = raw[key]
        except (OSError, ValueError, TypeError):
            pass
    return {
        "chain_max_depth": int(cfg["chain_max_depth"]),
        "growth_cap": float(cfg["growth_cap"]),
        "chain_margin_reserve": float(cfg["chain_margin_reserve"]),
        "chain_brier_gate": bool(cfg["chain_brier_gate"]),
    }


def _merge_config(config: dict | None) -> dict:
    cfg = load_chain_config()
    if isinstance(config, dict):
        for key in CHAIN_DEFAULTS:
            if key in config:
                cfg[key] = config[key]
    return {
        "chain_max_depth": int(cfg["chain_max_depth"]),
        "growth_cap": float(cfg["growth_cap"]),
        "chain_margin_reserve": float(cfg["chain_margin_reserve"]),
        "chain_brier_gate": bool(cfg["chain_brier_gate"]),
    }


@dataclass
class ChainLeg:
    leg: int = 1
    side: str = "buy"
    entry: float = 0.0
    lot: float = 0.0
    sl: float | None = None
    tp: float | None = None
    pnl: float = 0.0
    status: str = "open"
    exit: float | None = None
    closed_reason: str = ""
    be_stop: float | None = None


@dataclass
class ChainState:
    chain_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    symbol: str = "EURUSD"
    legs: list[ChainLeg] = field(default_factory=list)
    realized_pnl: float = 0.0
    ended: bool = False
    ended_reason: str = ""

    def open_leg(self) -> ChainLeg | None:
        for leg in reversed(self.legs):
            if (getattr(leg, "status", "open") or "open") == "open":
                return leg
        return None

    def accumulated_plus(self) -> float:
        open_plus = sum(float(getattr(leg, "pnl", 0.0) or 0.0)
                        for leg in self.legs
                        if (getattr(leg, "status", "open") or "open") == "open")
        return float(self.realized_pnl or 0.0) + open_plus


@dataclass
class MarketState:
    next_lot: float | None = None
    side: str | None = None
    m5_bos: bool = False
    reversal_setup: dict | None = None
    available_margin: float | None = None
    next_leg_margin: float | None = None
    brier: float | None = None
    leg_k_closed: bool = False
    bos_cancelled: bool = False
    veto: bool = False
    veto_reason: str = ""
    price: float | None = None


@dataclass
class ChainLegCandidate:
    chain_id: str
    leg: int
    side: str
    entry_ref: float
    lot: float
    sl: float
    be_stop_on_leg_k: float
    p_a: float
    expires_ts: str
    costs_source: str = "assumption"
    costs_measured: bool = False
    brier_at_emit: float | None = None
    reason_if_no_candidate: str | None = None


def _legs(chain_state: Any) -> list:
    legs = _val(chain_state, "legs", [])
    return list(legs or [])


def _open_leg(chain_state: Any) -> Any | None:
    legs = _legs(chain_state)
    for leg in reversed(legs):
        if (str(_val(leg, "status", "open") or "open").lower() == "open"):
            return leg
    return None


def _accumulated_plus(chain_state: Any) -> float:
    realized = float(_val(chain_state, "realized_pnl", 0.0) or 0.0)
    plus = realized
    for leg in _legs(chain_state):
        status = str(_val(leg, "status", "open") or "open").lower()
        if status == "open":
            plus += float(_val(leg, "pnl", 0.0) or 0.0)
    return plus


# ── cost helpers ────────────────────────────────────────────────────────────

def _leg_cost(entry: float, lot: float, symbol: str, days: float = 0.0) -> float:
    c = cost_model.symbol_costs(symbol or "EURUSD")
    total_pct = (float(c.get("spread_pct", 0.0))
                 + float(c.get("commission_pct", 0.0))
                 + float(c.get("swap_pct_per_day", 0.0)) * max(0.0, float(days or 0.0)))
    return abs(float(entry)) * abs(float(lot)) * total_pct


def exact_zero_lock_sl(leg_a: Any, entry_b: float, lot_b: float,
                       side_b: str, symbol: str = "EURUSD",
                       days: float = 0.0, include_costs: bool = True) -> float | None:
    """Solve total chain P&L = 0 for price P (= SL_B), including costs.

    dA*(P-EA)*LA + dB*(P-EB)*LB = costA + costB
    where dB = -dA. Returns None when lots are equal (no finite solution).
    """
    entry_a = float(_val(leg_a, "entry", 0.0) or 0.0)
    lot_a = float(_val(leg_a, "lot", 0.0) or 0.0)
    side_a = _normalize_side(_val(leg_a, "side", "buy"))
    side_b = _normalize_side(side_b)
    entry_b = float(entry_b)
    lot_b = float(lot_b)
    if entry_a <= 0 or entry_b <= 0 or lot_a <= 0 or lot_b <= 0:
        raise ValueError("entry and lot must be positive")
    if side_a not in ("buy", "sell") or side_b not in ("buy", "sell"):
        raise ValueError("side must be buy/sell")
    if side_a == side_b:
        raise ValueError("hedge side must be opposite to leg A")
    d_a = 1.0 if side_a == "buy" else -1.0
    d_b = -d_a
    denom = d_a * lot_a + d_b * lot_b
    if abs(denom) < 1e-12:
        return None
    cost = 0.0
    if include_costs:
        cost = (_leg_cost(entry_a, lot_a, symbol, days)
                + _leg_cost(entry_b, lot_b, symbol, days))
    numer = cost + d_a * entry_a * lot_a + d_b * entry_b * lot_b
    return numer / denom


def e5b_approx_sl(leg_a: Any, entry_b: float, lot_b: float,
                  side_b: str, p_a: float, symbol: str = "EURUSD",
                  days: float = 0.0, include_costs: bool = True) -> float:
    """Approximate E5b p.2 formula: |EB-SL|*LB == +P_A (+ costs)."""
    entry_b = float(entry_b)
    lot_b = float(lot_b)
    p_a = float(p_a)
    side_b = _normalize_side(side_b)
    cost = 0.0
    if include_costs:
        cost = (_leg_cost(float(_val(leg_a, "entry", entry_b) or entry_b),
                          float(_val(leg_a, "lot", lot_b) or lot_b), symbol, days)
                + _leg_cost(entry_b, lot_b, symbol, days))
    distance = max(0.0, (p_a + cost) / max(lot_b, 1e-12))
    return entry_b + distance if side_b == "sell" else entry_b - distance


def chain_pnl_at_price(chain_state: Any, candidate: Any, price: float,
                       symbol: str | None = None, days: float = 0.0,
                       include_costs: bool = True) -> float:
    """Total P&L of the active leg A plus candidate B at a given price."""
    leg_a = _open_leg(chain_state)
    if leg_a is None:
        raise ValueError("chain_state has no open leg")
    sym = symbol or _val(chain_state, "symbol", None) or "EURUSD"
    realized = float(_val(chain_state, "realized_pnl", 0.0) or 0.0)
    entry_a = float(_val(leg_a, "entry", 0.0) or 0.0)
    lot_a = float(_val(leg_a, "lot", 0.0) or 0.0)
    side_a = _normalize_side(_val(leg_a, "side", "buy"))
    d_a = 1.0 if side_a == "buy" else -1.0
    side_b = _normalize_side(_val(candidate, "side", "sell"))
    d_b = 1.0 if side_b == "buy" else -1.0
    entry_b = float(_val(candidate, "entry_ref", 0.0) or 0.0)
    lot_b = float(_val(candidate, "lot", 0.0) or 0.0)
    price = float(price)
    pnl = (realized
           + d_a * (price - entry_a) * lot_a
           + d_b * (price - entry_b) * lot_b)
    if include_costs:
        pnl -= (_leg_cost(entry_a, lot_a, sym, days)
                + _leg_cost(entry_b, lot_b, sym, days))
    return pnl


def sl_formula_check(chain_state: Any, candidate: Any,
                     days: float = 0.0) -> dict:
    """Journal-ready zero-P&L check at candidate SL."""
    symbol = _val(chain_state, "symbol", None) or "EURUSD"
    sl = float(_val(candidate, "sl", 0.0) or 0.0)
    actual = chain_pnl_at_price(chain_state, candidate, sl, symbol, days=days)
    expected_zero = 0.0
    return {
        "expected_zero": expected_zero,
        "actual": round(actual, 10),
        "delta": round(actual - expected_zero, 10),
    }


# ── Brier gate ──────────────────────────────────────────────────────────────

def latest_brier() -> float | None:
    """Latest graded scenario Brier score from verdict_journal, if any."""
    try:
        import liquidity_desk.core.verdict_log as verdict_log
        data = verdict_log._load()
    except Exception:
        return None
    records = data.get("records") or []
    records = sorted(records, key=lambda r: str(r.get("created_at") or r.get("ts") or ""),
                     reverse=True)
    for rec in records:
        b = rec.get("brier_score")
        if isinstance(b, (int, float)):
            return float(b)
        for item in (rec.get("symbols") or {}).values():
            scenario = (item or {}).get("scenario_outcome") or {}
            b = scenario.get("brier_score")
            if isinstance(b, (int, float)):
                return float(b)
    return None


# ── E5c gate ────────────────────────────────────────────────────────────────

def can_extend_chain(chain_state: Any, market_state: Any,
                     config: dict | None = None) -> tuple[bool, str]:
    """Check all E5c conditions; return (True, "ok") or (False, reason)."""
    cfg = _merge_config(config)
    legs = _legs(chain_state)
    if bool(_val(chain_state, "ended", False)):
        return False, "chain ended"
    leg_k = _open_leg(chain_state)
    if leg_k is None:
        return False, "no open leg"
    open_count = sum(1 for leg in legs
                     if str(_val(leg, "status", "open") or "open").lower() == "open")
    if open_count > 1:
        return False, "one active hedge per leg"
    if bool(_val(market_state, "leg_k_closed", False)):
        return False, "leg_k closed"
    if bool(_val(market_state, "bos_cancelled", False)):
        return False, "M5-BOS cancelled"
    if bool(_val(market_state, "veto", False)):
        return False, str(_val(market_state, "veto_reason", "") or "risk veto")

    pnl = float(_val(leg_k, "pnl", 0.0) or 0.0)
    if pnl <= 0.0:
        return False, "leg_k pnl<=0 (martingale check)"

    max_depth = int(cfg["chain_max_depth"])
    if len(legs) >= max_depth:
        return False, "chain_max_depth reached"

    leg_side = _normalize_side(_val(leg_k, "side", "buy"))
    next_side = _val(market_state, "side", None)
    if next_side is not None and _normalize_side(next_side) == leg_side:
        return False, "hedge side must be opposite"

    prev_lot = float(_val(leg_k, "lot", 0.0) or 0.0)
    next_lot = _val(market_state, "next_lot", None)
    if next_lot is not None and prev_lot > 0:
        growth = sizing.can_grow_lot(prev_lot, float(next_lot), cfg["growth_cap"])
        if not growth["allowed"]:
            return False, growth["reason"]

    avail = _val(market_state, "available_margin", None)
    next_margin = _val(market_state, "next_leg_margin", None)
    if avail is not None and next_margin is not None:
        avail_f = float(avail)
        next_f = float(next_margin)
        if avail_f <= 0 or next_f < 0:
            return False, "margin reserve"
        reserve = float(cfg["chain_margin_reserve"])
        if next_f > avail_f * (1.0 - reserve) + 1e-9:
            return False, "margin reserve"

    reversal = _val(market_state, "reversal_setup", None)
    m5_bos = bool(_val(market_state, "m5_bos", False))
    if not reversal and not m5_bos:
        return False, "no M5-BOS reversal"
    if isinstance(reversal, dict) and next_side is not None:
        rev_side = reversal.get("side")
        if rev_side is not None and _normalize_side(rev_side) != _normalize_side(next_side):
            return False, "M5-BOS side mismatch"

    if cfg["chain_brier_gate"]:
        brier = _val(market_state, "brier", None)
        if brier is not None and float(brier) > 0.5:
            return False, "brier>0.5"
    return True, "ok"


def _parse_now(value: Any) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(float(value), tz=timezone.utc)
    elif isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            dt = datetime.now(timezone.utc)
    else:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_chain_leg(chain_state: Any, signal: dict,
                      config: dict | None = None) -> ChainLegCandidate:
    """Build a candidate for leg k+1 from chain state and signal snapshot."""
    cfg = _merge_config(config)
    legs = _legs(chain_state)
    leg_k = _open_leg(chain_state)
    if leg_k is None:
        raise ValueError("chain_state has no open leg")
    signal = signal or {}
    symbol = str(_val(chain_state, "symbol", None) or signal.get("symbol") or "EURUSD")
    chain_id = str(_val(chain_state, "chain_id", None) or uuid.uuid4())

    leg_k_side = _normalize_side(_val(leg_k, "side", "buy"))
    default_side = "sell" if leg_k_side == "buy" else "buy"
    side_b = _normalize_side(signal.get("side") or default_side)
    entry_ref = signal.get("entry_ref", signal.get("price"))
    if entry_ref is None:
        raise ValueError("signal.entry_ref is required")
    entry_ref = float(entry_ref)
    if entry_ref <= 0:
        raise ValueError("signal.entry_ref must be positive")

    prev_lot = float(_val(leg_k, "lot", 0.0) or 0.0)
    lot_b = signal.get("lot", signal.get("next_lot"))
    lot_b = float(lot_b) if lot_b is not None else prev_lot
    if lot_b <= 0:
        raise ValueError("lot must be positive")

    p_a = _accumulated_plus(chain_state)
    brier = signal.get("brier")
    if brier is None and cfg["chain_brier_gate"]:
        brier = latest_brier()
    brier_val = float(brier) if isinstance(brier, (int, float)) else None

    now = _parse_now(signal.get("now"))
    if signal.get("expires_ts"):
        expires_ts = str(signal["expires_ts"])
    else:
        expires_in = float(signal.get("expires_in_sec", 900) or 900)
        expires_ts = (now + timedelta(seconds=expires_in)).isoformat()

    market_state = MarketState(
        next_lot=lot_b,
        side=side_b,
        m5_bos=bool(signal.get("m5_bos", False)),
        reversal_setup=signal.get("reversal_setup"),
        available_margin=signal.get("available_margin"),
        next_leg_margin=signal.get("next_leg_margin", signal.get("next_margin")),
        brier=brier_val,
        leg_k_closed=bool(signal.get("leg_k_closed", False)),
        bos_cancelled=bool(signal.get("bos_cancelled", False)),
        veto=bool(signal.get("veto", False)),
        veto_reason=str(signal.get("veto_reason", "")),
        price=entry_ref,
    )
    ok, reason = can_extend_chain(chain_state, market_state, cfg)

    days = float(signal.get("days", 0.0) or 0.0)
    sl = exact_zero_lock_sl(leg_k, entry_ref, lot_b, side_b, symbol, days=days)
    if sl is None:
        sl = e5b_approx_sl(leg_k, entry_ref, lot_b, side_b, p_a, symbol, days=days)

    leg_num = len(legs) + 1
    try:
        leg_num = max(int(_val(l, "leg", i + 1) or (i + 1))
                      for i, l in enumerate(legs)) + 1
    except (TypeError, ValueError):
        pass

    cost_meta = cost_model.symbol_costs(symbol)
    return ChainLegCandidate(
        chain_id=chain_id,
        leg=leg_num,
        side=side_b,
        entry_ref=entry_ref,
        lot=lot_b,
        sl=float(sl),
        be_stop_on_leg_k=float(_val(leg_k, "entry", 0.0) or 0.0),
        p_a=float(p_a),
        expires_ts=expires_ts,
        costs_source=str(cost_meta.get("source", "assumption")),
        costs_measured=bool(cost_meta.get("measured", False)),
        brier_at_emit=brier_val,
        reason_if_no_candidate=None if ok else reason,
    )


# ── events ──────────────────────────────────────────────────────────────────

def _events_path() -> Path:
    env = os.environ.get("LD_AGENT_EVENTS")
    return Path(env) if env else Path(AGENT_EVENTS)


def _candidate_fields(candidate: Any) -> dict:
    return {
        "chain_id": _val(candidate, "chain_id"),
        "leg": _val(candidate, "leg"),
        "side": _val(candidate, "side"),
        "entry_ref": _val(candidate, "entry_ref"),
        "lot": _val(candidate, "lot"),
        "sl": _val(candidate, "sl"),
        "be_stop_on_leg_k": _val(candidate, "be_stop_on_leg_k"),
        "p_a": _val(candidate, "p_a"),
        "expires_ts": _val(candidate, "expires_ts"),
        "costs_source": _val(candidate, "costs_source", "assumption"),
        "costs_measured": bool(_val(candidate, "costs_measured", False)),
        "brier_at_emit": _val(candidate, "brier_at_emit"),
    }


def _append_event(event: dict) -> dict:
    path = _events_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def emit_chain_candidate(candidate: Any) -> dict | None:
    """Write chain_candidate (or chain_candidate_blocked for Brier gate)."""
    reason = _val(candidate, "reason_if_no_candidate")
    base = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "seat": "SNIPER",
        **_candidate_fields(candidate),
    }
    if reason:
        if str(reason) != "brier>0.5":
            return None
        event = {
            **base,
            "kind": "chain_candidate_blocked",
            "reason": "brier>0.5",
            "reason_if_no_candidate": "brier>0.5",
        }
        return _append_event(event)
    event = {
        **base,
        "kind": "chain_candidate",
        "reason_if_no_candidate": None,
    }
    return _append_event(event)


def emit_chain_candidate_expired(candidate: Any, reason: str) -> dict:
    if reason not in EXPIRY_REASONS:
        raise ValueError(f"unknown expiry reason: {reason}")
    event = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "seat": "SNIPER",
        **_candidate_fields(candidate),
        "kind": "chain_candidate_expired",
        "reason": reason,
    }
    return _append_event(event)


def is_expired(candidate: Any, now: Any = None) -> bool:
    expires = _val(candidate, "expires_ts", None)
    if not expires:
        return False
    try:
        exp = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        return _parse_now(now) >= exp
    except (ValueError, TypeError):
        return False


def expire_if_due(candidate: Any, now: Any = None) -> bool:
    if not is_expired(candidate, now):
        return False
    emit_chain_candidate_expired(candidate, "expires_ts passed")
    return True


def load_events(limit: int = 100, kind: str | None = None) -> list[dict]:
    path = _events_path()
    if not path.is_file():
        return []
    events = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if kind and ev.get("kind") != kind:
                continue
            events.append(ev)
    except OSError:
        return []
    return list(reversed(events[-max(0, int(limit)):]))


# ── chain state transition helpers ──────────────────────────────────────────

def apply_be_exit(chain_state: Any) -> dict:
    """E5c p.5: BE stop on leg k closes k at BE; leg k+1 becomes new A."""
    if bool(_val(chain_state, "ended", False)):
        raise ValueError("chain ended")
    legs = _legs(chain_state)
    if len(legs) < 2:
        raise ValueError("BE transition needs leg k and leg k+1")
    prev, current = legs[-2], legs[-1]
    be_price = float(_val(prev, "entry", 0.0) or 0.0)
    _set(prev, "status", "closed")
    _set(prev, "exit", be_price)
    _set(prev, "pnl", 0.0)
    _set(prev, "closed_reason", "be")
    _set(prev, "be_stop", be_price)
    _set(current, "status", "open")
    return {
        "closed_leg": _val(prev, "leg", len(legs) - 1),
        "new_a_leg": _val(current, "leg", len(legs)),
        "be_stop_on_prev": be_price,
        "accumulated_plus": _accumulated_plus(chain_state),
    }


def apply_sl_exit(chain_state: Any, price: Any = None) -> dict:
    """D1: SL(k+1) ends the chain; close all open legs at the stop price."""
    if bool(_val(chain_state, "ended", False)):
        raise ValueError("chain ended")
    legs = _legs(chain_state)
    open_legs = [leg for leg in legs
                 if str(_val(leg, "status", "open") or "open").lower() == "open"]
    if not open_legs:
        raise ValueError("SL exit needs an open leg")
    last = open_legs[-1]
    sl = price if price is not None else _val(last, "sl", None)
    if sl is None:
        raise ValueError("SL exit price unknown")
    sl = float(sl)
    sym = _val(chain_state, "symbol", None) or "EURUSD"
    total = 0.0
    closed_nums = []
    for leg in open_legs:
        side = _normalize_side(_val(leg, "side", "buy"))
        entry = float(_val(leg, "entry", 0.0) or 0.0)
        lot = float(_val(leg, "lot", 0.0) or 0.0)
        pnl = ((sl - entry) if side == "buy" else (entry - sl)) * lot
        pnl -= _leg_cost(entry, lot, str(sym), 0.0)
        total += pnl
        _set(leg, "status", "closed")
        _set(leg, "exit", sl)
        _set(leg, "pnl", pnl)
        _set(leg, "closed_reason", "sl")
        closed_nums.append(_val(leg, "leg", None))
    realized = float(_val(chain_state, "realized_pnl", 0.0) or 0.0) + total
    _set(chain_state, "realized_pnl", realized)
    _set(chain_state, "ended", True)
    _set(chain_state, "ended_reason", "sl")
    return {
        "closed_legs": closed_nums,
        "exit": sl,
        "total_pnl": total,
        "accumulated_plus": _accumulated_plus(chain_state),
        "chain_ended": True,
    }


# ── stats ───────────────────────────────────────────────────────────────────

def chainStats(entries: list | None = None, path: str | Path | None = None) -> dict:
    """Separate stats for chain legs (tag hedge_risk_zero), additive."""
    if entries is None:
        journal_path = Path(path) if path else JOURNAL_FILE
        try:
            data = json.loads(journal_path.read_text(encoding="utf-8"))
            entries = data if isinstance(data, list) else []
        except (OSError, ValueError):
            entries = []
    rows = [e for e in entries or []
            if isinstance(e, dict)
            and (e.get("tag") == CHAIN_TAG or e.get("chain_id"))]
    by_chain: dict[str, dict] = {}
    for e in rows:
        cid = str(e.get("chain_id") or "unknown")
        bucket = by_chain.setdefault(cid, {
            "legs": 0, "open": 0, "closed": 0,
            "wins": 0, "losses": 0, "total_r": 0.0,
        })
        bucket["legs"] += 1
        status = str(e.get("status") or "open").lower()
        r = e.get("r")
        r_val = float(r) if isinstance(r, (int, float)) else 0.0
        if status == "open":
            bucket["open"] += 1
        else:
            bucket["closed"] += 1
            bucket["total_r"] += r_val
            if status == "win" or r_val > 0:
                bucket["wins"] += 1
            elif status == "loss" or r_val < 0:
                bucket["losses"] += 1
    total_closed = sum(b["closed"] for b in by_chain.values())
    total_wins = sum(b["wins"] for b in by_chain.values())
    return {
        "chains": len(by_chain),
        "legs": len(rows),
        "open": sum(b["open"] for b in by_chain.values()),
        "closed": total_closed,
        "wins": total_wins,
        "losses": sum(b["losses"] for b in by_chain.values()),
        "winrate": round(total_wins / total_closed * 100, 1) if total_closed else None,
        "total_r": round(sum(b["total_r"] for b in by_chain.values()), 3),
        "by_chain": by_chain,
    }


chain_stats = chainStats
