"""Deterministic tests for isolated paper-engine replay of M15 research events."""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.paper_replay as pr  # noqa: E402
import liquidity_desk.research.vembit_layer as vl  # noqa: E402
import liquidity_desk.trading.paper_engine as pe  # noqa: E402

BASE = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc).timestamp()


def bar(idx, o, h, lo, c):
    return {"time": BASE + idx * 900, "open": o, "high": h, "low": lo, "close": c}


def test_replay_events_uses_paper_engine_and_restores_state(tmp_path, monkeypatch):
    user_state = tmp_path / "user_paper_state.json"
    monkeypatch.setattr(pe, "STATE", user_state)
    bars = [
        bar(0, 1.1000, 1.1010, 1.0995, 1.1005),
        bar(1, 1.1005, 1.1020, 1.1000, 1.1015),
        bar(2, 1.1015, 1.1230, 1.1010, 1.1200),
    ]
    events = [{"strategy": "test", "side": 1, "signal_bar": 0, "entry_bar": 1,
               "stop": 1.0900, "tp_r": 2.0}]
    out = pr.replay_events("EURUSD", bars, events, strategy_name="test",
                           prices={"EURUSD": 1.1005}, max_trades=10)
    assert out["read_only"] is True and out["production_change_allowed"] is False
    assert out["paper_state_isolated"] is True
    assert out["attempted"] == 1 and out["opened"] == 1 and out["closed"] == 1
    assert out["close_reasons"] == {"tp": 1}
    assert out["gross_r"][0] == 2.0
    assert out["closed_r"][0] == round(2.0 - out["cost_r"][0], 4)
    assert out["costs_measured_any"] is False
    assert out["avg_cost_r"] > 0
    assert out["errors"] == []
    assert pe.STATE == user_state and not user_state.exists()
    assert pe._now.__name__ != "fake_now"


def test_replay_events_records_margin_cap_veto_without_opening(tmp_path):
    bars = [
        bar(0, 1.10000, 1.10001, 1.09999, 1.10000),
        bar(1, 1.10000, 1.10001, 1.09999, 1.10000),
        bar(2, 1.10000, 1.10020, 1.09999, 1.10010),
    ]
    events = [{"strategy": "tight", "side": 1, "signal_bar": 0, "entry_bar": 1,
               "stop": 1.09999, "tp_r": 2.0}]
    out = pr.replay_events("EURUSD", bars, events, strategy_name="tight",
                           risk_pct=0.5, prices={"EURUSD": 1.1},
                           state_path=tmp_path / "replay.json")
    assert out["opened"] == 0 and out["vetoed"] == 1 and out["closed"] == 0
    reason = next(iter(out["veto_reasons"]))
    assert "margin cap" in reason
    assert (tmp_path / "replay.json").is_file()


def test_replay_strategy_adds_params_and_evaluator_with_vembit_registry():
    bars = []
    price = 1.10
    for i in range(120):
        wave = ((i % 10) - 5) * 0.0002
        price += 0.00002
        o = price + wave
        c = o + (0.0003 if i % 3 else -0.0002)
        bars.append(bar(i, o, max(o, c) + 0.0004, min(o, c) - 0.0003, c))
    out = pr.replay_strategy("EURUSD", bars, "v_ema_trend_cross",
                             registry=vl.VEMBIT_STRATEGIES, max_trades=5)
    assert out["strategy"] == "v_ema_trend_cross"
    assert out["params"]["fast"] == 9 and out["params"]["slow"] == 21
    assert out["research_evaluator"]["note"].startswith("Descriptive only")
    assert out["costs_measured_any"] is False


def test_replay_time_exit_uses_bar_clock_not_wall_clock():
    bars = [
        bar(0, 1.1000, 1.1005, 1.0995, 1.1000),
        bar(1, 1.1000, 1.1005, 1.0995, 1.1000),
        bar(2, 1.1000, 1.1005, 1.0995, 1.1000),
        bar(3, 1.1000, 1.1005, 1.0995, 1.1000),
    ]
    events = [{"strategy": "time", "side": 1, "signal_bar": 0, "entry_bar": 1,
               "stop": 1.0900, "tp_r": 2.0}]
    out = pr.replay_events("EURUSD", bars, events, strategy_name="time",
                           prices={"EURUSD": 1.1000}, max_hold_bars=2)
    assert out["closed"] == 1 and out["close_reasons"] == {"manual": 1}
    assert out["holding_days"] and out["holding_days"][0] < 0.1
    assert out["costs_measured_any"] is False


def test_min_lot_required_deposit_reports_risk_and_margin_floor():
    out = pr.min_lot_required_deposit("EURUSD", 1.1000, 1.0990, risk_pct=0.5)
    assert out["min_lot"] == 0.01 and out["risk_pct"] == 0.5
    assert out["risk_money_0_01_usd"] == 1.0
    assert out["required_deposit_risk_usd"] == 200.0
    assert out["required_deposit_usd"] >= out["required_deposit_risk_usd"]
    assert out["measured"] is False and out["source"] == "assumption"
    with pytest.raises(ValueError):
        pr.min_lot_required_deposit("EURUSD", 1.1, 1.1)
    with pytest.raises(ValueError):
        pr.min_lot_required_deposit("NOPE", 1.1, 1.0)
    with pytest.raises(ValueError):
        pr.min_lot_required_deposit("EURUSD", float("nan"), 1.0)
    with pytest.raises(ValueError):
        pr.min_lot_required_deposit("EURUSD", 1.1, 1.0, risk_pct=float("nan"))


def test_replay_events_small_equity_uses_min_lot_floor_honestly(tmp_path):
    bars = [
        bar(0, 1.1000, 1.1010, 1.0995, 1.1005),
        bar(1, 1.1005, 1.1020, 1.1000, 1.1015),
        bar(2, 1.1015, 1.1230, 1.1010, 1.1200),
    ]
    events = [{"strategy": "small", "side": 1, "signal_bar": 0, "entry_bar": 1,
               "stop": 1.0900, "tp_r": 2.0}]
    out = pr.replay_events("EURUSD", bars, events, strategy_name="small",
                           prices={"EURUSD": 1.1005}, equity=50.0,
                           state_path=tmp_path / "small.json")
    assert out["equity"] == 50.0
    assert out["opened"] == 0 and out["vetoed"] == 1 and out["closed"] == 0
    assert "минимальный лот 0.01" in next(iter(out["veto_reasons"]))
    ok = pr.replay_events("EURUSD", bars, events, strategy_name="small",
                          prices={"EURUSD": 1.1005}, equity=100000.0,
                          state_path=tmp_path / "big.json")
    assert ok["opened"] == 1 and ok["closed"] == 1
