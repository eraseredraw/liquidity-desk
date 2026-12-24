"""Autonomous execution S1: order model, lifecycle, cancellation, expiry.

Deterministic, offline, isolated state file. Covers: order types, pending
status, setup_id/execution_seq, expires_at validation, cancellation rules,
expiry boundaries, pending orders occupying risk, market back-compatibility.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.paper_engine as pe  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)


PRICES = {"GBPJPY": {"price": 206.2}, "USDJPY": {"price": 150.0},
          "EURUSD": {"price": 1.1}, "XAUUSD": {"price": 3600.0}}

# Fri 2023-11-17 18:00 UTC (market open, EST period).
T0 = int(datetime(2023, 11, 17, 18, tzinfo=timezone.utc).timestamp())


def limit_req(**kw):
    """Buy limit below the last close: entry 205.2, stop 204.2, tp 207.2."""
    base = {"symbol": "GBPJPY", "side": "buy", "type": "limit",
            "entry": 205.2, "stop": 204.2, "tp": 207.2, "risk_pct": 0.5,
            "expires_at": T0 + 48 * 3600, "setup_id": "setup-001"}
    base.update(kw)
    return base


def bars(*specs):
    """[(offset_hours, high, low), ...] -> candle dicts on the hourly grid."""
    out = []
    for dt_h, hi, lo in specs:
        t = T0 + dt_h * 3600
        mid = (hi + lo) / 2
        out.append({"time": t, "open": mid, "close": mid,
                    "high": hi, "low": lo})
    return out


# ── validation ───────────────────────────────────────────────────────────────

def test_unknown_order_type_vetoed():
    d = pe.validate_order(pe._empty(), limit_req(type="iceberg"), PRICES)
    assert d["veto"] and "unknown order type" in d["reason"]


def test_limit_requires_expires_at():
    req = limit_req()
    del req["expires_at"]
    d = pe.validate_order(pe._empty(), req, PRICES)
    assert d["veto"] and "requires expires_at" in d["reason"]


def test_market_rejects_expires_at():
    req = {"symbol": "GBPJPY", "side": "buy", "entry": 206.2,
           "stop": 205.2, "tp": 208.2, "expires_at": T0 + 3600}
    d = pe.validate_order(pe._empty(), req, PRICES)
    assert d["veto"] and "expires_at" in d["reason"]


def test_invalid_expires_at_vetoed():
    d = pe.validate_order(pe._empty(), limit_req(expires_at="not-a-time"), PRICES)
    assert d["veto"] and "expires_at" in d["reason"]


def test_limit_geometry_same_as_market():
    d = pe.validate_order(pe._empty(), limit_req(), PRICES)
    assert d["veto"] is False
    assert d["rr"] == pytest.approx(2.0)


# ── placement & pending lifecycle ────────────────────────────────────────────

def test_limit_order_placed_pending_not_open():
    res = pe.place_order(limit_req(), PRICES)
    assert res["ok"] is True
    order = res["order"]
    assert order["status"] == "pending"
    assert order["type"] == "limit"
    assert order["setup_id"] == "setup-001"
    assert order["execution_seq"] == 1
    assert order["fill"] is None
    # Pending order must not count as an open position in equity.
    snap = pe.snapshot()
    assert snap["stats"]["pending"] == 1
    assert snap["stats"]["open"] == 0


def test_execution_seq_increments_within_setup():
    first = pe.place_order(limit_req(), PRICES)
    assert first["ok"] is True
    pe.cancel_order(first["order"]["id"])
    second = pe.place_order(limit_req(), PRICES)
    assert second["ok"] is True
    assert second["order"]["execution_seq"] == 2


def test_pending_occupies_risk_same_symbol_vetoed():
    first = pe.place_order(limit_req(), PRICES)
    assert first["ok"] is True
    second = pe.place_order(limit_req(), PRICES)
    assert second["ok"] is False and second["veto"] is True
    assert "уже есть открытая вирт-позиция" in second["reason"]


def test_market_orders_remain_back_compatible():
    req = {"symbol": "GBPJPY", "side": "buy", "entry": 206.2,
           "stop": 205.2, "tp": 208.2, "risk_pct": 0.5}
    res = pe.place_order(req, PRICES)
    assert res["ok"] is True
    order = res["order"]
    assert order["status"] == "open" and order["type"] == "market"
    assert order["expires_at"] is None and order["setup_id"] is None


# ── cancellation ─────────────────────────────────────────────────────────────

def test_cancel_pending_order():
    res = pe.place_order(limit_req(), PRICES)
    oid = res["order"]["id"]
    done = pe.cancel_order(oid, reason="setup invalidated")
    assert done["ok"] is True
    assert done["order"]["status"] == "cancelled"
    assert done["order"]["cancel_reason"] == "setup invalidated"
    assert done["order"]["cancelled_at"] is not None
    snap = pe.snapshot()
    assert snap["stats"]["pending"] == 0
    assert snap["stats"]["cancelled"] == 1
    # Risk slot freed: a new order on the symbol is allowed again.
    again = pe.place_order(limit_req(), PRICES)
    assert again["ok"] is True


def test_cancel_unknown_and_terminal_orders_rejected():
    res = pe.place_order(limit_req(), PRICES)
    oid = res["order"]["id"]
    assert pe.cancel_order("no-such-id")["ok"] is False
    pe.cancel_order(oid)
    assert pe.cancel_order(oid)["ok"] is False  # already terminal


def test_cancel_open_position_rejected_use_close():
    req = {"symbol": "GBPJPY", "side": "buy", "entry": 206.2,
           "stop": 205.2, "tp": 208.2, "risk_pct": 0.5}
    res = pe.place_order(req, PRICES)
    done = pe.cancel_order(res["order"]["id"])
    assert done["ok"] is False and "pending" in done["reason"]


# ── expiry ───────────────────────────────────────────────────────────────────

def test_pending_expires_at_boundary_bar():
    res = pe.place_order(limit_req(expires_at=T0 + 4 * 3600), PRICES)
    oid = res["order"]["id"]
    # Bar opening exactly at the expiry boundary: no fill attempt, expired.
    res = pe.mark_to_bars({"GBPJPY": bars((4, 206.0, 205.0))}, PRICES,
                          account="single_entry")
    assert res["expired"] == 1
    state = pe.load_state()
    order = next(o for o in pe._account(state, "single_entry")["orders"]
                 if o["id"] == oid)
    assert order["status"] == "expired"
    assert order["close_reason"] == "expired unfilled"


def test_pending_survives_bars_before_expiry():
    pe.place_order(limit_req(expires_at=T0 + 4 * 3600), PRICES)
    res = pe.mark_to_bars({"GBPJPY": bars((1, 206.0, 205.0),
                                          (2, 205.9, 205.1))}, PRICES,
                          account="single_entry")
    assert res["expired"] == 0
    snap = pe.snapshot()
    assert snap["stats"]["pending"] == 1


def test_expired_pending_frees_risk_slot():
    pe.place_order(limit_req(expires_at=T0 + 2 * 3600), PRICES)
    pe.mark_to_bars({"GBPJPY": bars((2, 206.0, 205.0))}, PRICES,
                    account="single_entry")
    again = pe.place_order(limit_req(), PRICES)
    assert again["ok"] is True
