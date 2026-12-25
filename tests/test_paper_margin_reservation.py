"""Autonomous execution S3: formal pending/open margin reservation.

Margin is an explicit configured assumption (`margin_leverage`,
`max_margin_pct`), never a broker/venue fact (`measured=false`). Tests cover
the assumption math, fail-closed missing conversions/config, pending-risk
slots (`max_concurrent`), reservation release on cancel/expiry/close, cap
veto, stored-margin authority, and snapshot visibility.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.risk_guard as risk_guard  # noqa: E402
import liquidity_desk.core.sizing as sizing  # noqa: E402
import liquidity_desk.trading.paper_engine as pe  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402

PRICES = {"GBPJPY": {"price": 206.2}, "USDJPY": {"price": 150.0},
          "EURUSD": {"price": 1.1}, "XAUUSD": {"price": 3600.0}}
FIXED_NOW = "2023-11-17T17:00:00+00:00"
FIXED_EPOCH = int(datetime(2023, 11, 17, 17, tzinfo=timezone.utc).timestamp())
T0 = FIXED_EPOCH + 3600


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.setattr(pe, "_now", lambda: FIXED_NOW)
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)


def market_req(**kw):
    base = {"symbol": "GBPJPY", "side": "buy", "entry": 206.2,
            "stop": 205.2, "tp": 208.2, "risk_pct": 0.5}
    base.update(kw)
    return base


def limit_req(**kw):
    base = {"symbol": "GBPJPY", "side": "buy", "type": "limit",
            "entry": 205.2, "stop": 204.2, "tp": 207.2, "risk_pct": 0.5,
            "expires_at": T0 + 48 * 3600}
    base.update(kw)
    return base


def test_margin_required_is_configured_assumption_and_fails_closed():
    assert sizing.load_limits()["margin_leverage"] == 30.0
    assert sizing.load_limits()["max_margin_pct"] == 50.0
    settings = risk_guard.margin_settings()
    assert settings["valid"] is True
    assert settings["measured"] is False
    assert settings["source"] == "assumption"

    notional = 0.74 * 100_000 * 206.2 / 150.0
    res = sizing.margin_required("GBPJPY", 0.74, 206.2,
                                 prices={"USDJPY": 150.0}, leverage=30.0)
    assert res["ok"] is True
    assert res["notional_usd"] == pytest.approx(round(notional, 2))
    assert res["required_usd"] == pytest.approx(round(notional / 30.0, 2))
    assert res["quote_to_usd"] == pytest.approx(1 / 150.0, abs=1e-8)
    assert res["leverage"] == 30.0
    assert res["measured"] is False and res["source"] == "assumption"

    eur = sizing.margin_required("EURUSD", 0.5, 1.1, prices={}, leverage=30.0)
    assert eur["ok"] is True
    assert eur["required_usd"] == pytest.approx(55_000.0 / 30.0, abs=0.01)
    assert eur["measured"] is False

    missing = sizing.margin_required("GBPJPY", 0.74, 206.2,
                                     prices={"GBPJPY": 206.2}, leverage=30.0)
    assert missing["ok"] is False
    assert missing["required_usd"] is None
    assert "USDJPY" in missing["reason"]
    assert missing["measured"] is False

    bad_lev = sizing.margin_required("EURUSD", 0.5, 1.1,
                                     prices={}, leverage=0.0)
    assert bad_lev["ok"] is False and "invalid margin inputs" in bad_lev["reason"]


def test_pre_trade_check_reserves_margin_and_fails_closed():
    rules = {"margin_leverage": 30.0, "max_margin_pct": 5.0}
    ok = risk_guard.pre_trade_check(
        "EURUSD", "buy", 2.0, entry=1.1, stop=1.09, equity=10_000.0,
        risk_pct=0.5, prices={"EURUSD": 1.1}, rules=rules)
    assert ok["veto"] is False
    detail = ok["margin"]
    expected = ok["lots"] * 100_000 * 1.1 / 30.0
    assert detail["required_usd"] == pytest.approx(expected, abs=0.01)
    assert detail["margin_cap_usd"] == pytest.approx(500.0)
    assert detail["reserved_before_usd"] == 0.0
    assert detail["reserved_after_usd"] == detail["required_usd"]
    assert detail["allowed"] is True and detail["measured"] is False

    over = risk_guard.pre_trade_check(
        "EURUSD", "buy", 2.0, entry=1.1, stop=1.09, equity=10_000.0,
        risk_pct=0.5, prices={"EURUSD": 1.1}, rules=rules,
        reserved_margin_usd=400.0)
    assert over["veto"] is True and "margin cap" in over["reason"]
    assert over["margin"]["allowed"] is False
    assert over["margin"]["reserved_after_usd"] == pytest.approx(
        400.0 + expected, abs=0.02)

    bad_cfg = risk_guard.pre_trade_check(
        "EURUSD", "buy", 2.0, entry=1.1, stop=1.09, equity=10_000.0,
        risk_pct=0.5, prices={"EURUSD": 1.1},
        rules={"margin_leverage": 0, "max_margin_pct": 5.0})
    assert bad_cfg["veto"] is True and "margin config invalid" in bad_cfg["reason"]

    missing_fx = risk_guard.pre_trade_check(
        "GBPJPY", "buy", 2.0, entry=195.0, stop=194.0, equity=10_000.0,
        risk_pct=0.5, prices={"GBPJPY": 195.0})
    assert missing_fx["veto"] is True and "USDJPY" in missing_fx["reason"]


def test_pending_orders_reserve_margin_slot_and_cancel_releases_it():
    first = pe.place_order(limit_req(), PRICES)
    assert first["ok"] is True
    m1 = first["order"]["margin"]
    assert m1["measured"] is False and m1["ok"] is True
    assert m1["required_usd"] > 0

    snap = pe.snapshot()
    mg = snap["margin"]
    assert mg["status"] == "ok" and mg["complete"] is True
    assert mg["measured"] is False and mg["source"] == "assumption"
    assert mg["reserved_usd"] == pytest.approx(m1["required_usd"])
    assert mg["pending_reserved_usd"] == pytest.approx(m1["required_usd"])
    assert mg["open_reserved_usd"] == 0.0
    assert mg["active_orders"] == 1 and mg["leverage"] == 30.0
    assert mg["cap_usd"] == pytest.approx(50_000.0)

    second = pe.place_order(
        limit_req(symbol="EURUSD", entry=1.1, stop=1.09, tp=1.12),
        PRICES)
    assert second["ok"] is True
    m2 = second["order"]["margin"]
    snap2 = pe.snapshot()
    total = m1["required_usd"] + m2["required_usd"]
    assert snap2["margin"]["reserved_usd"] == pytest.approx(total, abs=0.02)
    assert snap2["margin"]["active_orders"] == 2

    # Pending orders now occupy max_concurrent slots too (S3): a third
    # different symbol is vetoed before margin/sizing.
    third = pe.place_order(
        limit_req(symbol="GBPUSD", entry=1.3, stop=1.29, tp=1.32), PRICES)
    assert third["ok"] is False and third["veto"] is True
    assert "max_concurrent" in third["reason"]

    cancelled = pe.cancel_order(first["order"]["id"])
    assert cancelled["ok"] is True
    after_cancel = pe.snapshot()["margin"]
    assert after_cancel["reserved_usd"] == pytest.approx(m2["required_usd"])
    assert after_cancel["pending_reserved_usd"] == pytest.approx(m2["required_usd"])
    assert after_cancel["active_orders"] == 1
    # Slot and symbol are free again.
    again = pe.place_order(limit_req(), PRICES)
    assert again["ok"] is True


def test_fill_moves_reservation_to_open_expiry_and_close_release_it():
    placed = pe.place_order(limit_req(), PRICES)
    order = placed["order"]
    required = order["margin"]["required_usd"]
    assert pe.snapshot()["margin"]["pending_reserved_usd"] == pytest.approx(required)

    bar = {"time": T0, "open": 205.3, "high": 205.4, "low": 205.0}
    filled = pe.mark_to_bars({"GBPJPY": [bar]}, PRICES,
                             account="single_entry")
    assert filled["filled"] == 1
    after_fill = pe.snapshot()["margin"]
    assert after_fill["reserved_usd"] == pytest.approx(required)
    assert after_fill["pending_reserved_usd"] == 0.0
    assert after_fill["open_reserved_usd"] == pytest.approx(required)

    closed = pe.close_order(order["id"], PRICES)
    assert closed["ok"] is True
    after_close = pe.snapshot()["margin"]
    assert after_close["reserved_usd"] == 0.0
    assert after_close["active_orders"] == 0 and after_close["complete"] is True

    exp = pe.place_order(limit_req(expires_at=T0 + 2 * 3600), PRICES)
    assert exp["ok"] is True
    expiry_bar = {"time": T0 + 2 * 3600, "open": 206.0,
                  "high": 206.0, "low": 205.5}
    pe.mark_to_bars({"GBPJPY": [expiry_bar]}, PRICES,
                    account="single_entry")
    assert pe.locate_order(exp["order"]["id"])[1]["status"] == "expired"
    after_expiry = pe.snapshot()["margin"]
    assert after_expiry["reserved_usd"] == 0.0
    assert after_expiry["active_orders"] == 0


def test_margin_cap_veto_and_stored_margin_is_authoritative(monkeypatch):
    monkeypatch.setattr(risk_guard, "load_rules",
                        lambda: {"margin_leverage": 30, "max_margin_pct": 1.0})
    too_big = pe.validate_order(pe._empty(), market_req(), PRICES)
    assert too_big["veto"] is True and "margin cap" in too_big["reason"]
    assert too_big["guard"]["margin"]["allowed"] is False

    monkeypatch.setattr(risk_guard, "load_rules",
                        lambda: {"margin_leverage": 30, "max_margin_pct": 50.0})
    first = pe.place_order(market_req(), PRICES)
    assert first["ok"] is True
    stored = first["order"]["margin"]["required_usd"]

    # Later config changes must not restate the saved reservation; new orders
    # are evaluated under the new configured leverage/cap.
    monkeypatch.setattr(risk_guard, "load_rules",
                        lambda: {"margin_leverage": 2, "max_margin_pct": 10.0})
    snap = pe.snapshot()
    assert snap["margin"]["reserved_usd"] == pytest.approx(stored)
    assert snap["margin"]["leverage"] == 2.0
    assert snap["margin"]["cap_usd"] == pytest.approx(10_000.0)
    second = pe.validate_order(
        pe.load_state(),
        {"symbol": "EURUSD", "side": "buy", "entry": 1.1,
         "stop": 1.09, "tp": 1.12, "risk_pct": 0.5},
        PRICES)
    assert second["veto"] is True and "margin cap" in second["reason"]
    expected_second = second["guard"]["lots"] * 100_000 * 1.1 / 2.0
    assert second["guard"]["margin"]["required_usd"] == pytest.approx(
        expected_second, abs=0.01)


def test_missing_fx_or_legacy_margin_is_fail_closed_and_visible():
    missing = pe.validate_order(pe._empty(), market_req(),
                                {"GBPJPY": {"price": 206.2}})
    assert missing["veto"] is True and "USDJPY" in missing["reason"]

    state = pe._empty()
    acct = pe._account(state, "single_entry")
    acct["orders"].append({
        "id": "legacy-open-1", "status": "open", "symbol": "GBPJPY",
        "side": "buy", "entry": 206.2, "lots": 0.74,
    })
    eur = {"symbol": "EURUSD", "side": "buy", "entry": 1.1,
           "stop": 1.09, "tp": 1.12, "risk_pct": 0.5}
    unknown = pe.validate_order(state, eur, {"EURUSD": {"price": 1.1}},
                                account="single_entry")
    assert unknown["veto"] is True
    assert "резерв" in unknown["reason"] and "legacy-open-1" in unknown["reason"]

    priced = pe.validate_order(state, eur, PRICES, account="single_entry")
    assert priced["veto"] is False
    assert priced["margin"]["reserved_before_usd"] == pytest.approx(
        0.74 * 100_000 * 206.2 / 150.0 / 30.0, abs=0.02)

    pe.save_state(state)
    snap = pe.snapshot()
    assert snap["margin"]["status"] == "incomplete"
    assert snap["margin"]["complete"] is False
    assert snap["margin"]["unknown_orders"] == 1
    assert snap["margin"]["unknown_order_ids"] == ["legacy-open-1"]
    assert snap["margin"]["measured"] is False
