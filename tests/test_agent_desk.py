# -*- coding: utf-8 -*-
"""Offline tests for the deterministic 10-seat desk on D1 signals."""
import json

import pytest

from liquidity_desk.trading import agent_desk


def _sig():
    return {
        "symbol": "DAX", "dir": "buy", "entry": 26585.06, "sl": 25954.41,
        "tp": 29107.66, "rr": 4.0, "bar_time": 1798617600,
        "strategy": "d1_breakout",
        "extra": {
            "bar_date": "2026-12-30", "prior_low": 25500.0,
            "prior_high": 26400.0, "atr_pct": 1.2, "volume_ratio": 1.35,
            "max_hold": 20,
        },
    }


def test_all_ten_seats_emit_once_per_signal(tmp_path, monkeypatch):
    events_path = tmp_path / "agent_events.jsonl"
    monkeypatch.setattr(agent_desk, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setenv("LD_AGENT_EVENTS", str(events_path))
    result = agent_desk.run_for_signals([_sig()])
    assert result["signals"] == 1
    assert result["events"] == 10
    assert result["skipped"] == 0
    assert result["seats"] == sorted(agent_desk.SEATS)
    rows = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 10
    assert {r["seat"] for r in rows} == set(agent_desk.SEATS)
    assert all(r["paper_only"] is True and r["orders_sent"] is False for r in rows)
    chief = next(r for r in rows if r["seat"] == "CHIEF")
    assert "OOS" in chief["text"] and "не гарантия" in chief["text"]
    risk = next(r for r in rows if r["seat"] == "RISK")
    assert "Risk Engine" in risk["text"]
    second = agent_desk.run_for_signals([_sig()])
    assert second["events"] == 0 and second["skipped"] == 1


def test_unknown_seat_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "e.jsonl"))
    with pytest.raises(ValueError):
        agent_desk.emit("UNKNOWN", "test", "text")


def _mtf_sig(model="orb_m15"):
    return {
        "symbol": "EURUSD", "dir": "sell", "entry": 1.06, "sl": 1.065,
        "tp": 1.05, "rr": 2.0, "bar_time": 1798697700, "strategy": "intraday",
        "timeframe": "15m", "model": model, "extra": {"bar_date": "2026-12-30"},
    }


def test_mtf_seats_reflect_validation_status(tmp_path, monkeypatch):
    events_path = tmp_path / "agent_events.jsonl"
    monkeypatch.setattr(agent_desk, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setenv("LD_AGENT_EVENTS", str(events_path))
    agent_desk.run_for_signals([_mtf_sig("orb_m15")])
    rows = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    chief = next(r for r in rows if r["seat"] == "CHIEF")
    verify = next(r for r in rows if r["seat"] == "VERIFY")
    assert "9/10" in chief["text"] and "не гарантия" in chief["text"]
    assert "валидированный кандидат" in verify["text"]

    events_path.write_text("", encoding="utf-8")
    agent_desk.run_for_signals([_mtf_sig("ema_pullback_m15")])
    rows = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    chief = next(r for r in rows if r["seat"] == "CHIEF")
    verify = next(r for r in rows if r["seat"] == "VERIFY")
    assert "не прошла OOS" in chief["text"] and "research-only" in chief["text"]
    assert "research-only" in verify["text"]
