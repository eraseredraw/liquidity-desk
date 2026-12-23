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

    stale_ok = webui._feed_status(
        good_raw, {"status": "ok", "age_s": 4000.0, "stale": True},
        True, 200.0, cache_ttl_s=90)
    assert stale_ok["ok"] is False
    assert stale_ok["alerts"] == ["calendar: stale (4000 s)"]


def test_signal_status_flags_stale_or_empty_journal():
    from datetime import datetime, timezone
    import liquidity_desk.webui as webui

    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc).timestamp()
    fresh = [{"ts": "2026-12-19T10:00:00+00:00"}]
    ok = webui._signal_status(fresh, now, max_age_h=48)
    assert ok["stale"] is False
    assert ok["alerts"] == []
    assert ok["age_h"] == 2.0
    assert ok["last_signal_at"] == "2026-12-19T10:00:00+00:00"

    stale = [{"ts": "2026-12-09T01:31:03.153046+00:00"},
             {"ts": "not-a-date"}, {"bad": 1}]
    bad = webui._signal_status(stale, now, max_age_h=48)
    assert bad["stale"] is True
    assert bad["age_h"] > 48
    assert any("signals_log" in a and "сигналов нет" in a for a in bad["alerts"])

    empty = webui._signal_status([], now)
    assert empty["stale"] is True and empty["age_h"] is None
    assert any("signals_log" in a for a in empty["alerts"])


def test_attach_signal_status_turns_feeds_bad_and_keeps_reason():
    from datetime import datetime, timezone
    import liquidity_desk.webui as webui

    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc).timestamp()
    feeds = {"feeds": {"thesis": {"stale": False}}, "alerts": [], "ok": True}
    out = webui._attach_signal_status(feeds, [], now)
    assert out["ok"] is False
    assert out["feeds"]["signals"]["stale"] is True
    assert any("signals_log" in a for a in out["alerts"])

    fresh = [{"ts": "2026-12-19T11:00:00+00:00"}]
    ok = webui._attach_signal_status(
        {"feeds": {}, "alerts": [], "ok": True}, fresh, now)
    assert ok["ok"] is True
    assert ok["feeds"]["signals"]["age_h"] == 1.0
    assert "alerts" not in ok["feeds"]["signals"]


def test_service_status_flags_missing_and_stale_heartbeat(tmp_path, monkeypatch):
    import liquidity_desk.core.heartbeat as heartbeat
    import liquidity_desk.webui as webui

    monkeypatch.setattr(heartbeat, "HEARTBEAT_DIR", tmp_path / "heartbeats")
    now = 10_000.0
    missing = webui._service_status(now)
    assert missing["ok"] is False
    assert set(missing["services"]) == {"sentinel", "alerts", "bot"}
    assert any("sentinel" in a and "heartbeat" in a for a in missing["alerts"])
    assert any("alerts" in a and "heartbeat" in a for a in missing["alerts"])
    assert any("bot" in a and "heartbeat" in a for a in missing["alerts"])

    heartbeat.beat("sentinel", interval_s=300, now=now)
    heartbeat.beat("alerts", interval_s=30, now=now)
    heartbeat.beat("bot", interval_s=60, now=now)
    ok = webui._service_status(now + 10)
    assert ok["ok"] is True and ok["alerts"] == []
    assert ok["services"]["sentinel"]["alive"] is True
    assert ok["services"]["bot"]["alive"] is True

    stale = webui._service_status(now + 500)
    assert stale["services"]["alerts"]["alive"] is False
    assert stale["services"]["sentinel"]["alive"] is True
    assert any("alerts" in a and "heartbeat устарел" in a for a in stale["alerts"])

    feeds = {"feeds": {}, "alerts": [], "ok": True}
    out = webui._attach_service_status(feeds, status_data=missing)
    assert out["ok"] is False
    assert out["feeds"]["services"] is missing["services"]
    assert any("heartbeat" in a for a in out["alerts"])


def test_overdue_pending_counts_flags_only_past_horizon():
    from datetime import datetime, timezone
    import liquidity_desk.webui as webui

    recs = [
        {"record_type": "assistant_forecast", "timestamp_order_valid": True,
         "forecast_at": "2026-12-01T00:00:00+00:00", "forecast_horizon_hours": 36,
         "symbols": {"A": {"hourly_outcome": {"status": "pending"},
                           "reversal_zones": [{"outcome": {"status": "pending"}}]}}},
        {"record_type": "assistant_forecast", "timestamp_order_valid": True,
         "forecast_at": "2026-12-19T00:00:00+00:00", "forecast_horizon_hours": 36,
         "symbols": {"B": {"hourly_outcome": {"status": "pending"},
                           "reversal_zones": []}}},
        {"record_type": "assistant_forecast", "timestamp_order_valid": True,
         "forecast_at": "2026-12-01T00:00:00+00:00", "forecast_horizon_hours": 36,
         "symbols": {"C": {"hourly_outcome": {"status": "graded"},
                           "reversal_zones": [],
                           "scenario_outcome": {"status": "pending"}}}},
    ]
    before = datetime(2026, 12, 2, 11, 0, tzinfo=timezone.utc).timestamp()
    assert webui._overdue_pending_counts(recs, before) == {
        "symbol": 0, "zone": 0, "scenario": 0}
    after = datetime(2026, 12, 2, 13, 0, tzinfo=timezone.utc).timestamp()
    assert webui._overdue_pending_counts(recs, after) == {
        "symbol": 1, "zone": 1, "scenario": 2}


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
    cfg_path = ROOT / "config" / "data_source.json"
    if not cfg_path.is_file():
        pytest.skip("data_source.json not configured")
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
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


def test_all_tracked_config_json_parses():
    """Every config template and config file must be valid JSON.

    Regression: data_source.json.example shipped ``"chat_id": 000000000``
    (leading zeros are not valid JSON), so the README quick-start copy broke
    providers.load_config() and crashed any test/code that read the file.
    """
    config_dir = ROOT / "config"
    files = sorted(config_dir.glob("*.json")) + sorted(config_dir.glob("*.json.example"))
    assert files, "no config files found"
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            pytest.fail(f"{path.name} is not valid JSON: {exc}")
        assert isinstance(data, dict), f"{path.name} must hold a JSON object"
    example = json.loads((config_dir / "data_source.json.example").read_text(encoding="utf-8"))
    assert {"twelvedata_key", "finnhub_key", "telegram"} <= set(example)
    assert {"token", "chat_id"} <= set(example["telegram"])
