"""Telegram: заглушки не делают сетевых запросов, настоящий конфиг работает."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.telegram_alert as telegram_alert  # noqa: E402


def test_placeholder_telegram_never_hits_network(monkeypatch):
    monkeypatch.setattr(telegram_alert, "_config", lambda: {
        "token": "YOUR_BOT_TOKEN_FROM_BOTFATHER",
        "chat_id": "000000000",
    })
    calls = []
    monkeypatch.setattr(telegram_alert.requests, "post",
                        lambda *a, **k: calls.append((a, k)))
    assert telegram_alert.configured() is False
    assert telegram_alert.send("hello") is False
    assert calls == []


def test_zero_chat_id_is_not_a_real_channel(monkeypatch):
    monkeypatch.setattr(telegram_alert, "_config", lambda: {
        "token": "123456:real-token", "chat_id": "0",
    })
    assert telegram_alert.configured() is False
    assert telegram_alert.send("hello") is False


def test_configured_telegram_posts_message(monkeypatch):
    monkeypatch.setattr(telegram_alert, "_config", lambda: {
        "token": "123456:real-token", "chat_id": "-1001234567890",
    })
    calls = []

    class Resp:
        status_code = 200

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return Resp()

    monkeypatch.setattr(telegram_alert.requests, "post", fake_post)
    assert telegram_alert.configured() is True
    assert telegram_alert.send("hello") is True
    assert len(calls) == 1
    assert calls[0][0].endswith("/sendMessage")
    assert calls[0][1]["json"]["text"] == "hello"


def test_direction_is_explicit_in_telegram_messages(monkeypatch):
    sent = []
    monkeypatch.setattr(telegram_alert, "send", sent.append)
    telegram_alert.alert_m5_entry("GBPJPY", "buy", 206.6, 206.1, 207.6, 2.0, "")
    telegram_alert.alert_zone("XAUUSD", 3600.0, "zone_above", "sell", 62)
    telegram_alert.alert_signal_change("EURUSD", "neutral", "buy", 1.08)
    assert "BUY (ЛОНГ)" in sent[0]
    assert "SELL (ШОРТ)" in sent[1]
    assert "BUY (ЛОНГ)" in sent[2]


def test_bot_polling_log_does_not_leak_token():
    from pathlib import Path
    src = (Path(__file__).parent.parent / "liquidity_desk" / "trading"
           / "telegram_bot.py").read_text(encoding="utf-8")
    assert "Bot polling {API}" not in src
    assert "Bot polling api.telegram.org" in src
