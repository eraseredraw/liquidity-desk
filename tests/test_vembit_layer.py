"""Deterministic offline tests for the optional Vembit-style research layer."""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.m15_strategies as m15  # noqa: E402
import liquidity_desk.research.vembit_layer as vl  # noqa: E402

BASE = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc).timestamp()


def bar(idx, o, h, lo, c, start=BASE):
    return {"time": start + idx * 900, "open": o, "high": h, "low": lo, "close": c}


def test_layer_metadata_is_honest_and_excludes_grid_dca():
    meta = vl.metadata()
    assert meta["affiliated"] is False and meta["api_connected"] is False
    assert len(meta["available"]) == 15
    assert set(meta["excluded"]) == {"grid_trader", "dca_accumulator"}
    assert "not affiliated" in meta["note"]
    assert set(vl.VEMBIT_STRATEGIES) == set(vl.VEMBIT_SWEEP_GRIDS)
    assert all("Vembit-style" in spec["title"] for spec in vl.VEMBIT_STRATEGIES.values())


def test_all_layer_strategies_run_offline_without_lookahead_on_prefix():
    bars = []
    price = 100.0
    for i in range(260):
        wave = ((i % 16) - 8) * 0.15
        o = price + wave
        c = o + (0.35 if i % 3 else -0.25)
        bars.append(bar(i, o, max(o, c) + 0.5, min(o, c) - 0.4, c))
        price += 0.015
    out = vl.backtest_all(bars, cost_r=0.05)
    assert set(out) == set(vl.VEMBIT_STRATEGIES)
    for name, res in out.items():
        assert res["read_only"] is True and res["production_change_allowed"] is False
        assert res["costs"] == {"cost_r": 0.05, "measured": False, "source": "assumption"}
        assert res["summary"]["n"] == len(res["trades"])
        for ev in res["events"]:
            assert ev["strategy"] == name
            assert ev["entry_bar"] == ev["signal_bar"] + 1
            assert ev["side"] in (1, -1)
            assert ev["tp_r"] > 0
        cut = 180
        full = vl.VEMBIT_STRATEGIES[name]["fn"](bars, **vl.VEMBIT_STRATEGIES[name]["defaults"])
        short = vl.VEMBIT_STRATEGIES[name]["fn"](bars[:cut], **vl.VEMBIT_STRATEGIES[name]["defaults"])
        assert short == [e for e in full if e["signal_bar"] < cut - 1]


def test_ema_cross_and_channel_breakout_events_have_next_open_and_stop():
    bars = [bar(i, 100 - i * 0.1, 100.1 - i * 0.1, 99.8 - i * 0.1, 99.9 - i * 0.1)
            for i in range(10)]
    bars += [bar(10 + i, 99.0 + i * 0.6, 99.4 + i * 0.6, 98.8 + i * 0.6, 99.2 + i * 0.6)
             for i in range(20)]
    ev = vl.ema_trend_cross_m15(bars, fast=3, slow=5, atr_period=3)
    assert ev and ev[0]["side"] == 1 and ev[0]["entry_bar"] == ev[0]["signal_bar"] + 1
    assert ev[0]["stop"] < bars[ev[0]["signal_bar"]]["low"]
    ch = vl.channel_breakout_m15(bars, lookback=5, atr_period=3)
    assert ch and ch[0]["side"] == 1 and ch[0]["stop"] < bars[ch[0]["signal_bar"]]["low"]


def test_rsi_reversal_triggers_out_of_oversold():
    bars = []
    p = 100.0
    for i in range(25):
        p -= 0.5
        bars.append(bar(i, p, p + 0.2, p - 0.5, p - 0.4))
    for i in range(25, 30):
        p += 0.8
        bars.append(bar(i, p, p + 0.9, p - 0.1, p + 0.7))
    events = vl.rsi_reversal_m15(bars, period=5, oversold=30, overbought=70, atr_period=3)
    assert any(e["side"] == 1 for e in events)


def test_fvg_retest_and_silver_bullet_enter_on_retest():
    bars = [bar(i, 100, 100.5, 99.5, 100) for i in range(10)]
    bars.append(bar(10, 100.0, 101.8, 99.9, 101.7))
    bars.append(bar(11, 101.8, 103.0, 101.4, 102.8))
    bars.append(bar(12, 102.8, 103.2, 101.3, 102.4))
    bars.append(bar(13, 102.4, 106.6, 102.2, 105.8))
    events = vl.fvg_retest_m15(bars, atr_period=3, min_gap_atr=0.0)
    assert events and events[0]["side"] == 1 and events[0]["signal_bar"] == 12
    assert events[0]["entry_bar"] == 13
    assert events[0]["fvg_bottom"] == bars[9]["high"]
    t = m15.evaluate_events(bars, events, max_hold_bars=4)[0]
    assert t["exit_reason"] == "target" and t["gross_r"] == pytest.approx(2.0)

    sb_bars = []
    start = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc).timestamp()
    sb_bars.append(bar(0, 100, 100.5, 99.5, 100, start=start))
    sb_bars.append(bar(1, 100.0, 101.8, 99.9, 101.7, start=start))
    sb_bars.append(bar(2, 101.8, 103.0, 101.4, 102.8, start=start))
    sb_bars.append(bar(3, 102.8, 103.2, 101.3, 102.4, start=start))
    sb_bars.append(bar(4, 102.4, 106.6, 102.2, 105.8, start=start))
    sb = vl.ict_silver_bullet_m15(sb_bars, atr_period=3, min_gap_atr=0.0, retest_window=4)
    assert sb and sb[0]["side"] == 1 and sb[0]["strategy"] == "v_ict_silver_bullet"
    outside = [bar(i, b["open"], b["high"], b["low"], b["close"],
                   start=datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc).timestamp())
               for i, b in enumerate(sb_bars)]
    assert vl.ict_silver_bullet_m15(outside, atr_period=3, min_gap_atr=0.0) == []


def test_supertrend_flip_and_heikin_ashi_streak():
    bars = []
    p = 100.0
    for i in range(20):
        p += 0.6
        bars.append(bar(i, p, p + 0.7, p - 0.2, p + 0.5))
    for i in range(20, 45):
        p -= 0.6
        bars.append(bar(i, p, p + 0.2, p - 0.7, p - 0.5))
    for i in range(45, 70):
        p += 0.6
        bars.append(bar(i, p, p + 0.7, p - 0.2, p + 0.5))
    st = vl.supertrend_flip_m15(bars, period=5, mult=2.0, atr_period=5)
    assert any(e["side"] == 1 for e in st)
    assert any(e["side"] == -1 for e in st)
    ha = vl.heikin_ashi_trend_m15(bars, streak=3, atr_period=5)
    assert any(e["side"] == 1 for e in ha) and any(e["side"] == -1 for e in ha)


def test_wrappers_relabel_core_events():
    bars = [bar(i, 100, 101, 99, 100) for i in range(20)]
    bars += [bar(20, 100, 100.5, 98.5, 99.5), bar(21, 99.5, 100.5, 99.2, 100.2),
             bar(22, 100.2, 102.2, 100.0, 101.8)]
    sw = vl.liquidity_sweep_reversal_m15(bars, lookback=20, atr_period=14)
    assert sw and all(e["strategy"] == "v_liquidity_sweep_reversal" for e in sw)
    orb_bars = [bar(i, 100, 101, 99, 100) for i in range(3)]
    orb_bars += [bar(3, 100, 102.5, 99.8, 102.2), bar(4, 102.2, 104.5, 102.0, 104.0)]
    start = datetime(2026, 12, 1, 14, 30, tzinfo=timezone.utc).timestamp()
    orb_bars = [bar(i, b["open"], b["high"], b["low"], b["close"], start=start)
                for i, b in enumerate(orb_bars)]
    sr = vl.session_range_breakout_m15(orb_bars, session_start_utc="14:30", range_bars=1)
    assert sr and all(e["strategy"] == "v_session_range_breakout" for e in sr)


def test_layer_sweep_selects_on_train_and_returns_oos_trades():
    bars = []
    p = 100.0
    for i in range(300):
        wave = ((i % 12) - 6) * 0.2
        p += 0.02 + (0.08 if i % 5 == 0 else -0.03)
        bars.append(bar(i, p + wave, p + wave + 0.8, p + wave - 0.5, p + wave + 0.4))
    out = vl.sweep(bars, "v_ema_trend_cross", {"fast": [3], "slow": [5], "tp_r": [1.5, 2.0]},
                   train_frac=0.7, cost_r=0.05, min_trades=1)
    assert out["selected"] is not None
    sel = out["selected"]
    assert all(t["entry_time"] >= bars[out["split_bar"]]["time"] for t in sel["test_trades"])
    assert out["costs"]["measured"] is False
    with pytest.raises(ValueError):
        vl.sweep(bars, "nope")


def test_m15_research_api_vembit_flag_is_opt_in_and_layered(monkeypatch):
    import liquidity_desk.webui as webui

    bars = []
    price = 100.0
    for i in range(260):
        wave = ((i % 12) - 6) * 0.2
        bars.append(bar(i, price + wave, price + wave + 0.8,
                        price + wave - 0.5, price + wave + 0.4))
        price += 0.02
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: {
        "candles": bars, "fetched_at": BASE + 300 * 900, "provider": "test"})
    core = webui.research_m15(symbol="EURUSD")
    assert core["vembit"] == {"enabled": False}
    assert set(core["results"]) == set(m15.STRATEGIES)
    assert core["costs"] == {"cost_r": 0.05, "measured": False, "source": "assumption"}
    with_layer = webui.research_m15(symbol="EURUSD", vembit=True)
    assert with_layer["vembit"]["enabled"] is True
    assert with_layer["vembit"]["affiliated"] is False
    assert set(with_layer["results"]) == set(m15.STRATEGIES) | set(vl.VEMBIT_STRATEGIES)
    assert all(with_layer["results"][n]["layer"] == "core" for n in m15.STRATEGIES)
    assert all(with_layer["results"][n]["layer"] == "vembit" for n in vl.VEMBIT_STRATEGIES)
