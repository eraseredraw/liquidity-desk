"""C: wait/skip — технический DEBUG, а не пользовательский лог."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.decision_debug as dd  # noqa: E402


def test_abstention_reason_goes_to_debug_file(tmp_path, monkeypatch):
    monkeypatch.setattr(dd, "DEBUG_FILE", tmp_path / "decision_debug.log")
    monkeypatch.setattr(dd, "_handler", None)
    dd._logger.handlers.clear()
    dd.log_abstention("GBPJPY", "wait", "календарное вето за 12 мин", source="webui",
                      detail={"kill_zone": False, "veto": True})
    text = (tmp_path / "decision_debug.log").read_text(encoding="utf-8")
    assert "DEBUG" in text and "GBPJPY" in text
    row = json.loads(text.split("DEBUG ", 1)[1].strip())
    assert row["action"] == "wait"
    assert "вето" in row["reason"]
    assert row["detail"]["veto"] is True


def test_entry_and_unknown_actions_are_not_logged(tmp_path, monkeypatch):
    monkeypatch.setattr(dd, "DEBUG_FILE", tmp_path / "decision_debug.log")
    monkeypatch.setattr(dd, "_handler", None)
    dd._logger.handlers.clear()
    dd.log_abstention("EURUSD", "buy", "signal", source="test")
    assert not (tmp_path / "decision_debug.log").exists()
