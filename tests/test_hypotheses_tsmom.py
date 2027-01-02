"""TSMOM H1 pre-registered primitives: tsmom signal, vol-scaling, no-target exit."""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from liquidity_desk.desk import baseline as bl
from liquidity_desk.desk import hypotheses as hyp


def _ts(year, month, day):
    return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp())


def _defn(**over):
    d = {
        "id": "h1_tsmom_test",
        "title": "TSMOM test",
        "family": "momentum",
        "horizon": "intraday",
        "tf": "1h",
        "symbols": ["ALL"],
        "direction": "both",
        "entry": {"type": "tsmom", "lookback": 24},
        "stop": {"type": "atr_multiple", "k": 1.5, "atr_period": 14},
        "target": {"type": "none"},
        "hold_bars": 24,
        "execution": "market",
        "filters": {"session": None, "vol_bucket": None, "trend": None,
                    "hour_utc": None, "dow": None},
        "vol_scaling": {"vol_target": 0.10, "ewma_com": 60, "cap": 2.0},
        "notes": "test pre-registered TSMOM H1",
        "registered_at": "2027-01-02",
    }
    d.update(over)
    return d


def _series_bars(n=200, *, drift=0.001, vol=0.002, seed=1, start=None):
    start = _ts(2025, 1, 1) if start is None else start
    rng = np.random.default_rng(seed)
    price = 100.0
    bars = []
    for i in range(n):
        o = price
        r = drift + float(rng.normal(0.0, vol))
        c = o * math.exp(r)
        hi = max(o, c) * (1.0 + abs(float(rng.normal(0.0, vol * 0.3))))
        lo = min(o, c) * (1.0 - abs(float(rng.normal(0.0, vol * 0.3))))
        bars.append({"time": start + i * 3600, "open": o, "high": hi,
                     "low": lo, "close": c, "volume": 100.0})
        price = c
    return bars


def _validate(d):
    return hyp.validate_hypothesis(d, filename=f"{d['id']}.json")


def test_tsmom_validation_requires_vol_scaling_and_params():
    assert _validate(_defn()) == []
    no_vs = _defn()
    no_vs.pop("vol_scaling")
    errs = _validate(no_vs)
    assert any("vol_scaling" in e for e in errs)
    assert any("lookback" in e for e in _validate(_defn(entry={"type": "tsmom", "lookback": 1})))
    assert any("lookback" in e for e in _validate(_defn(entry={"type": "tsmom", "lookback": 501})))
    for bad in (
        {"vol_target": 0.0, "ewma_com": 60, "cap": 2.0},
        {"vol_target": 0.10, "ewma_com": 1, "cap": 2.0},
        {"vol_target": 0.10, "ewma_com": 60, "cap": 0.0},
        {"vol_target": 0.10, "ewma_com": 60, "cap": 2.0, "extra": 1},
    ):
        assert _validate(_defn(vol_scaling=bad)), bad
    other = _defn(id="h1_other", entry={"type": "momentum_continuation", "lookback": 5})
    assert any("vol_scaling" in e for e in _validate(other))
    other.pop("vol_scaling")
    assert _validate(other) == []
    # target none is valid; other target specs still validate as before
    assert _validate(_defn(target={"type": "none"})) == []


def test_tsmom_signal_sign_and_vol_warmup():
    up = _series_bars(180, drift=0.003, vol=0.001, seed=2)
    down = _series_bars(180, drift=-0.003, vol=0.001, seed=3)
    d = _defn(entry={"type": "tsmom", "lookback": 24})
    prep_up = hyp.prepare_bars(up, "1h")
    prep_down = hyp.prepare_bars(down, "1h")
    w_up = hyp._vol_scale_series(prep_up, d)
    assert w_up is not None and len(w_up) == prep_up["n"]
    # EWMA(COM=60, min_periods=60) warmup: no signal/weight before index 60
    assert not (w_up[:60] > 0).any()
    assert (w_up[60:] > 0).all()
    for i in range(60, prep_up["n"]):
        assert hyp.signal_at(prep_up, d, i) == 1
        assert hyp.signal_at(prep_down, d, i) == -1
    flat = hyp.prepare_bars(_series_bars(120, drift=0.0, vol=0.0, seed=4), "1h")
    d_flat = _defn(entry={"type": "tsmom", "lookback": 24})
    # zero volatility -> no tradable weight, hence no signal
    w_flat = hyp._vol_scale_series(flat, d_flat)
    assert w_flat is not None and not (w_flat > 0).any()
    assert all(hyp.signal_at(flat, d_flat, i) == 0 for i in range(flat["n"]))


def test_vol_scale_formula_matches_ewma_and_cap():
    bars = _series_bars(200, drift=0.0002, vol=0.001, seed=5)
    d = _defn(vol_scaling={"vol_target": 0.10, "ewma_com": 60, "cap": 2.0})
    prep = hyp.prepare_bars(bars, "1h")
    w = hyp._vol_scale_series(prep, d)
    c = prep["c"]
    lr = np.log(c[1:] / c[:-1])
    sq = pd.Series(np.concatenate([[np.nan], lr ** 2]))
    var = sq.ewm(com=60, adjust=False, min_periods=60).mean().to_numpy()
    vol_ann = np.sqrt(var * (365.0 * 24.0))
    for i in (60, 90, 150, 199):
        expected = min(0.10 / vol_ann[i], 2.0)
        assert w[i] == pytest.approx(expected, rel=1e-12)
    # low-vol series hits the 2x cap; a high-vol series gets a smaller weight
    low = hyp.prepare_bars(_series_bars(200, drift=0.0, vol=0.0005, seed=6), "1h")
    high = hyp.prepare_bars(_series_bars(200, drift=0.0, vol=0.02, seed=7), "1h")
    w_low = hyp._vol_scale_series(low, d)
    w_high = hyp._vol_scale_series(high, d)
    assert w_low[150] == pytest.approx(2.0, abs=1e-12)
    assert 0.0 < w_high[150] < 2.0
    assert w_high[150] < w_low[150]
    # parameters are part of the cache key
    d_other = _defn(vol_scaling={"vol_target": 0.05, "ewma_com": 60, "cap": 2.0})
    w_other = hyp._vol_scale_series(prep, d_other)
    assert w_other is not None and w_other[100] != pytest.approx(w[100])


def test_target_none_exits_only_stop_or_timeout():
    bars = _series_bars(120, drift=0.002, vol=0.001, seed=8)
    d = _defn(target={"type": "none"}, stop={"type": "atr_multiple", "k": 1.5, "atr_period": 14})
    prep = hyp.prepare_bars(bars, "1h")
    i = 80
    entry = float(prep["o"][i + 1])
    geo = hyp.compute_geometry(prep, d, i, 1, entry)
    assert geo is not None
    assert math.isfinite(geo["target"])
    assert geo["target"] > entry
    # timeout exit with no target hit
    ex = hyp._simulate_exit(prep, 1, geo["stop"], geo["target"], i + 1, 24,
                            entry=entry)
    assert ex["reason"] in {"timeout", "stop"}
    assert ex["exit_index"] <= i + 24
    # a huge favourable move still does not hit the non-binding target
    ex2 = hyp._simulate_exit(prep, 1, geo["stop"], geo["target"], i + 1, 5,
                             entry=entry)
    assert ex2["reason"] != "target"
    assert ex2["reason"] != "gap_target"


def test_tsmom_trade_vol_scaling_and_baseline_compatibility():
    bars = _series_bars(260, drift=0.0005, vol=0.003, seed=9)
    d = _defn(entry={"type": "tsmom", "lookback": 24}, hold_bars=24,
              vol_scaling={"vol_target": 0.10, "ewma_com": 60, "cap": 2.0})
    prep = hyp.prepare_bars(bars, "1h")
    res = hyp.run_symbol(d, "EURUSD", prep, cost_fn=lambda *a, **k: {"cost_r": 0.05})
    trades = res["trades"]
    assert trades, "TSMOM should trade on a trending synthetic series"
    w = hyp._vol_scale_series(prep, d)
    for tr in trades[:10]:
        sig_idx = int(np.searchsorted(prep["times"], int(tr["signal_bar_time"])))
        weight = float(w[sig_idx])
        assert 0.0 < weight <= 2.0
        unscaled_gross = (float(tr["exit_price"]) - float(tr["entry"])) * int(tr["side"]) / float(tr["risk_dist"])
        assert tr["gross_r"] == pytest.approx(round(unscaled_gross * weight, 4), abs=2e-4)
        assert tr["cost_r"] == pytest.approx(round(0.05 * weight, 4), abs=2e-4)
        assert tr["net_r"] == pytest.approx(round(tr["gross_r"] - tr["cost_r"], 4), abs=2e-4)
        assert tr["exit_reason"] in {"stop", "timeout", "gap_stop", "end_of_data"}
    # random baseline works on the same TSMOM definition and skips vol warmup bars
    out = bl.candidate_outcomes(prep, d, "EURUSD", 1, cost_fn=lambda *a, **k: {"cost_r": 0.05})
    pool = [v for h in out for v in out[h]]
    assert pool and all(math.isfinite(v) for v in pool)
    base = bl.random_baseline(d, trades, {"EURUSD": prep}, n_variants=20, seed=3,
                              cost_fn=lambda *a, **k: {"cost_r": 0.05})
    assert base["reason"] is None
    assert base["p_value"] is not None
    assert base["n_observed"] == len(trades)
    assert len(base["variant_means"]) == 20
    # early warmup bars cannot enter the random pool: n bars - warmup
    assert max(base["pool_sizes"].values()) <= prep["n"] - 60


def test_tsmom_point_in_time_truncation():
    bars = _series_bars(220, drift=0.0004, vol=0.003, seed=10)
    d = _defn(entry={"type": "tsmom", "lookback": 24})
    full = hyp.prepare_bars(bars, "1h")
    w_full = hyp._vol_scale_series(full, d)
    sig_full = [hyp.signal_at(full, d, i) for i in range(full["n"])]
    for cut in (120, 160, 200):
        pre = hyp.prepare_bars(bars[:cut], "1h")
        w_pre = hyp._vol_scale_series(pre, d)
        sig_pre = [hyp.signal_at(pre, d, i) for i in range(pre["n"])]
        assert sig_pre == sig_full[:cut]
        assert np.allclose(w_pre, w_full[:cut], equal_nan=True)
