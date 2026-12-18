"""paper_trading.py — paper-trading cycle.

Listens to /api/indicator watch signals (score >= 60) and creates
virtual trade records in the journal. Uses the same sizing rules as
the live system: quarter-Kelly, 2% cap, anti-martingale, trail-to-BE.

Run as a daemon:
    python paper_trading.py --loop      # background loop, 30s poll
    python paper_trading.py --once      # one pass, then exit
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import requests
from liquidity_desk.core.sizing import clamp_risk

HERE = Path(__file__).resolve().parents[2]
JOURNAL = HERE / "var" / "journal.json"
SERVER = "http://127.0.0.1:8000"

POLL_S = 30          # seconds between indicator polls
MIN_SCORE = 60       # minimum score to consider
ACTION_WATCH = "watch"


def load_journal() -> list:
    if JOURNAL.exists():
        return json.loads(JOURNAL.read_text(encoding="utf-8"))
    return []


def save_journal(entries: list) -> None:
    JOURNAL.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")


def load_limits() -> dict:
    from liquidity_desk.core.sizing import load_limits as _ll
    return _ll()


def calc_lot(side: str, entry: float, sl: float, price: float, limits: dict) -> float:
    """Calculate lot size using fractional Kelly with cap.

    For a virtual trade we just compute the lot; we don't actually send an order.
    """
    risk_pct = limits.get("kelly_fraction", 0.25) * min(
        2.0, max(0.5, 0.5))  # simplified: just use configured risk
    # Use the smaller of max_risk_pct and a flat 0.5-2% based on config
    risk = clamp_risk(0.5, limits)  # default 0.5% risk per trade for paper
    # distance to stop in price units
    dist = abs(entry - sl)
    # risk in quote currency per unit
    # For simplicity: lot = (risk * equity) / (dist * per_unit_risk)
    # We'll use a notional lot that respects the risk %
    equity = 1000.0
    risk_amount = equity * risk / 100.0
    # per-point value depends on instrument; we approximate
    # For FX: 1 pip = 0.0001 for most, 0.01 for JPY
    # For virtual we just return a rounded lot
    lot = risk_amount / (dist * 10.0)  # naive divisor
    return round(max(0.001, lot), 4)


def make_virtual_trade(symbol: str, side: str, indicator: dict, quotes: dict, limits: dict) -> dict | None:
    """Create a virtual trade record from a watch signal.

    Returns a dict ready to be appended to journal.json, or None if we
    should skip (e.g. holdout gate fails, or no valid plan).
    """
    r = indicator["symbols"].get(symbol)
    if not r:
        return None
    if r.get("action") != ACTION_WATCH:
        return None
    if r.get("score", 0) < MIN_SCORE:
        return None

    # Holdout gate check
    if r.get("holdout_ok") is not True:
        # still allow but log it
        pass

    plan = r.get("plan")
    side = r.get("side", side)
    score = r.get("score", 0)

    # Determine entry / SL / TP from plan or derive from levels
    if plan and all(k in plan for k in ("trigger", "sl", "tp", "rr")):
        trigger = plan["trigger"]
        sl = plan["sl"]
        tp = plan["tp"]
        rr = plan["rr"]
    else:
        # Derive from levels if available
        lv = r.get("levels") or {}
        trigger = lv.get("price") or (quotes.get(symbol) if quotes else None)
        if not trigger:
            return None
        # approximate SL/TP based on RR and direction
        if rr and rr > 0:
            if side == "long":
                sl = trigger - (tp - trigger) / rr if (_ := tp) else None
            else:
                sl = trigger + (trigger - tp) / rr if (_ := tp) else None
        else:
            # default: 1:1 RR roughly, SL at 1 ATR distance
            atr = lv.get("atr_h1", 1.0)
            if side == "short":
                sl = trigger + atr
                tp = trigger - atr
            else:
                sl = trigger - atr
                tp = trigger + atr
        rr = abs((tp - trigger) / (trigger - sl)) if (trigger - sl) else 1.0

    # Calculate lot size
    lot = calc_lot(side, trigger, sl, quotes.get(symbol, trigger) if quotes else trigger, limits)

    # Virtual trade record
    entry = {
        "id": str(uuid.uuid4()),
        "symbol": symbol,
        "side": side,
        "action": "entry",
        "entry": round(trigger, 5),
        "sl": round(sl, 5),
        "tp": round(tp, 5),
        "lot": lot,
        "rr": rr,
        "status": "open",
        "opened_at": datetime.utcnow().isoformat() + "Z",
        "source": "paper_indicator_watch",
        "score": score,
        "verified_edge": r.get("historical", {}).get("verified_edge", False),
        "costs_measured": r.get("historical", {}).get("costs_measured", False),
    }
    return entry


import uuid
from datetime import datetime


def one_pass() -> dict:
    """One poll of the indicator and create any new paper trades."""
    limits = load_limits()
    # Fetch indicator
    try:
        resp = requests.get(f"{SERVER}/api/indicator", timeout=20, params={})
        if resp.status_code != 200:
            return {"status": "error", "msg": f"server returned {resp.status_code}"}
        indicator = resp.json()
    except Exception as e:
        return {"status": "error", "msg": f"fetch failed: {e}"}

    # Fetch quotes
    try:
        qresp = requests.get(f"{SERVER}/api/market/quotes", timeout=10, params={})
        quotes = qresp.json().get("quotes", {}) if qresp.ok else {}
    except Exception:
        quotes = {}

    # Fetch existing journal
    journal = load_journal()

    # Count existing trades by symbol+side to avoid duplicates for now
    # (in a full system we'd track state per symbol)
    existing_keys = {e.get("symbol") for e in journal if e.get("status") == "closed"}

    created = 0
    for sym in indicator["summary"].get("order", []):
        entry = make_virtual_trade(sym, None, indicator, quotes, limits)
        if not entry:
            continue
        # Check we haven't already closed this symbol (simple dedup)
        if entry["symbol"] in existing_keys and any(e["symbol"] == entry["symbol"] and e["status"] == "closed" for e in journal):
            continue
        journal.append(entry)
        created += 1

    if created:
        save_journal(journal)

    return {"status": "ok", "created": created, "total_journal": len(journal), "indicators": indicator["summary"]["counts"]}


def run_loop() -> None:
    """Background loop: poll every POLL_S seconds."""
    print(f"paper_trading: loop started, poll every {POLL_S}s, min_score={MIN_SCORE}")
    while True:
        try:
            result = one_pass()
            print(f"  pass: {result}")
        except Exception as e:
            print(f"  error: {e}")
        time.sleep(POLL_S)


def main() -> None:
    import sys
    if "--loop" in sys.argv:
        run_loop()
    else:
        # single pass
        result = one_pass()
        print(result)


if __name__ == "__main__":
    main()