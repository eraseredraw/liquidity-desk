"""Telegram-алерты деска: новые forward-сигналы, follow-up, дедуп, dry-run, CLI."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from liquidity_desk.core import costs as costs_mod
from liquidity_desk.data import econ_calendar
from liquidity_desk.desk import forward, journal, notify, rulebook
from liquidity_desk.desk.models import iso_utc
from liquidity_desk.trading import telegram_alert


@pytest.fixture(autouse=True)
def _clear_rulebook_cache(tmp_path, monkeypatch):
    notify.clear_rulebook_cache()
    monkeypatch.setattr(econ_calendar, "CACHE_FILE", tmp_path / "calendar_cache.json")
    monkeypatch.setenv("LD_DESK_NETWORK", "0")
    yield
    notify.clear_rulebook_cache()


def _sig(sid="sig_fwd_1", *, status="triggered", source="forward",
         direction="long", symbol="BTCUSD", tf="15m", rule_id="orb_m15",
         setup_name="ORB M15", known_at="2027-01-01T08:00:05Z", r=None,
         exit_at="2027-01-01T09:00:00Z"):
    sig = {
        "id": sid, "symbol": symbol, "tf": tf, "direction": direction,
        "rule_id": rule_id, "rule_version": "1", "setup_name": setup_name,
        "status": status, "known_at_utc": known_at,
        "created_at_utc": known_at, "expires_at_utc": "2027-01-01T16:00:00Z",
        "window_bars": 32, "entry": {"price": 101.5, "zone": None},
        "invalidation": {"price": 99.0, "reason": "стоп правила"},
        "targets": [{"price": 106.5, "label": "TP1", "r": 2.0}],
        "rr": 2.0,
        "rationale": {"facts": [], "mechanism": "m",
                      "rule_summary": "r",
                      "invalidation_text": "касание 99.0 или истечение 32 баров"},
        "stats": None, "context": None, "outcome": None,
        "source": source, "rulebook_status": "probation",
    }
    if r is not None:
        sig["outcome"] = {
            "exit_price": 106.5 if r > 0 else 99.0,
            "exit_at_utc": exit_at, "r": r, "mfe_r": max(r, 0.0),
            "mae_r": min(r, 0.0), "bars_to_target": 4 if r > 0 else None,
            "reason": "tp" if r > 0 else "sl", "gross_r": r + 0.05,
            "cost_r": 0.05, "costs_measured": False,
            "costs_source": "assumption",
        }
    return sig


def _backtest_closed(n=40, *, rule_id="orb_m15", symbol="BTCUSD", tf="15m",
                     always_lose=False):
    out = []
    for i in range(n):
        hit = (not always_lose) and i % 2 == 0
        s = _sig(f"bt_{i}", status="closed_tp" if hit else "closed_sl",
                 source="backtest", rule_id=rule_id, symbol=symbol, tf=tf,
                 known_at=iso_utc(1_700_000_000 + i * 900), r=2.0 if hit else -1.0,
                 exit_at=iso_utc(1_700_000_100 + i * 900))
        out.append(s)
    return out


def _mock_transport(monkeypatch, *, configured=True, mid=501):
    calls = []
    dry = []

    def fake_send_with_id(message, reply_to=None):
        calls.append({"text": message, "reply_to": reply_to})
        return True, mid + len(calls) - 1

    monkeypatch.setattr(telegram_alert, "configured", lambda: configured)
    monkeypatch.setattr(telegram_alert, "send_with_id", fake_send_with_id)
    monkeypatch.setattr(telegram_alert, "dry_run", lambda msg: dry.append(msg))
    return calls, dry


def test_new_signal_sends_once_escaped_with_stats_and_ignores_backtest(monkeypatch):
    calls, dry = _mock_transport(monkeypatch)
    signals = [
        _sig(setup_name="ORB <M15> & Co"),
        _sig("sig_bt", source="backtest", status="triggered"),
        _sig("sig_live_armed", status="armed"),
    ] + _backtest_closed(40)
    state = {}
    res = notify.process_signals(signals, state)
    assert res["sent"] == 1 and res["dry_run"] == 0 and res["failed"] == 0
    assert len(calls) == 1 and dry == []
    text = calls[0]["text"]
    lines = text.split("\n")
    assert 12 <= len(lines) <= 13
    assert "LONG BTCUSD 15m · ORB &lt;M15&gt; &amp; Co" in text
    assert f"Вход: <b>{telegram_alert._price('BTCUSD', 101.5)}</b>" in text
    assert f"Стоп/инвалидация: <b>{telegram_alert._price('BTCUSD', 99.0)}</b>" in text
    assert f"TP1 {telegram_alert._price('BTCUSD', 106.5)} (2.00R)" in text
    assert "R:R 2.00" in text
    cost = costs_mod.cost_r("BTCUSD", 101.5, 99.0, days=0.0)["cost_r"]
    net = 2.0 - cost
    be = f"{100.0 / (1.0 + net):.0f}%"
    assert f"Издержки: <b>{cost:.2f}R</b>" in text
    assert f"ожидаемый net R: <b>{net:+.2f}R</b>" in text
    assert f"безубыточный WR: <b>{be}</b>" in text
    assert "Причина: r · m" in text
    assert "Время: сигнал <b>2027-01-01T08:00:05Z</b>" in text
    assert "обнаружен 2027-01-01T08:00:05Z" in text
    assert "до 2027-01-01T16:00:00Z" in text
    assert "Уверенность:" not in text
    assert "Статистика сетапа: n=40" in text
    assert "OOS=" in text and "avg R=" in text
    assert "Правило: <b>active</b> · ORB M15 · id orb_m15" in text
    assert "Выборка правила: n=40, OOS n=12, forward n=0" in text
    assert "издержки: assumption (не измерены)" in text
    assert "не торговать" not in text
    assert "Отмена:" in text and "Источник: forward" in text
    assert "triggered" in text
    assert state["alerts"]["sig_fwd_1"]["message_id"] == 501
    assert state["alerts"]["sig_fwd_1"]["rule_status"] == "active"
    assert state["alerts"]["sig_fwd_1"]["direction"] == "long"
    assert state["alerts"]["sig_fwd_1"]["closed_sent"] is False
    assert "sig_bt" not in state["alerts"]
    assert "sig_live_armed" not in state["alerts"]

    again = notify.process_signals(signals, state)
    assert again["sent"] == 0 and len(calls) == 1


def test_close_sends_followup_with_reply_to_and_no_duplicates(monkeypatch):
    calls, _ = _mock_transport(monkeypatch)
    sig = _sig()
    history = _backtest_closed(40)
    state = {}
    assert notify.process_signals([sig] + history, state)["sent"] == 1
    first_mid = state["alerts"][sig["id"]]["message_id"]
    assert first_mid == 501

    closed = dict(sig)
    closed["status"] = "closed_tp"
    closed["outcome"] = _sig(r=1.95)["outcome"]
    res = notify.process_signals([closed] + history, state)
    assert res["closed"] == 1 and res["sent"] == 0
    assert len(calls) == 2
    follow = calls[1]
    assert follow["reply_to"] == first_mid
    assert "ЗАКРЫТИЕ LONG BTCUSD 15m · ORB M15" in follow["text"]
    assert "TP" in follow["text"] and "+1.95R" in follow["text"]
    assert f"#{first_mid}" in follow["text"]
    assert "Правило: <b>active</b> · ORB M15" in follow["text"]
    assert state["alerts"][sig["id"]]["closed_sent"] is True
    assert state["alerts"][sig["id"]]["closed_message_id"] == 502

    again = notify.process_signals([closed] + history, state)
    assert again["closed"] == 0 and len(calls) == 2


def test_close_without_prior_alert_is_silent(monkeypatch):
    calls, _ = _mock_transport(monkeypatch)
    state = {}
    old_closed = _sig("sig_old", status="closed_tp", r=1.0)
    res = notify.process_signals([old_closed], state)
    assert res["closed"] == 0 and calls == [] and state["alerts"] == {}


def test_no_credentials_is_dry_run_and_dedup(monkeypatch):
    calls, dry = _mock_transport(monkeypatch, configured=False)
    state = {}
    history = _backtest_closed(40)
    res = notify.process_signals([_sig()] + history, state)
    assert res["sent"] == 0 and res["dry_run"] == 1
    assert calls == [] and len(dry) == 1
    assert state["alerts"]["sig_fwd_1"]["dry_run"] is True
    assert state["alerts"]["sig_fwd_1"]["message_id"] is None
    again = notify.process_signals([_sig()] + history, state)
    assert again["dry_run"] == 0 and len(dry) == 1


def test_probation_and_retired_not_alerted_by_default(monkeypatch):
    calls, dry = _mock_transport(monkeypatch)
    probation = _sig("sig_prob", rule_id="orb_m15", setup_name="ORB M15")
    retired = _sig("sig_ret", rule_id="liquidity_sweep_m15",
                   setup_name="Liquidity Sweep M15")
    history = _backtest_closed(40, rule_id="liquidity_sweep_m15",
                               always_lose=True)
    state = {}
    res = notify.process_signals([probation, retired] + history, state)
    assert res["sent"] == 0 and res["dry_run"] == 0 and calls == [] and dry == []
    assert res["suppressed"] == 2
    reasons = res["suppressed_reasons"]
    assert "probation" in reasons["sig_prob"]
    assert "retired" in reasons["sig_ret"]
    assert state["alerts"] == {}


def test_probation_env_enables_with_explicit_warning_retired_never(monkeypatch):
    calls, _ = _mock_transport(monkeypatch)
    monkeypatch.setenv("LD_DESK_ALERTS_PROBATION", "1")
    probation = _sig("sig_prob", rule_id="orb_m15", setup_name="ORB M15")
    retired = _sig("sig_ret", rule_id="liquidity_sweep_m15",
                   setup_name="Liquidity Sweep M15")
    history = _backtest_closed(40, rule_id="liquidity_sweep_m15",
                               always_lose=True)
    state = {}
    res = notify.process_signals([probation, retired] + history, state)
    assert res["sent"] == 1 and len(calls) == 1
    text = calls[0]["text"]
    assert "Правило: <b>probation</b> · ORB M15" in text
    assert "не торговать, только наблюдение" in text.lower()
    assert res["suppressed"] == 1
    assert "retired" in res["suppressed_reasons"]["sig_ret"]
    assert "sig_prob" in state["alerts"]
    assert state["alerts"]["sig_prob"]["rule_status"] == "probation"
    assert "sig_ret" not in state["alerts"]


def test_unknown_rule_status_is_not_alerted_with_reason(monkeypatch):
    calls, dry = _mock_transport(monkeypatch)
    sig = _sig("sig_unknown", rule_id="mystery_rule", setup_name="Mystery")
    state = {}
    res = notify.process_signals([sig], state)
    assert res["sent"] == 0 and calls == [] and dry == []
    assert res["suppressed"] == 1
    assert res["suppressed_reasons"]["sig_unknown"].startswith("unknown_rule_status")
    assert state["alerts"] == {}


def test_rulebook_status_cached_between_ticks(monkeypatch):
    calls, _ = _mock_transport(monkeypatch)
    real = rulebook.get_rulebook
    seen = []

    def counting(signals, **kw):
        seen.append(len(signals))
        return real(signals, **kw)

    monkeypatch.setattr(notify.rulebook_mod, "get_rulebook", counting)
    history = _backtest_closed(40)
    sig = _sig()
    state = {}
    notify.process_signals([sig] + history, state)
    notify.process_signals([sig] + history, state)
    assert len(seen) == 1, "rulebook cached for identical journal signature"
    changed = history + _backtest_closed(1, rule_id="orb_m15")
    changed[-1]["id"] = "bt_new"
    notify.process_signals([sig] + changed, state)
    assert len(seen) == 2, "new closed backtest record invalidates cache"


def test_closure_of_previously_alerted_probation_still_sent(monkeypatch):
    calls, _ = _mock_transport(monkeypatch)
    sig = _sig("sig_old", rule_id="orb_m15")
    state = {"alerts": {"sig_old": {
        "symbol": "BTCUSD", "rule_id": "orb_m15", "tf": "15m",
        "source": "forward", "status": "triggered",
        "sent_at_utc": "2026-12-31T08:00:00Z", "message_id": 777,
        "dry_run": False, "closed_sent": False, "rule_status": "probation",
    }}}
    closed = dict(sig)
    closed["status"] = "closed_tp"
    closed["outcome"] = _sig(r=1.5)["outcome"]
    res = notify.process_signals([closed], state)
    assert res["closed"] == 1 and len(calls) == 1
    assert calls[0]["reply_to"] == 777
    assert "не торговать, только наблюдение" in calls[0]["text"].lower()
    assert state["alerts"]["sig_old"]["closed_sent"] is True


def test_alerts_disabled_by_env(monkeypatch):
    calls, dry = _mock_transport(monkeypatch)
    monkeypatch.setenv("LD_DESK_ALERTS", "0")
    assert notify.enabled() is False
    state = {}
    res = notify.process_signals([_sig()], state)
    assert res.get("disabled") is True
    assert calls == [] and dry == [] and state.get("alerts", {}) == {}


def test_notify_test_sent_and_dry_run(monkeypatch):
    calls, dry = _mock_transport(monkeypatch)
    res = notify.notify_test()
    assert res["ok"] is True and res["sent"] is True
    assert res["mode"] == "sent" and res["message_id"] == 501
    assert "тест алертов" in calls[0]["text"]
    assert dry == []

    calls2, dry2 = _mock_transport(monkeypatch, configured=False)
    res2 = notify.notify_test()
    assert res2["ok"] is True and res2["dry_run"] is True
    assert res2["mode"] == "dry_run" and res2["message_id"] is None
    assert calls2 == [] and len(dry2) == 1


def test_forward_tick_sends_and_persists_message_id(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "desk_predictions.jsonl"))
    monkeypatch.setenv("LD_DESK_FORWARD_STATE", str(tmp_path / "forward.json"))
    monkeypatch.setenv("LD_DESK_FORWARD_DAILY", str(tmp_path / "forward_daily.json"))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("LD_DESK_REPLAY", str(tmp_path / "replay.json"))
    monkeypatch.setenv("LD_DESK_REPLAY_JOURNAL", str(tmp_path / "replay_journal.jsonl"))
    monkeypatch.setenv("LD_PAPER_STATE", str(tmp_path / "paper_state.json"))
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "agent_events.jsonl"))
    monkeypatch.setenv("LD_D1_SIGNALS", str(tmp_path / "d1.json"))
    monkeypatch.setenv("LD_MTF_SIGNALS", str(tmp_path / "mtf.json"))
    monkeypatch.setenv("LD_SIGNALS_LOG", str(tmp_path / "signals_log.json"))
    (tmp_path / "settings.json").write_text(json.dumps({
        "watchlist": ["BTCUSD"], "timeframes": ["15m", "1d"], "locale": "ru",
    }), encoding="utf-8")
    calls, dry = _mock_transport(monkeypatch, mid=9001)
    now = datetime(2027, 1, 1, 8, 0, 10, tzinfo=timezone.utc)
    sig = forward._forward_signal(
        "BTCUSD", "15m", "orb_m15", "long", 101.5, 99.0, 106.5, 2.0,
        int(datetime(2027, 1, 1, 7, 45, tzinfo=timezone.utc).timestamp()),
        32, now_dt=now, run_id="fwd_test", facts=[], rule_summary="r")
    monkeypatch.setattr(forward, "_closed_bar_snapshot",
                        lambda syms, now_dt: {"BTCUSD": {"15m": 1, "1d": 2}})
    monkeypatch.setattr(forward, "_scan_symbol",
                        lambda symbol, now_dt, run_id, **kw: [sig])
    monkeypatch.setattr(forward.sync_mod, "sync_all", lambda **kw: {"created": 0})
    monkeypatch.setattr(forward.sync_mod, "grade_open",
                        lambda **kw: {"graded": 0})
    monkeypatch.setattr(
        forward.notify_mod, "rulebook_status_map",
        lambda signals, **kw: {"orb_m15": {
            "status": "active", "name": "ORB M15", "stats": {}}})
    monkeypatch.setattr(forward.notify_mod, "clear_rulebook_cache", lambda: None)
    res = forward.tick(now=now, allow_network=False, symbols=["BTCUSD"])
    assert res["errors"] == []
    assert res["created"] == 1
    assert res["alerts"]["sent"] == 1
    assert len(calls) == 1 and dry == []
    state = forward.load_state()
    assert state["alerts"][sig["id"]]["message_id"] == 9001
    assert state["alerts"][sig["id"]]["symbol"] == "BTCUSD"

    res2 = forward.tick(now=now, allow_network=False, symbols=["BTCUSD"])
    assert res2["created"] == 0
    assert res2["alerts"]["sent"] == 0
    assert len(calls) == 1


def test_signal_format_includes_confidence_and_escapes_reason(monkeypatch):
    calls, _ = _mock_transport(monkeypatch)
    sig = _sig("sig_strength")
    sig["strength"] = 4.0
    sig["rationale"]["rule_summary"] = "Причина <b>с</b> & фактами"
    sig["rationale"]["facts"] = [{"label": "ATR", "value": "1.5"}]
    state = {}
    res = notify.process_signals([sig] + _backtest_closed(40), state)
    assert res["sent"] == 1
    text = calls[0]["text"]
    assert "Уверенность: <b>4/5</b>" in text
    assert "Причина: Причина &lt;b&gt;с&lt;/b&gt; &amp; фактами" in text
    assert "факты: ATR=1.5" in text
    assert "· m" in text


def test_signal_format_missing_cost_and_rationale_is_dash(monkeypatch):
    calls, _ = _mock_transport(monkeypatch)
    sig = _sig("sig_bare")
    sig["invalidation"] = {"price": 101.5, "reason": "стоп"}
    sig["rationale"] = {}
    state = {}
    res = notify.process_signals([sig] + _backtest_closed(40), state)
    assert res["sent"] == 1
    text = calls[0]["text"]
    assert "Издержки: — · ожидаемый net R: — · безубыточный WR: —" in text
    assert "Причина: —" in text


def test_alert_cooldown_suppresses_repeat_same_setup_persistently(monkeypatch):
    calls, _ = _mock_transport(monkeypatch)
    history = _backtest_closed(40)
    state = {}
    t0 = datetime(2027, 1, 1, 8, 0, 5, tzinfo=timezone.utc)
    first = _sig("sig_a", known_at="2027-01-01T08:00:05Z")
    second = _sig("sig_b", known_at="2027-01-01T08:15:05Z")
    res = notify.process_signals([first, second] + history, state, now=t0)
    assert res["sent"] == 1 and len(calls) == 1
    assert res["suppressed"] == 1
    assert res["suppressed_reasons"]["sig_b"].startswith("cooldown:")
    assert state["alerts"]["sig_b"]["suppressed"] == "cooldown"
    assert state["alerts"]["sig_b"]["sent_at_utc"] is None
    assert state["alerts"]["sig_a"]["direction"] == "long"

    third = _sig("sig_c", known_at="2027-01-01T09:00:05Z")
    res2 = notify.process_signals([first, second, third] + history, state,
                                  now=datetime(2027, 1, 1, 9, 0, 5, tzinfo=timezone.utc))
    assert res2["sent"] == 1 and len(calls) == 2
    assert "sig_c" in state["alerts"]


def test_check_news_veto_window_is_120_minutes_before_event():
    events = [{"title": "US CPI", "country": "US",
               "date": "2027-01-02T12:00:00Z", "impact": "high"}]
    at_90 = datetime(2027, 1, 2, 10, 30, tzinfo=timezone.utc)
    at_150 = datetime(2027, 1, 2, 9, 30, tzinfo=timezone.utc)
    res = econ_calendar.check_news_veto("EURUSD", 120, now=at_90, events=events)
    assert res["veto"] is True and res["minutes_to"] == 90
    assert econ_calendar.check_news_veto("EURUSD", 30, now=at_90, events=events)["veto"] is False
    assert econ_calendar.check_news_veto("EURUSD", 120, now=at_150, events=events)["veto"] is False
    assert econ_calendar.check_news_veto("GBPJPY", 120, now=at_90, events=events)["veto"] is False


def test_process_signals_suppresses_new_alert_by_news_veto(monkeypatch):
    calls, dry = _mock_transport(monkeypatch)
    now = datetime(2027, 1, 2, 10, 30, tzinfo=timezone.utc)
    cached = {"fetched_at": now.timestamp(), "status": "ok", "events": [
        {"title": "US CPI", "country": "US",
         "date": "2027-01-02T12:00:00Z", "impact": "high"}]}
    econ_calendar.CACHE_FILE.write_text(json.dumps(cached), encoding="utf-8")
    history = _backtest_closed(40)
    state = {}
    res = notify.process_signals([_sig()] + history, state, now=now)
    assert res["sent"] == 0 and calls == [] and dry == []
    assert res["suppressed"] == 1
    reason = res["suppressed_reasons"]["sig_fwd_1"]
    assert reason.startswith("news_veto_120m:")
    assert "CPI" in reason
    assert state["alerts"]["sig_fwd_1"]["suppressed"] == "news_veto"
    closed = dict(_sig())
    closed["status"] = "closed_tp"
    closed["outcome"] = _sig(r=1.5)["outcome"]
    res2 = notify.process_signals([closed] + history, state, now=now)
    assert res2["closed"] == 0 and calls == []


def test_news_veto_offline_uses_cache_only_and_fail_open():
    now = datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)
    res = econ_calendar.check_news_veto("EURUSD", 120, now=now, allow_network=False)
    assert res["veto"] is False
    cached = {"fetched_at": now.timestamp(), "status": "ok", "events": [
        {"title": "NFP", "country": "US",
         "date": "2027-01-02T11:00:00Z", "impact": "high"}]}
    econ_calendar.CACHE_FILE.write_text(json.dumps(cached), encoding="utf-8")
    res2 = econ_calendar.check_news_veto("EURUSD", 120, now=now, allow_network=False)
    assert res2["veto"] is True and "NFP" in res2["reason"] and res2["minutes_to"] == 60


def test_forward_tick_news_veto_is_surfaced_as_skip_reason(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "desk_predictions.jsonl"))
    monkeypatch.setenv("LD_DESK_FORWARD_STATE", str(tmp_path / "forward.json"))
    monkeypatch.setenv("LD_DESK_FORWARD_DAILY", str(tmp_path / "forward_daily.json"))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("LD_DESK_REPLAY", str(tmp_path / "replay.json"))
    monkeypatch.setenv("LD_DESK_REPLAY_JOURNAL", str(tmp_path / "replay_journal.jsonl"))
    monkeypatch.setenv("LD_PAPER_STATE", str(tmp_path / "paper_state.json"))
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "agent_events.jsonl"))
    monkeypatch.setenv("LD_D1_SIGNALS", str(tmp_path / "d1.json"))
    monkeypatch.setenv("LD_MTF_SIGNALS", str(tmp_path / "mtf.json"))
    monkeypatch.setenv("LD_SIGNALS_LOG", str(tmp_path / "signals_log.json"))
    (tmp_path / "settings.json").write_text(json.dumps({
        "watchlist": ["BTCUSD"], "timeframes": ["15m", "1d"], "locale": "ru",
    }), encoding="utf-8")
    calls, _ = _mock_transport(monkeypatch)
    now = datetime(2027, 1, 2, 10, 30, tzinfo=timezone.utc)
    cached = {"fetched_at": now.timestamp(), "status": "ok", "events": [
        {"title": "US CPI", "country": "US",
         "date": "2027-01-02T12:00:00Z", "impact": "high"}]}
    econ_calendar.CACHE_FILE.write_text(json.dumps(cached), encoding="utf-8")
    sig = forward._forward_signal(
        "BTCUSD", "15m", "orb_m15", "long", 101.5, 99.0, 106.5, 2.0,
        int(datetime(2027, 1, 2, 10, 15, tzinfo=timezone.utc).timestamp()),
        32, now_dt=now, run_id="fwd_test", facts=[], rule_summary="r")
    monkeypatch.setattr(forward, "_closed_bar_snapshot",
                        lambda syms, now_dt: {"BTCUSD": {"15m": 1, "1d": 2}})
    monkeypatch.setattr(forward, "_scan_symbol",
                        lambda symbol, now_dt, run_id, **kw: [sig])
    monkeypatch.setattr(forward.sync_mod, "sync_all", lambda **kw: {"created": 0})
    monkeypatch.setattr(forward.sync_mod, "grade_open", lambda **kw: {"graded": 0})
    monkeypatch.setattr(
        forward.notify_mod, "rulebook_status_map",
        lambda signals, **kw: {"orb_m15": {
            "status": "active", "name": "ORB M15", "stats": {}}})
    res = forward.tick(now=now, allow_network=False, symbols=["BTCUSD"])
    assert res["errors"] == [] and res["created"] == 1
    assert res["alerts"]["sent"] == 0 and calls == []
    assert res["alerts"]["suppressed"] == 1
    assert res["alerts"]["suppressed_reasons"][sig["id"]].startswith("news_veto_120m:")
