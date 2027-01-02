"""telegram_alert.py — push-алерты в Telegram (опционально).

Настройка:
1. @BotFather → /newbot → BOT_TOKEN
2. Написать боту любое сообщение
3. https://api.telegram.org/bot<BOT_TOKEN>/getUpdates → chat_id
4. Записать в data_source.json: {"telegram": {"token": "...", "chat_id": "..."}}
"""

import html
import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

import requests

from liquidity_desk.core.progress import http_timeout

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


def send_with_id(message: str, reply_to: int | None = None) -> tuple[bool, int | None]:
    """Отправить HTML-сообщение; вернуть (ok, message_id) для follow-up."""
    creds = _credentials()
    if not creds:
        return False, None
    token, chat_id = creds
    payload = {"chat_id": chat_id, "text": message, "parse_mode": "HTML"}
    if reply_to is not None:
        payload["reply_to_message_id"] = int(reply_to)
    try:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        resp = requests.post(url, json=payload, timeout=http_timeout(10.0))
        if resp.status_code != 200:
            return False, None
        mid = None
        try:
            data = resp.json()
            if isinstance(data, dict):
                result = data.get("result")
                if isinstance(result, dict) and result.get("message_id") is not None:
                    mid = int(result["message_id"])
        except Exception:
            mid = None
        return True, mid
    except Exception:
        return False, None


def send(message: str) -> bool:
    return send_with_id(message)[0]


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
        f"{emoji} <b>{_esc(symbol)}</b> в зоне\n"
        f"Цена: <b>{_price(symbol, price)}</b>\n"
        f"Зона: {_esc(zone)}\n"
        f"Сигнал: <b>{_esc(_side(signal))}</b>\n"
        f"Скор: <b>{_esc(score)}/100</b>"
    )


def alert_signal_change(symbol: str, old_signal: str, new_signal: str, price: float) -> bool:
    emoji = "🚀" if new_signal == "buy" else "🔻" if new_signal == "sell" else "➡️"
    return send(
        f"{emoji} <b>{_esc(symbol)}</b> сигнал изменился\n"
        f"{_esc(_side(old_signal))} → <b>{_esc(_side(new_signal))}</b>\n"
        f"Цена: {_price(symbol, price)}"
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


def _decimals(symbol: str) -> int:
    """Price precision from the canonical symbol table (core/symbols.py)."""
    try:
        from liquidity_desk.core.symbols import SYMBOLS
        sym = str(symbol or "").upper()
        meta = SYMBOLS.get(sym)
        if meta is None:
            for name, info in SYMBOLS.items():
                if str(info.get("yahoo") or "").upper() == sym:
                    meta = info
                    break
        if meta is not None and isinstance(meta.get("decimals"), int):
            return int(meta["decimals"])
    except Exception:
        pass
    return 4


def _price(symbol: str, value) -> str:
    return _num(value, _decimals(symbol))


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=False)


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


def _plan_cost_line(symbol: str, entry, sl, rr) -> str:
    try:
        from liquidity_desk.core.costs import cost_r
        c = cost_r(symbol, float(entry), float(sl), days=0.0)
        cost = float(c.get("cost_r") or 0.0)
        source = "measured" if c.get("measured") else "assumption"
        net = float(rr) - cost if rr is not None else None
        net_txt = f"{net:+.2f}R" if net is not None else "—"
        be = f"{100.0 / (1.0 + net):.0f}%" if net is not None and net > 0 else "—"
        return (f"Издержки: <b>{cost:.2f}R</b> ({source}) · ожидаемый net R: "
                f"<b>{net_txt}</b> · безубыточный WR: <b>{be}</b>")
    except Exception:
        return "Издержки: — · ожидаемый net R: — · безубыточный WR: —"


def alert_d1_entry(symbol: str, direction: str, entry, sl, tp, rr, bar_date: str = "") -> bool:
    emoji = "🟢" if direction == "buy" else "🔴"
    side = "LONG" if direction == "buy" else "SHORT"
    return send(
        f"{emoji} <b>D1 BREAKOUT {side} {_esc(symbol)}</b>\n"
        f"Правило/гипотеза: <b>d1_breakout</b> · D1 Donchian-20\n"
        f"Время (бар): {_esc(bar_date or 'last closed 1D')}\n"
        f"Вход: <b>{_price(symbol, entry)}</b>\n"
        f"SL: {_price(symbol, sl)} | TP: {_price(symbol, tp)}\n"
        f"RR: <b>{_num(rr, 2)}</b> · Donchian 20 · 1D\n"
        f"{_plan_cost_line(symbol, entry, sl, rr)}\n"
        f"Инвалидация: касание SL {_price(symbol, sl)} или истечение окна\n"
        f"<i>Research-кандидат, не исполненная сделка. Издержки — assumption.</i>"
    )


def alert_m5_entry(symbol: str, direction: str, entry, sl, tp, rr, kz_tag: str) -> bool:
    emoji = "🟢" if direction == "buy" else "🔴"
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return send(
        f"{emoji} <b>SNIPER ENTRY {_esc(symbol)}</b> {_esc(kz_tag)}\n"
        f"Время: {now_iso}\n"
        f"Вход: <b>{_esc(_side(direction))} @ {_price(symbol, entry)}</b>\n"
        f"SL: {_price(symbol, sl)} | TP: {_price(symbol, tp)}\n"
        f"RR: <b>{_num(rr, 2)}</b>\n"
        f"{_plan_cost_line(symbol, entry, sl, rr)}\n"
        f"Инвалидация: касание SL {_price(symbol, sl)} или живой пробой отменён\n"
        f"Входить только при живом пробое и свежей свече!"
    )