"""HTTP contract for the manual verdict journal; no live feeds are touched."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.thesis as thesis  # noqa: E402
import liquidity_desk.core.verdict_log as verdict_log  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


def test_verdict_log_routes_are_separate_from_trade_ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(verdict_log, "LOG_FILE", tmp_path / "verdict_journal.json")
    monkeypatch.setattr(thesis, "collect", lambda force=False: {
        "generated": "2026-12-01T10:00:00+00:00", "source": "test",
        "symbols": {"EURUSD": {
            "ok": True,
            "levels": {"price": 1.08, "engine_signal": "neutral"},
            "direction": {"direction": "short", "conviction": 2,
                          "trends": {}, "reasons": [], "risks": []},
            "timing": {"veto": False, "kill_zone": True},
            "validation": {"holdout_ok": False},
        }},
    })
    paths = {route.path for route in webui.app.routes}
    assert {"/api/verdict-log", "/api/verdict-log/grade", "/api/verdict-log/{record_id}"} <= paths
    assert webui.verdict_log_api()["count"] == 0
    posted = webui.verdict_log_capture({"note": "wait for level"})
    assert posted["symbols"]["EURUSD"]["action"] == "wait"
    assert webui.verdict_log_api()["count"] == 1
    assert webui.verdict_log_record(posted["id"])["note"] == "wait for level"
    monkeypatch.setattr(verdict_log, "grade", lambda **kwargs: {"graded": 0})
    assert webui.verdict_log_grade()["graded"] == 0  # no future daily closes yet
