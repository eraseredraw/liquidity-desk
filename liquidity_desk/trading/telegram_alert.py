"""telegram_alert.py — push-алерты в Telegram (опционально).

Настройка:
1. @BotFather → /newbot → BOT_TOKEN
2. Написать боту любое сообщение
3. https://api.telegram.org/bot<BOT_TOKEN>/getUpdates → chat_id
4. Записать в data_source.json: {"telegram": {"token": "...", "chat_id": "..."}}
"""

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parents[2]
OUTBOX = HERE / "var" / "alerts" / "outbox.log"


def _config() -> dict:
    cfg = {}
    try:
        data = json.loads((HERE / "config" / "data_source.json").read_text(encoding="utf-8"))
        cfg = dict(data.get("telegram", {}) or {})
    except Exception:
        pass
    env_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    env_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if env_token:
        cfg["token"] = env_token
    if env_chat:
        cfg["chat_id"] = env_chat
    return cfg


def _credentials():
    """(token, chat_id) только для настоящей настройки, иначе None.

    Заглушки ``YOUR_BOT_TOKEN...`` и ``000000000`` раньше уходили в
    requests.post с таймаутом 10 с: каждый новый сигнал sentinel ждал сеть
    (а в блокирующей сети — десятки секунд), хотя отправлять было некуда.
    """
    cfg = _config()
    token = str(cfg.get("token") or "").strip()
    chat_id = str(cfg.get("chat_id") or "").strip()
    if not token or not chat_id:
        return None
    if token.upper().startswith("YOUR") or "BOT_TOKEN" in token.upper():
        return None
    if not chat_id.strip("-").strip("0"):
        return None
    return token, chat_id


def configured() -> bool:
    return _credentials() is not None


def send(message: str) -> bool:
    creds = _credentials()
    if not creds:
        return False
    token, chat_id = creds
    try:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        resp = requests.post(url, json={"chat_id": chat_id, "text": message, "parse_mode": "HTML"}, timeout=10)
        return resp.status_code == 200
    except Exception:
        return False


def send_async(message: str) -> None:
    """Не блокировать фоновый цикл сетевым запросом в Telegram."""
    if not configured():
        return
    threading.Thread(target=send, args=(message,), daemon=True,
                     name="telegram-send").start()


def _side(value: str) -> str:
    """Направление без двусмысленности: и ENG-сигнал, и RU-сторона."""
    s = str(value or "").upper()
    if s in ("BUY", "LONG", "BULLISH"):
        return "BUY (ЛОНГ)"
    if s in ("SELL", "SHORT", "BEARISH"):
        return "SELL (ШОРТ)"
    return s or "НЕОПРЕДЕЛЕНО"


def alert_zone(symbol: str, price: float, zone: str, signal: str, score: int) -> bool:
    emoji = "🚀" if signal == "buy" else "🔻" if signal == "sell" else "👀"
    return send(
        f"{emoji} <b>{symbol}</b> в зоне\n"
        f"Цена: <b>{price:.4f}</b>\n"
        f"Зона: {zone}\n"
        f"Сигнал: <b>{_side(signal)}</b>\n"
        f"Скор: <b>{score}/100</b>"
    )


def alert_signal_change(symbol: str, old_signal: str, new_signal: str, price: float) -> bool:
    emoji = "🚀" if new_signal == "buy" else "🔻" if new_signal == "sell" else "➡️"
    return send(
        f"{emoji} <b>{symbol}</b> сигнал изменился\n"
        f"{_side(old_signal)} → <b>{_side(new_signal)}</b>\n"
        f"Цена: {price:.4f}"
    )


def dry_run(message: str) -> None:
    """Живая отправка выключена — текст всё равно должен быть где-то виден,
    иначе логику нельзя проверить, не дёргая телефон."""
    try:
        OUTBOX.parent.mkdir(exist_ok=True)
        plain = re.sub(r"</?b>", "", message).replace("<", "&lt;")
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with OUTBOX.open("a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] {plain}\n")
    except Exception:
        pass


def _num(value, digits: int = 4) -> str:
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def send_alert(alert_type: str, **kw) -> bool:
    """Единая точка входа для sentinel.py: раньше сюда звали несуществующую
    функцию, и Telegram-алерты молча проваливались в except."""
    if alert_type == "signal":
        if kw.get("strategy") == "d1_breakout":
            return alert_d1_entry(kw.get("sym", "?"), kw.get("direction", ""),
                                  kw.get("entry"), kw.get("sl"), kw.get("tp"),
                                  kw.get("rr"), kw.get("bar_date", ""))
        return alert_m5_entry(kw.get("sym", "?"), kw.get("direction", ""),
                              kw.get("entry"), kw.get("sl"), kw.get("tp"),
                              kw.get("rr"), kw.get("kz_tag", ""))
    if alert_type == "zone":
        return alert_zone(kw.get("sym", "?"), kw.get("price", 0.0),
                          kw.get("zone", ""), kw.get("signal", "watch"),
                          kw.get("score", 0))
    if alert_type == "signal_change":
        return alert_signal_change(kw.get("sym", "?"), kw.get("old", "neutral"),
                                   kw.get("new", "neutral"), kw.get("price", 0.0))
    return False


def alert_d1_entry(symbol: str, direction: str, entry, sl, tp, rr, bar_date: str = "") -> bool:
    emoji = "🟢" if direction == "buy" else "🔴"
    side = "LONG" if direction == "buy" else "SHORT"
    return send(
        f"{emoji} <b>D1 BREAKOUT {side} {symbol}</b>\n"
        f"Бар: {bar_date or 'last closed 1D'}\n"
        f"Вход: <b>{_num(entry)}</b>\n"
        f"SL: {_num(sl)} | TP: {_num(tp)}\n"
        f"RR: <b>{rr}</b> · Donchian 20 · 1D\n"
        f"<i>Research-кандидат, не исполненная сделка. Издержки — assumption.</i>"
    )


def alert_m5_entry(symbol: str, direction: str, entry, sl, tp, rr, kz_tag: str) -> bool:
    emoji = "🟢" if direction == "buy" else "🔴"
    return send(
        f"{emoji} <b>SNIPER ENTRY {symbol}</b> {kz_tag}\n"
        f"Вход: <b>{_side(direction)} @ {_num(entry)}</b>\n"
        f"SL: {_num(sl)} | TP: {_num(tp)}\n"
        f"RR: <b>{rr}</b>\n"
        f"Входить только при живом пробое и свежей свече!"
    )