# -*- coding: utf-8 -*-
"""Tests for the v2 AI analyst prompt, validator, archive and scenario grader."""
import copy
import json
from pathlib import Path

import pytest

from liquidity_desk.core import verdict_log
from liquidity_desk.llm import verdict

SESSION = {"utc_hour": 9, "session": "Лондон — высокая волатильность",
           "kill_zone": True, "kill_zone_name": "london"}
RULES = [
    {"id": "r1", "rule": "Правило один: D1 и H4 согласны.",
     "condition": "trends.d1 == trends.h4", "check": "сверить trends.d1 и trends.h4"},
    {"id": "r2", "rule": "Правило два: holdout_ok истинен.",
     "condition": "backtest.holdout_ok == true", "check": "проверить backtest.holdout_ok"},
]


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    monkeypatch.setenv("LD_PATTERNS", "0")
    monkeypatch.setattr(verdict, "SYSTEM_RULES_FILE", Path("/nonexistent/system_rules.json"))
    monkeypatch.setattr(verdict, "CALENDAR_CACHE_FILE", Path("/nonexistent/calendar_cache.json"))
    monkeypatch.setattr(verdict, "MACRO_CONTEXT_FILE", Path("/nonexistent/macro_context.json"))
    monkeypatch.setattr(verdict, "POSITIONS_FILE", Path("/nonexistent/positions.json"))


def make_thesis():
    return {
        "generated": "2026-12-30T09:00:00+00:00",
        "source": "test",
        "breadth": {"long": ["XAUUSD"], "short": [], "none": ["BAD"]},
        "calendar": {"ok": True, "status": "ok", "stale": False, "events": 0, "uncovered": []},
        "sentiment_meta": {},
        "symbols": {
            "XAUUSD": {
                "ok": True,
                "levels": {
                    "price": 4500.0, "engine_signal": "buy",
                    "entry": 4490.0, "sl": 4470.0, "tp": 4540.0,
                    "zone_below": 4480.0, "zone_above": 4520.0,
                    "support": 4475.0, "resistance": 4525.0, "equilibrium": 4500.0,
                    "rsi_h1": 55.0, "atr_h1": 12.5,
                    "range": {"low": 4450.0, "high": 4550.0},
                    "fib": {"0.5": 4500.0},
                    "mtf": {"m15": [4495.0]},
                },
                "direction": {
                    "direction": "long", "conviction": 2,
                    "trends": {"trend_w1": "bullish", "trend_d1": "bullish",
                               "trend_h4": "bullish", "trend_h1": "bullish"},
                    "reasons": ["D1 и H4 бычьи"], "risks": ["новости"],
                },
                "quality": {"issues": []},
                "validation": {"dev": {"n": 10}, "oos": {"n": 3},
                               "holdout": {"n": 2}, "holdout_ok": False},
                "sentiment": {}, "news": "нет новостей", "headlines": [],
                "timing": {"kill_zone": True, "kill_zone_name": "london",
                           "veto": False, "veto_reason": None},
                "params": {"atr_mult": 1.5},
            },
            "BAD": {
                "ok": False, "error": "no data",
                "levels": {},
                "direction": {"direction": "none", "conviction": 0, "trends": {},
                              "reasons": [], "risks": []},
                "quality": {"issues": ["no data"]},
                "timing": {"kill_zone": False, "kill_zone_name": None,
                           "veto": True, "veto_reason": "no data"},
                "sentiment": {}, "news": "нет", "headlines": [], "validation": None,
            },
        },
    }


def _base_symbol_row():
    return {
        "step_a_independent": {
            "htf_bias": "bullish", "structure": "uptrend",
            "independent_direction": "long",
            "volatility": {"atr_h1": 12.5, "assessment": "normal"},
            "session": dict(SESSION),
            "key_levels": [{"level": 4475.0, "basis": "support", "role": "support"}],
            "scenario_probabilities": {"up_pct": 50, "down_pct": 30, "sideways_pct": 20},
            "reversal_zones": [],
            "risks": ["новости против позиции"],
            "data_trust": "срез пригоден, календарь недоступен",
            "invalidates": "закрытие H1 ниже 4475",
        },
        "step_b_system_check": {
            "status": "SYSTEM_RULES_NOT_SET", "checks": [], "system_signal": "unknown",
        },
        "step_c_filters": {
            "news": {"status": "NO_DATA", "reason": "календарь недоступен"},
            "liquidity_session": {"status": "OK", "reason": "London kill-zone"},
            "macro_regime": {"status": "NO_DATA", "reason": "макро-данных нет"},
            "correlation_open_positions": {"status": "OK", "reason": "открытых позиций нет"},
        },
        "step_d_verdict": {
            "verdict": "WAIT", "direction": "long", "confidence": 2,
            "confidence_anchors": ["только независимый рыночный разбор"],
            "confirmations": [{"source": "market", "name": "htf_alignment",
                               "detail": "W1/D1/H4 бычьи"}],
            "divergence": {"present": False, "independent_side": "long",
                           "system_side": "unknown", "note": "система не настроена"},
            "reason": "независимый разбор бычий, но система не настроена",
            "plan": "ждать настройки правил; cost-adjusted R и breakeven WR из cost_context",
        },
    }


def _base_bad_row():
    return {
        "step_a_independent": {
            "htf_bias": "unknown", "structure": "unknown",
            "independent_direction": "none",
            "volatility": {"atr_h1": None, "assessment": "unknown"},
            "session": dict(SESSION),
            "key_levels": [],
            "scenario_probabilities": None,
            "reversal_zones": [],
            "risks": ["нет валидной цены"],
            "data_trust": "цена отсутствует",
            "invalidates": "появление валидной цены",
        },
        "step_b_system_check": {
            "status": "SYSTEM_RULES_NOT_SET", "checks": [], "system_signal": "unknown",
        },
        "step_c_filters": {
            "news": {"status": "NO_DATA", "reason": "календарь недоступен"},
            "liquidity_session": {"status": "OK", "reason": "нет данных для оценки"},
            "macro_regime": {"status": "NO_DATA", "reason": "макро-данных нет"},
            "correlation_open_positions": {"status": "OK", "reason": "открытых позиций нет"},
        },
        "step_d_verdict": {
            "verdict": "SKIP", "direction": "none", "confidence": 1,
            "confidence_anchors": ["нет валидной цены"],
            "confirmations": [],
            "divergence": {"present": False, "independent_side": "none",
                           "system_side": "unknown", "note": "нет данных"},
            "reason": "нет валидной цены", "plan": "наблюдать",
        },
    }


def base_answer():
    return {
        "schema_version": 2,
        "market_read": "Рынок смешанный, золото в восходящей структуре.",
        "total_risk_note": "суммарный риск умеренный",
        "system_check_status": "SYSTEM_RULES_NOT_SET",
        "system_rules_version": None,
        "symbols": {
            "XAUUSD": _base_symbol_row(),
            "BAD": _base_bad_row(),
        },
    }


def _install_rules(monkeypatch, tmp_path, rules=None):
    path = tmp_path / "system_rules.json"
    path.write_text(json.dumps({"version": "test-1", "rules": rules or RULES},
                               ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(verdict, "SYSTEM_RULES_FILE", path)
    return rules or RULES


def _with_rules(answer, rules):
    answer = copy.deepcopy(answer)
    answer["system_check_status"] = "OK"
    answer["system_rules_version"] = "test-1"
    checks = [{"rule_id": r["id"], "rule_text": r["rule"], "result": "pass",
               "evidence": "проверено по срезу"} for r in rules]
    for sym, row in answer["symbols"].items():
        row["step_b_system_check"] = {
            "status": "OK", "checks": copy.deepcopy(checks),
            "system_signal": "long" if sym == "XAUUSD" else "unknown",
        }
        row["step_d_verdict"]["divergence"] = {
            "present": False,
            "independent_side": row["step_a_independent"]["independent_direction"],
            "system_side": "long" if sym == "XAUUSD" else "unknown",
            "note": "стороны согласны",
        }
    x = answer["symbols"]["XAUUSD"]["step_d_verdict"]
    x.update({
        "verdict": "EXECUTE", "direction": "long", "confidence": 3,
        "confidence_anchors": ["A и B согласны", "2 подтверждения"],
        "confirmations": [
            {"source": "market", "name": "htf_alignment", "detail": "D1/H4 bullish"},
            {"source": "system", "name": "rule_r1_pass", "detail": "r1 pass"},
        ],
        "reason": "независимый разбор и правила согласны",
        "plan": "вход по плану; cost-adjusted R из cost_context",
    })
    return answer


def test_prompt_v2_has_grader_sideways_definition_and_raises_version():
    assert "АТР" not in verdict.PROMPT_HEAD_V2  # Cyrillic typo guard
    assert "ATR(H1)*sqrt(N)/2*0.5" in verdict.PROMPT_HEAD_V2
    assert "sideways" in verdict.PROMPT_HEAD_V2
    for marker in ("ШАГ A", "ШАГ B", "ШАГ C", "ШАГ D", "SYSTEM_RULES_NOT_SET",
                   "EXECUTE", "SKIP", "WAIT", "MANUAL_REVIEW", "Double-count"):
        assert marker in verdict.PROMPT_HEAD_V2
    assert verdict.prompt_version() != verdict.legacy_prompt_version()
    assert verdict.prompt_version() == verdict.prompt_version()


def test_build_prompt_includes_rules_or_not_set(monkeypatch, tmp_path):
    thesis = make_thesis()
    prompt = verdict.build_prompt(thesis)
    assert "SYSTEM_RULES_NOT_SET" in prompt
    assert "ATR(H1)*sqrt(N)/2*0.5" in prompt
    assert "candidate_reversal_levels" in prompt
    rules = _install_rules(monkeypatch, tmp_path)
    prompt2 = verdict.build_prompt(thesis)
    assert rules[0]["rule"] in prompt2
    assert rules[1]["rule"] in prompt2
    assert prompt2 != prompt


def test_valid_v2_answer_without_rules_passes():
    thesis = make_thesis()
    assert verdict.validate_structured_forecast(base_answer(), thesis) is None


def test_valid_v2_answer_with_rules_and_execute_passes(monkeypatch, tmp_path):
    rules = _install_rules(monkeypatch, tmp_path)
    thesis = make_thesis()
    answer = _with_rules(base_answer(), rules)
    assert verdict.validate_structured_forecast(answer, thesis) is None


def test_sum_100_violation_rejected():
    thesis = make_thesis()
    answer = base_answer()
    answer["symbols"]["XAUUSD"]["step_a_independent"]["scenario_probabilities"] = {
        "up_pct": 51, "down_pct": 30, "sideways_pct": 20}
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "sum to 100" in err


def test_level_not_from_snapshot_rejected():
    thesis = make_thesis()
    answer = base_answer()
    answer["symbols"]["XAUUSD"]["step_a_independent"]["key_levels"] = [
        {"level": 4499.0, "basis": "support", "role": "support"}]
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "key_level must quote an exact candidate level/basis" in err
    answer = base_answer()
    answer["symbols"]["XAUUSD"]["step_a_independent"]["reversal_zones"] = [{
        "level": 4501.0, "basis": "support", "direction_after_touch": "up",
        "reaction_probability_pct": 55, "condition": "закрытие H1 выше"}]
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "reversal zone must quote an exact candidate level/basis" in err


def test_divergence_requires_wait_or_manual_review(monkeypatch, tmp_path):
    rules = _install_rules(monkeypatch, tmp_path)
    thesis = make_thesis()
    answer = _with_rules(base_answer(), rules)
    x = answer["symbols"]["XAUUSD"]
    x["step_a_independent"].update({
        "htf_bias": "bearish", "structure": "downtrend",
        "independent_direction": "short",
        "scenario_probabilities": {"up_pct": 25, "down_pct": 55, "sideways_pct": 20},
    })
    x["step_b_system_check"]["system_signal"] = "long"
    x["step_d_verdict"].update({
        "verdict": "EXECUTE", "direction": "long",
        "divergence": {"present": True, "independent_side": "short",
                       "system_side": "long", "note": "A вниз, система вверх"},
    })
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "divergence requires WAIT or MANUAL_REVIEW" in err
    for verdict_name in ("WAIT", "MANUAL_REVIEW"):
        x["step_d_verdict"]["verdict"] = verdict_name
        x["step_d_verdict"]["direction"] = "none"
        assert verdict.validate_structured_forecast(answer, thesis) is None


def test_system_rules_not_set_forbids_execute():
    thesis = make_thesis()
    answer = base_answer()
    x = answer["symbols"]["XAUUSD"]["step_d_verdict"]
    x.update({
        "verdict": "EXECUTE", "direction": "long", "confidence": 3,
        "confirmations": [
            {"source": "market", "name": "htf_alignment", "detail": "D1/H4 bullish"},
            {"source": "filter", "name": "liquidity_session_ok",
             "detail": "сессия подходит"},
        ],
    })
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "EXECUTE requires configured and checked system rules" in err


def test_rules_check_literal_quote_and_all_rules(monkeypatch, tmp_path):
    rules = _install_rules(monkeypatch, tmp_path)
    thesis = make_thesis()
    answer = _with_rules(base_answer(), rules)
    checks = answer["symbols"]["XAUUSD"]["step_b_system_check"]["checks"]
    checks[0]["rule_text"] = "пересказ правила, не цитата"
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "literally" in err
    answer = _with_rules(base_answer(), rules)
    fresh_checks = answer["symbols"]["XAUUSD"]["step_b_system_check"]["checks"]
    answer["symbols"]["XAUUSD"]["step_b_system_check"]["checks"] = fresh_checks[:1]
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "all configured rules must be checked" in err
    answer = _with_rules(base_answer(), rules)
    answer["system_rules_version"] = "wrong-version"
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "system_rules_version must match" in err


def test_failed_rule_and_filter_block_veto_execute(monkeypatch, tmp_path):
    rules = _install_rules(monkeypatch, tmp_path)
    thesis = make_thesis()
    answer = _with_rules(base_answer(), rules)
    x = answer["symbols"]["XAUUSD"]
    x["step_b_system_check"]["checks"][0]["result"] = "fail"
    x["step_b_system_check"]["system_signal"] = "none"
    x["step_d_verdict"]["divergence"]["system_side"] = "none"
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and ("EXECUTE requires all system rule checks to pass" in err
                    or "EXECUTE requires independent_direction" in err)
    answer = _with_rules(base_answer(), rules)
    answer["symbols"]["XAUUSD"]["step_c_filters"]["liquidity_session"]["status"] = "BLOCK"
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "filter BLOCK vetoes EXECUTE" in err


def test_news_filter_must_match_calendar_data():
    thesis = make_thesis()
    answer = base_answer()
    answer["symbols"]["XAUUSD"]["step_c_filters"]["news"] = {
        "status": "OK", "reason": "событий нет"}
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "news filter must be NO_DATA" in err


def test_confirmation_double_count_guard():
    thesis = make_thesis()
    answer = base_answer()
    answer["symbols"]["XAUUSD"]["step_d_verdict"]["confirmations"] = [
        {"source": "market", "name": "trend", "detail": "D1/H4 bullish"},
        {"source": "filter", "name": "Trend", "detail": "сессия совпала"},
    ]
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "double-count guard" in err


def test_confidence_anchor_floors(monkeypatch, tmp_path):
    rules = _install_rules(monkeypatch, tmp_path)
    thesis = make_thesis()
    answer = _with_rules(base_answer(), rules)
    answer["symbols"]["XAUUSD"]["step_d_verdict"]["confidence"] = 5
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "confidence 5 requires >= 4 confirmations" in err
    answer = _with_rules(base_answer(), rules)
    answer["symbols"]["XAUUSD"]["step_d_verdict"]["confidence"] = 4
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "confidence 4 requires >= 3 confirmations" in err
    answer = _with_rules(base_answer(), rules)
    answer["symbols"]["XAUUSD"]["step_d_verdict"]["confirmations"] = [
        {"source": "market", "name": "htf_alignment", "detail": "D1/H4 bullish"}]
    err = verdict.validate_structured_forecast(answer, thesis)
    assert err and "confidence 3+ requires >= 2 distinct confirmations" in err


def test_v1_legacy_answer_still_validates_and_schema_version_required():
    thesis = make_thesis()
    v1 = {
        "market_read": "рынок",
        "total_risk_note": "риск",
        "symbols": {
            "XAUUSD": {
                "verdict": "long", "conviction": 3,
                "scenario_probabilities": {"up_pct": 50, "down_pct": 30, "sideways_pct": 20},
                "reversal_zones": [], "reason": "r", "plan": "p",
                "invalidates": "i", "data_trust": "d",
            },
            "BAD": {
                "verdict": "skip", "conviction": 1,
                "scenario_probabilities": None, "reversal_zones": [],
                "reason": "r", "plan": "p", "invalidates": "i", "data_trust": "d",
            },
        },
    }
    assert verdict.validate_structured_forecast(v1, thesis) is None
    bad_v2 = base_answer()
    bad_v2.pop("schema_version")
    err = verdict.validate_structured_forecast(bad_v2, thesis)
    assert err and "schema_version must be 2" in err


def test_record_ai_v2_fields_and_scenario_grader(monkeypatch, tmp_path):
    monkeypatch.setattr(verdict_log, "LOG_FILE", tmp_path / "verdict_journal.json")
    thesis = make_thesis()
    answer = base_answer()
    snapshot = verdict.market_snapshot(thesis)
    verdict_dict = {
        "ok": True, "cached": False, "provider": "test", "model": "m",
        "generated": thesis["generated"], "request_at": thesis["generated"],
        "response_at": thesis["generated"], "raw_model_response": answer,
        "symbols": answer["symbols"], "market_snapshot": snapshot,
        "prompt_version": verdict.prompt_version(),
        "rules_version": verdict.RULES_VERSION, "schema_version": 2,
        "system_check_status": "SYSTEM_RULES_NOT_SET",
    }
    record = verdict_log.record_ai(thesis, verdict_dict, snapshot, prompt_text="p")
    assert record is not None
    assert record["schema_version"] == 2
    x = record["symbols"]["XAUUSD"]
    assert x["ai_verdict"] == "wait"
    assert x["combined_verdict"] == "WAIT"
    assert x["ai_conviction"] == 2 and x["confidence"] == 2
    assert x["confirmation_count"] == 1
    assert x["confirmations"][0]["name"] == "htf_alignment"
    assert x["system_check_status"] == "SYSTEM_RULES_NOT_SET"
    assert x["scenario_evaluation"]["horizon_hours"] == 72
    bad = record["symbols"]["BAD"]
    assert bad["ai_verdict"] == "skip" and bad["confirmation_count"] == 0

    item = {"price": 4500.0, "scenario_probabilities":
            {"up_pct": 50, "down_pct": 30, "sideways_pct": 20}}
    atr = 12.5
    band = verdict_log.scenario_band(atr, 72)
    assert verdict_log._grade_scenario(item, atr, 4500.0 + band / 2, 72)["realized_class"] == "sideways"
    assert verdict_log._grade_scenario(item, atr, 4500.0 + band * 2, 72)["realized_class"] == "up"
    assert verdict_log._grade_scenario(item, atr, 4500.0 - band * 2, 72)["realized_class"] == "down"
    out = verdict_log._grade_scenario(item, atr, 4500.0, 72)
    assert "ATR(H1)*sqrt(N)/2*0.5" in out["criterion"]


def test_example_system_rules_file_loads():
    path = Path(__file__).resolve().parents[1] / "config" / "system_rules.example.json"
    state = verdict.load_system_rules(path)
    assert state["status"] == "OK"
    assert len(state["rules"]) >= 1
    for rule in state["rules"]:
        for key in ("id", "rule", "condition", "check"):
            assert isinstance(rule[key], str) and rule[key].strip()
