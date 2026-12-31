# -*- coding: utf-8 -*-
"""Forward paper scoreboard: closed virtual trades decide model continuation.

The virtual paper ledger is the forward test of every entry model. This module
turns closed paper orders into a deterministic per-account scorecard:

  * ``closed < MIN_CLOSED`` -> ``collecting`` (allowed, not enough evidence);
  * ``closed >= MIN_CLOSED`` and ``avg_closed_r > 0`` -> ``active`` (allowed);
  * ``closed >= MIN_CLOSED`` and ``avg_closed_r <= 0`` -> ``demoted`` (blocked).

It never touches the Risk Engine or the ledger: it only reads closed orders
(``closed_r`` is already net of costs; ``costs_measured`` stays explicit) and
answers whether the model may keep emitting new entry points. Results are
descriptive, not a profitability claim.
"""

from __future__ import annotations

import datetime as dt
import math

MIN_CLOSED = 20
MIN_AVG_R = 0.0

MODEL_LABELS = {
    "single_entry": "single_entry (manual/opt-in auto)",
    "lot_acceleration": "lot_acceleration (manual/opt-in auto)",
    "d1_breakout": "D1 Donchian-20 breakout",
    "intraday": "M15 Opening Range Breakout",
}

RULE = ("collecting until 20 closed virtual trades; then active while avg "
        "closed_r > 0, demoted (no new entry points) when avg closed_r <= 0")


def _num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _max_drawdown_r(values: list[float]) -> float:
    peak = cumulative = dd = 0.0
    for value in values:
        cumulative += value
        peak = max(peak, cumulative)
        dd = max(dd, peak - cumulative)
    return round(dd, 4)


def _scorecard(name: str, acct: dict, *, min_closed: int = MIN_CLOSED) -> dict:
    orders = acct.get("orders") if isinstance(acct.get("orders"), list) else []
    closed = [o for o in orders
              if isinstance(o, dict) and o.get("status") == "closed"]
    closed_r = [float(o["closed_r"]) for o in closed if _num(o.get("closed_r"))]
    open_count = sum(1 for o in orders
                     if isinstance(o, dict) and o.get("status") == "open")
    pending_count = sum(1 for o in orders
                        if isinstance(o, dict) and o.get("status") == "pending")
    n = len(closed_r)
    avg = round(sum(closed_r) / n, 4) if n else None
    wins = [x for x in closed_r if x > 0]
    losses = [-x for x in closed_r if x < 0]
    pf = round(sum(wins) / sum(losses), 3) if losses else (99.0 if wins else None)
    if n < int(min_closed):
        status, allowed = "collecting", True
    elif avg is not None and avg > MIN_AVG_R:
        status, allowed = "active", True
    else:
        status, allowed = "demoted", False
    return {
        "account": name,
        "model": MODEL_LABELS.get(name, name),
        "status": status,
        "allowed": allowed,
        "closed": n,
        "open": open_count,
        "pending": pending_count,
        "avg_closed_r": avg,
        "winrate": round(100.0 * len(wins) / n, 1) if n else None,
        "profit_factor": pf,
        "max_drawdown_r": _max_drawdown_r(closed_r) if closed_r else 0.0,
        "total_closed_r": round(sum(closed_r), 4) if closed_r else 0.0,
        "costs_measured": any(o.get("costs_measured") for o in closed) if closed else False,
        "min_closed": int(min_closed),
        "remaining_to_verdict": max(0, int(min_closed) - n),
    }


def scoreboard(*, state: dict | None = None, min_closed: int = MIN_CLOSED) -> dict:
    """Read-only scorecard for every paper account (never mutates state)."""
    from liquidity_desk.trading import paper_engine as pe

    if state is None:
        state = pe.load_state()
    accounts = {}
    for name in pe.ACCOUNTS:
        try:
            acct = pe._account(state, name)
            accounts[name] = _scorecard(name, acct, min_closed=min_closed)
        except Exception as exc:  # noqa: BLE001 — scoreboard must not break the UI
            accounts[name] = {
                "account": name, "model": MODEL_LABELS.get(name, name),
                "status": "error", "allowed": True, "error": f"{type(exc).__name__}: {exc}",
                "closed": 0, "open": 0, "pending": 0, "avg_closed_r": None,
                "winrate": None, "profit_factor": None, "max_drawdown_r": 0.0,
                "total_closed_r": 0.0, "costs_measured": False,
                "min_closed": int(min_closed), "remaining_to_verdict": int(min_closed),
            }
    return {
        "status": "ok",
        "generated": _iso_now(),
        "min_closed": int(min_closed),
        "min_avg_r": MIN_AVG_R,
        "rule": RULE,
        "accounts": accounts,
        "note": ("Forward paper scoreboard: closed virtual trades (net of costs, "
                 "costs_measured explicit) decide whether a model keeps emitting "
                 "entry points. Descriptive only; no profitability is claimed."),
    }


def account_scorecard(account: str, *, state: dict | None = None,
                      min_closed: int = MIN_CLOSED) -> dict:
    from liquidity_desk.trading import paper_engine as pe

    name = pe._account_name(account)
    if state is None:
        state = pe.load_state()
    return _scorecard(name, pe._account(state, name), min_closed=min_closed)


def model_allowed(account: str, *, state: dict | None = None,
                  min_closed: int = MIN_CLOSED) -> tuple[bool, dict | None]:
    """(allowed, scorecard). Fails open with None if the scoreboard itself errors."""
    try:
        card = account_scorecard(account, state=state, min_closed=min_closed)
        return bool(card["allowed"]), card
    except Exception:  # noqa: BLE001
        return True, None
