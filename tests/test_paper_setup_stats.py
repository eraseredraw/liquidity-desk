"""Phase C (S5): setup-level vs execution-level paper statistics.

Setup_id links signals/orders to one independent setup; execution_seq numbers
executions inside a setup. Execution counts are reported separately and never
inflate the setup-level sample. Rates are accounting/simulation metrics on
closed-bar models, not measured market facts.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.paper_engine as pe  # noqa: E402
import liquidity_desk.trading.strategy_intelligence as si  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402
from liquidity_desk.core.symbols import SYMBOL_PARAMS  # noqa: E402


FIXED_NOW = "2023-11-17T17:00:00+00:00"
FIXED_EPOCH = int(datetime(2023, 11, 17, 17, tzinfo=timezone.utc).timestamp())
T0 = FIXED_EPOCH + 3600
BAR = 1_700_000_000
PRICES = {"GBPJPY": {"price": 206.2}, "USDJPY": {"price": 150.0},
          "EURUSD": {"price": 1.1}, "XAUUSD": {"price": 3600.0}}
SPREAD_PCT = 0.0001


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.setattr(pe, "_now", lambda: FIXED_NOW)
    monkeypatch.delenv(pe.PAPER_AUTO_ENV, raising=False)
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)


def _analysis(price=206.2):
    return {
        "symbol": "GBPJPY", "last_price": price, "signal": "buy", "tradable": True,
        "params": dict(SYMBOL_PARAMS["GBPJPY"]), "h1_ema200": price + 3.0,
        "trend_h4": "bullish", "trend_d1": "bullish", "trend_w1": "bullish",
        "liquidity_pool_below": price - 0.2, "liquidity_pool_above": price + 10.0,
        "nearest_support": price - 6.0, "nearest_resistance": price + 4.0,
        "atr_h1": 0.4, "rsi_h1": 40.0, "volume_z_d1": 1.1,
        "confluence": True, "gate_mode": "trade",
    }


def _quality(sig):
    return {"ok": True, "symbol": "GBPJPY", "bar_time": sig["bar_time"],
            "price": sig["entry"], "provider": "yahoo",
            "source_symbol": "GBPJPY=X", "instrument_fidelity": "exact"}


def _limit_req(**kw):
    base = {"symbol": "GBPJPY", "side": "buy", "type": "limit",
            "entry": 205.2, "stop": 204.2, "tp": 207.2, "risk_pct": 0.5,
            "expires_at": T0 + 48 * 3600, "setup_id": "setup-fill"}
    base.update(kw)
    return base


def _bar(offset_h, open_, high, low):
    return {"time": T0 + offset_h * 3600, "open": open_, "high": high,
            "low": low, "close": open_}


def test_build_signal_assigns_signal_id_setup_by_default_and_allows_explicit_setup():
    default = si.build_signal(_analysis(), symbol="GBPJPY",
                              signal_id="sig-default-1", bar_time=BAR)
    assert default is not None
    assert default["setup_id"] == "sig-default-1"

    explicit = si.build_signal(_analysis(), symbol="GBPJPY",
                               signal_id="sig-explicit-1",
                               setup_id="setup-explicit-1", bar_time=BAR)
    assert explicit is not None
    assert explicit["setup_id"] == "setup-explicit-1"

    # process_signal without snapshot setup_id still gets a stable derived one.
    manual = {k: v for k, v in default.items() if k != "setup_id"}
    res = pe.process_signal(manual, PRICES, data_quality={
        "ok": True, "symbol": "GBPJPY", "bar_time": BAR, "price": manual["entry"],
        "provider": "yahoo", "source_symbol": "GBPJPY=X",
        "instrument_fidelity": "exact",
    }, now=BAR + 3610, enabled=True)
    assert res["ok"] is True and res["order"]["setup_id"] == "setup:sig-default-1"
    assert res["order"]["execution_seq"] == 1
    assert res["signal"]["setup_id"] == "setup:sig-default-1"


def test_auto_lifecycle_signals_are_grouped_by_setup_and_rates_use_explicit_bases():
    first = si.build_signal(_analysis(), symbol="GBPJPY", signal_id="sig-1",
                            setup_id="setup-group", bar_time=BAR)
    assert first is not None
    opened = pe.process_signal(first, PRICES, data_quality=_quality(first),
                               now=BAR + 3610, enabled=True)
    assert opened["ok"] is True and opened["status"] == "opened"
    order = opened["order"]
    assert order["setup_id"] == "setup-group" and order["execution_seq"] == 1

    # Second signal from the SAME setup: risk slot is occupied, so it is
    # rejected but remains a setup-tagged signal (not a new setup).
    second = si.build_signal(_analysis(), symbol="GBPJPY", signal_id="sig-2",
                             setup_id="setup-group", bar_time=BAR)
    assert second is not None
    vetoed = pe.process_signal(second, PRICES, data_quality=_quality(second),
                               now=BAR + 3610, enabled=True)
    assert vetoed["status"] == "rejected"
    assert vetoed["signal"]["setup_id"] == "setup-group"

    expired_sig = si.build_signal(_analysis(), symbol="GBPJPY",
                                  signal_id="sig-expired",
                                  setup_id="setup-expired", bar_time=BAR)
    assert expired_sig is not None
    expired = pe.process_signal(expired_sig, PRICES,
                                data_quality=_quality(expired_sig),
                                now=BAR + 8000, enabled=True)
    assert expired["status"] == "expired"
    assert expired["signal"]["setup_id"] == "setup-expired"

    snap = pe.snapshot()
    assert snap["stats"]["signals"] == {
        "total": 3, "pending": 0, "opened": 1, "expired": 1,
        "missed": 0, "rejected": 1,
    }
    assert snap["stats"]["setup_level"]["n_setups"] == 2
    assert snap["stats"]["setup_level"]["n_with_signal"] == 2
    assert snap["stats"]["setup_level"]["n_with_order"] == 1
    assert snap["stats"]["setup_level"]["n_resolved"] == 0
    assert snap["stats"]["setup_level"]["winrate"] is None
    assert snap["stats"]["setup_level"]["unassigned_signals"] == 0
    assert snap["stats"]["setup_level"]["independence_unit"] == "setup"

    ex = snap["stats"]["execution_level"]
    assert ex["n_orders"] == 1 and ex["n_fills"] == 1
    assert ex["fill_rate"] == 100.0 and ex["expiration_rate"] == 0.0
    assert ex["n_signals"] == 3
    assert ex["signal_fill_rate"] == 33.3
    assert ex["signal_expiration_rate"] == 33.3
    assert ex["rejection_rate"] == 33.3
    assert ex["missed_rate"] == 0.0
    assert ex["rate_bases"]["fill_rate"].startswith("orders")
    assert ex["rate_bases"]["rejection_rate"] == "signals"


def test_setup_winrate_uses_one_unit_per_setup_not_each_execution(monkeypatch):
    monkeypatch.setattr(pe, "_symbol_spread_pct", lambda sym: SPREAD_PCT)

    # Same setup: execution #1 cancelled, execution #2 filled and closed at TP.
    first = pe.place_order(_limit_req(setup_id="setup-multi"), PRICES)
    assert first["ok"] is True
    assert first["order"]["execution_seq"] == 1
    cancelled = pe.cancel_order(first["order"]["id"], reason="retry entry")
    assert cancelled["ok"] is True
    second = pe.place_order(_limit_req(setup_id="setup-multi"), PRICES)
    assert second["ok"] is True
    assert second["order"]["execution_seq"] == 2
    order_id = second["order"]["id"]

    filled = pe.mark_to_bars(
        {"GBPJPY": [_bar(0, 205.3, 205.4, 205.1)]}, PRICES, account="single_entry")
    assert filled["filled"] == 1
    closed = pe.mark_to_bars(
        {"GBPJPY": [_bar(1, 206.0, 207.5, 205.5)]}, PRICES, account="single_entry")
    assert closed["touched"] == 1
    closed_order = pe.locate_order(order_id)[1]
    assert closed_order["status"] == "closed" and closed_order["closed_r"] > 0

    # Another setup: pending order expires unfilled.
    expired = pe.place_order(_limit_req(setup_id="setup-expired",
                                        expires_at=T0 + 2 * 3600), PRICES)
    assert expired["ok"] is True
    exp_res = pe.mark_to_bars(
        {"GBPJPY": [_bar(2, 206.0, 206.2, 205.8)]}, PRICES, account="single_entry")
    assert exp_res["expired"] == 1

    snap = pe.snapshot()
    setup = snap["stats"]["setup_level"]
    assert setup["n_setups"] == 2
    assert setup["n_with_order"] == 2
    assert setup["n_resolved"] == 1
    assert setup["wins"] == 1
    assert setup["winrate"] == 100.0 and setup["setup_winrate"] == 100.0
    assert setup["avg_closed_r"] == pytest.approx(round(closed_order["closed_r"], 3))
    assert setup["unassigned_orders"] == 0
    assert setup["unassigned_signals"] == 0

    ex = snap["stats"]["execution_level"]
    assert ex["n_orders"] == 3  # 2 executions in setup-multi + 1 setup-expired
    assert ex["n_fills"] == 1 and ex["n_closed"] == 1
    assert ex["n_cancelled"] == 1 and ex["n_expired"] == 1
    assert ex["fill_rate"] == 33.3
    assert ex["expiration_rate"] == 33.3
    assert ex["cancel_rate"] == 33.3
    assert ex["rejection_rate"] is None and ex["missed_rate"] is None
    # The extra execution must not raise the setup-level sample size.
    assert setup["n_setups"] == 2


def test_legacy_orders_without_setup_are_reported_separately_not_hidden():
    res = pe.place_order(_limit_req(setup_id=None), PRICES)
    assert res["ok"] is True
    assert res["order"]["setup_id"] is None
    snap = pe.snapshot()
    setup = snap["stats"]["setup_level"]
    assert setup["n_setups"] == 0
    assert setup["unassigned_orders"] == 1
    ex = snap["stats"]["execution_level"]
    assert ex["n_orders"] == 1 and ex["n_fills"] == 0
    assert ex["fill_rate"] == 0.0
    assert snap["stats"]["pending"] == 1
