"""desk grader: known_at, stop-first, timeout, net R, MFE/MAE, bars_to_target."""
from __future__ import annotations

import pytest

from liquidity_desk.desk import grader
from liquidity_desk.desk.models import compute_expires_at, compute_known_at


def _signal(**over):
    sig = {
        "id": "sig_test_1", "symbol": "EURUSD", "tf": "15m", "direction": "long",
        "rule_id": "orb_m15", "status": "triggered",
        "entry": {"price": 100.0, "zone": None},
        "invalidation": {"price": 90.0, "reason": "stop"},
        "targets": [{"price": 120.0, "label": "TP1", "r": 2.0}],
        "rr": 2.0, "window_bars": 3, "bar_time": 1798761600,
        "known_at_utc": compute_known_at(1798761600, "15m", 5),
        "expires_at_utc": compute_expires_at(1798761600, "15m", 3),
    }
    sig.update(over)
    return sig


def _bars(*rows):
    base = 1798761600
    out = []
    for i, (o, h, l, c) in enumerate(rows, start=1):
        out.append({"time": base + i * 900, "open": o, "high": h,
                    "low": l, "close": c, "volume": 1.0})
    return out


def test_known_at_is_bar_close_plus_latency():
    assert compute_known_at(1798761600, "15m", 5) == "2027-01-01T00:15:05Z"
    assert compute_expires_at(1798761600, "15m", 3) == "2027-01-01T01:00:00Z"


def test_grader_tp_hit_bars_to_target_and_net_r():
    sig = _signal()
    bars = _bars((100, 105, 99, 104), (104, 122, 103, 118), (118, 119, 117, 119))
    graded = grader.grade_signal(sig, bars)
    assert graded is not None
    assert graded["status"] == "closed_tp"
    out = graded["outcome"]
    assert out["reason"] == "tp"
    assert out["exit_price"] == 120.0
    assert out["bars_to_target"] == 2
    assert out["gross_r"] == pytest.approx(2.0)
    assert out["r"] == pytest.approx(2.0 - out["cost_r"])
    assert out["costs_measured"] is False
    assert out["costs_source"]
    assert out["mfe_r"] >= 2.0
    assert out["mae_r"] <= 0.0
    assert out["exit_at_utc"] == "2027-01-01T00:45:00Z"


def test_grader_stop_first_when_bar_touches_both():
    sig = _signal()
    bars = _bars((100, 101, 99, 100), (100, 130, 80, 125))
    graded = grader.grade_signal(sig, bars)
    assert graded["status"] == "closed_sl"
    out = graded["outcome"]
    assert out["reason"] == "sl"
    assert out["exit_price"] == 90.0
    assert out["gross_r"] == -1.0
    assert out["bars_to_target"] is None
    assert out["r"] == pytest.approx(-1.0 - out["cost_r"])
