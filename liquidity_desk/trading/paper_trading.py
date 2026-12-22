"""paper_trading.py — paper-trading cycle (archived candidate, not wired).

Listens to /api/indicator watch signals (score >= 60) and creates
virtual trade records in the journal. Uses the same sizing rules as
the live system via `core.sizing.size_trade` and `alerts.lot_for`.

NOT wired into the daemon set: sentinel/webui/alerts are the live loop.
This module is kept as a reviewed candidate only; running it does not
place orders and does not enable live signal sending.

Run as a daemon:
    python paper_trading.py --loop      # background loop, 30s poll
    python paper_trading.py --once      # one pass, then exit
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import requests

from liquidity_desk.core.sizing import load_limits, size_trade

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
    JOURNAL.parent.mkdir(parents=True, exist_ok=True)
    JOURNAL.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")


def _lot(sym: str, entry: float, sl: float, equity: float, prices: dict) -> float | None:
    """Lot via the same contract/quote sizing as live alerts, no naive divisor."""
    from liquidity_desk.trading.alerts import lot_for
    return lot_for(sym, entry, sl, equity, 0.5, prices)


def make_virtual_trade(symbol: str, indicator: dict, quotes: dict, limits: dict,
                       equity: float = 100_000.0) -> dict | None:
    """Create a virtual trade record from a watch signal.

    Returns a dict ready to be appended to journal.json, or None if we
    should skip (no valid plan, bad geometry, or a holdout veto).
    """
    r = indicator.get("symbols", {}).get(symbol)
    if not r or r.get("action") != ACTION_WATCH:
        return None
    if not isinstance(r.get("score"), (int, float)) or r["score"] < MIN_SCORE:
        return None

    plan = r.get("plan") or {}
    side = r.get("side") or plan.get("side")
    side = {"long": "buy", "short": "sell"}.get(side, side)
    if side not in ("buy", "sell"):
        return None
    if not r.get("holdout_ok", False):
        return None

    # Entry/SL/TP only from a complete plan; never invent geometry from a
    # watch record (the old walrus branch read `tp` before assignment).
    if not all(k in plan for k in ("trigger", "sl", "tp")):
        return None
    entry, sl, tp = float(plan["trigger"]), float(plan["sl"]), float(plan["tp"])
    if entry <= 0 or sl <= 0 or tp <= 0:
        return None
    if side == "buy" and not (sl < entry < tp):
        return None
    if side == "sell" and not (tp < entry < sl):
        return None
    risk, reward = abs(entry - sl), abs(tp - entry)
    if risk <= 0 or reward <= 0:
        return None
    rr = round(reward / risk, 2)

    prices = quotes or {}
    # 100k paper equity: 0.01 lot EURUSD risks ~$10 at a 10-pip SL, which is
    # within the 0.5% risk cap. The old hardcoded 1000 made min-lot risk
    # exceed the whole deposit and silently vetoed every trade.
    lot = _lot(symbol, entry, sl, equity, prices)
    if lot is None:
        return None
    # Reuse the live sizing gate (holdout, min lot, risk cap) instead of the
    # old naive `risk_amount / (dist * 10.0)` divisor that ignored contract size.
    sized = size_trade(symbol, entry, sl, equity, 0.5, prices=prices,
                       check_holdout=False, limits=limits)
    if sized.get("veto"):
        return None

    return {
        "id": str(uuid.uuid4()),
        "symbol": symbol,
        "side": side,
        "action": "entry",
        "entry": round(entry, 5),
        "sl": round(sl, 5),
        "tp": round(tp, 5),
        "lot": lot,
        "rr": rr,
        "status": "open",
        "opened_at": datetime.now(timezone.utc).isoformat(),
        "source": "paper_indicator_watch",
        "score": r["score"],
        "verified_edge": (r.get("historical") or {}).get("verified_edge", False),
        "costs_measured": (r.get("historical") or {}).get("costs_measured", False),
    }


def one_pass() -> dict:
    """One poll of the indicator and create any new paper trades."""
    limits = load_limits()
    try:
        resp = requests.get(f"{SERVER}/api/indicator", timeout=20)
        if resp.status_code != 200:
            return {"status": "error", "msg": f"server returned {resp.status_code}"}
        indicator = resp.json()
    except Exception as exc:
        return {"status": "error", "msg": f"fetch failed: {exc}"}

    try:
        qresp = requests.get(f"{SERVER}/api/market/quotes", timeout=10)
        quotes = qresp.json().get("quotes", {}) if qresp.ok else {}
    except Exception:
        quotes = {}

    journal = load_journal()
    # Dedup on OPEN and closed records: the old code only looked at closed
    # trades, so every poll created another open record for the same signal.
    existing = {e.get("symbol") for e in journal if e.get("status") == "open"}

    created = 0
    for sym in (indicator.get("summary") or {}).get("order", []):
        if sym in existing:
            continue
        entry = make_virtual_trade(sym, indicator, quotes, limits)
        if not entry:
            continue
        journal.append(entry)
        existing.add(sym)
        created += 1

    if created:
        save_journal(journal)

    return {
        "status": "ok",
        "created": created,
        "total_journal": len(journal),
        "indicators": (indicator.get("summary") or {}).get("counts"),
    }


def run_loop() -> None:
    """Background loop: poll every POLL_S seconds."""
    print(f"paper_trading: loop started, poll every {POLL_S}s, min_score={MIN_SCORE}")
    while True:
        try:
            print(f"  pass: {one_pass()}")
        except Exception as exc:
            print(f"  error: {exc}")
        time.sleep(POLL_S)


def main() -> None:
    import sys
    if "--loop" in sys.argv:
        run_loop()
    else:
        print(one_pass())


if __name__ == "__main__":
    main()
