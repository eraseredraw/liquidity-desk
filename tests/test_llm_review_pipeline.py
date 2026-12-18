"""F7/E4: LLM review in the agent_loop pipeline + oracle quality check."""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.verdict_log as verdict_log  # noqa: E402
import liquidity_desk.llm.llm_review as llm_review  # noqa: E402
import liquidity_desk.trading.agent_loop as agent_loop  # noqa: E402


@pytest.fixture(autouse=True)
def _no_ambient_router(monkeypatch):
    """Tests start with the honest placeholder defaults (no real LLM calls)."""
    for name in ("LLM_BASE", "LLM_MODEL", "LLM_API_KEY", "LD_AGENT_EVENTS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(llm_review, "LLM_BASE", llm_review._DEFAULT_BASE)
    monkeypatch.setattr(llm_review, "LLM_MODEL", llm_review._DEFAULT_MODEL)
    monkeypatch.setattr(llm_review, "LLM_KEY", "sk-dummy")


@pytest.fixture
def events_file(tmp_path, monkeypatch):
    path = tmp_path / "agent_events.jsonl"
    monkeypatch.setattr(llm_review, "AGENT_EVENTS", path)
    return path


def _reads_events(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def _signal(**over) -> dict:
    sig = {
        "dir": "sell",
        "entry": 195.0,
        "sl": 196.0,
        "tp": 193.0,
        "rr": 2.0,
        "strategy": "zone",
        "symbol": "GBPJPY",
        "kz_in": False,
        "extra": {"zone_key": "liquidity_pool_above", "zone_level": 195.2},
    }
    sig.update(over)
    return sig


def _fake_llm():
    calls = []

    def fake(prompt: str, system: str) -> str:
        calls.append((prompt, system))
        if system == llm_review.BULL:
            return "БЫК: структура и RR поддерживают вход"
        if system == llm_review.BEAR:
            return "МЕДВЕДЬ: риск стоп-хантинга у уровня"
        if system == llm_review.JUDGE:
            return "AGREED\n1) риск умеренный\n2) итог: сетап валиден"
        return "unknown"

    return calls, fake


def test_llm_review_no_router(events_file):
    res = llm_review.review_signal(_signal(), symbol="GBPJPY", strategy="zone")
    assert res["ok"] is False and res["status"] == "skipped"
    assert res["reason"] == "no_llm_router"
    assert res["artifact"] is None
    rows = _reads_events(events_file)
    assert len(rows) == 1
    ev = rows[0]
    assert set(ev) == {"ts", "seat", "kind", "text", "reason"}
    assert ev["seat"] == "CHIEF" and ev["kind"] == "llm_review_skipped"
    assert ev["reason"] == "no_llm_router"
    assert "GBPJPY" in ev["text"]


def test_llm_review_with_router(events_file, monkeypatch):
    monkeypatch.setattr(llm_review, "LLM_BASE", "http://router.local/v1")
    monkeypatch.setattr(llm_review, "LLM_MODEL", "judge-test")
    monkeypatch.setattr(llm_review, "LLM_KEY", "test-key")
    calls, fake = _fake_llm()
    monkeypatch.setattr(llm_review, "llm_call", fake)
    res = llm_review.review_signal(_signal(), symbol="GBPJPY", strategy="zone")
    assert res["ok"] is True and res["status"] == "reviewed"
    assert len(calls) == 3
    assert res["artifact"]["bull"].startswith("БЫК")
    assert res["artifact"]["bear"].startswith("МЕДВЕДЬ")
    assert res["artifact"]["judge"].startswith("AGREED")
    rows = _reads_events(events_file)
    assert len(rows) == 1
    ev = rows[0]
    assert ev["kind"] == "llm_review" and ev["seat"] == "CHIEF"
    assert ev["artifact"] == res["artifact"]
    assert "AGREED" in ev["text"]


def test_llm_review_artifact_schema(events_file):
    def fake(prompt: str, system: str) -> str:
        if system == llm_review.BULL:
            return "bull voice"
        if system == llm_review.BEAR:
            return "bear voice"
        return "NEUTRAL\njudge voice"

    res = llm_review.review_setup(
        _signal(dir="buy"), symbol="EURUSD", strategy="ny_open", call_fn=fake)
    assert res["ok"] is True
    ev = res["event"]
    assert set(ev) == {"ts", "seat", "kind", "text", "artifact"}
    assert ev["seat"] == "CHIEF" and ev["kind"] == "llm_review"
    assert set(ev["artifact"]) == {"bull", "bear", "judge"}
    assert all(isinstance(v, str) and v for v in ev["artifact"].values())
    assert ev["artifact"]["bull"] == "bull voice"
    assert ev["artifact"]["bear"] == "bear voice"
    assert ev["artifact"]["judge"].startswith("NEUTRAL")
    assert isinstance(ev["text"], str) and ev["text"]
    assert datetime.fromisoformat(ev["ts"]).tzinfo is not None
    assert _reads_events(events_file) == [ev]


def test_oracle_compares_llm_review(tmp_path, monkeypatch):
    journal = tmp_path / "verdict_journal.json"
    journal.write_text(json.dumps({
        "schema": 1,
        "records": [{
            "id": "rec-1",
            "record_type": "ai_verdict",
            "created_at": "2026-12-18T10:00:00+00:00",
            "timestamp_order_valid": True,
            "symbols": {
                "GBPJPY": {
                    "bias": "short",
                    "ai_verdict": "short",
                    "horizons": {
                        "1": {
                            "status": "graded",
                            "direction_correct": True,
                            "return_pct": -0.4,
                            "bias_return_pct": 0.4,
                        },
                    },
                },
            },
        }],
    }), encoding="utf-8")
    monkeypatch.setattr(verdict_log, "LOG_FILE", journal)

    agreed = {"bull": "за вход", "bear": "против входа", "judge": "AGREED\nсетап ок"}
    res = llm_review.compare_with_oracle(agreed, "GBPJPY", "sell")
    assert res["status"] == "graded"
    assert res["actual_direction"] == "down"
    assert res["setup_direction"] == "down"
    assert res["setup_correct"] is True
    assert res["bull_correct"] is True
    assert res["bear_correct"] is False
    assert res["judge_stance"] == "AGREED"
    assert res["judge_correct"] is True
    assert res["oracle"]["record_id"] == "rec-1"

    disagree = {"bull": "за вход", "bear": "против входа",
                "judge": "DISAGREE\nсомнительно"}
    flipped = llm_review.compare_with_oracle(disagree, "GBPJPY", "buy")
    assert flipped["setup_correct"] is False
    assert flipped["bull_correct"] is False
    assert flipped["bear_correct"] is True
    assert flipped["judge_direction"] == "down"
    assert flipped["judge_correct"] is True

    assert llm_review.compare_with_oracle(agreed, "EURUSD", "sell")["status"] == "pending"


def test_agent_loop_reviews_formed_setup(events_file, monkeypatch):
    monkeypatch.setattr(llm_review, "LLM_BASE", "http://router.local/v1")
    monkeypatch.setattr(llm_review, "LLM_MODEL", "judge-test")
    monkeypatch.setattr(llm_review, "LLM_KEY", "test-key")
    _calls, fake = _fake_llm()
    monkeypatch.setattr(llm_review, "llm_call", fake)
    monkeypatch.setattr(agent_loop, "_route", lambda *a, **kw: ["zone"])
    monkeypatch.setattr(agent_loop, "check_strategy", lambda *a, **kw: _signal())
    result = agent_loop.run_loop("GBPJPY", "GBPJPY=X", {}, trace=True)
    assert set(result["signals"]) == {"zone"}
    assert result["signals"]["zone"]["dir"] == "sell"
    assert len(result["llm_reviews"]) == 1
    review = result["llm_reviews"][0]
    assert review["strategy"] == "zone" and review["status"] == "reviewed"
    assert review["artifact"]["judge"].startswith("AGREED")
    rows = _reads_events(events_file)
    assert len(rows) == 1 and rows[0]["kind"] == "llm_review"
