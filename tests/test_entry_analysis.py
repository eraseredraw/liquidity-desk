"""entry_analysis: point-in-time признаки, train/OOS, FDR, структурные варианты."""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone

import pytest

from liquidity_desk.research import entry_analysis as ea


def _ts(year, month, day, hour=0, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp())


def _bars_15m(n=200, start_ts=None, base=100.0):
    start_ts = start_ts or _ts(2026, 12, 1)
    bars = []
    for i in range(n):
        t = start_ts + i * 900
        drift = 0.02 * i
        o = base + drift
        h = o + 0.5
        lo = o - 0.5
        c = o + (0.1 if i % 3 else -0.1)
        bars.append({"time": t, "open": round(o, 6), "high": round(h, 6),
                     "low": round(lo, 6), "close": round(c, 6), "volume": 100.0})
    return bars


def _bars_d1(n=260, start_ts=None, base=100.0, slope=0.05):
    start_ts = start_ts or _ts(2026, 1, 1)
    bars = []
    for i in range(n):
        t = start_ts + i * 86400
        c = base + slope * i
        bars.append({"time": t, "open": c - 0.1, "high": c + 0.3,
                     "low": c - 0.3, "close": c, "volume": 1000.0})
    return bars


def _write_cache(tmp_path, symbol, tf, bars):
    p = tmp_path / f"{symbol}_{tf}.json"
    p.write_text(json.dumps({"symbol": symbol, "tf": tf, "bars": bars}), encoding="utf-8")
    return p


def _signal(sig_id="sig1", *, rule_id="orb_m15", symbol="EURUSD", tf="15m",
            bar_time=None, direction="long", entry=101.0, stop=99.0, rr=2.0,
            atr=1.0, window=32, r=1.0, gross_r=1.05, cost_r=0.05,
            reason="tp", exit_at=None, mae=-0.2, mfe=2.1):
    if bar_time is None:
        bar_time = _ts(2026, 12, 1, 1, 0)
    step = 900 if tf == "15m" else 86400
    if exit_at is None:
        exit_at = bar_time + step + 4 * step
    return {
        "id": sig_id, "event": "created", "rule_id": rule_id, "symbol": symbol,
        "tf": tf, "direction": direction, "bar_time": bar_time,
        "entry": {"price": entry}, "invalidation": {"price": stop},
        "targets": [{"price": entry + (entry - stop) * rr, "label": "TP1", "r": rr}],
        "rr": rr, "window_bars": window, "context": {"atr": atr, "strategy": rule_id},
        "status": "closed_tp" if reason == "tp" else "closed_sl" if reason == "sl" else "closed_timeout",
        "outcome": {
            "r": r, "gross_r": gross_r, "cost_r": cost_r, "mae_r": mae, "mfe_r": mfe,
            "reason": reason, "exit_at_utc": datetime.fromtimestamp(
                exit_at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "bars_to_target": 4 if reason == "tp" else None,
            "exit_price": entry, "costs_measured": False, "costs_source": "assumption",
        },
        "source": "backtest", "strength": None,
    }


def test_atr_and_ema_series():
    bars = _bars_15m(30)
    atr = ea.atr_series(bars, 14)
    assert atr[12] is None
    assert atr[13] is not None and atr[13] > 0
    ema = ea.ema_series([float(i) for i in range(10)], 5)
    assert ema[3] is None
    assert ema[4] == pytest.approx(2.0)
    assert ema[9] is not None


def test_t_and_fdr_helpers():
    assert ea.t_two_sided_p(0.0, 10) == pytest.approx(1.0)
    assert ea.t_two_sided_p(2.0, 10) == pytest.approx(0.0734, abs=1e-3)
    assert ea.t_two_sided_p(1.96, 1000) == pytest.approx(0.0500, abs=1e-3)
    q = ea.bh_fdr([0.01, 0.04, 0.03, 0.2])
    assert q[0] == pytest.approx(0.04, abs=1e-9)
    assert q[1] == pytest.approx(0.053333, abs=1e-5)
    assert q[2] == pytest.approx(0.053333, abs=1e-5)
    assert q[3] == pytest.approx(0.2, abs=1e-9)
    assert ea.bh_fdr([]) == []


def test_cluster_robust_tests_detect_shift():
    values = []
    ind = []
    clusters = []
    for g in range(8):
        shift = 0.0 if g < 4 else 1.0
        for j in range(2):
            values.append(shift + 0.05 * (g % 4) + 0.01 * j)
            ind.append(0 if g < 4 else 1)
            clusters.append(f"c{g}")
    res = ea.cluster_robust_diff(values, ind, clusters)
    assert res["diff"] == pytest.approx(1.0, abs=1e-9)
    assert res["p"] < 0.05
    assert res["clusters"] == 8
    flat = ea.cluster_robust_diff(values, [1] * len(values), clusters)
    assert flat["p"] == 1.0
    mean_vals = []
    mean_clusters = []
    for g in range(8):
        for j in range(2):
            mean_vals.append(2.0 + 0.01 * g + 0.001 * j)
            mean_clusters.append(f"c{g}")
    mean_res = ea.cluster_robust_mean(mean_vals, mean_clusters)
    assert mean_res["mean"] == pytest.approx(sum(mean_vals) / len(mean_vals))
    assert mean_res["p"] < 0.05


def test_build_features_point_in_time(tmp_path):
    bars15 = _bars_15m(120)
    d1 = _bars_d1(260, slope=0.05)
    _write_cache(tmp_path, "EURUSD", "15m", bars15)
    _write_cache(tmp_path, "EURUSD", "1d", d1)
    bar_time = bars15[60]["time"]
    sig = _signal(bar_time=bar_time, entry=bars15[60]["close"] + 0.1,
                  stop=bars15[60]["close"] - 0.9, atr=1.0, r=1.2, gross_r=1.25)
    store = ea.BarsStore(tmp_path)
    recs = ea.build_features([sig], store)
    assert len(recs) == 1
    rec = recs[0]
    assert rec["hour"] == 15 and rec["dow"] == 1 and rec["session"] == "ny"
    assert rec["atr_pct"] == pytest.approx(1.0 / sig["entry"]["price"] * 100.0, abs=1e-4)
    assert rec["risk_atr"] == pytest.approx(1.0, abs=1e-6)
    assert rec["rr"] == 2.0
    assert rec["d1_trend"] == "up" and rec["d1_align"] == 1
    assert rec["hit"] == 1 and rec["reason"] == "tp"
    assert rec["duration_bars"] == 4.0

    # future bars: радикально другой рынок после входа — признаки не должны меняться
    bars_future = [dict(b) for b in bars15]
    for i in range(61, len(bars_future)):
        bars_future[i]["close"] = 1.0
        bars_future[i]["high"] = 1.1
        bars_future[i]["low"] = 0.9
        bars_future[i]["open"] = 1.0
    _write_cache(tmp_path, "EURUSD", "15m", bars_future)
    # D1: будущие дни после входа обваливаются
    d1_future = [dict(b) for b in d1]
    entry_ts = bar_time + 900
    for b in d1_future:
        if b["time"] + 86400 > entry_ts:
            b["close"] = 1.0
            b["high"] = 1.1
            b["low"] = 0.9
            b["open"] = 1.0
    _write_cache(tmp_path, "EURUSD", "1d", d1_future)
    store2 = ea.BarsStore(tmp_path)
    rec2 = ea.build_features([sig], store2)[0]
    for field in ("hour", "dow", "session", "atr_pct", "atr_pctl", "risk_atr", "rr",
                  "d1_trend", "d1_align", "d1_don_align", "d1_don_pos", "gap_atr",
                  "bar_range_atr"):
        assert rec2[field] == rec[field], field


def test_d1_alignment_short_in_uptrend_is_counter(tmp_path):
    bars15 = _bars_15m(120)
    d1 = _bars_d1(260, slope=0.05)
    _write_cache(tmp_path, "EURUSD", "15m", bars15)
    _write_cache(tmp_path, "EURUSD", "1d", d1)
    bt = bars15[60]["time"]
    sig = _signal(bar_time=bt, direction="short", entry=100.0, stop=101.0, rr=2.0)
    rec = ea.build_features([sig], ea.BarsStore(tmp_path))[0]
    assert rec["d1_trend"] == "up"
    assert rec["d1_align"] == -1
    assert rec["d1_don_align"] in (1, -1)


def test_split_chronological_within_groups():
    recs = []
    for rule in ("r1", "r2"):
        for i in range(10):
            recs.append({"id": f"{rule}_{i}", "rule_id": rule, "symbol": "EURUSD",
                         "tf": "15m", "entry_ts": 1000 + i})
    import random
    shuffled = list(recs)
    random.Random(7).shuffle(shuffled)
    ea.assign_split(shuffled, 0.7)
    for rule in ("r1", "r2"):
        group = sorted([r for r in shuffled if r["rule_id"] == rule],
                       key=lambda r: r["entry_ts"])
        assert [r["split"] for r in group] == ["train"] * 7 + ["oos"] * 3
    ea.assign_split([{"id": "x", "rule_id": "r", "symbol": "S", "tf": "15m",
                      "entry_ts": 1}], 0.7)
    assert recs  # no-op sanity


def test_simulate_stop_first_tp_timeout_and_stops():
    start = _ts(2026, 12, 1)
    bars = [
        {"time": start, "open": 100.0, "high": 100.1, "low": 99.9, "close": 100.0},
        # вход на open 100, стоп 98, цель 104 (2R): бар касается и стопа, и цели -> стоп
        {"time": start + 900, "open": 100.0, "high": 105.0, "low": 97.0, "close": 100.0},
    ]
    sim = ea._simulate(bars, start, 900, 100.0, 98.0, 1, 2.0, 1)
    assert sim["reason"] == "sl" and sim["gross_r"] == pytest.approx(-1.0)
    # цель без стопа
    bars2 = [
        {"time": start, "open": 100.0, "high": 100.1, "low": 99.9, "close": 100.0},
        {"time": start + 900, "open": 100.0, "high": 104.5, "low": 99.5, "close": 104.0},
    ]
    sim2 = ea._simulate(bars2, start, 900, 100.0, 98.0, 1, 2.0, 1)
    assert sim2["reason"] == "tp" and sim2["gross_r"] == pytest.approx(2.0)
    # таймаут: 2 бара окна, цена между уровнями
    bars3 = [
        {"time": start, "open": 100.0, "high": 100.1, "low": 99.9, "close": 100.0},
        {"time": start + 900, "open": 100.0, "high": 101.0, "low": 99.0, "close": 101.0},
        {"time": start + 1800, "open": 101.0, "high": 102.0, "low": 100.0, "close": 101.5},
    ]
    sim3 = ea._simulate(bars3, start, 900, 100.0, 98.0, 1, 2.0, 2)
    assert sim3["reason"] == "timeout"
    assert sim3["gross_r"] == pytest.approx(0.75)
    # stop_mult расширяет риск и цель симметрично
    sim4 = ea._simulate(bars3, start, 900, 100.0, 98.0, 1, 2.0, 2, stop_mult=2.0)
    assert sim4["risk"] == pytest.approx(4.0)
    # BE: после +1R стоп уходит в безубыток и закрывает следующую свечу
    bars5 = [
        {"time": start, "open": 100.0, "high": 100.1, "low": 99.9, "close": 100.0},
        {"time": start + 900, "open": 100.0, "high": 101.2, "low": 99.8, "close": 101.0},
        {"time": start + 1800, "open": 101.0, "high": 101.1, "low": 99.5, "close": 99.6},
    ]
    sim5 = ea._simulate(bars5, start, 900, 100.0, 99.0, 1, 2.0, 3, be_at=1.0)
    assert sim5["reason"] == "be" and sim5["gross_r"] == pytest.approx(0.0)
    # трейлинг: после 1R стоп тащится за MFE - 0.5R
    sim6 = ea._simulate(bars5, start, 900, 100.0, 99.0, 1, 2.0, 3,
                        trail_after=1.0, trail_dist=0.5)
    assert sim6["reason"] == "trail"
    assert sim6["gross_r"] == pytest.approx(0.7, abs=1e-6)


def test_simulate_matches_grader_on_synthetic_signal():
    from liquidity_desk.desk import grader
    start = _ts(2026, 12, 1)
    bars = [
        {"time": start, "open": 100.0, "high": 100.2, "low": 99.8, "close": 100.0},
        {"time": start + 900, "open": 100.5, "high": 101.0, "low": 99.2, "close": 100.8},
        {"time": start + 1800, "open": 100.8, "high": 102.5, "low": 100.6, "close": 102.0},
        {"time": start + 2700, "open": 102.0, "high": 102.2, "low": 101.5, "close": 102.1},
    ]
    sig = _signal(bar_time=start, entry=100.5, stop=99.5, rr=2.0, window=3, atr=1.0)
    sig["status"] = "triggered"
    sig["outcome"] = None
    graded = grader.grade_signal(sig, bars)
    assert graded is not None
    sim = ea._simulate(bars, start, 900, 100.5, 99.5, 1, 2.0, 3)
    cost_params = {"EURUSD": {"spread_pct": 0.00007, "commission_pct": 0.00005,
                              "swap_pct_per_day": 0.00002, "slippage_pct": 0.0}}
    rec = {"symbol": "EURUSD", "entry": 100.5}
    cost = ea._variant_cost(rec, sim["days"], sim["risk"], cost_params, None)
    assert sim["reason"] == graded["outcome"]["reason"]
    assert sim["gross_r"] == pytest.approx(graded["outcome"]["gross_r"], abs=1e-3)
    assert round(sim["gross_r"] - cost, 4) == pytest.approx(graded["outcome"]["r"], abs=1e-3)


def test_maker_cost_factors():
    store = ea.BarsStore("/nonexistent")
    params = ea._cost_params(store)
    btc = params["BTCUSD"]
    assert btc["commission_pct"] == pytest.approx(0.002)
    total = btc["spread_pct"] + btc["commission_pct"] + btc["swap_pct_per_day"]
    saved = btc["commission_pct"] * 0.5
    assert (total - saved) / total == pytest.approx(0.507, abs=0.01)
    rec = {"symbol": "BTCUSD", "entry": 50000.0}
    base = ea._variant_cost(rec, 0.0, 500.0, params, None)
    maker = ea._variant_cost(rec, 0.0, 500.0, params, "maker_entry")
    both = ea._variant_cost(rec, 0.0, 500.0, params, "maker_both")
    assert maker == pytest.approx(base * (total - saved) / total, abs=1e-9)
    assert both == pytest.approx(base * 0.5, abs=1e-6)


def test_resample_bars_drops_incomplete_and_keeps_ohlc():
    bars = _bars_15m(8, start_ts=_ts(2026, 12, 1, 0, 0))
    h1 = ea.resample_bars(bars, 3600)
    assert len(h1) == 2
    assert h1[0]["time"] == _ts(2026, 12, 1, 0, 0)
    assert h1[0]["open"] == bars[0]["open"]
    assert h1[0]["high"] == max(b["high"] for b in bars[:4])
    assert h1[0]["low"] == min(b["low"] for b in bars[:4])
    assert h1[0]["close"] == bars[3]["close"]
    assert h1[0]["volume"] == pytest.approx(sum(b["volume"] for b in bars[:4]))
    h4 = ea.resample_bars(bars, 14400)
    assert len(h4) == 0  # неполный 4h-бакет отбрасывается


def test_analyze_end_to_end_small(tmp_path):
    bars15 = _bars_15m(400)
    d1 = _bars_d1(260, slope=0.05)
    _write_cache(tmp_path, "EURUSD", "15m", bars15)
    _write_cache(tmp_path, "EURUSD", "1d", d1)
    signals = []
    for i in range(40):
        idx = 100 + i * 5
        bt = bars15[idx]["time"]
        entry = bars15[idx + 1]["open"]
        win = i % 2 == 0
        signals.append(_signal(
            sig_id=f"sig_{i}", rule_id="orb_m15" if i % 2 else "ema_pullback_m15",
            bar_time=bt, entry=entry, stop=entry - 1.0, rr=2.0, atr=1.0,
            r=2.0 if win else -1.0, gross_r=2.05 if win else -0.95, cost_r=0.05,
            reason="tp" if win else "sl", exit_at=bt + 900 + (4 if win else 6) * 900,
        ))
    journal_path = tmp_path / "journal.jsonl"
    journal_path.write_text("\n".join(json.dumps(s) for s in signals) + "\n",
                            encoding="utf-8")
    res = ea.analyze(journal_path=journal_path, bars_dir=tmp_path,
                     resamples=40, include_htf=False)
    assert res["schema_version"] == ea.SCHEMA_VERSION
    assert res["inputs"]["closed_signals"] == 40
    assert res["overall"]["all"]["n"] == 40
    assert res["settings"]["trial_count"]["total"] > 0
    assert "hypotheses" in res and isinstance(res["hypotheses"], list)
    assert res["costs"]["avg_cost_r"] is not None
    assert res["structural"]["base_resim"]["reproduction_checked"] == 40
    json.dumps(res, ensure_ascii=False)


def test_gate_verdict_rejects_negative_and_accepts_strict_pass():
    strict = ea._gate_verdict(
        train_n=200, oos_n=100, train_avg=0.2, oos_avg=0.15, oos_ci_low=0.05,
        train_q=0.01, delta_train=0.2, delta_oos=0.15,
        stability={"both_halves_positive": True, "loo_symbols_positive": True},
    )
    assert strict["verdict"] == "внедрять"
    weak = ea._gate_verdict(
        train_n=40, oos_n=20, train_avg=0.1, oos_avg=0.05, oos_ci_low=-0.05,
        train_q=0.4, delta_train=0.1, delta_oos=0.05,
        stability={"both_halves_positive": False, "loo_symbols_positive": False},
    )
    assert weak["verdict"] == "отклонить"
    negative = ea._gate_verdict(
        train_n=200, oos_n=100, train_avg=-0.1, oos_avg=-0.05, oos_ci_low=-0.1,
        train_q=0.01, delta_train=-0.1, delta_oos=-0.05,
        stability={"both_halves_positive": False, "loo_symbols_positive": False},
    )
    assert negative["verdict"] == "отклонить"
