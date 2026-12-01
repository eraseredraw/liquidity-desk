"""Manual directional verdict snapshots are separate from trade executions."""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import verdict_log as vl  # noqa: E402


@pytest.fixture(autouse=True)
def _log(tmp_path, monkeypatch):
    monkeypatch.setattr(vl, "LOG_FILE", tmp_path / "verdict_journal.json")
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", None)


def sample_thesis():
    return {
        "generated": "2026-12-01T12:00:00+00:00",
        "source": "test feed",
        "symbols": {
            "EURUSD": {
                "ok": True,
                "levels": {"price": 1.08, "engine_signal": "neutral",
                           "entry": None, "sl": None, "tp": None,
                           "zone_above": 1.10, "zone_below": 1.07, "atr_h1": .01},
                "direction": {"direction": "short", "conviction": 3,
                              "trends": {"trend_d1": "bearish", "trend_h4": "bearish"},
                              "reasons": ["D1/H4 bearish"], "risks": []},
                "timing": {"veto": False, "kill_zone": True},
                "validation": {"holdout_ok": False},
            },
            "BTCUSD": {
                "ok": True,
                "levels": {"price": 60000, "engine_signal": "neutral"},
                "direction": {"direction": "none", "conviction": 0, "trends": {},
                              "reasons": [], "risks": ["timeframes disagree"]},
                "timing": {"veto": False}, "validation": {},
            },
        },
    }


def test_capture_bias_separately_from_wait_action_and_is_append_only():
    first = vl.capture(sample_thesis(), "EURUSD short bias; wait for trigger")
    second = vl.capture(sample_thesis(), "second manual snapshot")
    x = first["symbols"]["EURUSD"]
    assert x["bias"] == "short"
    assert x["action"] == "wait"  # holdout failed; bearish direction is not entry
    assert x["price"] == 1.08 and x["tier"] == "C"
    assert x["horizons"] == {"1": {"status": "pending"},
                              "3": {"status": "pending"},
                              "5": {"status": "pending"}}
    assert first["id"] != second["id"]
    assert vl.list_records()["count"] == 2


def test_buy_action_requires_fresh_a_holdout_and_no_veto():
    d = sample_thesis()
    x = d["symbols"]["EURUSD"]
    x["direction"]["direction"] = "long"
    x["levels"].update({"engine_signal": "buy", "entry": 1.08,
                        "sl": 1.07, "tp": 1.10, "zone_below": 1.08})
    x["validation"]["holdout_ok"] = True
    x["direction"]["conviction"] = 3
    r = vl.capture(d)
    assert r["symbols"]["EURUSD"]["action"] == "buy"
    x["timing"]["veto"] = True
    assert vl.capture(d)["symbols"]["EURUSD"]["action"] == "wait"


def test_grade_uses_future_daily_closes_and_signed_bias_return(monkeypatch):
    d = sample_thesis()
    d["generated"] = "2026-12-01T10:00:00+00:00"
    vl.capture(d)
    bars = pd.DataFrame(
        {"close": [1.07, 1.06, 1.05, 1.04, 1.03]},
        index=pd.date_range("2026-12-02", periods=5, tz="UTC", freq="D"),
    )
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda ticker, interval, range_: bars)
    result = vl.grade(today=datetime(2026, 12, 9, tzinfo=timezone.utc))
    got = result["log"]["records"][0]["symbols"]["EURUSD"]["horizons"]
    assert result["graded"] == 3
    assert got["1"]["return_pct"] < 0 and got["1"]["bias_return_pct"] > 0
    assert got["1"]["direction_correct"] is True
    assert got["3"]["sessions"] == 3 and got["5"]["status"] == "graded"


def test_grade_does_not_count_snapshot_day_or_grade_early(monkeypatch):
    vl.capture(sample_thesis())
    bars = pd.DataFrame(
        {"close": [1.09]},
        index=pd.date_range("2026-12-01", periods=1, tz="UTC", freq="D"),
    )
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda ticker, interval, range_: bars)
    result = vl.grade()
    item = result["log"]["records"][0]["symbols"]["EURUSD"]
    assert item["horizons"]["1"]["status"] == "pending"
    assert item["horizons"]["3"]["status"] == "pending"
