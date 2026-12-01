"""AI verdict archive loop: exact inputs, idempotency, grading and prompt memory."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import verdict  # noqa: E402
import verdict_log as vl  # noqa: E402


@pytest.fixture(autouse=True)
def archive_files(tmp_path, monkeypatch):
    monkeypatch.setattr(vl, "LOG_FILE", tmp_path / "verdict_journal.json")
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", None)
    monkeypatch.setattr(verdict, "CACHE_FILE", tmp_path / "verdict_cache.json")


def market():
    return {
        "generated": "2026-12-01T10:00:00+00:00",
        "source": "test market feed",
        "breadth": {"up": 1, "down": 5},
        "calendar": {"status": "fresh"},
        "symbols": {
            "EURUSD": {
                "ok": True,
                "levels": {"price": 1.08, "engine_signal": "neutral",
                           "entry": None, "sl": None, "tp": None,
                           "zone_below": 1.07, "zone_above": 1.10,
                           "rsi_h1": 44.0, "atr_h1": 0.01},
                "direction": {"direction": "short", "conviction": 3,
                              "trends": {"trend_d1": "bearish"},
                              "reasons": ["daily trend down"], "risks": []},
                "timing": {"veto": False, "kill_zone": False},
                "validation": {"holdout_ok": False},
                "quality": {"issues": []},
            },
            "BTCUSD": {
                "ok": True,
                "levels": {"price": 60000.0, "engine_signal": "neutral"},
                "direction": {"direction": "none", "conviction": 0,
                              "trends": {}, "reasons": [], "risks": []},
                "timing": {"veto": True, "veto_reason": "high-impact event"},
                "validation": {}, "quality": {"issues": []},
            },
        },
    }


def ai_response(generated="2026-12-01T10:01:00+00:00"):
    return {
        "ok": True, "generated": generated, "provider": "test-provider", "model": "test-model",
        "market_read": "Broad USD strength, but no entry trigger.",
        "total_risk_note": "Avoid correlated USD exposure.",
        "symbols": {
            "EURUSD": {"verdict": "short", "conviction": 4,
                       "reason": "Bearish daily structure; wait for zone.",
                       "plan": "Wait for return to 1.10 and rejection.",
                       "invalidates": "Daily close above 1.105.",
                       "data_trust": "Yahoo prices; holdout failed."},
            "BTCUSD": {"verdict": "skip", "conviction": 1,
                       "reason": "News veto.", "plan": "No trade.",
                       "invalidates": "Veto clears.", "data_trust": "Event calendar."},
        },
    }


def test_ai_archive_stores_exact_market_and_model_words_idempotently():
    thesis = market()
    snapshot = verdict.market_snapshot(thesis)
    snapshot["symbols"]["EURUSD"]["rsi_h1"] = float("nan")
    answer = ai_response()
    first = vl.record_ai(thesis, answer, snapshot, {"verified_ai_forecasts": 0})
    second = vl.record_ai(thesis, answer, snapshot, {"verified_ai_forecasts": 0})

    assert first["id"] == second["id"]
    assert vl.list_records()["count"] == 1
    stored = vl.get_record(first["id"])
    assert stored["record_type"] == "ai_verdict"
    assert stored["market_snapshot"]["symbols"]["EURUSD"]["price"] == 1.08
    assert stored["market_snapshot"]["symbols"]["EURUSD"]["rsi_h1"] is None
    assert stored["symbols"]["EURUSD"]["ai_verdict"] == "short"
    assert stored["symbols"]["EURUSD"]["ai_invalidates"] == "Daily close above 1.105."
    assert stored["symbols"]["BTCUSD"]["ai_verdict"] == "skip"
    assert stored["model_response"]["symbols"]["EURUSD"]["reason"] == "Bearish daily structure; wait for zone."
    json.dumps(stored, allow_nan=False)


def test_prompt_receives_only_verified_numeric_feedback_not_old_prose():
    thesis = market()
    vl.record_ai(thesis, ai_response(), verdict.market_snapshot(thesis))
    data = vl.get_record(vl.list_records()["records"][0]["id"])
    data["symbols"]["EURUSD"]["horizons"]["1"] = {
        "status": "graded", "direction_correct": False,
        "bias_return_pct": -0.75, "return_pct": 0.75,
    }
    vl._save({"schema": 1, "records": [data]})

    feedback = vl.feedback_context()
    prompt = verdict.build_prompt(thesis, feedback)
    assert "ПРОВЕРЕННАЯ ИСТОРИЯ" in prompt
    assert '"correct":false' in prompt
    assert '"bias_return_pct":-0.75' in prompt
    assert "Bearish daily structure" not in prompt
    assert "Daily close above 1.105" not in prompt


def test_grade_anchors_horizon_to_market_snapshot_not_ai_completion(monkeypatch):
    thesis = market()
    answer = ai_response(generated="2026-12-02T00:10:00+00:00")
    rec = vl.record_ai(thesis, answer, verdict.market_snapshot(thesis))
    bars = pd.DataFrame(
        {"close": [1.07]},
        index=pd.date_range("2026-12-02", periods=1, tz="UTC", freq="D"),
    )
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda ticker, interval, range_: bars)
    # Dec 2 is the first completed session after the Dec 1 market snapshot,
    # even though the model response itself arrived after midnight.
    vl.grade(today=datetime(2026, 12, 4, tzinfo=timezone.utc), ai_only=True, force=True)
    got = vl.get_record(rec["id"])["symbols"]["EURUSD"]["horizons"]["1"]
    assert got["status"] == "graded"
    assert got["close"] == 1.07


def test_wait_and_skip_grade_observed_move_without_fake_direction_accuracy(monkeypatch):
    thesis = market()
    rec = vl.record_ai(thesis, ai_response(), verdict.market_snapshot(thesis))
    bars = pd.DataFrame(
        {"close": [1.09, 1.10, 1.11, 61000, 62000]},
        index=pd.date_range("2026-12-02", periods=5, tz="UTC", freq="D"),
    )
    # One isolated frame is sufficient to check grading rules; BTC's scale
    # doesn't matter for the non-directional observed-move assertion.
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda ticker, interval, range_: bars)
    result = vl.grade(today=datetime(2026, 12, 9, tzinfo=timezone.utc), ai_only=True)
    stored = vl.get_record(rec["id"])
    skip = stored["symbols"]["BTCUSD"]["horizons"]["1"]
    assert result["graded"] == 6
    assert skip["status"] == "graded"
    assert skip["direction_correct"] is None
    assert "bias_return_pct" not in skip
    assert skip["absolute_return_pct"] > 0
    feedback = vl.feedback_context()
    assert feedback["graded_abstentions"] == 1
    assert feedback["abstention_by_horizon"]["1"]["n"] == 1


def test_get_verdict_archives_successful_live_response_automatically(monkeypatch):
    thesis = market()
    response = ai_response()
    monkeypatch.setattr(verdict, "PROVIDERS", [{
        "name": "test-provider", "base": "https://example.invalid/v1",
        "key_env": ("TEST_KEY",), "models": ["test-model"],
    }])
    monkeypatch.setattr(verdict, "provider_keys", lambda _prov: "test-key")
    monkeypatch.setattr(vl, "grade", lambda **_kwargs: {"graded": 0})
    monkeypatch.setattr(vl, "feedback_context", lambda: {"verified_ai_forecasts": 0})
    monkeypatch.setattr(verdict, "_attempt", lambda *args, **kwargs: (response, "", 800, False))

    result = verdict.get_verdict(thesis, force=True)
    assert result["ok"] is True
    assert result["model"] == "test-model"
    assert result["archive_id"]
    rows = vl.list_records()["records"]
    assert len(rows) == 1
    assert rows[0]["record_type"] == "ai_verdict"
    assert rows[0]["symbols"]["EURUSD"]["ai_verdict"] == "short"
    assert rows[0]["prompt_sha256"]
    assert "market_read" in vl.get_record(rows[0]["id"])["prompt_text"]
    # A cache hit may backfill a missing archive record, but cannot duplicate it.
    cached = verdict.get_verdict(thesis, force=False)
    assert cached["cached"] is True
    assert cached["archive_id"] == rows[0]["id"]
    assert vl.list_records()["count"] == 1
