"""paper_trading is an archived candidate: it must not create broken trades."""
from __future__ import annotations

import json

import liquidity_desk.trading.paper_trading as pt


def _indicator(**overrides):
    row = {
        "action": "watch", "score": 70, "side": "long", "holdout_ok": True,
        "plan": {"trigger": 1.10, "sl": 1.09, "tp": 1.12},
    }
    row.update(overrides)
    return {"symbols": {"EURUSD": row}, "summary": {"order": ["EURUSD"], "counts": {}}}


def test_virtual_trade_uses_complete_plan_and_correct_geometry():
    entry = pt.make_virtual_trade("EURUSD", _indicator(), {"EURUSD": 1.10}, {})
    assert entry is not None
    assert entry["side"] == "buy"
    assert entry["entry"] == 1.10 and entry["sl"] == 1.09 and entry["tp"] == 1.12
    assert entry["rr"] == 2.0
    assert entry["status"] == "open" and entry["lot"] >= 0.01
    assert entry["id"] and entry["opened_at"].endswith("+00:00")


def test_no_plan_no_invented_geometry(monkeypatch):
    # The old walrus branch read `tp` before assignment -> UnboundLocalError.
    assert pt.make_virtual_trade("EURUSD", _indicator(plan={}), {}, {}) is None


def test_holdout_veto_and_score_gate():
    assert pt.make_virtual_trade("EURUSD", _indicator(holdout_ok=False), {}, {}) is None
    assert pt.make_virtual_trade("EURUSD", _indicator(score=59), {}, {}) is None


def test_bad_geometry_is_rejected():
    # SL above entry for a buy must not become a "trade".
    bad = _indicator(plan={"trigger": 1.10, "sl": 1.11, "tp": 1.12})
    assert pt.make_virtual_trade("EURUSD", bad, {}, {}) is None


def test_one_pass_dedups_open_trades(monkeypatch, tmp_path):
    pt.JOURNAL = tmp_path / "journal.json"
    pt.SERVER = "http://unused"
    monkeypatch.setattr(pt, "load_limits", lambda: {})
    monkeypatch.setattr(pt.requests, "get", lambda *a, **kw: type(
        "R", (), {"status_code": 200, "ok": True, "json": lambda self: _indicator()})())
    monkeypatch.setattr(pt, "load_journal", lambda: [])
    first = pt.one_pass()
    assert first["created"] == 1
    # Second pass sees the open record for the symbol -> no duplicate.
    # Use a fresh loader that reads the record the first pass just saved.
    monkeypatch.setattr(pt, "load_journal", lambda: json.loads(
        pt.JOURNAL.read_text(encoding="utf-8")))
    second = pt.one_pass()
    assert second["created"] == 0
