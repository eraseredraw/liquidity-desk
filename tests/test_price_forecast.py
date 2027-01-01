"""price_forecast: point-in-time карта цены, касания, аналоги, калибровка."""
from __future__ import annotations

import json
import math
import random
from datetime import datetime, timezone

import numpy as np
import pytest

from liquidity_desk.research import price_forecast as pf


def _ts(year, month, day, hour=0, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp())


def _rand_bars(n=400, tf="1d", seed=7, start_ts=None, base=100.0, vol=0.01):
    rng = random.Random(seed)
    step = pf.TF_SECONDS[tf]
    start_ts = start_ts or _ts(2024, 1, 1)
    bars = []
    price = base
    for i in range(n):
        drift = rng.gauss(0.0, vol)
        o = price
        c = max(0.01, o * (1.0 + drift))
        hi = max(o, c) * (1.0 + abs(rng.gauss(0.0, vol * 0.4)))
        lo = min(o, c) * (1.0 - abs(rng.gauss(0.0, vol * 0.4)))
        bars.append({
            "time": start_ts + i * step,
            "open": round(o, 6), "high": round(hi, 6),
            "low": round(lo, 6), "close": round(c, 6), "volume": 100.0,
        })
        price = c
    return bars


def _trend_bars(n=320, tf="1d", seed=3, start_ts=None, base=100.0):
    """Регулярная пила с трендом: детерминированные экстремумы для проверок."""
    rng = random.Random(seed)
    step = pf.TF_SECONDS[tf]
    start_ts = start_ts or _ts(2024, 1, 1)
    bars = []
    price = base
    for i in range(n):
        wave = math.sin(i / 7.0) * 0.6 + (0.03 if i % 2 else -0.03)
        c = max(1.0, price * (1.0 + wave * 0.01 + rng.gauss(0.0, 0.002)))
        hi = max(price, c) + 0.25
        lo = min(price, c) - 0.25
        bars.append({
            "time": start_ts + i * step,
            "open": price, "high": hi, "low": lo, "close": c, "volume": 50.0,
        })
        price = c
    return bars


# ── базовые хелперы ─────────────────────────────────────────────────────────
def test_wilson_interval_bounds():
    ci0 = pf.wilson_interval(0, 20)
    assert ci0[0] == 0.0
    assert 0.10 < ci0[1] < 0.20
    ci20 = pf.wilson_interval(20, 20)
    assert ci20[1] == 1.0
    assert 0.80 < ci20[0] < 0.90
    ci10 = pf.wilson_interval(10, 20)
    assert ci10[0] < 0.5 < ci10[1]
    assert pf.wilson_interval(0, 0) is None


def test_bh_fdr_known_values():
    pvals = [0.001, 0.01, 0.04, 0.5, None]
    q = pf.bh_fdr(pvals, q=0.05)
    assert q[4] is None
    assert q[0] == pytest.approx(0.004, rel=1e-6)
    assert q[1] == pytest.approx(0.02, rel=1e-6)
    assert q[2] == pytest.approx(0.0533333333, rel=1e-6)
    assert q[3] == pytest.approx(0.5, rel=1e-6)


def test_atr_series_known():
    high = np.array([10.0, 11.0, 12.0, 11.0])
    low = np.array([9.0, 10.0, 11.0, 9.0])
    close = np.array([9.5, 10.5, 11.5, 10.0])
    atr = pf.atr_series(high, low, close, period=2)
    assert math.isnan(atr[0])
    tr = [1.0, max(1.0, 1.5, 1.5), max(1.0, 1.5, 1.5), max(2.0, 0.5, 2.5)]
    assert atr[1] == pytest.approx((tr[0] + tr[1]) / 2)
    assert atr[2] == pytest.approx((tr[1] + tr[2]) / 2)
    assert atr[3] == pytest.approx((tr[2] + tr[3]) / 2)


def test_forward_stats_exact():
    close = np.array([100.0, 101.0, 99.0, 102.0, 103.0])
    high = np.array([100.5, 101.5, 100.0, 102.5, 104.0])
    low = np.array([99.5, 100.0, 98.0, 101.0, 102.0])
    fs = pf.forward_stats(high, low, close, horizon=2)
    assert len(fs["fwd_ret"]) == 3
    assert fs["fwd_ret"][0] == pytest.approx(99.0 / 100.0 - 1.0)
    assert fs["fwd_ret"][1] == pytest.approx(102.0 / 101.0 - 1.0)
    assert fs["up_max"][0] == pytest.approx(101.5 / 100.0 - 1.0)
    assert fs["dn_min"][0] == pytest.approx(98.0 / 100.0 - 1.0)
    assert fs["up_max"][2] == pytest.approx(104.0 / 99.0 - 1.0)
    assert fs["dn_min"][2] == pytest.approx(101.0 / 99.0 - 1.0)


def test_corridor_quantiles_and_price_mapping():
    fwd = np.array([-0.02, -0.01, 0.0, 0.01, 0.02])
    up = np.array([0.0, 0.01, 0.02, 0.03, 0.04])
    dn = np.array([-0.04, -0.03, -0.02, -0.01, 0.0])
    corr = pf._corridor(fwd, up, dn, close_i=100.0, atr_i=1.0)
    assert corr["n"] == 5
    assert corr["price_quantiles"]["p05"] == pytest.approx(98.2)
    assert corr["price_quantiles"]["p20"] == pytest.approx(98.8)
    assert corr["price_quantiles"]["p50"] == pytest.approx(100.0)
    assert corr["price_quantiles"]["p80"] == pytest.approx(101.2)
    assert corr["price_quantiles"]["p95"] == pytest.approx(101.8)
    assert corr["max_up_quantiles"]["p50"] == pytest.approx(0.02)
    assert corr["max_up_quantiles"]["p95"] == pytest.approx(0.038)
    assert corr["max_dn_quantiles"]["p05"] == pytest.approx(-0.038)
    assert corr["mean_abs_move_atr"] == pytest.approx(0.012)
    assert pf._corridor(np.array([]), np.array([]), np.array([]), 100.0, 1.0) is None


def test_level_probabilities_exact():
    fwd = np.array([0.03, 0.01, -0.02, -0.05])
    up = np.array([0.04, 0.02, 0.01, 0.0])
    dn = np.array([-0.01, -0.01, -0.03, -0.06])
    analog_idx = np.array([0, 1, 2])
    base_idx = np.array([0, 1, 2, 3])
    lv_up = {"price": 102.0, "kind": "k", "source": "atr"}
    out = pf._level_probabilities(lv_up, 100.0, 1.0, fwd, up, dn, analog_idx, base_idx)
    assert out["side"] == "above"
    assert out["analog"]["n"] == 3
    assert out["analog"]["touched"] == 2
    assert out["analog"]["p_touch"] == pytest.approx(2 / 3)
    assert out["analog"]["closed_beyond"] == 1
    assert out["analog"]["p_close_beyond"] == pytest.approx(1 / 3)
    assert out["analog"]["p_close_beyond_given_touch"] == pytest.approx(0.5)
    assert out["analog"]["p_touch_ci95"] == pytest.approx(pf.wilson_interval(2, 3))
    assert out["base"]["n"] == 4
    assert out["base"]["touched"] == 2
    assert out["lift_touch"] == pytest.approx(2 / 3 - 0.5)
    assert out["reliable"] is False
    assert "мало данных" in out["note"]

    lv_dn = {"price": 97.0, "kind": "k", "source": "atr"}
    out_dn = pf._level_probabilities(lv_dn, 100.0, 1.0, fwd, up, dn, analog_idx, base_idx)
    assert out_dn["side"] == "below"
    assert out_dn["analog"]["touched"] == 1
    assert out_dn["analog"]["p_touch"] == pytest.approx(1 / 3)
    assert out_dn["analog"]["closed_beyond"] == 0
    assert out_dn["base"]["closed_beyond"] == 1
    assert out_dn["distance_atr"] == pytest.approx(-3.0)


def test_reliability_known_probability():
    obs = np.array([1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    pred = np.full(10, 0.3)
    rel = pf._reliability(pred, obs)
    assert rel["ece"] == pytest.approx(0.0)
    assert len(rel["bins"]) == 1
    assert rel["bins"][0]["n"] == 10
    assert rel["bins"][0]["mean_pred"] == pytest.approx(0.3)
    assert rel["bins"][0]["mean_obs"] == pytest.approx(0.3)
    merged = pf._merge_reliability([rel, rel])
    assert merged["bins"][0]["n"] == 20
    assert merged["ece"] == pytest.approx(0.0)


def test_reliability_and_metrics():
    obs = np.array([1.0, 1.0, 0.0, 0.0])
    perfect = obs.copy()
    m = pf._metrics(perfect, np.full(4, 0.5), obs)
    assert m["brier_analog"] == 0.0
    assert m["bss"] == pytest.approx(1.0)
    rel = m["reliability_analog"]
    assert rel["ece"] == pytest.approx(0.0)
    same = pf._metrics(np.full(4, 0.5), np.full(4, 0.5), obs)
    assert same["bss"] == pytest.approx(0.0)
    worse = pf._metrics(np.full(4, 0.5), np.array([0.9, 0.9, 0.1, 0.1]), obs)
    assert worse["bss"] < 0
    boot = pf._bootstrap_bss(perfect, np.full(4, 0.5), obs, resamples=50, seed=1)
    assert boot["ci95"][0] == pytest.approx(1.0)
    assert boot["p_value"] < 0.05
    assert pf._logloss(np.array([0.9]), np.array([1.0])) < 0.2


# ── point-in-time / анти-утечка ─────────────────────────────────────────────
def test_features_and_atr_truncation_invariant():
    bars = _rand_bars(300, "1d", seed=11)
    arr = pf._arrays(bars)
    atr = pf.atr_series(arr["high"], arr["low"], arr["close"])
    feat = pf.feature_matrix(arr["high"], arr["low"], arr["close"], atr,
                             times=arr["time"], tf_seconds=86400)
    cut = 220
    arr2 = pf._arrays(bars[:cut + 1])
    atr2 = pf.atr_series(arr2["high"], arr2["low"], arr2["close"])
    feat2 = pf.feature_matrix(arr2["high"], arr2["low"], arr2["close"], atr2,
                              times=arr2["time"], tf_seconds=86400)
    assert np.allclose(atr[:cut + 1], atr2, equal_nan=True)
    assert np.allclose(feat[:cut + 1], feat2, equal_nan=True)
    fs_full = pf.forward_stats(arr["high"], arr["low"], arr["close"], 5)
    fs_cut = pf.forward_stats(arr2["high"], arr2["low"], arr2["close"], 5)
    m = cut - 5 + 1
    assert np.allclose(fs_full["fwd_ret"][:m], fs_cut["fwd_ret"])
    assert np.allclose(fs_full["up_max"][:m], fs_cut["up_max"])
    assert np.allclose(fs_full["dn_min"][:m], fs_cut["dn_min"])


def test_analogs_never_use_unclosed_future():
    bars = _rand_bars(320, "1d", seed=13)
    arr = pf._arrays(bars)
    atr = pf.atr_series(arr["high"], arr["low"], arr["close"])
    feat = pf.feature_matrix(arr["high"], arr["low"], arr["close"], atr,
                             times=arr["time"], tf_seconds=86400)
    i = 250
    horizon = 5
    idx, _ = pf._nearest_analogs(feat, i, horizon, 20)
    assert len(idx) == 20
    assert int(idx.max()) <= i - horizon
    assert int(idx.min()) >= pf.MIN_HISTORY
    base_idx = pf._base_indices(i, horizon)
    assert int(base_idx.max()) <= i - horizon
    assert np.all(np.diff(base_idx) == horizon)


def test_map_truncation_identical():
    bars = _rand_bars(320, "1d", seed=17)
    cut = 260
    full = pf.build_map("TEST", "1d", bars, asof_index=cut)
    truncated = pf.build_map("TEST", "1d", bars[:cut + 1])
    assert full["status"] == "ok"
    assert json.dumps(full, sort_keys=True) == json.dumps(truncated, sort_keys=True)
    # будущие бары после asof не влияют даже при передаче полного массива
    changed = [dict(b) for b in bars]
    for b in changed[cut + 1:]:
        b["high"] *= 5.0
        b["low"] *= 0.2
        b["close"] *= 3.0
    full_changed = pf.build_map("TEST", "1d", changed, asof_index=cut)
    assert json.dumps(full["levels"], sort_keys=True) == json.dumps(
        full_changed["levels"], sort_keys=True)
    assert json.dumps(full["corridor"], sort_keys=True) == json.dumps(
        full_changed["corridor"], sort_keys=True)


def test_map_structure_and_levels():
    bars = _trend_bars(360, "1h", seed=5)
    mp = pf.build_map("TEST", "1h", bars)
    assert mp["status"] == "ok" and mp["sufficient"] is True
    assert mp["schema"] == pf.SCHEMA_VERSION
    assert mp["horizon_bars"] == pf.DEFAULT_HORIZON["1h"]
    assert mp["last_close"] > 0 and mp["atr"] > 0
    assert set(mp["features"]) == set(pf.feature_names("1h"))
    assert all(math.isfinite(v) for v in mp["features"].values())
    analogs = mp["analogs"]
    assert analogs["n"] == pf.K_ANALOGS
    assert len(analogs["dates"]) == analogs["n"]
    assert analogs["n_candidates"] >= pf.K_ANALOGS
    corr = mp["corridor"]["analog"]
    assert corr["n"] == pf.K_ANALOGS
    pq = corr["price_quantiles"]
    assert pq["p05"] <= pq["p20"] <= pq["p25"] <= pq["p50"] <= pq["p75"] <= pq["p80"] <= pq["p95"]
    assert corr["max_up_quantiles"]["p50"] >= 0
    assert corr["max_dn_quantiles"]["p50"] <= 0
    assert mp["corridor"]["base"]["n"] >= 10
    levels = mp["levels"]
    assert len(levels) >= 8
    prices = [lv["price"] for lv in levels]
    assert prices == sorted(prices)
    for lv in levels:
        assert lv["side"] in ("above", "below")
        assert (lv["distance_atr"] > 0) == (lv["side"] == "above")
        assert lv["analog"]["n"] == pf.K_ANALOGS
        assert 0.0 <= lv["analog"]["p_touch"] <= 1.0
        assert 0.0 <= lv["base"]["p_touch"] <= 1.0
        assert lv["analog"]["p_touch_ci95"][0] <= lv["analog"]["p_touch"]
        assert lv["analog"]["p_touch"] <= lv["analog"]["p_touch_ci95"][1]
        assert lv["analog"]["p_close_beyond"] <= lv["analog"]["p_touch"] + 1e-12
    assert any(lv["source"] == "atr" for lv in levels)
    assert any(lv["source"] == "day" for lv in levels)
    assert any(lv["source"] == "asia" for lv in levels)
    assert any(lv["source"] == "round" for lv in levels)
    above = [lv for lv in levels if lv["side"] == "above"]
    below = [lv for lv in levels if lv["side"] == "below"]
    for key in ("analog", "base"):
        probs_up = [lv[key]["p_touch"] for lv in above]
        assert probs_up == sorted(probs_up, reverse=True)
        probs_dn = [lv[key]["p_touch"] for lv in reversed(below)]
        assert probs_dn == sorted(probs_dn, reverse=True)
    oc = mp["analog_outcomes"]
    assert oc["n"] == pf.K_ANALOGS
    assert oc["up"] + oc["down"] + oc["flat"] == oc["n"]
    assert oc["p_up"] + oc["p_down"] == pytest.approx(1.0)
    assert oc["q25_move_atr"] <= oc["median_move_atr"] <= oc["q75_move_atr"]
    assert oc["p_up_ci95"][0] <= oc["p_up"] <= oc["p_up_ci95"][1]
    assert "похожих ситуаций" in oc["summary"]
    assert oc["peak_high_bar"]["median"] >= 1
    assert oc["trough_low_bar"]["median"] >= 1
    assert oc["bars_to_up_1atr"]["p_hit"] == pytest.approx(
        oc["bars_to_up_1atr"]["hit"] / oc["n"])
    assert 0.0 <= oc["reversal"]["share"] <= 1.0
    assert mp["caveats"] and any("аналоги" in c for c in mp["caveats"])


def test_build_levels_includes_swings_asia_and_round():
    n = 80
    bars = []
    start = _ts(2024, 3, 4)
    for i in range(n):
        h, l, c = 101.0, 99.0, 100.0
        if i == 30:
            h = 112.0
        if i == 40:
            h = 105.0
        if i == 50:
            l = 95.0
        if i == 60:
            h = 110.0
        if i == 70:
            l = 90.0
        bars.append({"time": start + i * 3600, "open": 100.0, "high": h,
                     "low": l, "close": c, "volume": 1.0})
    arr = pf._arrays(bars)
    atr = pf.atr_series(arr["high"], arr["low"], arr["close"])
    i = n - 1
    levels = pf._build_levels(arr["high"], arr["low"], arr["close"], arr["time"],
                              3600, i, float(arr["close"][i]), float(atr[i]))
    kinds = {(lv["source"], lv["kind"]) for lv in levels}
    assert ("swing", "swing_high") in kinds
    assert ("swing", "swing_low") in kinds
    swing_high = [lv["price"] for lv in levels if lv["kind"] == "swing_high"]
    swing_low = [lv["price"] for lv in levels if lv["kind"] == "swing_low"]
    assert 105.0 in swing_high
    assert 95.0 in swing_low
    assert any(lv["source"] == "asia" for lv in levels)
    assert any(lv["source"] == "round" for lv in levels)
    assert any(lv["source"] == "day" for lv in levels)


def test_map_insufficient_data():
    bars = _rand_bars(40, "1d", seed=19)
    mp = pf.build_map("TEST", "1d", bars)
    assert mp["status"] == "insufficient"
    assert mp["sufficient"] is False
    assert "мало данных" in mp["note"]


def test_map_bad_tf_raises():
    with pytest.raises(ValueError):
        pf.build_map("TEST", "5m", _rand_bars(10, "1d"))


# ── калибровка ──────────────────────────────────────────────────────────────
def test_calibrate_structure_and_split():
    bars = _rand_bars(700, "1d", seed=23)
    res = pf.calibrate(bars, "1d", horizon=5, resamples=60, seed=5, symbol="TEST")
    assert res["status"] == "ok"
    assert res["n_eval"] == res["n_eval_train"] + res["n_eval_oos"]
    assert res["n_eval_oos"] >= pf.MIN_OOS_N
    assert res["eval_start"] < res["eval_oos_start"] < res["eval_end"]
    for e in pf.EVENTS:
        ev = res["events"][e]
        assert ev["status"] == "ok"
        assert ev["n_eval"] == res["n_eval"]
        assert ev["all"]["n"] == res["n_eval"]
        assert ev["train"]["n"] + ev["oos"]["n"] == ev["n_eval"]
        assert 0.0 <= ev["all"]["brier_analog"] <= 1.0
        assert 0.0 <= ev["all"]["brier_base"] <= 1.0
        assert ev["bootstrap_oos"]["ci95"][0] <= ev["bootstrap_oos"]["ci95"][1]
        assert 0.0 < ev["bootstrap_oos"]["p_value"] <= 1.0
        assert ev["verdict"] in (
            "аналоги лучше базы (OOS)", "аналоги хуже базы (OOS)",
            "не отличаются от базы (OOS)", "мало данных",
        )
        rel = ev["oos"]["reliability_analog"]
        assert rel["ece"] is None or 0.0 <= rel["ece"] <= 1.0
        if rel["bins"]:
            assert sum(b["n"] for b in rel["bins"]) == ev["n_eval_oos"]
    cov = res["corridor_coverage"]
    assert cov["n"] == res["n_eval"]
    assert 0.0 <= cov["analog_90"] <= 1.0
    assert 0.0 <= cov["base_90"] <= 1.0
    assert cov["analog_width_90_atr"] > 0


def _ar_bars(n=1500, phi=0.9, seed=1, vol=0.01):
    rng = random.Random(seed)
    start = _ts(2018, 1, 1)
    bars = []
    price = 100.0
    r = 0.0
    for i in range(n):
        r = phi * r + rng.gauss(0.0, vol)
        o = price
        c = max(1.0, o * math.exp(r))
        hi = max(o, c) * (1.0 + abs(rng.gauss(0.0, vol * 0.3)))
        lo = min(o, c) * (1.0 - abs(rng.gauss(0.0, vol * 0.3)))
        bars.append({"time": start + i * 86400, "open": o, "high": hi,
                     "low": lo, "close": c, "volume": 1.0})
        price = c
    return bars


def test_calibrate_detects_synthetic_persistence():
    bars = _ar_bars(1500, phi=0.9, seed=3)
    res = pf.calibrate(bars, "1d", horizon=5, resamples=80, seed=1, symbol="SYN")
    assert res["status"] == "ok"
    better = [e for e, ev in res["events"].items()
              if ev["status"] == "ok" and ev["verdict"] == "аналоги лучше базы (OOS)"]
    assert len(better) >= 1
    for e in better:
        ev = res["events"][e]
        assert ev["oos"]["bss"] > 0
        assert ev["bootstrap_oos"]["ci95"][0] > 0


def test_calibrate_insufficient():
    res = pf.calibrate(_rand_bars(80, "1d", seed=29), "1d", horizon=5, resamples=20)
    assert res["status"] == "insufficient"
    assert "мало данных" in res["note"]


def test_calibrate_predictions_point_in_time():
    bars = _rand_bars(500, "1d", seed=31)
    horizon = 5
    arr = pf._arrays(bars)
    atr = pf.atr_series(arr["high"], arr["low"], arr["close"])
    feat = pf.feature_matrix(arr["high"], arr["low"], arr["close"], atr,
                             times=arr["time"], tf_seconds=86400)
    i = 350
    idx_full, dist_full = pf._nearest_analogs(feat, i, horizon, 20)
    bars2 = bars[:i + 1]
    arr2 = pf._arrays(bars2)
    atr2 = pf.atr_series(arr2["high"], arr2["low"], arr2["close"])
    feat2 = pf.feature_matrix(arr2["high"], arr2["low"], arr2["close"], atr2,
                              times=arr2["time"], tf_seconds=86400)
    idx_cut, dist_cut = pf._nearest_analogs(feat2, i, horizon, 20)
    assert np.array_equal(idx_full, idx_cut)
    assert np.allclose(dist_full, dist_cut)


def test_calibrate_symbols_fdr_and_pooled(tmp_path):
    bars = _rand_bars(700, "1d", seed=37)
    for sym in ("EURUSD", "GBPUSD"):
        payload = {"schema": "hyp_bars_v1", "symbol": sym, "tf": "1d",
                   "source": "test", "fetched_at": 1798761600.0,
                   "rows": bars, "hygiene": {}}
        (tmp_path / f"{sym}_1d.json").write_text(json.dumps(payload), encoding="utf-8")
    now = bars[-1]["time"] + 3 * 86400
    res = pf.calibrate_symbols(["EURUSD", "GBPUSD"], "1d", horizon=5, resamples=40,
                               seed=3, allow_network=False, cache_dir=tmp_path, now=now)
    assert res["schema"] == pf.CALIB_SCHEMA
    assert res["cells_tested"] == len(pf.EVENTS) * 2
    assert set(res["fdr"]) == {f"{s}:{e}" for s in ("EURUSD", "GBPUSD") for e in pf.EVENTS}
    for e in pf.EVENTS:
        assert res["pooled"][e]["status"] == "ok"
        assert res["pooled"][e]["n_eval"] == 2 * res["symbols"]["EURUSD"]["n_eval"]
        assert 0 <= res["pooled"][e]["symbols_bss_oos_positive"] <= 2
    assert res["verdict"]
    assert res["caveats"]


def test_map_symbol_from_cache(tmp_path):
    bars = _trend_bars(300, "1d", seed=41)
    payload = {"schema": "hyp_bars_v1", "symbol": "EURUSD", "tf": "1d",
               "source": "test", "fetched_at": 1798761600.0,
               "rows": bars, "hygiene": {}}
    (tmp_path / "EURUSD_1d.json").write_text(json.dumps(payload), encoding="utf-8")
    now = bars[-1]["time"] + 3 * 86400
    mp = pf.map_symbol("EURUSD", "1d", allow_network=False, cache_dir=tmp_path, now=now)
    assert mp["status"] == "ok"
    assert mp["symbol"] == "EURUSD"
    assert mp["origin"] == "cache"
    assert mp["source"] == "test"


def test_cli_map_and_calibrate(tmp_path, capsys, monkeypatch):
    bars = _rand_bars(500, "1d", seed=43)
    payload = {"schema": "hyp_bars_v1", "symbol": "EURUSD", "tf": "1d",
               "source": "test", "fetched_at": 1798761600.0,
               "rows": bars, "hygiene": {}}
    (tmp_path / "EURUSD_1d.json").write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv("LD_HYP_CACHE_DIR", str(tmp_path))
    out_map = tmp_path / "map.json"
    log_path = tmp_path / "run.log"
    rc = pf.main(["--symbol", "EURUSD", "--tf", "1d", "--out", str(out_map),
                  "--log", str(log_path)])
    assert rc == 0
    printed = capsys.readouterr().out
    assert "EURUSD 1d" in printed and "уровни" in printed
    assert "что было дальше" in printed
    log_text = log_path.read_text(encoding="utf-8")
    assert "map 1d start" in log_text and "map 1d done" in log_text
    blob = json.loads(out_map.read_text(encoding="utf-8"))
    assert blob["schema"] == pf.SCHEMA_VERSION
    assert blob["symbols"]["EURUSD"]["status"] == "ok"

    out_cal = tmp_path / "calib.json"
    rc = pf.main(["--calibrate", "--symbol", "EURUSD", "--tf", "1d",
                  "--resamples", "30", "--out", str(out_cal), "--json"])
    assert rc == 0
    cal = json.loads(capsys.readouterr().out)
    assert cal["schema"] == pf.CALIB_SCHEMA
    assert cal["symbols"]["EURUSD"]["status"] == "ok"
    assert out_cal.is_file()
