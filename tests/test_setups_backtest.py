"""Tests for setups_backtest.py (F4, E2): event-driven backtest, costs,
70/30 + walk-forward, Wilson/bootstrap/kill, B&H, multiple testing."""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.setups as setups
import liquidity_desk.trading.setups_backtest as sb
import liquidity_desk.core.signals_log as sl


def _h1_df():
    rows = []
    idx = pd.date_range("2025-01-01", periods=40, freq="1h", tz="UTC")
    for i in range(40):
        if i < 30:
            o = h = 101.0
            hi, lo, c = 102.0, 100.0, 101.0
        elif i == 30:
            o, hi, lo, c = 101.0, 101.0, 94.5, 95.0
        elif i == 31:
            o, hi, lo, c = 95.0, 95.5, 93.0, 93.0
        elif i == 32:
            o, hi, lo, c = 93.0, 93.5, 90.0, 90.5
        else:
            o = hi = lo = c = 90.5
        rows.append({"open": o, "high": hi, "low": lo, "close": c})
    return pd.DataFrame(rows, index=idx)


def _m5_df():
    from tests.test_setups import _long_reversal_df
    base = _long_reversal_df().astype(float)
    flat = pd.DataFrame({"open": [101.0] * 20, "high": [102.0] * 20,
                         "low": [100.0] * 20, "close": [101.0] * 20})
    entry = pd.DataFrame({"open": [105.0], "high": [106.0], "low": [104.0],
                          "close": [105.0]})
    target = pd.DataFrame({"open": [105.0], "high": [120.0], "low": [105.0],
                           "close": [118.0]})
    df = pd.concat([flat, base, entry, target], ignore_index=True)
    df.index = pd.date_range("2025-01-01", periods=len(df), freq="5min", tz="UTC")
    return df


def test_simulate_exit_conservative_sl_first():
    # both SL and TP inside one bar -> loss (conservative)
    bars = [{"high": 110.0, "low": 90.0, "close": 100.0}]
    out = sb.simulate_exit("long", 100.0, 95.0, 105.0, bars, 10)
    assert out["result"] == "loss" and out["exit_price"] == 95.0
    out_short = sb.simulate_exit("short", 100.0, 105.0, 95.0, bars, 10)
    assert out_short["result"] == "loss" and out_short["exit_price"] == 105.0


def test_simulate_exit_win_and_flat():
    bars = [{"high": 104.0, "low": 99.0, "close": 103.0},
            {"high": 106.0, "low": 102.0, "close": 105.0}]
    out = sb.simulate_exit("long", 100.0, 95.0, 105.0, bars, 10)
    assert out == {"result": "win", "exit_price": 105.0, "bars_held": 2}
    flat = sb.simulate_exit("long", 100.0, 90.0, 120.0, bars, 2)
    assert flat["result"] == "flat" and flat["exit_price"] == 105.0
    assert sb.simulate_exit("long", 100.0, 90.0, 120.0, [], 2)["bars_held"] == 0


def test_trade_record_gross_and_net_separated():
    setup = {"setup": "breakout", "side": "long", "sl": 95.0, "tp": 110.0}
    rec = sb.trade_record("EURUSD", setup, 100.0,
                          {"result": "win", "exit_price": 110.0, "bars_held": 24},
                          entry_ts="2025-01-01T00:00:00+00:00", bars_per_day=24)
    assert rec["gross_r"] == pytest.approx(2.0)
    assert rec["cost_r"] > 0
    assert rec["net_r"] == pytest.approx(rec["gross_r"] - rec["cost_r"], abs=1e-3)
    assert rec["measured"] is False and rec["cost_source"] == "assumption"


def test_run_event_backtest_breakout_uses_setups_and_next_open():
    df = _h1_df()
    zones = lambda ts: [{"level": 98.0, "side": "long"}]
    trades = sb.run_event_backtest(df, "breakout", "EURUSD", zones,
                                   hold_bars=10, bars_per_day=24)
    assert len(trades) == 1
    t = trades[0]
    assert t["setup"] == "breakout" and t["side"] == "short"
    assert t["entry"] == 95.0  # open of the bar after the breakdown close
    assert t["result"] == "win"
    assert t["gross_r"] == pytest.approx(4.0 / 3.0, abs=0.01)
    assert t["net_r"] < t["gross_r"]
    assert t["entry_ts"] == df.index[31].isoformat()
    # identical to live detector on the signal bar
    bar = {"o": 101.0, "h": 101.0, "l": 94.5, "c": 95.0}
    live = setups.breakout_setup(bar, {"level": 98.0, "side": "long"},
                                 atr=float(setups.atr_series(df, 14).iloc[30]))
    assert live is not None and live["side"] == "short"


def test_run_event_backtest_reversal_m5():
    df = _m5_df()
    target_ts = df.index[31]
    zones = lambda ts: [{"level": 101.0, "side": "long"}] if ts == target_ts else []
    trades = sb.run_event_backtest(df, "reversal", "EURUSD", zones,
                                   hold_bars=5, bars_per_day=24 * 12)
    assert len(trades) == 1
    t = trades[0]
    assert t["setup"] == "reversal" and t["side"] == "long"
    assert t["result"] == "win" and t["net_r"] > 0
    assert t["entry_ts"] == df.index[32].isoformat()


def test_run_event_backtest_skips_without_zones_or_data():
    df = _h1_df()
    assert sb.run_event_backtest(df, "breakout", "EURUSD", lambda ts: []) == []
    short = df.iloc[:10]
    assert sb.run_event_backtest(short, "breakout", "EURUSD",
                                 lambda ts: [{"level": 98.0, "side": "long"}]) == []


def test_summarize_wilson_and_drawdown():
    trades = [
        {"result": "win", "gross_r": 2.0, "net_r": 1.9, "entry_ts": "2025-01-01"},
        {"result": "loss", "gross_r": -1.0, "net_r": -1.1, "entry_ts": "2025-01-02"},
        {"result": "win", "gross_r": 2.0, "net_r": 1.9, "entry_ts": "2025-01-03"},
        {"result": "flat", "gross_r": 0.0, "net_r": 0.0, "entry_ts": "2025-01-04"},
    ]
    s = sb.summarize(trades)
    assert s["n_closed"] == 3 and s["wins_net"] == 2
    assert s["winrate_net"] == 66.7
    lo, hi = sl.wilson(2, 3)
    assert s["ci_low"] == round(lo * 100, 1)
    assert s["ci_high"] == round(hi * 100, 1)
    assert s["net_exp"] == pytest.approx((1.9 - 1.1 + 1.9) / 3, abs=0.001)
    assert s["gross_exp"] == pytest.approx((2.0 - 1.0 + 2.0) / 3, abs=0.001)
    assert s["max_drawdown_r"] == pytest.approx(1.1)


def test_split_70_30_keeps_order():
    trades = [{"entry_ts": f"2025-01-{i + 1:02d}"} for i in range(10)]
    train, test = sb.split_70_30(list(reversed(trades)))
    assert len(train) == 7 and len(test) == 3
    assert train[0]["entry_ts"] == "2025-01-01"
    assert test[0]["entry_ts"] == "2025-01-08"
    assert sb.split_70_30(trades[:1]) == (trades[:1], [])


def _monthly_trades(start="2024-01-15", months=18):
    stamps = pd.date_range(start, periods=months, freq="MS", tz="UTC")
    return [{"entry_ts": (ts + pd.Timedelta(days=14)).isoformat(),
             "result": "win", "net_r": 1.0, "gross_r": 1.1}
            for ts in stamps]


def test_walk_forward_12x3_non_overlapping():
    trades = _monthly_trades(months=18)
    wf = sb.walk_forward(trades)
    assert len(wf["windows"]) >= 2
    for w in wf["windows"]:
        t0, t1 = pd.Timestamp(w["test_start"]), pd.Timestamp(w["test_end"])
        assert t0 + pd.DateOffset(months=3) == t1
        tr0, tr1 = pd.Timestamp(w["train_start"]), pd.Timestamp(w["train_end"])
        assert tr0 + pd.DateOffset(months=12) == tr1
    # test windows don't overlap
    spans = [(w["test_start"], w["test_end"]) for w in wf["windows"]]
    for (a0, a1), (b0, b1) in zip(spans, spans[1:]):
        assert a1 <= b0
    assert wf["oos_summary"]["n_closed"] >= 1


def test_bootstrap_ci_and_pvalue_deterministic():
    vals = [1.0, 1.5, -1.0, 0.5, 2.0]
    a = sb.bootstrap_ci(vals, n_boot=200, seed=7)
    b = sb.bootstrap_ci(vals, n_boot=200, seed=7)
    assert a == b
    assert a["low"] <= a["mean"] <= a["high"]
    p_pos = sb.bootstrap_p_value([1.0, 2.0, 1.5], n_boot=200, seed=1)
    p_neg = sb.bootstrap_p_value([-1.0, -2.0, -1.5], n_boot=200, seed=1)
    assert p_pos < 0.05 and p_neg > 0.9
    assert sb.bootstrap_ci([])["mean"] is None
    assert sb.bootstrap_p_value([]) is None


def test_kill_criteria():
    killed_small = sb.kill_criteria({"n_closed": 3, "net_exp": 0.5,
                                     "measured": False})
    assert killed_small["killed"] is True
    assert any("мало" in r for r in killed_small["reasons"])
    assert killed_small["warnings"]
    killed_neg = sb.kill_criteria({"n_closed": 15, "net_exp": -0.1,
                                   "measured": True})
    assert killed_neg["killed"] is True
    alive = sb.kill_criteria({"n_closed": 15, "net_exp": 0.2,
                              "measured": True})
    assert alive["killed"] is False and alive["reasons"] == []


def test_buy_and_hold():
    df = _h1_df()
    bh = sb.buy_and_hold(df)
    assert bh["start_close"] == 101.0 and bh["end_close"] == 90.5
    assert bh["return_pct"] == pytest.approx((90.5 / 101.0 - 1) * 100, abs=0.01)
    assert bh["max_drawdown_pct"] == pytest.approx((101.0 - 90.5) / 101.0 * 100,
                                                   abs=0.01)
    assert sb.buy_and_hold(df.iloc[:1])["return_pct"] is None


def test_holm_adjust_and_multiple_testing():
    holm = sb.holm_adjust([0.01, 0.04, 0.5])
    assert holm["adjusted"] == [0.03, 0.08, 0.5]
    assert holm["rejected"] == [True, False, False]
    mt = sb.multiple_testing({"a": [1.0, 2.0, 1.5], "b": [-1.0, -2.0, -1.5],
                              "c": []}, n_boot=100, seed=1)
    assert mt["k_tests"] == 3
    by = {r["name"]: r for r in mt["tests"]}
    assert by["a"]["rejected"] is True
    assert by["b"]["rejected"] is False
    assert by["c"]["raw_p"] == 1.0
    assert by["a"]["adj_p"] >= by["a"]["raw_p"]


def test_build_swing_zones_no_lookahead():
    df = _h1_df()
    zones = sb.build_swing_zones(df, k=2, warmup=10)
    assert zones
    # a swing at i is only visible from bar i+k onward: reconstruct and check
    # that every zone level is a swing value confirmed before that timestamp
    first_ts = min(zones)
    assert df.index.get_loc(first_ts) >= 10
    df2 = df.copy()
    df2.iloc[30:, df2.columns.get_loc("high")] = 500.0
    # future highs must not change zones before bar 30
    z2 = sb.build_swing_zones(df2, k=2, warmup=10)
    for ts, z in zones.items():
        if ts < df.index[30]:
            assert z2.get(ts) == z
