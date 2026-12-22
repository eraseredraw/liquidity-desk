"""Regression tests for the Zone Liquidity sentinel strategy.

The strategy must use the validated engine geometry (trend filter, zone
multiplier, sl_buf/tp_buf from SYMBOL_PARAMS), not send at-market orders at
any nearby pool with TP = entry +/- 2R.
"""
from __future__ import annotations

import liquidity_desk.trading.strategy_registry as registry


PARAMS = {
    "zone": 1.005, "sl_buf": 0.998, "tp_buf": 1.008,
    "hold": 20, "k": 1, "filter": "d1",
}


def _analysis(**overrides):
    row = {
        "symbol": "EURUSD",
        "last_price": 1.09,
        "signal": "buy",
        "params": dict(PARAMS),
        "liquidity_pool_below": 1.088,
        "liquidity_pool_above": 1.10,
        "nearest_support": 1.085,
        "nearest_resistance": 1.10,
        "trend_h1": "bearish",
        "trend_h4": "bearish",
        "trend_d1": "bearish",
        "trend_w1": "bearish",
        "confluence": True,
    }
    row.update(overrides)
    return row


def test_zone_buy_uses_engine_signal_and_structure_levels():
    res = registry._check_zone(
        "EURUSD=X", "EURUSD", {}, _analysis=[_analysis(signal="buy")],
    )
    assert res is not None
    assert res["dir"] == "buy"
    assert res["entry"] == 1.09
    assert res["sl"] == round(1.088 * PARAMS["sl_buf"], 5)
    assert res["tp"] == round(1.10 * PARAMS["tp_buf"], 5)
    assert res["rr"] > 1.0
    assert res["extra"]["zone_key"] == "liquidity_pool_below"
    assert res["extra"]["zone_level"] == 1.088
    assert res["extra"]["filter"] == "d1"
    assert res["strategy"] == "zone_liquidity"


def test_zone_sell_uses_engine_signal_and_structure_levels():
    a = _analysis(
        signal="sell",
        liquidity_pool_above=1.092,
        nearest_support=1.08,
    )
    res = registry._check_zone("EURUSD=X", "EURUSD", {}, _analysis=[a])
    assert res is not None
    assert res["dir"] == "sell"
    assert res["sl"] == round(1.092 / PARAMS["sl_buf"], 5)
    assert res["tp"] == round(1.08 / PARAMS["tp_buf"], 5)
    assert res["tp"] < res["entry"] < res["sl"]
    assert res["extra"]["zone_key"] == "liquidity_pool_above"


def test_zone_rejects_nearby_pool_when_engine_signal_is_neutral():
    a = _analysis(signal="neutral")  # e.g. trend filter opposes the trade
    assert registry._check_zone("EURUSD=X", "EURUSD", {}, _analysis=[a]) is None


def test_zone_rejects_invalid_geometry():
    # Target on the wrong side of entry must not become a "buy".
    a = _analysis(signal="buy", nearest_resistance=1.08)
    assert registry._check_zone("EURUSD=X", "EURUSD", {}, _analysis=[a]) is None
    # No SL buffer parameters -> no invented geometry.
    a = _analysis(signal="buy", params={})
    assert registry._check_zone("TEST=X", "TEST", {}, _analysis=[a]) is None


def test_zone_uses_cached_analysis_without_refetching(monkeypatch):
    from liquidity_desk.trading import strategy

    def boom(*args, **kwargs):
        raise AssertionError("analyze_all must not run when _analysis is passed")

    monkeypatch.setattr(strategy, "analyze_all", boom)
    res = registry._check_zone(
        "EURUSD=X", "EURUSD", {}, _analysis=[_analysis(signal="buy")],
    )
    assert res is not None and res["dir"] == "buy"


def test_zone_crypto_flag_comes_from_params():
    a = _analysis(signal="buy", params={**PARAMS, "crypto": True})
    res = registry._check_zone("BTC-USD", "BTCUSD", {}, _analysis=[a])
    assert res is not None and res["is_crypto"] is True
