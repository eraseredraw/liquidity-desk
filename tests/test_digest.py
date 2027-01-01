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


@pytest.fixture(autouse=True)
def _isolate_scenario_state(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_SCENARIOS_STATE", str(tmp_path / "scenarios.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_JOURNAL", str(tmp_path / "scenarios.jsonl"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_STATS", str(tmp_path / "scenario_stats.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_RUNTIME", str(tmp_path / "scenarios_state.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_ALERTS", "0")
    monkeypatch.setenv("LD_DESK_SCENARIOS_DIGEST", "0")


def _scen_ctx(kind):
    base_sc = {
        "scenario_id": "sc_eur_london_a",
        "symbol": "EURUSD", "tf": "15m", "session": "london",
        "kind": "A", "title": "A · пробой вверх", "status": "waiting",
        "mapped_rule": "orb_m15", "rule_status": "active",
        "limit_text": "1.1050", "sl_text": "1.1020", "tp_text": "1.1125",
        "rr": 2.5,
        "probability": {"p": 0.34, "n": 120, "ci_low": 0.26, "ci_high": 0.43},
    }
    evening_sc = {**base_sc, "scenario_id": "sc_eur_evening_b",
                  "session": "evening", "kind": "B", "title": "B · пробой вниз"}
    scenarios = [base_sc, evening_sc] if kind == "morning" else [evening_sc]
    return {
        "kind": kind,
        "instruments": [{"symbol": "EURUSD", "price": 1.105}],
        "accumulation": [
            "EURUSD · 1.1010–1.1040 · 3.2 ATR (0.27%) · "
            "ATR-перцентиль 12.5 · баров после окна нет (рынок закрыт)"],
        "accumulation_count": 1,
        "scenarios": scenarios,
        "recent": [], "confirmed_recent": [], "terminal_recent": [],
        "signals": [], "summary": {},
        "calibration": {"n_scenarios": len(scenarios), "n_confirmed": 0,
                        "tp": 0, "sl": 0, "expired": 0, "total_r": 0.0,
                        "predicted_vs_actual": {"brier": None, "n": 0}},
    }


def test_morning_formatting_on_synthetic_data():
    now = datetime(2027, 1, 1, 7, 5, tzinfo=timezone.utc)
    prev = {"orb_m15": "probation", "d1_breakout": "probation",
            "ema_pullback_m15": "probation"}
    book = _rulebook({"orb_m15": "active", "d1_breakout": "probation",
                      "ema_pullback_m15": "retired"})
    text = digest.build_morning(now, signals=_signals(), events=_events(),
                                rulebook=book, market=_market(),
                                prev_rule_status=prev,
                                scenarios=_scen_ctx("morning"))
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
    assert "Что накопилось за ночь" in text
    assert "EURUSD · 1.1010–1.1040" in text
    assert "Сценарии на открытие/день" in text
    assert ("EURUSD 15m · A · пробой вверх: лимит 1.1050 · SL 1.1020 · "
            "TP 1.1125 · R:R 2.5 · p 34% (n=120, ДИ 26–43%) · "
            "orb_m15: active") in text
    assert "Зафиксировано с прошлого дайджеста" in text
    assert "Дальнейший анализ по подтверждённым" in text
    assert "Калибровка сценариев" in text
    assert "сценариев 2 · подтверждено 0 · TP 0 · SL 0 · истёк 0 · итог +0.00R" in text
    assert "честность" not in text.lower()
    assert len(text.split("\n")) <= 60


def test_evening_formatting_on_synthetic_data():
    now = datetime(2027, 1, 1, 17, 5, tzinfo=timezone.utc)
    book = _rulebook({"orb_m15": "active", "d1_breakout": "probation"})
    text = digest.build_evening(now, signals=_signals(), events=_events(),
                                rulebook=book, market=_market(),
                                scenarios=_scen_ctx("evening"))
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
    assert "Сценарии: итог дня" in text
    assert "подтверждений и исходов с прошлого дайджеста не было" in text
    assert "Сценарии на вечер/ночь" in text
    assert ("EURUSD 15m · B · пробой вниз: лимит 1.1050 · SL 1.1020 · "
            "TP 1.1125 · R:R 2.5 · p 34% (n=120, ДИ 26–43%) · "
            "orb_m15: active") in text
    assert "Зафиксировано с прошлого дайджеста" in text
    assert "Дальнейший анализ по подтверждённым" in text
    assert "Калибровка сценариев" in text
    assert "сценариев 1 · подтверждено 0 · TP 0 · SL 0 · истёк 0 · итог +0.00R" in text
    assert len(text.split("\n")) <= 60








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
