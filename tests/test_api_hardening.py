"""P2 #10/#11: API hardening and Telegram stats report."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))


def test_entry_markers_have_no_store_cache_control(tmp_path, monkeypatch):
    import liquidity_desk.core.verdict_log as verdict_log
    import liquidity_desk.webui as webui

    monkeypatch.setattr(verdict_log, "LOG_FILE", tmp_path / "verdict_journal.json")
    monkeypatch.setattr(webui, "_replay_journal_records", lambda: [])
    resp = webui.entry_markers_api(limit=10)
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    body = json.loads(resp.body)
    assert set(body) == {"markers", "sources"}


def test_telegram_stats_report_is_plain_escaped_text(tmp_path, monkeypatch):
    cfg = json.loads((ROOT / "config" / "data_source.json").read_text(encoding="utf-8"))
    if not (cfg.get("telegram") or {}).get("token"):
        pytest.skip("telegram token not configured")
    import liquidity_desk.core.signals_log as sl
    from liquidity_desk.trading import telegram_bot

    monkeypatch.setattr(sl, "LOG_FILE", tmp_path / "signals_log.json")
    monkeypatch.setattr(sl, "report_text", lambda thesis=None: "СИГНАЛОВ всего 0")
    assert telegram_bot.cmd_stats() == "СИГНАЛОВ всего 0"
    monkeypatch.setattr(sl, "report_text", lambda thesis=None: "<b>тираж A</b>")
    assert telegram_bot.cmd_stats() == "&lt;b&gt;тираж A&lt;/b&gt;"
    assert "/stats" in telegram_bot.COMMANDS
