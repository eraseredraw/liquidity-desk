"""C: дедуп прогнозов по торговому снимку, а не по байтовому sha."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.verdict_log as vl  # noqa: E402


def thesis(price=1.087):
    return {"generated": "2026-12-09T00:00:00+00:00", "source": "test"}
def forecast(price):
    snap = {"symbols": {"EURUSD": {"price": price, "direction": "short",
             "engine_signal": "neutral", "candidate_reversal_levels": [
                 {"basis": "support", "level": 1.08}]}}}
    return {"market_snapshot": snap, "symbols": {"EURUSD": {
        "verdict": "wait", "bias": "short", "conviction": 3,
        "scenario_probabilities": {"up_pct": 25, "down_pct": 45, "sideways_pct": 30},
        "reversal_zones": [], "reason": "test", "plan": "test", "invalidates": "test"}}}


def test_same_trade_snapshot_does_not_duplicate(tmp_path, monkeypatch):
    monkeypatch.setattr(vl, "LOG_FILE", tmp_path / "v.json")
    a = vl.record_assistant(thesis(), forecast(1.087), "test")
    b = vl.record_assistant(thesis(), forecast(1.087), "test")
    assert a["id"] == b["id"]
    assert vl.list_records()["count"] == 1


def test_changed_price_creates_new_record(tmp_path, monkeypatch):
    monkeypatch.setattr(vl, "LOG_FILE", tmp_path / "v.json")
    a = vl.record_assistant(thesis(), forecast(1.087), "test")
    b = vl.record_assistant(thesis(), forecast(1.09001), "test")
    assert a["id"] != b["id"]
    assert vl.list_records()["count"] == 2
