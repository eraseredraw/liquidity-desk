"""Deterministic tests for the append-only unified signal registry."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from liquidity_desk.core import signal_registry as sr  # noqa: E402


def candidate(**overrides):
    payload = {
        "signal_id": "sig-eurusd-001",
        "symbol": "EURUSD",
        "side": "buy",
        "strategy": "single_entry",
        "strategy_version": "1.0.0",
        "params_fingerprint": "fp-123",
        "entry": 1.1000,
        "stop": 1.0950,
        "tp": 1.1100,
        "source_timestamp": "2026-12-23T15:00:00+00:00",
        "provider": "yahoo",
        "source_symbol": "EURUSD=X",
        "instrument_fidelity": "exact",
        "data_quality": {"ok": True},
        "market_context": {"regime": "sideways_range"},
        "scenario": {"bullish": "evidence_supported"},
    }
    payload.update(overrides)
    return payload


def test_full_lifecycle_and_append_only(tmp_path):
    path = tmp_path / "registry.jsonl"
    rec = sr.register_candidate(candidate(), path=path, at="2026-12-23T15:00:00+00:00")
    assert rec["status"] == "CANDIDATE"
    assert rec["snapshot_hash"] and len(rec["status_transitions"]) == 1
    first_line = path.read_text(encoding="utf-8")

    for to, kwargs in (
        ("ANALYZING", {"reason": "context built"}),
        ("APPROVED", {"reason": "risk pass", "risk_decision": {"ok": True}}),
        ("ACTIVE", {"reason": "paper filled",
                    "paper_execution_ref": {"order_id": "o-1", "status": "open"}}),
        ("COMPLETED", {"reason": "tp hit"}),
    ):
        rec = sr.transition(rec["signal_id"], to, path=path,
                            at="2026-12-23T15:01:00+00:00", **kwargs)
    assert rec["status"] == "COMPLETED"
    assert [t["to"] for t in rec["status_transitions"]] == [
        "CANDIDATE", "ANALYZING", "APPROVED", "ACTIVE", "COMPLETED"]
    assert rec["paper_execution_ref"]["order_id"] == "o-1"
    assert rec["risk_decision"] == {"ok": True}
    assert path.read_text(encoding="utf-8").startswith(first_line)
    s = sr.summary(path=path)
    assert s["events"] == 5 and s["signals"] == 1 and s["seq_ok"] is True
    assert s["by_status"] == {"COMPLETED": 1}
    assert s["append_only"] is True and s["auto_order_execution"] is False


def test_reject_and_invalidate_paths(tmp_path):
    path = tmp_path / "registry.jsonl"
    sr.register_candidate(candidate(signal_id="s1"), path=path)
    rec = sr.transition("s1", "REJECTED", reason="kill zone veto",
                        rejection_reason="kill_zone", path=path)
    assert rec["status"] == "REJECTED" and rec["rejection_reason"] == "kill_zone"
    with pytest.raises(ValueError, match="illegal transition"):
        sr.transition("s1", "ACTIVE", path=path)
    sr.register_candidate(candidate(signal_id="s2"), path=path)
    rec2 = sr.transition("s2", "APPROVED", path=path)
    rec2 = sr.transition("s2", "ACTIVE", path=path)
    rec2 = sr.transition("s2", "INVALIDATED", reason="structure broken",
                         invalidation_reason="bos_down", path=path)
    assert rec2["invalidation_reason"] == "bos_down"
    assert sr.summary(path=path)["by_status"] == {"REJECTED": 1, "INVALIDATED": 1}


def test_idempotency_and_immutable_conflict(tmp_path):
    path = tmp_path / "registry.jsonl"
    a = sr.register_candidate(candidate(), path=path, at="t0")
    b = sr.register_candidate(candidate(), path=path, at="t0")
    assert a == b
    with pytest.raises(ValueError, match="different immutable snapshot"):
        sr.register_candidate(candidate(entry=1.1050), path=path)
    assert len(sr.load_events(path=path)) == 1


def test_validation_and_corrupt_journal(tmp_path):
    path = tmp_path / "registry.jsonl"
    with pytest.raises(ValueError, match="missing immutable signal fields"):
        sr.register_candidate({"signal_id": "x"}, path=path)
    with pytest.raises(ValueError, match="invalid buy geometry"):
        sr.register_candidate(candidate(stop=1.1050, tp=1.1010), path=path)
    with pytest.raises(ValueError, match="unknown state"):
        sr.transition("missing", "BOGUS", path=path)
    path.write_text("{bad json\n", encoding="utf-8")
    with pytest.raises(ValueError, match="corrupt JSON"):
        sr.load_events(path=path)


def test_paper_adapter_maps_statuses_without_orders(tmp_path):
    path = tmp_path / "registry.jsonl"
    sig = candidate()
    rec = sr.record_paper_signal(
        sig, {"status": "opened", "order": {"id": "o-42"}},
        data_quality={"ok": True}, path=path)
    assert rec["status"] == "ACTIVE"
    assert rec["paper_execution_ref"]["order_id"] == "o-42"
    assert [t["to"] for t in rec["status_transitions"]] == [
        "CANDIDATE", "ANALYZING", "APPROVED", "ACTIVE"]
    rec2 = sr.record_paper_signal(
        candidate(signal_id="sig-2"), {"status": "rejected", "reason": "weekly DD veto"},
        path=path)
    assert rec2["status"] == "REJECTED"
    assert rec2["rejection_reason"] == "weekly DD veto"
    assert sr.record_paper_signal({}, {}, path=path) is None
    assert "orders" not in json.dumps(sr.summary(path=path))


def test_webui_readonly_routes(tmp_path, monkeypatch):
    import liquidity_desk.webui as webui
    from fastapi import HTTPException

    path = tmp_path / "registry.jsonl"
    sr.register_candidate(candidate(), path=path, at="t0")
    monkeypatch.setattr(sr, "DEFAULT_PATH", path)
    out = webui.signal_registry_summary(limit=5)
    assert out["signals"] == 1 and out["recent"][0]["signal_id"] == "sig-eurusd-001"
    assert webui.signal_registry_record("sig-eurusd-001")["status"] == "CANDIDATE"
    with pytest.raises(HTTPException):
        webui.signal_registry_record("missing")
    monkeypatch.delenv(sr.ENABLE_ENV, raising=False)
    monkeypatch.setattr(webui, "venue_specs_status", webui.venue_specs_status)
    assert webui.venue_specs_status()["no_builtin_broker_specs"] is True
