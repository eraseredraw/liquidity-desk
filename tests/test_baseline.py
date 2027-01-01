"""Random-baseline harness: same symbols/count/geometry/costs/stop-first, p-value."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

from liquidity_desk.desk import baseline as bl
from liquidity_desk.desk import hypotheses as hyp

ROOT = Path(__file__).resolve().parents[1]


def _ts(year, month, day, hour=0):
    return int(datetime(year, month, day, hour, tzinfo=timezone.utc).timestamp())


def _bar(t, o, h, l, c, v=100.0):
    return {"time": int(t), "open": float(o), "high": float(h),
            "low": float(l), "close": float(c), "volume": float(v)}


def _defn(hid="h_test", **over):
    d = {
        "id": hid, "title": hid, "family": "breakout", "horizon": "swing",
        "tf": "1d", "symbols": ["ALL"], "direction": "both",
        "entry": {"type": "donchian_breakout", "lookback": 5},
        "stop": {"type": "atr_multiple", "k": 1.0, "atr_period": 14},
        "target": {"type": "r_multiple", "r": 1.0},
        "hold_bars": 1, "execution": "market", "filters": {},
        "notes": "test", "registered_at": "2027-01-01",
    }
    d.update(over)
    return d


def _flat_bars(n=20, start=None):
    start = _ts(2025, 1, 1) if start is None else start
    return [_bar(start + i * 86400, 100, 101, 99, 100) for i in range(n)]


def _random_bars(seed, n=300, start=None, base=100.0, vol=0.01, drift=0.001):
    start = _ts(2025, 1, 1) if start is None else start
    rng = np.random.default_rng(seed)
    price = base
    bars = []
    for i in range(n):
        o = price
        c = price * (1.0 + float(rng.normal(drift, vol)))
        hi = max(o, c) * (1.0 + abs(float(rng.normal(0.0, vol * 0.4))))
        lo = min(o, c) * (1.0 - abs(float(rng.normal(0.0, vol * 0.4))))
        bars.append(_bar(start + i * 86400, o, hi, lo, c, 1000.0))
        price = c
    return bars


def _zero_cost(symbol, entry, stop, days, execution="market"):
    return {"cost_r": 0.1, "total_pct": 0.0, "measured": False,
            "source": "test", "cost_model": "custom"}


def test_candidate_outcomes_stop_first_long_and_short():
    bars = _flat_bars(20)
    t0 = bars[0]["time"]
    # bar 20 is the signal bar; bar 21 hits both stop (98) and target (102).
    bars.append(_bar(t0 + 20 * 86400, 100, 101, 99, 100))
    bars.append(_bar(t0 + 21 * 86400, 100, 103, 97, 100))
    bars.append(_bar(t0 + 22 * 86400, 100, 101, 99, 100))
    defn = _defn()
    prep = hyp.prepare_bars(bars, "1d")
    for side in (1, -1):
        outcomes = bl.candidate_outcomes(prep, defn, "EURUSD", side, cost_fn=_zero_cost)
        values = [v for h in outcomes for v in outcomes[h]]
        # stop-first: gross -1R minus 0.1 cost = -1.1R; target-first would be +0.9R
        assert any(abs(v - (-1.1)) < 1e-9 for v in values)
        assert not any(abs(v - 0.9) < 1e-9 for v in values)
        # flat bars time out at close = entry -> gross 0 - cost = -0.1R
        assert any(abs(v - (-0.1)) < 1e-9 for v in values)


def test_random_baseline_p_value_and_determinism():
    bars = _flat_bars(20)
    t0 = bars[0]["time"]
    bars.append(_bar(t0 + 20 * 86400, 100, 101, 99, 100))
    bars.append(_bar(t0 + 21 * 86400, 100, 103, 97, 100))
    defn = _defn()
    prep = hyp.prepare_bars(bars, "1d")
    bars_map = {"EURUSD": prep}
    hi_trade = [{"symbol": "EURUSD", "side": 1, "direction": "long",
                 "signal_bar_time": t0 + 20 * 86400, "net_r": 100.0}]
    lo_trade = [{"symbol": "EURUSD", "side": 1, "direction": "long",
                 "signal_bar_time": t0 + 20 * 86400, "net_r": -100.0}]
    r1 = bl.random_baseline(defn, hi_trade, bars_map, n_variants=49, seed=7,
                            cost_fn=_zero_cost)
    r2 = bl.random_baseline(defn, hi_trade, bars_map, n_variants=49, seed=7,
                            cost_fn=_zero_cost)
    assert r1["p_value"] == r2["p_value"]
    assert r1["random_mean_r"] == r2["random_mean_r"]
    assert r1["n_observed"] == 1
    assert r1["observed_avg_r_net"] == 100.0
    assert len(r1["variant_means"]) == 49
    ge = sum(1 for m in r1["variant_means"] if m >= 100.0 - 1e-12)
    assert r1["p_value"] == round((1 + ge) / 50.0, 6)
    assert r1["p_value"] == round(1 / 50.0, 6)
    assert r1["share_ge"] == 0.0
    assert r1["edge_r"] == round(100.0 - r1["random_mean_r"], 6)
    rlo = bl.random_baseline(defn, lo_trade, bars_map, n_variants=49, seed=7,
                             cost_fn=_zero_cost)
    assert rlo["p_value"] == 1.0
    assert rlo["share_ge"] == 1.0


def test_random_baseline_keeps_symbol_counts_and_hours():
    bars = _random_bars(11, n=120)
    defn = _defn(entry={"type": "donchian_breakout", "lookback": 5}, hold_bars=3)
    prep = hyp.prepare_bars(bars, "1d")
    trades = [
        {"symbol": "EURUSD", "side": 1, "signal_bar_time": bars[30]["time"], "net_r": 0.5},
        {"symbol": "EURUSD", "side": -1, "signal_bar_time": bars[40]["time"], "net_r": -0.2},
        {"symbol": "GBPUSD", "side": 1, "signal_bar_time": bars[50]["time"], "net_r": 0.1},
    ]
    res = bl.random_baseline(defn, trades, {"EURUSD": prep, "GBPUSD": prep},
                             n_variants=25, seed=3)
    assert res["key_counts"]["EURUSD|1|0"] == 1
    assert res["key_counts"]["EURUSD|-1|0"] == 1
    assert res["key_counts"]["GBPUSD|1|0"] == 1
    assert res["p_value"] is not None
    assert res["observed_avg_r_net"] == round((0.5 - 0.2 + 0.1) / 3, 6)


def test_random_baseline_matches_engine_observed_and_no_trades():
    bars = _random_bars(5, n=260)
    defn = _defn(entry={"type": "donchian_breakout", "lookback": 7}, hold_bars=5)
    trades = hyp.backtest_hypothesis(defn, {"EURUSD": bars})
    assert trades
    res = bl.random_baseline(defn, trades, {"EURUSD": bars},
                             n_variants=30, seed=11)
    obs = sum(float(t["net_r"]) for t in trades) / len(trades)
    assert res["observed_avg_r_net"] == round(obs, 6)
    assert res["n_observed"] == len(trades)
    assert res["reason"] is None
    assert 0.0 < res["p_value"] <= 1.0
    # the baseline uses the engine's own trade outcomes: pool contains the observed values
    prep = hyp.prepare_bars(bars, "1d")
    pool = bl.candidate_outcomes(prep, defn, "EURUSD", 1)
    flat = [v for h in pool for v in pool[h]]
    for t in trades[:5]:
        if t.get("side") == 1:
            assert any(abs(v - float(t["net_r"])) < 1e-9 for v in flat)

    empty = bl.random_baseline(defn, [], {"EURUSD": bars}, n_variants=10)
    assert empty["reason"] == "no_observed_trades"
    assert empty["p_value"] is None


def test_fast_cost_fn_matches_engine_cost_model():
    fast = bl._make_fast_cost_fn()
    cases = [
        ("EURUSD", 1.1000, 1.0950, 0.0, "market"),
        ("XAUUSD", 2400.0, 2380.0, 2.5, "market"),
        ("BTCUSD", 60000.0, 58000.0, 1.0, "maker_both"),
        ("DAX", 25000.0, 24800.0, 0.25, "maker_both"),
        ("GBPJPY", 195.0, 194.0, 3.0, "market"),
    ]
    for sym, entry, stop, days, execution in cases:
        expected = hyp.default_trade_cost(sym, entry, stop, days, execution)
        got = fast(sym, entry, stop, days, execution)
        assert got["cost_r"] == pytest.approx(expected["cost_r"], rel=1e-12, abs=1e-12)


def test_run_registry_baseline_wiring(tmp_path):
    src = json.loads((ROOT / "hypotheses" / "d1_donchian10_swing.json").read_text())
    reg = tmp_path / "hypotheses"
    reg.mkdir()
    a = dict(src, id="h_a")
    b = dict(src, id="h_b", entry={"type": "donchian_breakout", "lookback": 5000})
    for d in (a, b):
        (reg / f"{d['id']}.json").write_text(json.dumps(d), encoding="utf-8")
    bars = _random_bars(21, n=220)
    res = bl.run_registry_baseline(
        reg, n_variants=12, seed=5, bars_provider=lambda s, tf: bars,
        funding_provider=lambda s: [])
    assert res["schema"] == bl.BASELINE_SCHEMA
    by_id = {r["hypothesis_id"]: r for r in res["hypotheses"]}
    assert set(by_id) == {"h_a", "h_b"}
    assert by_id["h_a"]["p_value"] is not None
    assert by_id["h_b"]["reason"] == "no_observed_trades"
    assert res["summary"]["total"] == 2
    assert res["summary"]["with_baseline"] == 1
    assert res["summary"]["without_baseline"] == 1
