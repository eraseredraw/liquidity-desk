"""Autonomous execution S2: deterministic pending fill simulation on H1 bars.

Covers penetration buffer, limit gap price improvement, stop gap/slippage,
pending -> open -> SL/TP, no same-bar exit after fill, expiry boundary,
historical bars before placement, explicit ambiguous_exit flag and account
aggregation. All fill assumptions are deterministic and marked unmeasured.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.paper_engine as pe  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


FIXED_NOW = "2023-11-17T17:00:00+00:00"
FIXED_EPOCH = int(datetime(2023, 11, 17, 17, tzinfo=timezone.utc).timestamp())
T0 = FIXED_EPOCH + 3600  # first closed bar after placement, 18:00 UTC
SPREAD_PCT = 0.0001

PRICES = {"GBPJPY": {"price": 206.2}, "USDJPY": {"price": 150.0},
          "EURUSD": {"price": 1.1}, "XAUUSD": {"price": 3600.0}}


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.setattr(pe, "_now", lambda: FIXED_NOW)
    monkeypatch.setattr(pe, "_symbol_spread_pct", lambda sym: SPREAD_PCT)
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)


def req(**kw):
    base = {"symbol": "GBPJPY", "side": "buy", "type": "limit",
            "entry": 205.2, "stop": 204.2, "tp": 207.2, "risk_pct": 0.5,
            "expires_at": T0 + 48 * 3600, "setup_id": "setup-fill"}
    base.update(kw)
    return base


def bar(offset_h, open_, high, low, close=None):
    return {"time": T0 + offset_h * 3600, "open": open_, "high": high,
            "low": low, "close": open_ if close is None else close}


def order_by_id(order_id):
    _, order = pe.locate_order(order_id)
    return order


# ── limit fills: penetration buffer + gap price improvement ─────────────────

def test_limit_buy_requires_penetration_buffer_not_bare_touch():
    order = pe.place_order(req(), PRICES)["order"]
    # Buffer = 205.2 * 0.0001 = 0.02052; low 205.19 touches but does not
    # penetrate below 205.17948, so no fill is booked.
    result = pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.3, 205.4, 205.19)]}, PRICES,
        account="single_entry")
    assert result["filled"] == 0 and result["open"] == 0
    still = order_by_id(order["id"])
    assert still["status"] == "pending" and still["fill"] is None
    assert pe.snapshot()["stats"]["pending"] == 1


def test_limit_buy_fills_at_limit_after_buffer_and_records_assumption():
    order = pe.place_order(req(), PRICES)["order"]
    result = pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.3, 205.4, 205.1)]}, PRICES,
        account="single_entry")
    assert result["filled"] == 1 and result["open"] == 1
    assert result["touched"] == 0
    filled = order_by_id(order["id"])
    assert filled["status"] == "open"
    assert filled["entry"] == pytest.approx(205.2)
    assert filled["requested_entry"] == pytest.approx(205.2)
    fill = filled["fill"]
    assert fill["price"] == pytest.approx(205.2)
    assert fill["bar_time"] == T0
    assert fill["trigger"] == "level"
    assert fill["penetration"] == pytest.approx(0.1)
    assert fill["buffer"] == pytest.approx(205.2 * SPREAD_PCT)
    assert fill["slippage"] == pytest.approx(0.0)
    assert fill["measured"] is False
    assert fill["model"] == "closed_h1_ohlc_assumption"
    snap = pe.snapshot()
    assert snap["stats"]["pending"] == 0 and snap["stats"]["open"] == 1
    assert any(e["kind"] == "order_filled" and e["id"] == order["id"]
               for e in snap["events"])
    # Replaying the same bar is a no-op.
    again = pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.3, 205.4, 205.1)]}, PRICES,
        account="single_entry")
    assert again["filled"] == 0 and again["open"] == 1


def test_limit_buy_gap_below_limit_fills_at_open_price_improvement():
    order = pe.place_order(req(), PRICES)["order"]
    pe.mark_to_bars(
        {"GBPJPY": [bar(0, 204.8, 205.0, 204.6)]}, PRICES,
        account="single_entry")
    filled = order_by_id(order["id"])
    assert filled["status"] == "open"
    assert filled["entry"] == pytest.approx(204.8)
    fill = filled["fill"]
    assert fill["price"] == pytest.approx(204.8)
    assert fill["trigger"] == "gap_open"
    assert fill["slippage"] == pytest.approx(0.0)  # limit never fills worse


def test_limit_sell_level_and_gap_are_symmetric():
    level_order = pe.place_order(
        req(side="sell", entry=205.2, stop=206.2, tp=203.2),
        PRICES)["order"]
    pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.0, 205.4, 204.9)]},
        PRICES, account="single_entry")
    level = order_by_id(level_order["id"])
    assert level["status"] == "open"
    assert level["entry"] == pytest.approx(205.2)
    assert level["fill"]["trigger"] == "level"
    assert level["fill"]["price"] == pytest.approx(205.2)
    # Free the symbol slot with a gap-through sell limit in another account.
    gap_order = pe.place_order(
        req(side="sell", entry=205.2, stop=206.2, tp=203.2),
        PRICES, account="lot_acceleration")["order"]
    pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.8, 206.0, 205.7)]},
        PRICES, account="lot_acceleration")
    gap = order_by_id(gap_order["id"])
    assert gap["status"] == "open"
    assert gap["entry"] == pytest.approx(205.8)  # better than sell limit
    assert gap["fill"]["trigger"] == "gap_open"
    assert gap["fill"]["slippage"] == pytest.approx(0.0)


# ── stop fills: trigger buffer + adverse slippage / gap at open ──────────────

def test_stop_buy_level_fill_applies_adverse_slippage():
    order = pe.place_order(
        req(type="stop", entry=205.2, stop=204.2, tp=207.2),
        PRICES)["order"]
    # High 205.5 >= 205.2 + buffer(0.02052); open inside the bar => level.
    pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.0, 205.5, 204.9)]}, PRICES,
        account="single_entry")
    filled = order_by_id(order["id"])
    assert filled["status"] == "open"
    assert filled["fill"]["trigger"] == "level"
    assert filled["fill"]["price"] == pytest.approx(205.22052)
    assert filled["fill"]["slippage"] == pytest.approx(205.2 * SPREAD_PCT)
    assert filled["entry"] == pytest.approx(205.22052)


def test_stop_buy_gap_fills_at_open_plus_slippage():
    order = pe.place_order(
        req(type="stop", entry=205.2, stop=204.2, tp=207.2),
        PRICES)["order"]
    pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.4, 205.5, 205.3)]}, PRICES,
        account="single_entry")
    filled = order_by_id(order["id"])
    assert filled["fill"]["trigger"] == "gap_open"
    assert filled["fill"]["price"] == pytest.approx(205.42052)
    assert filled["fill"]["slippage"] == pytest.approx(205.2 * SPREAD_PCT)


def test_stop_sell_gap_fills_at_open_minus_slippage():
    order = pe.place_order(
        req(side="sell", type="stop", entry=205.2, stop=206.2, tp=203.2),
        PRICES)["order"]
    pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.0, 205.1, 204.8)]}, PRICES,
        account="single_entry")
    filled = order_by_id(order["id"])
    assert filled["status"] == "open"
    assert filled["fill"]["trigger"] == "gap_open"
    assert filled["fill"]["price"] == pytest.approx(204.97948)
    assert filled["fill"]["slippage"] == pytest.approx(205.2 * SPREAD_PCT)
    assert filled["entry"] < 205.2


def test_stop_does_not_fill_without_buffer_penetration():
    pe.place_order(req(type="stop", entry=205.2, stop=204.2, tp=207.2),
                   PRICES)
    # High 205.21 < 205.22052: stop level was touched but not penetrated.
    result = pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.0, 205.21, 204.9)]}, PRICES,
        account="single_entry")
    assert result["filled"] == 0
    assert pe.snapshot()["stats"]["pending"] == 1


# ── pending -> open -> SL/TP, same-bar boundary, expiry, history ─────────────

def test_pending_fill_then_tp_on_later_bar_in_same_mark_call():
    order = pe.place_order(req(), PRICES)["order"]
    result = pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.3, 206.0, 205.1),   # fills at 205.2
                    bar(1, 205.9, 207.3, 205.7)]},  # later bar hits TP
        PRICES, account="single_entry")
    assert result["filled"] == 1 and result["touched"] == 1
    assert result["open"] == 0
    closed = order_by_id(order["id"])
    assert closed["status"] == "closed"
    assert closed["close_reason"] == "tp"
    assert closed["exit"] == pytest.approx(207.2)
    assert closed["entry"] == pytest.approx(205.2)
    assert closed["gross_r"] == pytest.approx(2.0)
    assert closed["ambiguous_exit"] is False


def test_fill_bar_does_not_also_settle_sl_tp():
    order = pe.place_order(req(), PRICES)["order"]
    # Fill bar range spans both TP and SL, but intrabar order after the fill
    # is unknowable on OHLC: fill only, exits start from the next bar.
    first = pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.3, 209.0, 204.0)]}, PRICES,
        account="single_entry")
    assert first["filled"] == 1 and first["touched"] == 0
    assert order_by_id(order["id"])["status"] == "open"
    second = pe.mark_to_bars(
        {"GBPJPY": [bar(1, 205.3, 205.5, 204.1)]}, PRICES,
        account="single_entry")
    assert second["touched"] == 1
    closed = order_by_id(order["id"])
    assert closed["status"] == "closed" and closed["close_reason"] == "sl"


def test_pending_expires_at_boundary_before_any_fill():
    order = pe.place_order(
        req(expires_at=T0 + 2 * 3600), PRICES)["order"]
    # Bar opening exactly at expiry would trigger the limit, but expiry wins.
    result = pe.mark_to_bars(
        {"GBPJPY": [bar(2, 205.3, 205.4, 205.0)]}, PRICES,
        account="single_entry")
    assert result["filled"] == 0 and result["expired"] == 1
    expired = order_by_id(order["id"])
    assert expired["status"] == "expired"
    assert expired["fill"] is None and expired["close_reason"] == "expired unfilled"


def test_historical_bars_before_placement_cannot_fill_pending():
    order = pe.place_order(req(), PRICES)["order"]
    before = {"time": FIXED_EPOCH - 3600, "open": 206.0,
              "high": 206.1, "low": 205.0, "close": 205.5}
    result = pe.mark_to_bars(
        {"GBPJPY": [before]}, PRICES, account="single_entry")
    assert result["filled"] == 0
    assert order_by_id(order["id"])["status"] == "pending"

    eligible = pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.3, 205.4, 205.1)]}, PRICES,
        account="single_entry")
    assert eligible["filled"] == 1


# ── ambiguous exit flag + multi-account fill count ──────────────────────────

def test_ambiguous_exit_sets_flag_and_keeps_conservative_sl():
    order = pe.place_order(
        {"symbol": "GBPJPY", "side": "buy", "entry": 206.2, "stop": 205.2,
         "tp": 208.2, "risk_pct": 0.5}, PRICES)["order"]
    result = pe.mark_to_bars(
        {"GBPJPY": [bar(0, 206.2, 209.0, 204.0)]}, PRICES,
        account="single_entry")
    assert result["touched"] == 1
    closed = order_by_id(order["id"])
    assert closed["close_reason"] == "sl"
    assert closed["ambiguous_exit"] is True
    assert pe.snapshot()["stats"]["ambiguous_exits"] == 1


def test_unambiguous_tp_exit_has_false_ambiguous_flag():
    order = pe.place_order(
        {"symbol": "GBPJPY", "side": "buy", "entry": 206.2, "stop": 205.2,
         "tp": 208.2, "risk_pct": 0.5}, PRICES)["order"]
    pe.mark_to_bars(
        {"GBPJPY": [bar(0, 206.3, 208.5, 206.0)]}, PRICES,
        account="single_entry")
    closed = order_by_id(order["id"])
    assert closed["close_reason"] == "tp"
    assert closed["ambiguous_exit"] is False
    assert pe.snapshot()["stats"]["ambiguous_exits"] == 0


def test_mark_all_reports_filled_counts_across_accounts():
    first = pe.place_order(req(), PRICES, account="single_entry")["order"]
    second = pe.place_order(
        req(symbol="EURUSD", entry=1.1, stop=1.09, tp=1.12),
        PRICES, account="lot_acceleration")["order"]
    result = pe.mark_to_bars(
        {"GBPJPY": [bar(0, 205.3, 205.4, 205.1)],
         "EURUSD": [{"time": T0, "open": 1.1005, "high": 1.101,
                     "low": 1.099, "close": 1.1}]},
        PRICES, account="all")
    assert result["filled"] == 2
    assert result["accounts"]["single_entry"]["filled"] == 1
    assert result["accounts"]["lot_acceleration"]["filled"] == 1
    assert order_by_id(first["id"])["status"] == "open"
    assert order_by_id(second["id"])["status"] == "open"
