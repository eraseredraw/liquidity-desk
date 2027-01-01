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










def test_evaluator_stop_wins_tie_and_costs_are_subtracted():
    bars = [bar(0, 100, 101, 99, 100), bar(1, 100, 105, 95, 100)]
    ev = {"strategy": "test", "side": 1, "signal_bar": 0, "entry_bar": 1,
          "stop": 98.0, "tp_r": 2.0}
    t = m15.evaluate_events(bars, [ev], cost_r=0.1)[0]
    assert t["exit_reason"] == "stop" and t["gross_r"] == -1.0
    assert t["net_r"] == -1.1 and t["cost_r"] == 0.1
    assert t["mfe_r"] == 2.5 and t["mae_r"] == 2.5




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
