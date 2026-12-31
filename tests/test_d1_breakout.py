# -*- coding: utf-8 -*-
"""Offline tests for the D1 Donchian breakout candidate."""
import datetime as dt
import json
from pathlib import Path

import pandas as pd

from liquidity_desk.trading import d1_breakout, telegram_alert


def _bars(closes, highs=None, lows=None, start="2026-01-01"):
    idx = pd.date_range(start, periods=len(closes), freq="D", tz="UTC")
    if highs is None:
        highs = [c + 1.0 for c in closes]
    if lows is None:
        lows = [c - 1.0 for c in closes]
    return pd.DataFrame({"open": closes, "high": highs, "low": lows,
                         "close": closes, "volume": 1000}, index=idx)


def test_compute_signal_long_uses_prior_channel_and_closed_bars():
    closes = [100.0] * 25 + [110.0]
    df = _bars(closes)
    now = dt.datetime(2026, 1, 27, 12, tzinfo=dt.timezone.utc)
    sig = d1_breakout.compute_signal(df, "XAUUSD", now=now)
    assert sig is not None
    assert sig["dir"] == "buy"
    assert sig["entry"] == 110.0
    assert sig["sl"] < sig["entry"] < sig["tp"]
    assert sig["rr"] == 4.0
    assert sig["bar_time"] == int(df.index[-1].timestamp())


def test_compute_signal_short():
    closes = [100.0] * 25 + [90.0]
    df = _bars(closes)
    now = dt.datetime(2026, 1, 27, 12, tzinfo=dt.timezone.utc)
    sig = d1_breakout.compute_signal(df, "EURUSD", now=now)
    assert sig is not None
    assert sig["dir"] == "sell"
    assert sig["tp"] < sig["entry"] < sig["sl"]


def test_compute_signal_none_inside_channel():
    closes = [100.0] * 26
    df = _bars(closes)
    now = dt.datetime(2026, 1, 27, 12, tzinfo=dt.timezone.utc)
    assert d1_breakout.compute_signal(df, "EURUSD", now=now) is None


def test_forming_daily_bar_is_not_used():
    closes = [100.0] * 25 + [120.0]
    df = _bars(closes)
    now = dt.datetime(2026, 1, 26, 12, tzinfo=dt.timezone.utc)
    # Last bar is today's forming bar; it must be dropped, leaving no breakout.
    assert d1_breakout.compute_signal(df, "XAUUSD", now=now) is None


def test_record_signal_is_idempotent_and_marker_shape(tmp_path, monkeypatch):
    path = tmp_path / "d1_signals.json"
    monkeypatch.setattr(d1_breakout, "SIGNALS_PATH", path)
    sig = {
        "symbol": "DAX", "dir": "buy", "entry": 100.0, "sl": 95.0, "tp": 120.0,
        "rr": 4.0, "bar_time": 1767225600, "ts": "2026-12-31T00:00:00+00:00",
    }
    first = d1_breakout.record_signal(sig)
    second = d1_breakout.record_signal(sig)
    assert first["id"] == second["id"] == "DAX_1767225600_long"
    stored = json.loads(path.read_text(encoding="utf-8"))["signals"]
    assert len(stored) == 1
    assert stored[0]["marker_type"] == "rule"
    assert stored[0]["basis"] == "d1_breakout"
    assert stored[0]["direction"] == "long"
    assert stored[0]["fired"] is True


def test_telegram_env_fallback(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:real-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")
    cfg = telegram_alert._config()
    assert cfg["token"] == "123:real-token"
    assert str(cfg["chat_id"]) == "999"
    assert telegram_alert.configured() is True


def test_d1_alert_format(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram_alert, "send", lambda text: sent.append(text) or True)
    ok = telegram_alert.send_alert(
        "signal", sym="DAX", direction="buy", entry=100.0, sl=95.0,
        tp=120.0, rr=4.0, strategy="d1_breakout", bar_date="2026-12-30",
    )
    assert ok is True
    assert "D1 BREAKOUT LONG DAX" in sent[0]
    assert "SL: 95.0000 | TP: 120.0000" in sent[0]
    assert "не исполненная сделка" in sent[0]


def test_notify_sends_once_per_signal_id(tmp_path, monkeypatch):
    state_path = tmp_path / "d1_alerts_state.json"
    monkeypatch.setattr(d1_breakout, "ALERTS_STATE", state_path)
    monkeypatch.setattr(telegram_alert, "configured", lambda: True)
    sent = []
    monkeypatch.setattr(telegram_alert, "send", lambda text: sent.append(text) or True)
    sig = {
        "symbol": "DAX", "dir": "buy", "entry": 100.0, "sl": 95.0, "tp": 120.0,
        "rr": 4.0, "bar_time": 1767225600, "extra": {"lookback": 20},
    }
    first = d1_breakout.notify([sig])
    second = d1_breakout.notify([sig])
    assert first[0]["sent"] is True
    assert second[0]["skipped"] == "already_notified"
    assert len(sent) == 1
    forced = d1_breakout.notify([sig], force=True)
    assert forced[0]["sent"] is True
    assert len(sent) == 2


def test_telegram_bot_d1_command(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:test")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    from liquidity_desk.trading import telegram_bot
    importlib.reload(telegram_bot)
    monkeypatch.setattr(telegram_bot, "HERE", tmp_path)
    var = tmp_path / "var"
    var.mkdir()
    (var / "d1_signals.json").write_text(json.dumps({"signals": [{
        "symbol": "DAX", "direction": "long", "entry": 100.0,
        "sl": 95.0, "tp": 120.0, "rr": 4.0,
    }]}), encoding="utf-8")
    text = telegram_bot.cmd_d1()
    assert "DAX LONG" in text
    assert "не исполненная сделка" in text
    assert "/d1" in telegram_bot.COMMANDS


def test_grade_signals_marks_hit_and_miss(tmp_path, monkeypatch):
    path = tmp_path / "d1_signals.json"
    monkeypatch.setattr(d1_breakout, "SIGNALS_PATH", path)
    idx = pd.date_range("2026-01-01", periods=5, freq="D", tz="UTC")
    bars = pd.DataFrame({
        "open": [100.0] * 5, "high": [105.0, 121.0, 100.0, 100.0, 100.0],
        "low": [99.0, 98.0, 90.0, 100.0, 100.0], "close": [101.0, 120.0, 95.0, 100.0, 100.0],
    }, index=idx)
    markers = [
        {"id": "DAX_1_long", "symbol": "DAX", "direction": "long", "entry": 100.0,
         "sl": 95.0, "tp": 120.0, "bar_time": int(idx[0].timestamp()), "status": "pending"},
        {"id": "XAU_2_short", "symbol": "XAUUSD", "direction": "short", "entry": 100.0,
         "sl": 105.0, "tp": 80.0, "bar_time": int(idx[0].timestamp()), "status": "pending"},
    ]
    path.write_text(json.dumps({"signals": markers}), encoding="utf-8")
    now = dt.datetime(2026, 1, 6, 12, tzinfo=dt.timezone.utc)
    summary = d1_breakout.grade_signals({"DAX": bars, "XAUUSD": bars}, now=now)
    assert summary["hits"] == 1 and summary["misses"] == 1
    stored = {m["id"]: m for m in json.loads(path.read_text(encoding="utf-8"))["signals"]}
    assert stored["DAX_1_long"]["status"] == "hit"
    assert stored["DAX_1_long"]["outcome_r"] == 4.0
    assert stored["XAU_2_short"]["status"] == "miss"


def test_notify_dry_run_writes_outbox(tmp_path, monkeypatch):
    outbox = tmp_path / "outbox.log"
    monkeypatch.setattr(telegram_alert, "OUTBOX", outbox)
    monkeypatch.setattr(telegram_alert, "configured", lambda: False)
    sig = {
        "symbol": "DAX", "dir": "buy", "entry": 100.0, "sl": 95.0, "tp": 120.0,
        "rr": 4.0, "extra": {"lookback": 20},
    }
    res = d1_breakout.notify([sig], dry=False)
    assert res == [{"symbol": "DAX", "sent": False, "dry": True}]
    text = outbox.read_text(encoding="utf-8")
    assert "D1 BREAKOUT LONG DAX" in text
    assert "Research-кандидат" in text
