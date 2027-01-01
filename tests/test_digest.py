"""Утренний/вечерний дайджест: форматирование, слоты, дедуп, dry-run, алерты."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from liquidity_desk.desk import digest, notify
from liquidity_desk.desk.models import iso_utc
from liquidity_desk.trading import telegram_alert


def _sig(sid, *, source="forward", status="triggered", symbol="BTCUSD",
         tf="15m", direction="long", rule_id="orb_m15",
         setup_name="ORB M15", known_at="2027-01-01T00:00:05Z",
         entry=101.5, r=None, reason=None, exit_at=None, late=False,
         costs_measured=False):
    sig = {
        "id": sid, "symbol": symbol, "tf": tf, "direction": direction,
        "rule_id": rule_id, "rule_version": "1", "setup_name": setup_name,
        "status": status, "known_at_utc": known_at,
        "created_at_utc": known_at, "expires_at_utc": "2027-01-02T00:00:00Z",
        "window_bars": 32, "entry": {"price": entry, "zone": None},
        "invalidation": {"price": entry - 1, "reason": "стоп правила"},
        "targets": [{"price": entry + 2, "label": "TP1", "r": 2.0}],
        "rr": 2.0,
        "rationale": {"facts": [], "mechanism": "m", "rule_summary": "r",
                      "invalidation_text": "i"},
        "stats": None, "context": None, "outcome": None,
        "source": source, "rulebook_status": "probation", "late": late,
    }
    if r is not None:
        if reason is None:
            reason = "tp" if r > 0 else "sl"
        status_map = {"tp": "closed_tp", "sl": "closed_sl",
                      "timeout": "closed_timeout",
                      "invalidated": "closed_invalidated"}
        sig["status"] = status_map.get(reason, "closed_sl")
        sig["outcome"] = {
            "exit_price": entry + r, "exit_at_utc": exit_at or known_at,
            "r": r, "mfe_r": max(r, 0.0), "mae_r": min(r, 0.0),
            "bars_to_target": 4 if reason == "tp" else None,
            "reason": reason, "gross_r": r + 0.05, "cost_r": 0.05,
            "costs_measured": costs_measured, "costs_source": "assumption",
        }
    return sig


def _rulebook(statuses):
    names = {
        "orb_m15": "ORB M15",
        "d1_breakout": "D1 Donchian-20",
        "ema_pullback_m15": "EMA Pullback M15",
    }
    return {"rules": [{"id": rid, "name": names.get(rid, rid),
                       "status": status}
                      for rid, status in statuses.items()]}


def _market():
    return {
        "crypto": {"closed": False, "reason": None},
        "forex": {"closed": True, "reason": "full_closure"},
        "metal": {"closed": True, "reason": "full_closure"},
        "index": {"closed": True, "reason": "full_closure"},
    }


def _events():
    return [
        {"title": "FOMC Meeting Minutes", "country": "USD",
         "date": "2027-01-01T08:30:00-05:00", "impact": "high"},
        {"title": "ECB Rate Decision", "country": "EUR",
         "date": "2027-01-02T12:00:00Z", "impact": "high"},
        {"title": "Old Event", "country": "GBP",
         "date": "2026-12-31T09:00:00Z", "impact": "high"},
    ]


def _signals():
    out = [
        _sig("fwd_open_dax", symbol="DAX", tf="1d", direction="long",
             rule_id="d1_breakout", setup_name="D1 Donchian-20",
             known_at="2026-12-31T08:00:05Z", entry=20100.0),
        _sig("fwd_tp_btc", symbol="BTCUSD", tf="15m", direction="long",
             rule_id="orb_m15", setup_name="ORB M15",
             known_at="2026-12-31T20:00:05Z", entry=101.5, r=2.0,
             reason="tp", exit_at="2027-01-01T03:00:00Z"),
        _sig("fwd_sl_xau", symbol="XAUUSD", tf="15m", direction="short",
             rule_id="liquidity_sweep_m15",
             setup_name="Liquidity Sweep M15",
             known_at="2026-12-31T22:00:05Z", entry=2100.0, r=-1.0,
             reason="sl", exit_at="2027-01-01T05:00:00Z"),
        _sig("fwd_old_eur", symbol="EURUSD", tf="15m", direction="long",
             rule_id="orb_m15", setup_name="ORB M15",
             known_at="2026-12-29T09:00:05Z", entry=1.1, r=2.0,
             reason="tp", exit_at="2026-12-29T10:00:00Z"),
    ]
    for i in range(4):
        hit = i % 2 == 0
        out.append(_sig(
            f"bt_{i}", source="backtest", symbol="BTCUSD", tf="15m",
            known_at=iso_utc(1_700_000_000 + i * 900),
            r=2.0 if hit else -1.0, reason="tp" if hit else "sl",
            exit_at=iso_utc(1_700_000_100 + i * 900)))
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


def test_morning_formatting_on_synthetic_data():
    now = datetime(2027, 1, 1, 7, 5, tzinfo=timezone.utc)
    prev = {"orb_m15": "probation", "d1_breakout": "probation",
            "ema_pullback_m15": "probation"}
    book = _rulebook({"orb_m15": "active", "d1_breakout": "probation",
                      "ema_pullback_m15": "retired"})
    text = digest.build_morning(now, signals=_signals(), events=_events(),
                                rulebook=book, market=_market(),
                                prev_rule_status=prev)
    assert "Liquidity Desk · утро · 1 янв 2027, 10:05 МСК" in text
    assert "полный выходной" in text and "крипта — открыта" in text
    assert "Вчера и ночь" in text
    assert "Закрыто: 2 · TP 1 / SL 1 · R +1.00R · hit 50%" in text
    assert "BTCUSD 15m LONG ORB M15 · TP · +2.00R" in text
    assert "XAUUSD 15m SHORT Liquidity Sweep M15 · SL · -1.00R" in text
    assert "Открыто: 1" in text
    assert "DAX 1d LONG D1 Donchian-20" in text
    assert f"вход {notify._price('DAX', 20100.0)}" in text
    assert "События сегодня" in text
    assert "16:30 МСК · USD · FOMC Meeting Minutes · высокая" in text
    assert "ECB Rate Decision" not in text
    assert "Old Event" not in text
    assert "active 1 · probation 1 · retired 1" in text
    assert "ema_pullback_m15: probation → retired" in text
    assert "orb_m15: probation → active" in text
    assert "Форвард: n=3 · net R +3.00R · hit 67% · выборка мала (n&lt;30)" in text
    assert "Бэктест: n=4 · net R +2.00R · hit 50%" in text
    assert "Издержки: допущение (measured=false)" in text
    assert "честность" not in text.lower()
    assert len(text.split("\n")) <= 25


def test_evening_formatting_on_synthetic_data():
    now = datetime(2027, 1, 1, 17, 5, tzinfo=timezone.utc)
    book = _rulebook({"orb_m15": "active", "d1_breakout": "probation"})
    text = digest.build_evening(now, signals=_signals(), events=_events(),
                                rulebook=book, market=_market())
    assert "Liquidity Desk · вечер · 1 янв 2027, 20:05 МСК" in text
    assert "Итог дня" in text
    assert "Закрыто: 2 · TP 1 / SL 1 · R +1.00R · hit 50%" in text
    assert "Открыто на ночь: 1" in text
    assert "DAX 1d LONG D1 Donchian-20" in text
    assert "События завтра" in text
    assert "15:00 МСК · EUR · ECB Rate Decision · высокая" in text
    assert "FOMC Meeting Minutes" not in text
    assert "active 1 · probation 1 · retired 0" in text
    assert "Изменения:" not in text
    assert "Форвард: n=3 · net R +3.00R · hit 67% · выборка мала (n&lt;30)" in text
    assert "Бэктест: n=4 · net R +2.00R · hit 50%" in text
    assert len(text.split("\n")) <= 25


def test_rich_digest_stays_within_line_budget():
    now = datetime(2027, 1, 1, 7, 5, tzinfo=timezone.utc)
    signals = []
    for i in range(5):
        signals.append(_sig(
            f"closed_{i}", symbol=f"SYM{i}", status="closed_tp",
            known_at="2026-12-31T20:00:05Z",
            r=2.0, reason="tp",
            exit_at=iso_utc(datetime(2027, 1, 1, 1 + i, tzinfo=timezone.utc))))
    for i in range(5):
        signals.append(_sig(
            f"open_{i}", symbol=f"OPN{i}",
            known_at=iso_utc(datetime(2026, 12, 31, 10 + i, tzinfo=timezone.utc))))
    events = [
        {"title": f"Event {i}", "country": "USD",
         "date": f"2027-01-01T{10 + i:02d}:00:00Z", "impact": "high"}
        for i in range(5)
    ]
    book = _rulebook({"orb_m15": "active", "d1_breakout": "probation",
                      "ema_pullback_m15": "retired"})
    prev = {"orb_m15": "probation", "d1_breakout": "probation",
            "ema_pullback_m15": "probation"}
    text = digest.build_morning(now, signals=signals, events=events,
                                rulebook=book, market=_market(),
                                prev_rule_status=prev)
    lines = text.split("\n")
    assert len(lines) <= 25
    assert "показаны 2 из 5" in text
    assert "показаны 3 из 5" in text


def test_empty_and_missing_data_does_not_crash():
    now = datetime(2027, 1, 1, 7, 5, tzinfo=timezone.utc)
    text = digest.build_morning(now, signals=[], events=[],
                                rulebook={"rules": []}, market={})
    assert "Liquidity Desk · утро" in text
    assert "Рынок: нет данных" in text
    assert "Закрыто: нет" in text
    assert "Открыто: нет" in text
    assert "События сегодня:</b> нет событий высокой важности" in text
    assert "правил нет" in text
    assert "Форвард: n=0 · net R — · hit — · выборка мала (n&lt;30)" in text
    assert "Бэктест: n=0" in text

    text2 = digest.build_evening(now, signals=[], events=None,
                                 rulebook=None, market=None)
    assert "События завтра:</b> нет данных календаря" in text2
    assert "нет данных" in text2
    assert "Открыто на ночь: нет" in text2

    empty_env_text = digest.build_morning(
        now, signals=[], events=[], rulebook={"rules": []}, market=_market())
    assert "Форвард: n=0" in empty_env_text


def test_slot_hours_and_due_kind(monkeypatch):
    state = {}
    assert digest.due_kind(datetime(2027, 1, 1, 6, 59, tzinfo=timezone.utc),
                           state) is None
    assert digest.due_kind(datetime(2027, 1, 1, 7, 0, tzinfo=timezone.utc),
                           state) == "morning"
    assert digest.due_kind(datetime(2027, 1, 1, 17, 0, tzinfo=timezone.utc),
                           state) == "evening"
    state = {"last_morning_date": "2027-01-01"}
    assert digest.due_kind(datetime(2027, 1, 1, 8, 0, tzinfo=timezone.utc),
                           state) is None
    assert digest.due_kind(datetime(2027, 1, 1, 17, 0, tzinfo=timezone.utc),
                           state) == "evening"
    state["last_evening_date"] = "2027-01-01"
    assert digest.due_kind(datetime(2027, 1, 1, 18, 0, tzinfo=timezone.utc),
                           state) is None
    assert digest.due_kind(datetime(2027, 1, 2, 7, 0, tzinfo=timezone.utc),
                           state) == "morning"

    monkeypatch.setenv("LD_DESK_DIGEST_MORNING_UTC", "9")
    monkeypatch.setenv("LD_DESK_DIGEST_EVENING_UTC", "21")
    assert digest.slot_hours() == (9, 21)
    assert digest.due_kind(datetime(2027, 1, 1, 8, 0, tzinfo=timezone.utc),
                           {}) is None
    assert digest.due_kind(datetime(2027, 1, 1, 9, 0, tzinfo=timezone.utc),
                           {}) == "morning"
    assert digest.due_kind(datetime(2027, 1, 1, 21, 0, tzinfo=timezone.utc),
                           {}) == "evening"


def _digest_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_DIGEST_STATE", str(tmp_path / "digest.json"))
    monkeypatch.setenv("LD_DESK_DIGEST", "1")
    return tmp_path / "digest.json"


def test_tick_dedup_morning_evening_and_state_atomic(tmp_path, monkeypatch):
    state_file = _digest_env(tmp_path, monkeypatch)
    calls, dry = _mock_transport(monkeypatch, configured=True, mid=700)
    book = _rulebook({"orb_m15": "active", "d1_breakout": "probation"})
    kwargs = {"signals": _signals(), "events": _events(),
              "rulebook": book, "market": _market()}

    early = digest.tick(datetime(2027, 1, 1, 6, 59, tzinfo=timezone.utc),
                        **kwargs)
    assert early["kind"] is None and early["sent"] == 0
    assert early["alerts"] == 0
    assert calls == [] and dry == []

    first = digest.tick(datetime(2027, 1, 1, 7, 0, tzinfo=timezone.utc),
                        **kwargs)
    assert first["kind"] == "morning" and first["mode"] == "sent"
    assert first["sent"] == 1 and first["message_id"] == 700
    assert len(calls) == 1 and dry == []
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["last_morning_date"] == "2027-01-01"
    assert state["last_sent_utc"] == "2027-01-01T07:00:00Z"
    assert state["last_kind"] == "morning"
    assert state["last_message_id"] == 700
    assert state["last_rule_status"] == {"orb_m15": "active",
                                         "d1_breakout": "probation"}
    assert not digest.lock_path().exists()
    assert not list(tmp_path.glob("digest.json.tmp-*"))

    dup = digest.tick(datetime(2027, 1, 1, 8, 30, tzinfo=timezone.utc),
                      **kwargs)
    assert dup["kind"] is None and dup["sent"] == 0
    assert len(calls) == 1

    eve = digest.tick(datetime(2027, 1, 1, 17, 0, tzinfo=timezone.utc),
                      **kwargs)
    assert eve["kind"] == "evening" and eve["sent"] == 1
    assert eve["message_id"] == 701
    assert len(calls) == 2
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["last_evening_date"] == "2027-01-01"

    dup_eve = digest.tick(datetime(2027, 1, 1, 17, 1, tzinfo=timezone.utc),
                          **kwargs)
    assert dup_eve["kind"] is None and len(calls) == 2

    next_day = digest.tick(datetime(2027, 1, 2, 7, 0, tzinfo=timezone.utc),
                           **kwargs)
    assert next_day["kind"] == "morning" and next_day["sent"] == 1
    assert next_day["message_id"] == 702
    assert len(calls) == 3

    explicit_dup = digest.tick(datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc),
                               kind="morning", **kwargs)
    assert explicit_dup["skipped"] == "duplicate" and len(calls) == 3
    forced = digest.tick(datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc),
                         kind="morning", force=True, **kwargs)
    assert forced["mode"] == "sent" and forced["sent"] == 1
    assert forced["message_id"] == 703
    assert len(calls) == 4


def test_tick_disabled_by_env(tmp_path, monkeypatch):
    _digest_env(tmp_path, monkeypatch)
    monkeypatch.setenv("LD_DESK_DIGEST", "0")
    calls, dry = _mock_transport(monkeypatch)
    assert digest.enabled() is False
    res = digest.tick(datetime(2027, 1, 1, 7, 0, tzinfo=timezone.utc),
                      signals=[], events=[], rulebook={"rules": []},
                      market=_market())
    assert res["skipped"] == "disabled" and res.get("disabled") is True
    assert calls == [] and dry == []


def test_dry_run_returns_text_and_reason_without_sending(tmp_path, monkeypatch):
    state_file = _digest_env(tmp_path, monkeypatch)
    calls, dry = _mock_transport(monkeypatch, configured=False)
    res = digest.tick(datetime(2027, 1, 1, 7, 0, tzinfo=timezone.utc),
                      signals=_signals(), events=_events(),
                      rulebook=_rulebook({"orb_m15": "active"}),
                      market=_market())
    assert res["mode"] == "dry_run" and res["dry_run"] == 1
    assert res["sent"] == 0 and res["message_id"] is None
    assert calls == [] and len(dry) == 1
    assert "Liquidity Desk · утро" in res["text"]
    assert "dry-run" in res["reason"] and "не настроен" in res["reason"]
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["last_morning_date"] == "2027-01-01"
    again = digest.tick(datetime(2027, 1, 1, 8, 0, tzinfo=timezone.utc),
                        signals=_signals(), events=_events(),
                        rulebook=_rulebook({"orb_m15": "active"}),
                        market=_market())
    assert again["kind"] is None and again["sent"] == 0
    assert len(dry) == 1


def test_cli_dry_run_and_test(tmp_path, monkeypatch, capsys):
    state_file = _digest_env(tmp_path, monkeypatch)
    journal_path = tmp_path / "journal.jsonl"
    rows = _signals()
    journal_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8")
    monkeypatch.setenv("LD_DESK_JOURNAL", str(journal_path))
    calls, dry = _mock_transport(monkeypatch, configured=True, mid=880)
    monkeypatch.setattr(digest, "_load_rulebook",
                        lambda now_dt: _rulebook({"orb_m15": "active"}))
    monkeypatch.setattr(digest, "_load_calendar_events",
                        lambda now_dt, allow_network=False: (_events(), True))
    monkeypatch.setattr(digest, "_collect_market", lambda now_dt: _market())

    rc = digest.main(["--dry-run", "--kind", "morning"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Liquidity Desk · утро" in out
    assert "BTCUSD 15m LONG ORB M15" in out
    assert calls == [] and dry == []
    assert not state_file.exists()

    rc = digest.main(["--test", "--kind", "morning"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["ok"] is True
    assert payload["mode"] == "sent" and payload["message_id"] == 880
    assert len(calls) == 1
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["last_morning_date"] == str(digest.utc_now().date())

    rc_dup = digest.main(["--test", "--kind", "morning"])
    dup_payload = json.loads(capsys.readouterr().out)
    assert rc_dup == 1 and dup_payload["ok"] is False
    assert dup_payload["skipped"] == "duplicate"
    assert len(calls) == 1

    rc_force = digest.main(["--test", "--kind", "morning", "--force"])
    force_payload = json.loads(capsys.readouterr().out)
    assert rc_force == 0 and force_payload["ok"] is True
    assert force_payload["message_id"] == 881
    assert len(calls) == 2


def test_rule_status_change_alert_and_hourly_throttle(tmp_path, monkeypatch):
    state_file = _digest_env(tmp_path, monkeypatch)
    calls, dry = _mock_transport(monkeypatch, configured=True, mid=900)
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    state = digest.load_state()
    state.update({
        "last_morning_date": "2027-01-01",
        "last_rule_status": {"orb_m15": "probation",
                             "d1_breakout": "probation"},
        "last_rule_check_utc": iso_utc(now - timedelta(hours=2)),
    })
    digest._save_json(state_file, state)
    book1 = _rulebook({"orb_m15": "active", "d1_breakout": "probation"})
    res = digest.tick(now, signals=[], events=[], market={}, rulebook=book1)
    assert res["alerts"] == 1 and res["sent"] == 0
    assert res["alert_mode"] == "sent" and res["alert_message_id"] == 900
    assert len(calls) == 1 and dry == []
    alert_text = calls[0]["text"]
    assert "статус правил" in alert_text
    assert "orb_m15: probation → active" in alert_text
    assert "active 1 · probation 1 · retired 0" in alert_text
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["last_rule_status"] == {"orb_m15": "active",
                                         "d1_breakout": "probation"}
    assert saved["last_rule_check_utc"] == iso_utc(now)

    book2 = _rulebook({"orb_m15": "active", "d1_breakout": "retired"})
    throttled = digest.tick(now + timedelta(minutes=10), signals=[],
                            events=[], market={}, rulebook=book2)
    assert throttled["alerts"] == 0 and len(calls) == 1
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["last_rule_status"] == {"orb_m15": "active",
                                         "d1_breakout": "probation"}

    later = digest.tick(now + timedelta(minutes=61), signals=[], events=[],
                        market={}, rulebook=book2)
    assert later["alerts"] == 1 and len(calls) == 2
    assert "d1_breakout: probation → retired" in calls[1]["text"]
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["last_rule_status"] == {"orb_m15": "active",
                                         "d1_breakout": "retired"}


def test_rule_alert_baseline_is_silent(tmp_path, monkeypatch):
    state_file = _digest_env(tmp_path, monkeypatch)
    calls, dry = _mock_transport(monkeypatch, configured=True)
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    state = digest.load_state()
    state["last_morning_date"] = "2027-01-01"
    digest._save_json(state_file, state)
    book = _rulebook({"orb_m15": "active", "d1_breakout": "probation"})
    res = digest.tick(now, signals=[], events=[], market={}, rulebook=book)
    assert res["alerts"] == 0 and calls == [] and dry == []
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["last_rule_status"] == {"orb_m15": "active",
                                         "d1_breakout": "probation"}
    assert saved["last_rule_check_utc"] == iso_utc(now)


def test_no_secrets_in_text_or_result(tmp_path, monkeypatch):
    _digest_env(tmp_path, monkeypatch)
    secret_token = "123456:SUPERSECRET_TOKEN_VALUE"
    secret_chat = "987654321"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", secret_token)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", secret_chat)
    calls, dry = _mock_transport(monkeypatch, configured=True, mid=42)
    book = _rulebook({"orb_m15": "active"})
    text = digest.build_morning(
        datetime(2027, 1, 1, 7, 0, tzinfo=timezone.utc),
        signals=_signals(), events=_events(), rulebook=book,
        market=_market())
    alert_text = digest.format_rule_alert(
        ["orb_m15: probation → active"], {"orb_m15": "active"})
    assert secret_token not in text and secret_chat not in text
    assert secret_token not in alert_text and secret_chat not in alert_text
    res = digest.tick(datetime(2027, 1, 1, 7, 0, tzinfo=timezone.utc),
                      signals=_signals(), events=_events(), rulebook=book,
                      market=_market())
    dumped = json.dumps(res, ensure_ascii=False)
    assert secret_token not in dumped and secret_chat not in dumped
    for call in calls:
        assert secret_token not in call["text"]
        assert secret_chat not in call["text"]
    for item in dry:
        assert secret_token not in item and secret_chat not in item


def test_measured_costs_status():
    now = datetime(2027, 1, 1, 7, 0, tzinfo=timezone.utc)
    signals = [_sig("m1", r=1.0, reason="tp",
                    exit_at="2027-01-01T01:00:00Z", costs_measured=True),
               _sig("m2", source="backtest", r=2.0, reason="tp",
                    exit_at="2027-01-01T02:00:00Z", costs_measured=True)]
    text = digest.build_morning(now, signals=signals, events=[],
                                rulebook={"rules": []}, market=_market())
    assert "Издержки: измерены" in text

    mixed = [_sig("m1", r=1.0, reason="tp",
                  exit_at="2027-01-01T01:00:00Z", costs_measured=True),
             _sig("m2", r=-1.0, reason="sl",
                  exit_at="2027-01-01T02:00:00Z", costs_measured=False)]
    text2 = digest.build_morning(now, signals=mixed, events=[],
                                 rulebook={"rules": []}, market=_market())
    assert "Издержки: частично измерены" in text2


def test_late_forward_note_in_sample():
    now = datetime(2027, 1, 1, 7, 0, tzinfo=timezone.utc)
    signals = [
        _sig("live_tp", r=2.0, reason="tp", late=False,
             exit_at="2027-01-01T01:00:00Z"),
        _sig("late_tp", r=2.0, reason="tp", late=True,
             exit_at="2027-01-01T02:00:00Z"),
    ]
    text = digest.build_morning(now, signals=signals, events=[],
                                rulebook={"rules": []}, market=_market())
    assert "Форвард: n=1 · net R +2.00R · hit 100% · выборка мала (n&lt;30)" in text
    assert "late 1 вне выборки" in text


def test_rule_status_changes_helper():
    prev = {"a": "probation", "b": "active", "c": "probation"}
    current = {"a": "active", "b": "active", "d": "retired"}
    changes = digest.rule_status_changes(prev, current)
    assert changes == [
        "a: probation → active",
        "c: probation → удалён",
        "d: новый → retired",
    ]
    assert digest.rule_status_changes({}, current) == []
    assert digest.rule_status_changes(prev, None) == []
