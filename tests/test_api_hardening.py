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


def test_feed_status_marks_only_real_failures():
    import liquidity_desk.webui as webui

    raw = {
        "ts": 100.0,
        "data": {
            "source": "Yahoo",
            "symbols": {"A": {"ok": True}, "B": {"ok": False}},
            "news_feeds": {
                "ForexLive": {"status": "dead", "n_items": 25, "cached": True},
                "FXStreet": {"status": "dead", "n_items": 0, "cached": False},
            },
        },
    }
    cal = {"status": "stale", "age_s": 900.0, "stale": True}
    bad = webui._feed_status(raw, cal, False, 200.0, cache_ttl_s=90)
    assert bad["ok"] is False
    assert bad["feeds"]["thesis"]["age_s"] == 100.0
    assert bad["feeds"]["thesis"]["stale"] is True
    assert bad["feeds"]["thesis"]["symbols_ok"] == 1
    assert bad["feeds"]["news"]["ForexLive"]["cached"] is True
    assert any("FXStreet" in a for a in bad["alerts"])
    assert not any("ForexLive" in a for a in bad["alerts"])
    assert any("yahoo" in a for a in bad["alerts"])
    assert any("calendar" in a for a in bad["alerts"])

    good_cal = {"status": "ok", "age_s": 12.0, "stale": False}
    good_raw = {"ts": 190.0, "data": {"source": "Yahoo", "symbols": {},
                                      "news_feeds": {"Investing": {"status": "ok",
                                                                   "n_items": 10,
                                                                   "cached": False}}}}
    good = webui._feed_status(good_raw, good_cal, True, 200.0, cache_ttl_s=90)
    assert good["ok"] is True
    assert good["alerts"] == []
    assert good["feeds"]["thesis"]["stale"] is False


def test_last_alert_event_reads_only_the_tail(tmp_path, monkeypatch):
    import liquidity_desk.webui as webui

    monkeypatch.setattr(webui, "HERE", tmp_path)
    path = tmp_path / "var" / "alerts_log.jsonl"
    path.parent.mkdir()
    assert webui._last_alert_event() is None
    path.write_text(
        '{"kind": "pre", "ts": "old"}\n'
        'not json\n'
        '{"kind": "go", "sym": "USDJPY", "sent": false, "ts": "new"}\n',
        encoding="utf-8")
    assert webui._last_alert_event() == {
        "kind": "go", "sym": "USDJPY", "sent": False, "ts": "new"}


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
