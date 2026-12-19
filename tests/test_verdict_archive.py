"""AI verdict archive loop: exact inputs, idempotency, grading and prompt memory."""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.llm.verdict as verdict  # noqa: E402
import liquidity_desk.core.verdict_log as vl  # noqa: E402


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
                       "scenario_probabilities": {"up_pct": 25, "down_pct": 60, "sideways_pct": 15},
                       "reversal_zones": [{"level": 1.10, "basis": "zone_above",
                                           "direction_after_touch": "down",
                                           "reaction_probability_pct": 55,
                                           "condition": "H4 rejection"}],
                       "reason": "Bearish daily structure; wait for zone.",
                       "plan": "Wait for return to 1.10 and rejection.",
                       "invalidates": "Daily close above 1.105.",
                       "data_trust": "Yahoo prices; holdout failed."},
            "BTCUSD": {"verdict": "skip", "conviction": 1,
                       "scenario_probabilities": {"up_pct": 30, "down_pct": 30, "sideways_pct": 40},
                       "reversal_zones": [],
                       "reason": "News veto.", "plan": "No trade.",
                       "invalidates": "Veto clears.", "data_trust": "Event calendar."},
        },
    }


def archive_ai(thesis, answer, **kwargs):
    return vl.record_ai(thesis, answer, verdict.market_snapshot(thesis),
                        request_at=thesis["generated"], **kwargs)


def test_ai_archive_stores_exact_market_and_model_words_idempotently():
    thesis = market()
    snapshot = verdict.market_snapshot(thesis)
    snapshot["symbols"]["EURUSD"]["rsi_h1"] = float("nan")
    answer = ai_response()
    first = vl.record_ai(thesis, answer, snapshot, {"verified_ai_forecasts": 0},
                         request_at=thesis["generated"])
    second = vl.record_ai(thesis, answer, snapshot, {"verified_ai_forecasts": 0},
                          request_at=thesis["generated"])

    assert first["id"] == second["id"]
    assert vl.list_records()["count"] == 1
    stored = vl.get_record(first["id"])
    assert stored["record_type"] == "ai_verdict"
    assert stored["market_snapshot"]["symbols"]["EURUSD"]["price"] == 1.08
    assert stored["market_snapshot"]["symbols"]["EURUSD"]["rsi_h1"] is None
    assert stored["symbols"]["EURUSD"]["ai_verdict"] == "short"
    assert stored["symbols"]["EURUSD"]["scenario_probabilities"]["down_pct"] == 60
    assert stored["symbols"]["EURUSD"]["reversal_zones"][0]["level"] == 1.10
    assert stored["symbols"]["EURUSD"]["ai_invalidates"] == "Daily close above 1.105."
    assert stored["symbols"]["BTCUSD"]["ai_verdict"] == "skip"
    assert stored["model_response"]["symbols"]["EURUSD"]["reason"] == "Bearish daily structure; wait for zone."
    json.dumps(stored, allow_nan=False)


def test_assistant_forecast_is_separate_and_exposes_annotated_chart_levels():
    thesis = market()
    snapshot = verdict.market_snapshot(thesis)
    snapshot["symbols"]["EURUSD"]["candidate_reversal_levels"] = [
        {"basis": "price", "level": 1.08},
        {"basis": "zone_above", "level": 1.10},
    ]
    forecast = {
        "market_snapshot": snapshot,
        "market_read": "USD broad strength",
        "symbols": {
            "EURUSD": {
                "bias": "short", "verdict": "wait", "conviction": 3,
                "scenario_probabilities": {"up_pct": 20, "down_pct": 55, "sideways_pct": 25},
                "reversal_zones": [{"basis": "zone_above", "level": 1.10,
                                    "direction_after_touch": "down",
                                    "reaction_probability_pct": 60,
                                    "condition": "H4 rejection"}],
                "reason": "Lower-high structure; wait for retest.",
                "plan": "Observe reaction at 1.10.",
                "invalidates": "Sustained move above 1.10.",
            },
        },
    }
    rec = vl.record_assistant(thesis, forecast, "assistant-test", horizon_hours=36)
    assert rec["record_type"] == "assistant_forecast"
    assert rec["provider"] == "OpenCode assistant (not verdict cascade)"
    assert vl.list_records()["assistant_count"] == 1
    symbol = rec["symbols"]["EURUSD"]
    assert symbol["hourly_outcome"]["status"] == "pending"
    assert symbol["chart_levels"][0]["title"] == "Цена снимка"
    assert symbol["chart_levels"][1]["forecast_zone"]["condition"] == "H4 rejection"
    latest = vl.latest_assistant_forecast()
    assert latest["symbols"]["EURUSD"]["scenario_probabilities"]["down_pct"] == 55
    assert "market_snapshot" not in latest


def test_assistant_forecast_grades_at_first_completed_hourly_bar_after_36h():
    thesis = market()
    thesis["generated"] = "2026-12-01T00:00:00+00:00"
    snapshot = verdict.market_snapshot(thesis)
    snapshot["symbols"] = {"EURUSD": snapshot["symbols"]["EURUSD"]}
    forecast = {"market_snapshot": snapshot, "symbols": {"EURUSD": {
        "bias": "short", "verdict": "wait", "conviction": 2,
        "scenario_probabilities": {"up_pct": 20, "down_pct": 50, "sideways_pct": 30},
        "reversal_zones": [], "reason": "test", "plan": "wait", "invalidates": "above level",
    }}}
    rec = vl.record_assistant(thesis, forecast, "assistant-test", horizon_hours=36)
    archive = vl._load()
    archive["records"][0]["forecast_at"] = "2026-12-01T00:00:00+00:00"
    archive["records"][0]["response_at"] = "2026-12-01T00:00:00+00:00"
    vl._save(archive)
    index = pd.date_range("2026-12-02T10:00:00+00:00", periods=5, freq="h")
    frame = pd.DataFrame({"open": [1.08] * 5, "high": [1.10] * 5,
                          "low": [1.07] * 5, "close": [1.08, 1.09, 1.09, 1.09, 1.09]},
                         index=index)
    vl._FETCH_OVERRIDE = lambda *_args: frame
    result = vl.grade_assistant(now=datetime.fromisoformat("2026-12-02T14:00:00+00:00"), force=True)
    assert result["graded"] == 1
    outcome = vl.get_record(rec["id"])["symbols"]["EURUSD"]["hourly_outcome"]
    assert outcome["status"] == "graded"
    assert outcome["actual_bar_end"] == "2026-12-02T12:00:00+00:00"
    assert outcome["direction_hit"] == -1
    assert outcome["net_return_after_costs_pct"] is None


def test_prompt_receives_only_verified_numeric_feedback_not_old_prose():
    thesis = market()
    archive_ai(thesis, ai_response())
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


def test_structured_scenarios_validate_sum_and_zones_must_quote_input_level():
    thesis = market()
    answer = ai_response()
    assert verdict.validate_structured_forecast(answer, thesis) is None
    answer["symbols"]["EURUSD"]["scenario_probabilities"]["down_pct"] = 59
    assert "sum to 100" in verdict.validate_structured_forecast(answer, thesis)
    answer = ai_response()
    answer["symbols"]["EURUSD"]["reversal_zones"][0]["level"] = 1.11
    assert "exact candidate level" in verdict.validate_structured_forecast(answer, thesis)
    answer = ai_response()
    answer["symbols"].pop("BTCUSD")
    assert "exactly match" in verdict.validate_structured_forecast(answer, thesis)


def test_unpriced_symbol_must_be_skip_with_null_probability():
    thesis = market()
    thesis["symbols"]["BTCUSD"]["ok"] = False
    thesis["symbols"]["BTCUSD"]["levels"] = {}
    answer = ai_response()
    answer["symbols"]["BTCUSD"]["scenario_probabilities"] = None
    answer["symbols"]["BTCUSD"]["reversal_zones"] = []
    assert verdict.validate_structured_forecast(answer, thesis) is None
    answer["symbols"]["BTCUSD"]["verdict"] = "wait"
    assert "requires skip" in verdict.validate_structured_forecast(answer, thesis)


def test_prompt_contains_scenarios_and_unverified_finality_warning():
    prompt = verdict.build_prompt(market())
    assert '"scenario_probabilities"' in prompt
    assert '"reversal_zones"' in prompt
    assert '"candidate_reversal_levels"' in prompt
    assert "не безусловная вероятность" in prompt


def test_grade_anchors_horizon_to_market_snapshot_not_ai_completion(monkeypatch):
    thesis = market()
    answer = ai_response(generated="2026-12-02T00:10:00+00:00")
    rec = archive_ai(thesis, answer)
    bars = pd.DataFrame(
        {"open": [1.08], "high": [1.09], "low": [1.06], "close": [1.07]},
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
    rec = archive_ai(thesis, ai_response())
    bars = pd.DataFrame(
        {"open": [1.08, 1.09, 1.10, 60000, 61000],
         "high": [1.10, 1.11, 1.12, 62000, 63000],
         "low": [1.06, 1.08, 1.09, 59000, 60000],
         "close": [1.09, 1.10, 1.11, 61000, 62000]},
        index=pd.date_range("2026-12-02", periods=5, tz="UTC", freq="D"),
    )
    # One isolated frame is sufficient to check grading rules; BTC's scale
    # doesn't matter for the non-directional observed-move assertion.
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda ticker, interval, range_: bars)
    result = vl.grade(today=datetime(2026, 12, 9, tzinfo=timezone.utc), ai_only=True)
    stored = vl.get_record(rec["id"])
    skip = stored["symbols"]["BTCUSD"]["horizons"]["1"]
    assert result["graded"] == 7  # six symbol/horizon outcomes + one zone observation
    assert skip["status"] == "graded"
    assert skip["direction_correct"] is None
    assert "bias_return_pct" not in skip
    assert skip["absolute_return_pct"] > 0
    feedback = vl.feedback_context()
    assert feedback["graded_abstentions"] == 1
    assert feedback["abstention_by_horizon"]["1"]["n"] == 1


def test_zone_outcome_requires_touch_and_reports_observed_excursions_only(monkeypatch):
    thesis = market()
    rec = archive_ai(thesis, ai_response())
    bars = pd.DataFrame(
        {"open": [1.09, 1.10, 1.09],
         "high": [1.11, 1.11, 1.10],
         "low": [1.08, 1.08, 1.07],
         "close": [1.10, 1.09, 1.08]},
        index=pd.date_range("2026-12-02", periods=3, tz="UTC", freq="D"),
    )
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda ticker, interval, range_: bars)
    vl.grade(today=datetime(2026, 12, 7, tzinfo=timezone.utc), ai_only=True, force=True)
    zone = vl.get_record(rec["id"])["symbols"]["EURUSD"]["reversal_zones"][0]["outcome"]
    assert zone["status"] == "touched_observed"
    assert zone["bars_to_touch"] == 1
    assert zone["reaction_class"] is None
    assert zone["post_touch_mfe_pct_in_expected_direction"] > 0
    assert "threshold not preregistered" in zone["note"]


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
    monkeypatch.setattr(verdict, "_attempt", lambda *args, **kwargs: (response, "", 800, False, json.dumps(response)))

    result = verdict.get_verdict(thesis, force=True)
    assert result["ok"] is True
    assert result["model"] == "test-model"
    assert result["archive_id"]
    rows = vl.list_records()["records"]
    assert len(rows) == 1
    assert rows[0]["record_type"] == "ai_verdict"
    assert rows[0]["symbols"]["EURUSD"]["ai_verdict"] == "short"
    assert rows[0]["prompt_sha256"]
    full_record = vl.get_record(rows[0]["id"])
    assert "market_read" in full_record["prompt_text"]
    assert full_record["timestamp_order_valid"] is True
    assert full_record["market_snapshot_sha256"]
    assert full_record["prompt_version"] and full_record["rules_version"]
    assert full_record["raw_model_text"].startswith("{")
    # Cache hit must reuse the exact captured market snapshot and never duplicate.
    cached = verdict.get_verdict(thesis, force=False)
    assert cached["cached"] is True
    assert cached["archive_id"] == rows[0]["id"]
    assert vl.list_records()["count"] == 1


def test_bad_timestamp_order_is_retained_for_audit_but_excluded_from_feedback():
    thesis = market()
    answer = ai_response()
    answer["generated"] = "2026-12-01T09:00:00+00:00"  # response before request
    rec = vl.record_ai(thesis, answer, verdict.market_snapshot(thesis),
                       request_at="2026-12-01T10:02:00+00:00")
    assert rec["timestamp_order_valid"] is False
    assert vl.feedback_context()["verified_ai_forecasts"] == 0


def test_no_touch_is_only_marked_after_full_observation_window(monkeypatch):
    thesis = market()
    rec = archive_ai(thesis, ai_response())
    bars = pd.DataFrame(
        {"open": [1.04, 1.05, 1.06], "high": [1.06, 1.07, 1.08],
         "low": [1.03, 1.04, 1.05], "close": [1.05, 1.06, 1.07]},
        index=pd.date_range("2026-12-02", periods=3, tz="UTC", freq="D"),
    )
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda ticker, interval, range_: bars)
    vl.grade(today=datetime(2026, 12, 7, tzinfo=timezone.utc), ai_only=True, force=True)
    zone = vl.get_record(rec["id"])["symbols"]["EURUSD"]["reversal_zones"][0]["outcome"]
    assert zone["status"] == "not_touched"
    assert zone["reaction_class"] is None


# ── грейдер assistant_forecast: зоны и сценарий по закрытым H1-барам ─────────
SNAPSHOT_AT = "2026-12-01T00:00:00+00:00"
TARGET_AT = "2026-12-02T12:00:00+00:00"   # +36 ч


def archive_assistant(thesis=None, atr_h1=0.01, zones=None, probs=None):
    thesis = thesis or market()
    thesis["generated"] = SNAPSHOT_AT
    if atr_h1 is None:
        thesis["symbols"]["EURUSD"]["levels"].pop("atr_h1", None)
    else:
        thesis["symbols"]["EURUSD"]["levels"]["atr_h1"] = atr_h1
    snapshot = verdict.market_snapshot(thesis)
    snapshot["symbols"] = {"EURUSD": snapshot["symbols"]["EURUSD"]}
    forecast = {"market_snapshot": snapshot, "market_read": "test read",
                "total_risk_note": "test risk",
                "symbols": {"EURUSD": {
                    "bias": "short", "verdict": "wait", "conviction": 2,
                    "scenario_probabilities": probs or {"up_pct": 20, "down_pct": 50, "sideways_pct": 30},
                    "reversal_zones": zones if zones is not None else [
                        {"basis": "zone_above", "level": 1.10, "direction_after_touch": "down",
                         "reaction_probability_pct": 55, "condition": "H1 close below level"}],
                    "reason": "test", "plan": "wait for the zone", "invalidates": "H1 close above 1.105",
                }}}
    rec = vl.record_assistant(thesis, forecast, "assistant-test", horizon_hours=36)
    data = vl._load()
    for row in data["records"]:
        if row.get("id") == rec["id"]:
            # forecast_at — время формулировки прогноза; в тесте он совпадает со снимком
            row["forecast_at"] = SNAPSHOT_AT
            row["response_at"] = SNAPSHOT_AT
    vl._save(data)
    return rec


def hourly_frame(rows):
    """rows: list of (high, low, close) по часам, начиная с SNAPSHOT_AT."""
    index = pd.date_range(SNAPSHOT_AT, periods=len(rows), freq="h", tz="UTC")
    return pd.DataFrame(
        {"open": [1.08] * len(rows),
         "high": [r[0] for r in rows], "low": [r[1] for r in rows], "close": [r[2] for r in rows]},
        index=index)


FLAT = (1.09, 1.075, 1.085)


def test_assistant_entry_rule_is_fixed_before_outcome(monkeypatch):
    thesis = market()
    thesis["symbols"]["EURUSD"]["levels"]["entry"] = 1.081
    thesis["symbols"]["EURUSD"]["direction"]["direction"] = "long"
    snapshot = verdict.market_snapshot(thesis)
    snapshot["symbols"] = {"EURUSD": snapshot["symbols"]["EURUSD"]}
    forecast = {"market_snapshot": snapshot, "market_read": "test", "total_risk_note": "test",
                "symbols": {"EURUSD": {
                    "bias": "long", "verdict": "wait", "conviction": 3,
                    "scenario_probabilities": {"up_pct": 40, "down_pct": 25, "sideways_pct": 35},
                    "reversal_zones": [{"basis": "entry", "level": 1.081,
                                        "direction_after_touch": "up",
                                        "reaction_probability_pct": 55,
                                        "condition": "H1 close above entry"}],
                    "reason": "test", "plan": "enter on H1 close above entry"}}}
    rec = vl.record_assistant(thesis, forecast, "assistant-test", horizon_hours=36)
    rule = rec["symbols"]["EURUSD"]["entry_rule"]
    assert rule["level"] == 1.081 and rule["direction"] == "long"
    assert "close >= level" in rule["trigger"] and rule["horizon_hours"] == 36
    assert rule["size_pct"] == 60 and rule["conviction"] == 3
    assert "not an executed order" in rule["note"]


def test_entry_markers_include_preregistered_zone_arrows_for_older_records(monkeypatch):
    # Старые записи не имеют entry_rule, но их зоны уже зарегистрировали
    # условие касания — стрелка обязана появиться из этого условия, а не из
    # нового правила, придуманного после факта.
    archive_assistant()
    rows = [FLAT] * 3 + [(1.101, 1.095, 1.099)] + [FLAT] * 32
    frame = hourly_frame(rows)
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: frame)
    vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    lookup = lambda sym: [{"time": int(ts.timestamp()), "close": float(r.close)}
                          for ts, r in frame.iterrows()]
    markers = vl.entry_markers(symbol="EURUSD", candle_lookup=lookup)
    zone_markers = [m for m in markers if m["marker_type"] == "zone"]
    assert len(zone_markers) == 1
    m = zone_markers[0]
    assert m["fired"] and m["time"] == int(frame.index[3].timestamp())
    assert m["direction"] == "short" and m["basis"] == "zone_above"
    assert m["probability_pct"] == 55 and m["status"] in ("hit", "graded")
    assert "not an executed order" in m["note"]


def test_assistant_grade_records_move_capture_not_only_direction(monkeypatch):
    archive_assistant()
    # short от 1.08: минимум 1.06 дал favorable 1.85%, полный размах 1.09/1.06.
    rows = [FLAT] * 5 + [(1.075, 1.06, 1.065)] + [FLAT] * 30
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: hourly_frame(rows))
    vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    hourly = vl.get_record(vl.list_records()["records"][0]["id"])["symbols"]["EURUSD"]["hourly_outcome"]
    assert hourly["status"] == "graded" and hourly["direction_hit"] == -1
    assert hourly["window_low"] == 1.06 and hourly["window_high"] == 1.09
    assert hourly["favorable_excursion_pct"] > 0
    assert hourly["adverse_excursion_pct"] > 0
    assert 0 <= hourly["move_capture_pct"] <= 100
    assert hourly["bars_to_favorable"] == 6


def test_assistant_zone_reaction_is_graded_by_preregistered_band(monkeypatch):
    archive_assistant()
    # касание на 6-м баре, на 7-м уровень - low = 0.011 ≥ 0.5·ATR (0.005) → реакция
    rows = [FLAT] * 5 + [(1.1005, 1.09, 1.095), (1.098, 1.089, 1.09)] + [FLAT] * 30
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: hourly_frame(rows))
    result = vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    zone = vl.get_record(vl.list_records()["records"][0]["id"])["symbols"]["EURUSD"]["reversal_zones"][0]["outcome"]
    assert result["graded"] == 1
    assert zone["status"] == "touched_reacted" and zone["reaction_hit"] is True
    assert zone["bars_to_touch"] == 6 and zone["bars_to_reaction"] == 1
    assert zone["atr_h1"] == 0.01 and zone["reaction_band"] == 0.005
    assert zone["post_touch_mfe_atr"] >= 1.0
    # критерий сохранён вместе с исходом и зафиксирован до просмотра факта
    assert "0.5·ATR(H1)" in zone["criterion"] and "6 закрытых H1-баров" in zone["criterion"]
    assert zone["bars_observed"] == 36


def test_assistant_zone_cancellation_is_a_miss_not_an_absence(monkeypatch):
    archive_assistant()
    # касание, затем закрытие на 0.006 выше уровня → отмена
    rows = ([FLAT] * 5 + [(1.1005, 1.09, 1.095)]
            + [(1.108, 1.099, 1.107)] + [FLAT] * 29)
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: hourly_frame(rows))
    vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    zone = vl.get_record(vl.list_records()["records"][0]["id"])["symbols"]["EURUSD"]["reversal_zones"][0]["outcome"]
    assert zone["status"] == "touched_failed" and zone["reaction_hit"] is False
    assert zone["bars_to_cancellation"] == 1


def test_assistant_zone_without_touch_waits_for_full_window(monkeypatch):
    archive_assistant()
    partial = hourly_frame([FLAT] * 12)          # только 12 ч из 36
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: partial)
    vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    zone = vl.get_record(vl.list_records()["records"][0]["id"])["symbols"]["EURUSD"]["reversal_zones"][0]["outcome"]
    assert zone["status"] == "pending" and zone["bars_observed"] == 12

    full = hourly_frame([FLAT] * 36 + [(1.09, 1.075, 1.082)])
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: full)
    vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    zone = vl.get_record(vl.list_records()["records"][0]["id"])["symbols"]["EURUSD"]["reversal_zones"][0]["outcome"]
    assert zone["status"] == "not_touched" and zone["bars_observed"] == 36
    assert zone["reaction_hit"] is None


def test_assistant_zone_touch_in_last_bar_has_no_followup_yet(monkeypatch):
    archive_assistant()
    rows = [FLAT] * 35 + [(1.1005, 1.09, 1.095)] + [(1.098, 1.089, 1.082)]
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: hourly_frame(rows))
    vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    zone = vl.get_record(vl.list_records()["records"][0]["id"])["symbols"]["EURUSD"]["reversal_zones"][0]["outcome"]
    # пока действует грация, исход остаётся pending: бары после касания ещё могут прийти
    assert zone["status"] == "pending" and zone["bars_to_touch"] == 36
    settled = datetime.fromisoformat(TARGET_AT) + timedelta(hours=7)
    vl.grade_assistant(now=settled, force=True)
    zone = vl.get_record(vl.list_records()["records"][0]["id"])["symbols"]["EURUSD"]["reversal_zones"][0]["outcome"]
    assert zone["status"] == "touched_no_followup" and zone["post_touch_bars"] == 0


def test_assistant_session_market_zone_becomes_terminal_not_endless(monkeypatch):
    """DAX-подобный случай: за горизонт источник даёт мало почасовых баров."""
    archive_assistant()
    rows = [FLAT] * 12 + [(1.09, 1.075, 1.082)]
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: hourly_frame(rows))
    settled = datetime.fromisoformat(TARGET_AT) + timedelta(hours=7)
    vl.grade_assistant(now=settled, force=True)
    zone = vl.get_record(vl.list_records()["records"][0]["id"])["symbols"]["EURUSD"]["reversal_zones"][0]["outcome"]
    assert zone["status"] == "not_measurable" and zone["bars_observed"] == 13
    assert zone["observation_partial"] is True
    assert "меньше порога" in zone["note"]
    item = vl.get_record(vl.list_records()["records"][0]["id"])["symbols"]["EURUSD"]
    assert item["hourly_outcome"]["status"] == "not_measurable"
    assert item["scenario_outcome"]["status"] == "not_measurable"
    # терминальный статус: повторный грейд не перечитывает источник бесконечно
    assert vl.grade_assistant(now=settled, force=True)["pending_until_horizon"] == 0


def test_assistant_scenario_outcome_scores_brier_against_declared_probs(monkeypatch):
    archive_assistant()
    rows = [FLAT] * 36
    rows[-1] = (1.09, 1.075, 1.082)   # закрытие на горизонте
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: hourly_frame(rows))
    vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    item = vl.get_record(vl.list_records()["records"][0]["id"])["symbols"]["EURUSD"]
    sc = item["scenario_outcome"]
    # сигма = ATR·sqrt(36)/2 = 0.03, полоса боковика = 0.015 → Δ 0.002 = sideways
    assert sc["status"] == "graded" and sc["realized_class"] == "sideways"
    assert abs(sc["sigma_estimate_price"] - 0.03) < 1e-9
    assert abs(sc["sideways_band_price"] - 0.015) < 1e-9
    # Brier = mean((0.2)² + (0.5)² + (1-0.3)²) = 0.26
    assert abs(sc["brier_score"] - 0.26) < 1e-6
    assert "sqrt(36)" in sc["criterion"]
    assert item["hourly_outcome"]["direction_hit"] == -1  # шорт против +0.185%


def test_assistant_grading_without_snapshot_atr_is_not_measurable(monkeypatch):
    archive_assistant(atr_h1=None)
    rows = [FLAT] * 36 + [(1.09, 1.075, 1.082)]
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: hourly_frame(rows))
    vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    item = vl.get_record(vl.list_records()["records"][0]["id"])["symbols"]["EURUSD"]
    assert item["hourly_outcome"]["status"] == "graded"   # направление считается без ATR
    assert item["reversal_zones"][0]["outcome"]["status"] == "not_measurable"
    assert item["scenario_outcome"]["status"] == "not_measurable"
    # not_measurable — терминальный статус: повторный грейд не бесконечен
    assert vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)["pending_until_horizon"] == 0


def test_assistant_expired_skip_without_scenario_probs_is_terminal(monkeypatch):
    """Skip без scenario_probabilities не должен висеть вечным pending."""
    thesis = market()
    thesis["generated"] = SNAPSHOT_AT
    snapshot = verdict.market_snapshot(thesis)
    snapshot["symbols"] = {"BTCUSD": snapshot["symbols"]["BTCUSD"]}
    forecast = {"market_snapshot": snapshot, "market_read": "test",
                "total_risk_note": "test",
                "symbols": {"BTCUSD": {
                    "bias": "none", "verdict": "skip", "conviction": 1,
                    "scenario_probabilities": None, "reversal_zones": [],
                    "reason": "no coverage", "plan": "observe",
                    "invalidates": "coverage appears"}}}
    rec = vl.record_assistant(thesis, forecast, "assistant-test", horizon_hours=36)
    data = vl._load()
    for row in data["records"]:
        if row.get("id") == rec["id"]:
            row["forecast_at"] = SNAPSHOT_AT
            row["response_at"] = SNAPSHOT_AT
            # как в живом журнале: направление уже graded, сценария ещё нет
            row["symbols"]["BTCUSD"]["hourly_outcome"] = {
                "status": "graded", "horizon_hours": 36}
    vl._save(data)

    def _no_fetch(*_args):
        raise AssertionError("терминальный skip-сценарий не должен требовать сети")

    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", _no_fetch)
    result = vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    item = vl.get_record(rec["id"])["symbols"]["BTCUSD"]
    scenario = item["scenario_outcome"]
    assert scenario["status"] == "not_measurable"
    assert "scenario_probabilities" in scenario["note"]
    assert scenario["bar_finality"].startswith("terminal")
    assert result["graded"] == 1
    assert result["pending_until_horizon"] == 0
    again = vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    assert again["graded"] == 0 and again["pending_until_horizon"] == 0


def test_assistant_grading_is_idempotent(monkeypatch):
    archive_assistant()
    rows = [FLAT] * 5 + [(1.1005, 1.09, 1.095), (1.098, 1.089, 1.09)] + [FLAT] * 30 + [(1.09, 1.075, 1.082)]
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: hourly_frame(rows))
    now = datetime.fromisoformat(TARGET_AT)
    first = vl.grade_assistant(now=now, force=True)
    second = vl.grade_assistant(now=now, force=True)
    assert first["graded"] == 1
    assert second["graded"] == 0 and second["pending_until_horizon"] == 0


def test_feedback_context_carries_assistant_capture_into_prompt(monkeypatch):
    archive_assistant()
    rows = [FLAT] * 5 + [(1.075, 1.06, 1.065)] + [FLAT] * 30
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: hourly_frame(rows))
    vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    feedback = vl.feedback_context()
    assistant = feedback["assistant"]
    assert assistant["assistant_graded"] == 1
    assert assistant["short"]["n"] == 1
    assert assistant["short"]["mean_move_capture_pct"] is not None
    assert any("capture=" in lesson for lesson in assistant["lessons"])
    assert "not a fill, not PnL" in assistant["capture_semantics"]
    prompt = verdict.build_prompt(market(), feedback)
    assert "ПРОВЕРЕННАЯ ИСТОРИЯ" in prompt
    assert "capture=" in prompt


def test_pattern_levels_are_allowed_as_reversal_zones():
    thesis = market()
    thesis["symbols"]["EURUSD"]["levels"]["price"] = 1.08
    snapshot = verdict.market_snapshot(thesis)
    snapshot["symbols"]["EURUSD"]["candidate_reversal_levels"].append(
        {"basis": "pattern.triangle.symmetric.breakout", "level": 1.085,
         "time": "2026-12-01T10:00:00+00:00", "direction": "long"})
    forecast = {"market_snapshot": snapshot, "market_read": "test", "total_risk_note": "test",
                "symbols": {"EURUSD": {
                    "bias": "long", "verdict": "wait", "conviction": 3,
                    "scenario_probabilities": {"up_pct": 40, "down_pct": 25, "sideways_pct": 35},
                    "reversal_zones": [{"basis": "pattern.triangle.symmetric.breakout",
                                        "level": 1.085, "direction_after_touch": "up",
                                        "reaction_probability_pct": 55, "condition": "H1 close above level"}],
                    "reason": "test", "plan": "enter on pattern breakout"}}}
    rec = vl.record_assistant(thesis, forecast, "assistant-test", horizon_hours=36)
    assert rec["symbols"]["EURUSD"]["reversal_zones"][0]["basis"].startswith("pattern.")


def test_entry_markers_place_archive_arrows_on_real_closed_bars(monkeypatch):
    th = market()
    th["generated"] = SNAPSHOT_AT
    th["symbols"]["EURUSD"]["levels"]["entry"] = 1.075
    th["symbols"]["EURUSD"]["direction"]["direction"] = "short"
    archive_assistant(th)
    rows = [FLAT] * 3 + [(1.09, 1.07, 1.074)] + [FLAT] * 32
    frame = hourly_frame(rows)
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda *_a: frame)
    vl.grade_assistant(now=datetime.fromisoformat(TARGET_AT), force=True)
    lookup = lambda sym: [{"time": int(ts.timestamp()), "close": float(r.close)}
                          for ts, r in frame.iterrows()]
    markers = vl.entry_markers(symbol="EURUSD", candle_lookup=lookup)
    assert len(markers) == 1
    m = markers[0]
    assert m["fired"] and m["time"] == int(frame.index[3].timestamp())
    assert m["price"] == 1.074 and m["direction"] == "short"
    assert m["status"] == "miss" and m["size_pct"] == 40  # вход сработал, но исход к цели — убыточный
    assert "not an executed order" in m["note"]
