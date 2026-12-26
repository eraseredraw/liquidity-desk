"""Deterministic MFE/MAE tracking on closed paper orders (observed OHLC only)."""

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.metrics as metrics  # noqa: E402
import liquidity_desk.research.lifecycle_audit as la  # noqa: E402
import liquidity_desk.trading.paper_engine as pe  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)


PRICES = {"GBPJPY": {"price": 206.2}, "USDJPY": {"price": 150.0},
          "EURUSD": {"price": 1.1}, "XAUUSD": {"price": 3600.0}}


def _later_bar(order, seconds=1):
    opened = datetime.fromisoformat(order["opened_at"])
    return int((opened + timedelta(seconds=seconds)).timestamp())


def _req(**kw):
    return {"symbol": "GBPJPY", "side": "buy", "entry": 206.2,
            "stop": 205.2, "tp": 208.2, "risk_pct": 0.5, **kw}


def _bar(t, open_, high, low):
    return {"time": t, "open": open_, "high": high, "low": low}


def test_buy_tp_mfe_mae_from_observed_ohlc_and_metrics_propagation():
    order = pe.place_order(_req(), PRICES)["order"]
    assert order["mfe_r"] is None and order["mae_r"] is None
    assert order["mfe_mae_bars"] == 0 and order["mfe_mae_source"] is None
    t = _later_bar(order)
    bars = [
        _bar(t, 206.2, 206.6, 205.9),      # fav +0.4R, adv -0.3R
        _bar(t + 1, 206.6, 207.2, 205.7),  # fav +1.0R, adv -0.5R
        _bar(t + 2, 207.2, 208.2, 207.0),  # TP hit
    ]
    res = pe.mark_to_bars({"GBPJPY": bars}, PRICES)
    assert res["touched"] == 1
    snap = pe.snapshot()
    closed = snap["orders"][0]
    assert closed["status"] == "closed" and closed["close_reason"] == "tp"
    assert closed["mfe_r"] == pytest.approx(2.0)
    assert closed["mae_r"] == pytest.approx(0.5)
    assert closed["mfe_pct"] == pytest.approx(2.0 * 1.0 / 206.2 * 100.0, abs=1e-3)
    assert closed["mae_pct"] == pytest.approx(0.5 * 1.0 / 206.2 * 100.0, abs=1e-3)
    assert closed["mfe_mae_bars"] == 3
    assert closed["mfe_mae_source"] == "closed_h1_ohlc_observed"
    assert all(isinstance(b, dict) and "high" in b and "low" in b
               for b in closed["marked_bars"])
    assert snap["stats"]["mfe_r_mean"] == pytest.approx(2.0)
    assert snap["stats"]["mae_r_mean"] == pytest.approx(0.5)
    assert snap["stats"]["mfe_mae_observations"] == 1
    assert snap["stats"]["mfe_mae_source"] == "closed_h1_ohlc_observed"
    assert snap["stats"]["holding_days_mean"] is not None

    rows = metrics.from_paper_orders([closed])
    assert len(rows) == 1
    assert rows[0]["mfe_r"] == pytest.approx(2.0)
    assert rows[0]["mae_r"] == pytest.approx(0.5)
    assert rows[0]["gross_r"] == pytest.approx(2.0)
    assert rows[0]["cost_r"] is not None
    assert rows[0]["holding_days"] is not None
    summary = metrics.summarize_trades(rows)
    assert summary["mfe_r_mean"] == pytest.approx(2.0)
    assert summary["mae_r_mean"] == pytest.approx(0.5)
    assert summary["mfe_mae_observations"] == 1
    assert summary["avg_win_r"] == pytest.approx(closed["closed_r"])
    assert summary["holding_days_mean"] is not None
    assert summary["cost_r_total"] == pytest.approx(round(closed["cost_r"], 4))

    audit = la.audit_paper_lifecycle({"single_entry": {"orders": [closed]}})
    assert audit["ok"] is True
    assert audit["mfe_mae_available_orders"] == 1
    assert audit["anomalies"] == []


def test_sell_sl_mfe_mae_positive_magnitude_convention():
    order = pe.place_order(_req(side="sell", entry=206.2, stop=207.2,
                                tp=204.2), PRICES)["order"]
    t = _later_bar(order)
    bars = [
        _bar(t, 206.2, 206.5, 205.9),      # fav +0.3R, adv -0.3R
        _bar(t + 1, 206.5, 207.2, 205.7),  # SL hit; fav +0.5R, adv -1.0R
    ]
    assert pe.mark_to_bars({"GBPJPY": bars}, PRICES)["touched"] == 1
    closed = pe.snapshot()["orders"][0]
    assert closed["close_reason"] == "sl"
    assert closed["mfe_r"] == pytest.approx(0.5)
    assert closed["mae_r"] == pytest.approx(1.0)
    assert closed["mae_r"] >= abs(closed["closed_r"]) - 0.05
    assert closed["mfe_mae_bars"] == 2


def test_manual_close_without_bars_never_fabricates_zero():
    order = pe.place_order(_req(), PRICES)["order"]
    res = pe.close_order(order["id"], PRICES)
    assert res["ok"] is True
    closed = res["order"]
    assert closed["mfe_r"] is None and closed["mae_r"] is None
    assert closed["mfe_pct"] is None and closed["mae_pct"] is None
    assert closed["mfe_mae_bars"] == 0
    assert closed["mfe_mae_source"] == "unavailable"
    stats = pe.snapshot()["stats"]
    assert stats["mfe_r_mean"] is None and stats["mae_r_mean"] is None
    assert stats["mfe_mae_observations"] == 0
    assert stats["mfe_mae_source"] is None
    summary = metrics.summarize_trades(metrics.from_paper_orders([closed]))
    assert summary["mfe_r_mean"] is None and summary["mae_r_mean"] is None
    assert summary["mfe_mae_observations"] == 0


def test_pre_entry_bar_does_not_inflate_excursion():
    order = pe.place_order(_req(), PRICES)["order"]
    opened = datetime.fromisoformat(order["opened_at"])
    pre = int(opened.timestamp()) - 3600
    t = int(opened.timestamp())  # entry bar stamped at open; <= cutoff
    bars = [
        _bar(pre, 206.2, 210.2, 201.2),   # pre-entry wick: must be ignored
        _bar(t, 206.2, 206.4, 206.0),     # entry bar: intra-bar path unknown
        _bar(t + 1, 206.4, 206.8, 206.1),  # +0.6R / -0.1R
        _bar(t + 2, 206.8, 208.2, 206.5),  # TP hit, +2.0R
    ]
    assert pe.mark_to_bars({"GBPJPY": bars}, PRICES)["touched"] == 1
    closed = pe.snapshot()["orders"][0]
    assert closed["close_reason"] == "tp"
    assert closed["mfe_r"] == pytest.approx(2.0)
    assert closed["mae_r"] == pytest.approx(0.1)
    assert closed["mfe_mae_bars"] == 2
    assert closed["marked_bars"][:2] == [pre, t]
    assert all(isinstance(b, dict) for b in closed["marked_bars"][2:])


def test_legacy_integer_marked_bars_backwards_compatible():
    order = pe.place_order(_req(), PRICES)["order"]
    t = _later_bar(order)
    state = pe.load_state()
    o = next(o for o in state["orders"] if o["id"] == order["id"])
    o["marked_bars"] = [t - 3600, t]
    pe.save_state(state)
    bars = [_bar(t, 206.2, 206.6, 205.9),
            _bar(t + 1, 206.5, 206.8, 205.7)]
    assert pe.mark_to_bars({"GBPJPY": bars}, PRICES)["open"] == 1
    updated = pe.snapshot()["orders"][0]
    stamps = updated["marked_bars"]
    assert len(stamps) == 3
    assert stamps[0] == t - 3600  # legacy int preserved
    assert stamps[1] == t  # existing epoch deduped, legacy value kept
    assert isinstance(stamps[-1], dict) and "high" in stamps[-1]
    assert len({pe._stamp_epoch(s) for s in stamps}) == 3
    # Replay does not duplicate bars.
    pe.mark_to_bars({"GBPJPY": bars}, PRICES)
    assert pe.snapshot()["orders"][0]["marked_bars"] == stamps
