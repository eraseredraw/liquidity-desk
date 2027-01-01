"""Deterministic offline tests for M15 entry-point research strategies."""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.m15_strategies as m15  # noqa: E402

BASE = datetime(2026, 12, 1, 7, 0, tzinfo=timezone.utc).timestamp()


def bar(idx, o, h, lo, c, start=BASE):
    return {"time": start + idx * 900, "open": o, "high": h, "low": lo, "close": c}


def test_orb_buy_breakout_enters_next_open_and_hits_target():
    bars = [
        bar(0, 100, 101, 99, 100),
        bar(1, 100, 100.5, 99.5, 100.2),
        bar(2, 100.2, 102.5, 100.2, 102.2),
        bar(3, 102.2, 103.0, 101.5, 102.8),
        bar(4, 102.8, 108.7, 102.0, 108.5),
    ]
    events = m15.orb_m15(bars, session_start_utc="07:00", tp_r=2.0)
    assert len(events) == 1
    ev = events[0]
    assert ev["side"] == 1 and ev["signal_bar"] == 2 and ev["entry_bar"] == 3
    assert ev["stop"] == 99.0 and ev["range_high"] == 101.0
    trades = m15.evaluate_events(bars, events)
    assert len(trades) == 1
    t = trades[0]
    assert t["entry"] == 102.2 and t["exit_reason"] == "target"
    assert t["gross_r"] == 2.0 and t["bars_held"] == 2


def test_orb_sell_breakout_and_no_signal_without_exact_open_bar():
    bars = [
        bar(0, 100, 101, 99, 100),
        bar(1, 100, 100.5, 99.5, 100),
        bar(2, 99.8, 99.9, 97.5, 97.8),
        bar(3, 97.8, 98.2, 97.0, 97.5),
        bar(4, 97.5, 97.8, 91.0, 91.5),
    ]
    events = m15.orb_m15(bars, session_start_utc="07:00", tp_r=2.0)
    assert len(events) == 1 and events[0]["side"] == -1
    assert events[0]["stop"] == 101.0
    t = m15.evaluate_events(bars, events)[0]
    assert t["exit_reason"] == "target" and t["gross_r"] == 2.0

    shifted = [bar(i + 1, 100, 101, 99, 100) for i in range(4)]
    assert m15.orb_m15(shifted, session_start_utc="07:00") == []


def test_liquidity_sweep_bullish_and_bearish_reclaim():
    flat = [bar(i, 100, 101, 99, 100) for i in range(20)]
    bullish = flat + [
        bar(20, 100, 100.5, 98.5, 99.5),
        bar(21, 99.5, 100.5, 99.2, 100.2),
        bar(22, 100.2, 102.2, 100.0, 101.8),
    ]
    events = m15.liquidity_sweep_m15(bullish, lookback=20, atr_period=14)
    assert len(events) == 1
    ev = events[0]
    assert ev["side"] == 1 and ev["signal_bar"] == 20 and ev["entry_bar"] == 21
    assert ev["stop"] < 98.5 and ev["swept_level"] == 99.0
    t = m15.evaluate_events(bullish, events)[0]
    assert t["exit_reason"] == "target" and t["gross_r"] == 2.0

    bearish = flat + [
        bar(20, 100, 101.5, 99.5, 100.5),
        bar(21, 100.5, 100.8, 99.5, 99.8),
        bar(22, 99.8, 100.0, 98.0, 98.2),
    ]
    events = m15.liquidity_sweep_m15(bearish, lookback=20, atr_period=14)
    assert len(events) == 1 and events[0]["side"] == -1
    assert events[0]["stop"] > 101.5


def test_liquidity_sweep_requires_reclaim_and_meaningful_depth():
    flat = [bar(i, 100, 101, 99, 100) for i in range(20)]
    no_reclaim = flat + [bar(20, 100, 100.5, 98.5, 98.9), bar(21, 98.9, 99, 98, 98.5)]
    assert m15.liquidity_sweep_m15(no_reclaim, lookback=20) == []
    tiny = flat + [bar(20, 100, 100.5, 98.95, 99.5), bar(21, 99.5, 100, 99, 99.8)]
    assert m15.liquidity_sweep_m15(tiny, lookback=20, min_sweep_atr=0.1) == []


def _bos_bars():
    return [
        bar(0, 99.5, 100.0, 99.0, 99.5),
        bar(1, 99.5, 100.2, 99.2, 100.0),
        bar(2, 100.0, 100.5, 99.8, 100.2),
        bar(3, 100.2, 100.4, 99.6, 99.8),
        bar(4, 99.8, 100.0, 99.4, 99.6),
        bar(5, 99.6, 99.8, 98.5, 99.0),
        bar(6, 99.0, 99.6, 98.8, 99.2),
        bar(7, 99.2, 100.0, 99.0, 99.8),
        bar(8, 99.9, 102.0, 99.9, 101.8),
        bar(9, 101.5, 101.6, 99.85, 100.2),
        bar(10, 100.2, 103.0, 100.0, 102.5),
        bar(11, 102.5, 104.0, 102.0, 103.8),
    ]


def test_bos_fvg_retest_enters_after_retest_and_hits_target():
    bars = _bos_bars()
    events = m15.bos_fvg_retest_m15(bars, swing_k=2, atr_period=3,
                                    min_break_atr=0.1, retest_window=12)
    assert len(events) == 1
    ev = events[0]
    assert ev["side"] == 1 and ev["signal_bar"] == 9 and ev["entry_bar"] == 10
    assert ev["fvg_bottom"] == 99.6 and ev["fvg_top"] == 99.9
    assert ev["stop"] < 98.5 and ev["swing_level"] == 100.5
    t = m15.evaluate_events(bars, events)[0]
    assert t["exit_reason"] == "target" and t["gross_r"] == 2.0


def test_bos_fvg_requires_gap_and_invalidation_cancels_setup():
    no_gap = _bos_bars()
    no_gap[8] = bar(8, 99.5, 102.0, 99.5, 101.8)
    assert m15.bos_fvg_retest_m15(no_gap, swing_k=2, atr_period=3) == []

    invalid = _bos_bars()
    invalid[9] = bar(9, 101.5, 101.6, 99.3, 99.4)
    assert m15.bos_fvg_retest_m15(invalid, swing_k=2, atr_period=3) == []


def test_bos_fvg_prefix_is_stable_when_future_bars_are_appended():
    bars = _bos_bars()
    events = m15.bos_fvg_retest_m15(bars, swing_k=2, atr_period=3)
    truncated = m15.bos_fvg_retest_m15(bars[:11], swing_k=2, atr_period=3)
    assert truncated == events


def test_ema_pullback_finds_trend_continuation_and_does_not_look_ahead():
    bars = []
    price = 100.0
    for i in range(12):
        bars.append(bar(i, price, price + 0.8, price - 0.2, price + 0.5))
        price += 0.5
    bars.append(bar(12, 105.0, 106.2, 104.0, 106.0))
    bars.append(bar(13, 106.0, 107.0, 105.5, 106.8))
    events = m15.ema_pullback_m15(bars, fast=3, slow=5, atr_period=3,
                                  touch_atr=0.5, cooldown_bars=0)
    assert events and all(e["side"] == 1 for e in events)
    ev = events[0]
    assert ev["entry_bar"] == ev["signal_bar"] + 1
    assert ev["stop"] < bars[ev["signal_bar"]]["low"]
    earlier = m15.ema_pullback_m15(bars[:ev["entry_bar"] + 1], fast=3, slow=5,
                                   atr_period=3, touch_atr=0.5, cooldown_bars=0)
    assert earlier[0] == ev


def test_evaluator_stop_wins_tie_and_costs_are_subtracted():
    bars = [bar(0, 100, 101, 99, 100), bar(1, 100, 105, 95, 100)]
    ev = {"strategy": "test", "side": 1, "signal_bar": 0, "entry_bar": 1,
          "stop": 98.0, "tp_r": 2.0}
    t = m15.evaluate_events(bars, [ev], cost_r=0.1)[0]
    assert t["exit_reason"] == "stop" and t["gross_r"] == -1.0
    assert t["net_r"] == -1.1 and t["cost_r"] == 0.1
    assert t["mfe_r"] == 2.5 and t["mae_r"] == 2.5


def test_evaluator_time_exit_and_summary_metrics():
    bars = [
        bar(0, 100, 100.5, 99.5, 100),
        bar(1, 100, 100.5, 99.8, 100.2),
        bar(2, 100.2, 100.8, 100.0, 100.5),
    ]
    ev = {"strategy": "test", "side": 1, "signal_bar": 0, "entry_bar": 1,
          "stop": 98.0, "tp_r": 2.0}
    trades = m15.evaluate_events(bars, [ev], max_hold_bars=2)
    assert trades[0]["exit_reason"] == "time" and trades[0]["exit"] == 100.5
    summary = m15.summarize(trades)
    assert summary["n"] == 1 and summary["win_rate_pct"] == 100.0
    assert summary["profit_factor"] is None and summary["max_drawdown_r"] == 0.0
    empty = m15.summarize([])
    assert empty["n"] == 0 and empty["win_rate_pct"] is None


def test_backtest_all_and_validation_errors():
    bars = [bar(i, 100, 101, 99, 100) for i in range(30)]
    out = m15.backtest_all(bars)
    assert set(out) == set(m15.STRATEGIES)
    for res in out.values():
        assert res["read_only"] is True
        assert res["production_change_allowed"] is False
        assert res["costs"]["measured"] is False
        assert res["summary"]["n"] == len(res["trades"])
    with pytest.raises(ValueError):
        m15.backtest(bars, "does_not_exist")
    with pytest.raises(ValueError):
        m15._clean_rows([bar(0, 100, 101, 99, 100), bar(0, 100, 101, 99, 100)])
    with pytest.raises(ValueError):
        m15._clean_rows([{"time": 1, "open": 100, "high": 99, "low": 98, "close": 100}])


def test_intraday_projection_reports_impulse_and_atr_envelope():
    bars = []
    price = 100.0
    for i in range(12):
        bars.append(bar(i, price, price + 0.8, price - 0.2, price + 0.5))
        price += 0.5
    out = m15.intraday_projection(bars, atr_period=3, fast=3, slow=5,
                                  lookback=5, horizon_bars=4)
    assert out["status"] == "ok" and out["read_only"] is True
    assert out["production_change_allowed"] is False
    assert out["trend"] == "up" and out["impulse_atr"] > 0
    er = out["expected_range"]
    assert er["horizon_bars"] == 4 and er["move"] > 0
    assert er["low"] < out["close"] < er["high"]
    assert out["recent_range"]["low"] <= out["close"] <= out["recent_range"]["high"]
    short = m15.intraday_projection(bars[:3], atr_period=3, fast=3, slow=5,
                                    lookback=5)
    assert short["status"] == "insufficient_data" and short["required_bars"] == 6
    with pytest.raises(ValueError):
        m15.intraday_projection(bars, fast=5, slow=3)



def _day_start():
    return datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc).timestamp()


def _session_raid_bars():
    day0 = _day_start()
    bars = []
    for k in range(28):
        hi = 101.0 if k % 2 == 0 else 100.6
        lo = 99.0 if k % 2 == 1 else 99.4
        bars.append({"time": day0 + k * 900, "open": 100.0, "high": hi,
                     "low": lo, "close": 100.0, "volume": 100.0})
    bars.append({"time": day0 + 7 * 3600, "open": 100.2, "high": 101.8,
                 "low": 100.1, "close": 100.6, "volume": 150.0})
    bars.append({"time": day0 + 7 * 3600 + 900, "open": 100.6, "high": 100.7,
                 "low": 98.5, "close": 98.8, "volume": 120.0})
    bars.append({"time": day0 + 7 * 3600 + 1800, "open": 98.8, "high": 99.0,
                 "low": 96.0, "close": 96.5, "volume": 120.0})
    return bars


def test_session_extreme_raid_high_raid_short_and_prefix_stable():
    bars = _session_raid_bars()
    events = m15.session_extreme_raid(bars, atr_period=14)
    assert len(events) == 1
    ev = events[0]
    assert ev["side"] == -1 and ev["signal_bar"] == 28 and ev["entry_bar"] == 29
    assert ev["session_high"] == 101.0 and ev["session_low"] == 99.0
    assert ev["raid_extreme"] == 101.8 and ev["stop"] > 101.8
    assert ev["window_bars"] == 20
    trades = m15.evaluate_events(bars, events)
    assert len(trades) == 1
    t = trades[0]
    assert t["entry"] == 100.6 and t["exit_reason"] == "target"
    assert t["gross_r"] == 1.5
    assert m15.session_extreme_raid(bars[:28], atr_period=14) == []
    assert m15.session_extreme_raid(bars[:29], atr_period=14) == events
    truncated = m15.session_extreme_raid(bars[:30], atr_period=14)
    assert truncated == events


def test_session_extreme_raid_low_raid_long_and_requires_asia_bars():
    day0 = _day_start()
    bars = [{"time": day0 + k * 900, "open": 100.0,
             "high": 101.0 if k % 2 == 0 else 100.6,
             "low": 99.0 if k % 2 == 1 else 99.4,
             "close": 100.0, "volume": 100.0} for k in range(28)]
    bars.append({"time": day0 + 7 * 3600, "open": 99.8, "high": 99.9,
                 "low": 98.2, "close": 99.6, "volume": 150.0})
    bars.append({"time": day0 + 7 * 3600 + 900, "open": 99.6, "high": 101.5,
                 "low": 99.4, "close": 101.2, "volume": 120.0})
    bars.append({"time": day0 + 7 * 3600 + 1800, "open": 101.2, "high": 103.5,
                 "low": 101.0, "close": 103.0, "volume": 120.0})
    events = m15.session_extreme_raid(bars, atr_period=14)
    assert len(events) == 1 and events[0]["side"] == 1
    assert events[0]["stop"] < 98.2
    t = m15.evaluate_events(bars, events)[0]
    assert t["exit_reason"] == "target" and t["gross_r"] == 1.5
    assert m15.session_extreme_raid(bars, atr_period=14, min_asia_bars=29) == []
    with pytest.raises(ValueError):
        m15.session_extreme_raid(bars, asia_end_utc="08:00",
                                 london_start_utc="07:00")


def _equal_level_bars():
    day0 = _day_start()
    rows = [
        (100.0, 100.5, 99.5, 100.0),
        (100.0, 100.5, 99.5, 100.0),
        (100.0, 100.5, 99.5, 100.0),
        (100.0, 100.5, 99.5, 100.0),
        (100.5, 102.0, 100.0, 101.0),
        (101.0, 101.0, 100.5, 100.8),
        (100.8, 100.8, 100.4, 100.6),
        (100.8, 101.0, 100.5, 100.8),
        (100.9, 102.05, 100.0, 101.0),
        (101.0, 101.0, 100.5, 100.8),
        (100.8, 100.8, 100.4, 100.6),
        (101.0, 102.5, 100.5, 101.5),
        (101.5, 101.6, 99.0, 99.2),
        (99.2, 99.4, 97.5, 97.8),
    ]
    return [{"time": day0 + i * 900, "open": o, "high": h, "low": lo,
             "close": c, "volume": 100.0}
            for i, (o, h, lo, c) in enumerate(rows)]


def test_equal_highs_lows_sweep_detects_sweep_and_is_prefix_stable():
    bars = _equal_level_bars()
    events = m15.equal_highs_lows_sweep(bars, swing_k=2, atr_period=3,
                                        eq_tol_atr=0.1, cooldown_bars=0)
    assert len(events) == 1
    ev = events[0]
    assert ev["side"] == -1 and ev["signal_bar"] == 11 and ev["entry_bar"] == 12
    assert ev["equal_level"] == 102.05 and ev["stop"] > 102.5
    assert ev["window_bars"] == 24
    trades = m15.evaluate_events(bars, events)
    assert trades[0]["entry"] == 101.5
    assert trades[0]["exit_reason"] == "target"
    assert trades[0]["gross_r"] == 1.5
    assert m15.equal_highs_lows_sweep(bars[:11], swing_k=2, atr_period=3,
                                      eq_tol_atr=0.1, cooldown_bars=0) == []
    assert m15.equal_highs_lows_sweep(bars[:12], swing_k=2, atr_period=3,
                                      eq_tol_atr=0.1, cooldown_bars=0) == events
    assert m15.equal_highs_lows_sweep(bars[:13], swing_k=2, atr_period=3,
                                      eq_tol_atr=0.1, cooldown_bars=0) == events
    with pytest.raises(ValueError):
        m15.equal_highs_lows_sweep(bars, swing_k=0)


def _vwap_bars(volume=10.0):
    day0 = _day_start() + 7 * 3600
    bars = [{"time": day0 + i * 900, "open": 100.0, "high": 100.2,
             "low": 99.8, "close": 100.0, "volume": volume}
            for i in range(31)]
    bars.append({"time": day0 + 31 * 900, "open": 100.2, "high": 100.6,
                 "low": 99.0, "close": 100.5, "volume": volume})
    bars.append({"time": day0 + 32 * 900, "open": 100.5, "high": 102.0,
                 "low": 100.3, "close": 101.8, "volume": volume})
    bars.append({"time": day0 + 33 * 900, "open": 101.8, "high": 103.5,
                 "low": 101.5, "close": 103.0, "volume": volume})
    return bars


def test_vwap_reclaim_long_and_volume_gate():
    bars = _vwap_bars()
    events = m15.vwap_reclaim(bars, atr_period=3, anchor_utc="07:00")
    assert len(events) == 1
    ev = events[0]
    assert ev["side"] == 1 and ev["signal_bar"] == 31 and ev["entry_bar"] == 32
    assert ev["vwap"] > 99.0 and ev["stop"] < 99.0
    assert ev["window_bars"] == 24
    trades = m15.evaluate_events(bars, events)
    assert trades[0]["entry"] == 100.5
    assert trades[0]["exit_reason"] == "target"
    assert trades[0]["gross_r"] == 1.5
    assert m15.vwap_reclaim(bars[:31], atr_period=3, anchor_utc="07:00") == []
    assert m15.vwap_reclaim(bars[:32], atr_period=3, anchor_utc="07:00") == events
    assert m15.vwap_reclaim(bars[:33], atr_period=3, anchor_utc="07:00") == events
    zero_vol = _vwap_bars(volume=0.0)
    assert m15.vwap_reclaim(zero_vol, atr_period=3, anchor_utc="07:00") == []


def test_new_strategies_registered_in_bench():
    assert {"session_extreme_raid", "equal_highs_lows_sweep",
            "vwap_reclaim"} <= set(m15.STRATEGIES)
    for name in ("session_extreme_raid", "equal_highs_lows_sweep",
                 "vwap_reclaim"):
        assert name not in m15.SWEEP_GRIDS
        res = m15.backtest(_session_raid_bars(), name)
        assert res["read_only"] is True
        assert res["params"]["tp_r"] == 1.5


def _orb_days(days=20):
    bars = []
    for day in range(days):
        start = BASE + day * 86400
        bars.extend([
            bar(0, 100, 101, 99, 100, start=start),
            bar(1, 100, 100.5, 99.5, 100.2, start=start),
            bar(2, 100.2, 102.5, 100.2, 102.2, start=start),
            bar(3, 102.2, 103.0, 101.5, 102.8, start=start),
            bar(4, 102.8, 108.7, 102.0, 108.5, start=start),
        ])
    return bars


def test_sweep_selects_on_train_and_reports_oos_trades():
    bars = _orb_days()
    out = m15.sweep(bars, "orb_m15", {"tp_r": [1.5, 2.0]},
                    train_frac=0.7, cost_r=0.05, min_trades=1)
    assert out["read_only"] is True and out["production_change_allowed"] is False
    assert out["split_bar"] == 70
    assert out["selected"] is not None
    assert out["selected"]["params"]["tp_r"] in (1.5, 2.0)
    assert out["selected"]["train"]["n"] >= 1
    assert out["selected"]["test"]["n"] >= 1
    assert all(t["signal_bar"] >= out["split_bar"]
               for t in out["selected"]["test_trades"])
    assert all(t["cost_r"] == 0.05 for t in out["selected"]["test_trades"])
    assert out["costs"]["measured"] is False


def test_sweep_no_eligible_params_and_validation():
    flat = [bar(i, 100, 100.1, 99.9, 100) for i in range(40)]
    out = m15.sweep(flat, "orb_m15", {"tp_r": [2.0]}, min_trades=20)
    assert out["selected"] is None and "min_trades" in out["reason"]
    with pytest.raises(ValueError):
        m15.sweep(flat, "nope")
    with pytest.raises(ValueError):
        m15.sweep(flat, "orb_m15", train_frac=0.05)
    with pytest.raises(ValueError):
        m15.sweep(flat[:10], "orb_m15")


def test_walk_forward_selects_on_expanding_train_and_reports_folds():
    bars = _orb_days()
    out = m15.walk_forward(bars, "orb_m15", {"tp_r": [1.5, 2.0]}, folds=2,
                           initial_train_frac=0.4, cost_r=0.05, min_trades=1)
    assert out["read_only"] is True and out["production_change_allowed"] is False
    assert out["folds"] == 2 and out["initial_train_bars"] == 40
    assert len(out["fold_results"]) == 2
    assert out["fold_results"][0]["train_end_bar"] == 40
    assert out["fold_results"][0]["test_end_bar"] == 70
    assert out["fold_results"][1]["train_end_bar"] == 70
    assert out["fold_results"][1]["test_end_bar"] == 100
    total = 0
    for fold in out["fold_results"]:
        assert fold["selected"] is not None
        assert fold["selected"]["params"]["tp_r"] in (1.5, 2.0)
        assert fold["selected"]["train"]["n"] >= 1
        assert all(fold["train_end_bar"] <= t["entry_bar"] < fold["test_end_bar"]
                   for t in fold["test_trades"])
        assert all(t["cost_r"] == 0.05 for t in fold["test_trades"])
        total += len(fold["test_trades"])
    assert out["summary"]["n"] == total
    assert out["selected_folds"] == 2 and out["costs"]["measured"] is False
    assert "HOLDOUT" in out["note"]


def test_walk_forward_validation_and_no_eligible_params():
    flat = [bar(i, 100, 100.1, 99.9, 100) for i in range(100)]
    out = m15.walk_forward(flat, "orb_m15", {"tp_r": [2.0]}, folds=2,
                           initial_train_frac=0.4, min_trades=20)
    assert out["summary"]["n"] == 0 and out["selected_folds"] == 0
    assert out["positive_folds"] == 0
    assert all(f["selected"] is None and "min_trades" in f["reason"]
               for f in out["fold_results"])
    with pytest.raises(ValueError):
        m15.walk_forward(flat, "nope")
    with pytest.raises(ValueError):
        m15.walk_forward(flat, "orb_m15", folds=1)
    with pytest.raises(ValueError):
        m15.walk_forward(flat, "orb_m15", folds=11)
    with pytest.raises(ValueError):
        m15.walk_forward(flat, "orb_m15", initial_train_frac=0.05)
    with pytest.raises(ValueError):
        m15.walk_forward(flat[:20], "orb_m15")


def test_cli_walk_forward_json_and_csv(tmp_path):
    import json

    data = tmp_path / "bars.json"
    data.write_text(json.dumps(_orb_days()), encoding="utf-8")
    out_csv = tmp_path / "wf.csv"
    rc = m15.main(["--data", str(data), "--strategy", "orb_m15",
                   "--walk-forward", "--folds", "2", "--min-trades", "1",
                   "--out-trades", str(out_csv)])
    assert rc == 0 and out_csv.exists()
    text = out_csv.read_text(encoding="utf-8")
    assert "net_r" in text and "exit_reason" in text and "orb_m15" in text
    with pytest.raises(SystemExit):
        m15.main(["--data", str(data), "--strategy", "orb_m15",
                  "--sweep", "--walk-forward"])


def test_cli_sweep_exports_test_trades_csv(tmp_path):
    import json

    data = tmp_path / "bars.json"
    data.write_text(json.dumps(_orb_days()), encoding="utf-8")
    out_csv = tmp_path / "trades.csv"
    rc = m15.main(["--data", str(data), "--strategy", "orb_m15", "--sweep",
                   "--min-trades", "1", "--out-trades", str(out_csv)])
    assert rc == 0 and out_csv.exists()
    text = out_csv.read_text(encoding="utf-8")
    assert "net_r" in text and "exit_reason" in text and "orb_m15" in text




def _last_bar_cases():
    flat20 = [bar(i, 100, 101, 99, 100) for i in range(20)]
    ema_bars = []
    price = 100.0
    for i in range(12):
        ema_bars.append(bar(i, price, price + 0.8, price - 0.2, price + 0.5))
        price += 0.5
    ema_bars.append(bar(12, 105.0, 106.2, 104.0, 106.0))
    return [
        ("orb_m15", m15.orb_m15,
         {"session_start_utc": "07:00", "tp_r": 2.0},
         [bar(0, 100, 101, 99, 100), bar(1, 100, 100.5, 99.5, 100.2),
          bar(2, 100.2, 102.5, 100.2, 102.2)], 1, False),
        ("liquidity_sweep_m15", m15.liquidity_sweep_m15,
         {"lookback": 20, "atr_period": 14},
         flat20 + [bar(20, 100, 100.5, 98.5, 99.5)], 1, False),
        ("bos_fvg_retest_m15", m15.bos_fvg_retest_m15,
         {"swing_k": 2, "atr_period": 3, "min_break_atr": 0.1, "retest_window": 12},
         _bos_bars()[:10], 1, False),
        ("ema_pullback_m15", m15.ema_pullback_m15,
         {"fast": 3, "slow": 5, "atr_period": 3, "touch_atr": 0.5,
          "cooldown_bars": 0}, ema_bars, 1, False),
        ("session_extreme_raid", m15.session_extreme_raid, {"atr_period": 14},
         _session_raid_bars()[:29], -1, True),
        ("equal_highs_lows_sweep", m15.equal_highs_lows_sweep,
         {"swing_k": 2, "atr_period": 3, "eq_tol_atr": 0.1, "cooldown_bars": 0},
         _equal_level_bars()[:12], -1, True),
        ("vwap_reclaim", m15.vwap_reclaim,
         {"atr_period": 3, "anchor_utc": "07:00"},
         _vwap_bars()[:32], 1, True),
    ]


def test_all_m15_detectors_signal_on_last_closed_bar_without_lookahead():
    for rule_id, fn, kwargs, bars, side, default_has in _last_bar_cases():
        default_events = fn(bars, **kwargs)
        assert fn(bars, allow_last=False, **kwargs) == default_events, rule_id
        events = fn(bars, allow_last=True, **kwargs)
        last = [e for e in events if e["signal_bar"] == len(bars) - 1]
        assert len(last) == 1, rule_id
        ev = last[0]
        assert ev["side"] == side, rule_id
        assert ev["entry_bar"] == len(bars), rule_id
        assert ev["stop"] > 0 and ev["tp_r"] > 0, rule_id
        if default_has:
            assert any(e["signal_bar"] == len(bars) - 1
                       for e in default_events), rule_id
        else:
            assert not any(e["signal_bar"] == len(bars) - 1
                           for e in default_events), rule_id
        future = [{"time": bars[-1]["time"] + k * 900, "open": 1.0,
                   "high": 2.0, "low": 0.5, "close": 1.5, "volume": 100.0}
                  for k in range(1, 6)]
        extended = fn(list(bars) + future, allow_last=True, **kwargs)
        assert [e for e in extended if e["signal_bar"] == len(bars) - 1] == [ev], rule_id


def test_all_m15_detectors_allow_last_does_not_invent_signals():
    day0 = _day_start()
    flat = [{"time": day0 + k * 900, "open": 100.0, "high": 100.5,
             "low": 99.5, "close": 100.0, "volume": 100.0}
            for k in range(300)]
    for rule_id, fn, kwargs, *_ in _last_bar_cases():
        events = fn(flat, allow_last=True, **kwargs)
        assert not any(e["signal_bar"] == len(flat) - 1 for e in events), rule_id


def test_backfill_default_ignores_last_bar_event():
    from liquidity_desk.desk import backfill
    start = BASE - 62 * 900
    bars = [{"time": start + i * 900, "open": 100.0, "high": 100.4,
             "low": 99.6, "close": 100.0, "volume": 100.0} for i in range(60)]
    bars.append({"time": start + 60 * 900, "open": 100.0, "high": 100.8,
                 "low": 99.4, "close": 100.2, "volume": 100.0})
    bars.append({"time": start + 61 * 900, "open": 100.2, "high": 101.6,
                 "low": 100.1, "close": 101.4, "volume": 100.0})
    assert m15.orb_m15(bars) == []
    sigs, skipped = backfill.generate_m15_signals("BTCUSD", bars, rules=("orb_m15",))
    assert sigs == [] and skipped == 0
