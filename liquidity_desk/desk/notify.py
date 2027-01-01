"""notify.py — Telegram-алерты деска по forward/paper/live сигналам.

Один сигнал = одно сообщение о появлении (triggered/active) и один follow-up
при закрытии (tp/sl/timeout/invalidated). Backtest никогда не отправляется.
message_id и флаги доставки хранятся в desk_forward.json (state["alerts"]).
Без кредов — dry-run в var/alerts/outbox.log; выключатель LD_DESK_ALERTS=0.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from liquidity_desk.desk import accuracy as accuracy_mod
from liquidity_desk.desk.models import (
    ACTIVE_STATUSES, CLOSED_STATUSES, finite, iso_utc, parse_iso, utc_now,
)
from liquidity_desk.trading import telegram_alert

ENV_ALERTS = "LD_DESK_ALERTS"
NEW_STATUSES = ("triggered", "active")
OUTCOME_LABELS = {
    "tp": "TP", "sl": "SL", "timeout": "TIMEOUT", "invalidated": "INVALIDATED",
}


def enabled() -> bool:
    raw = os.environ.get(ENV_ALERTS, "1").strip().lower()
    return raw not in ("0", "false", "off", "no")


def _esc(value: Any) -> str:
    return telegram_alert._esc(value)


def _price(symbol: str, value: Any) -> str:
    return telegram_alert._price(symbol, value)


def _num(value: Any, digits: int = 2) -> str:
    return telegram_alert._num(value, digits)


def _pct(value: Any) -> str:
    if not finite(value):
        return "—"
    return f"{float(value) * 100:.0f}%"


def _r(value: Any) -> str:
    if not finite(value):
        return "—"
    return f"{float(value):+.2f}R"


def _is_backtest(sig: dict) -> bool:
    return str(sig.get("source") or "backtest") == "backtest"


def _setup_stats(sig: dict, signals: list[dict]) -> str:
    rule_id = str(sig.get("rule_id") or "")
    symbol = str(sig.get("symbol") or "").upper()
    tf = str(sig.get("tf") or "").lower()
    closed = [s for s in signals or []
              if _is_backtest(s) and s.get("status") in CLOSED_STATUSES
              and isinstance(s.get("outcome"), dict)
              and str(s.get("rule_id") or "") == rule_id
              and str(s.get("symbol") or "").upper() == symbol
              and str(s.get("tf") or "").lower() == tf]
    if not closed:
        return "Статистика сетапа: нет статистики / предварительно"
    st = accuracy_mod.group_stats(closed, source="backtest")
    if not st.get("n"):
        return "Статистика сетапа: нет статистики / предварительно"
    oos = _pct(st.get("oos_hit_rate")) if st.get("oos_n") else "—"
    verdict = st.get("verdict") or "insufficient"
    tag = "предварительно" if verdict == "insufficient" or st["n"] < 30 else verdict
    return (f"Статистика сетапа: n={st['n']}, hit={_pct(st.get('hit_rate'))}, "
            f"OOS={oos}, avg R={_r(st.get('avg_r'))} · {tag}")


def format_new_signal(sig: dict, signals: list[dict]) -> str:
    side = str(sig.get("direction") or "").lower()
    arrow = "🟢" if side == "long" else "🔴"
    side_label = "LONG" if side == "long" else "SHORT"
    symbol = str(sig.get("symbol") or "?")
    tf = str(sig.get("tf") or "")
    setup = str(sig.get("setup_name") or sig.get("rule_id") or "")
    entry_raw = sig.get("entry")
    entry = entry_raw.get("price") if isinstance(entry_raw, dict) else entry_raw
    inv_raw = sig.get("invalidation")
    stop = inv_raw.get("price") if isinstance(inv_raw, dict) else inv_raw
    targets = sig.get("targets") if isinstance(sig.get("targets"), list) else []
    t_parts = []
    for t in targets:
        if not isinstance(t, dict):
            continue
        label = str(t.get("label") or "TP")
        r = t.get("r")
        price = _price(symbol, t.get("price"))
        t_parts.append(f"{label} {price}" + (f" ({_num(r, 2)}R)" if finite(r) else ""))
    targets_text = ", ".join(t_parts) if t_parts else "—"
    rr = sig.get("rr")
    rr_text = _num(rr, 2) if finite(rr) else "—"
    rationale = sig.get("rationale") if isinstance(sig.get("rationale"), dict) else {}
    inv_text = str(rationale.get("invalidation_text") or "").strip()
    stop_text = _price(symbol, stop)
    if inv_text:
        stop_line = f"Стоп/инвалидация: <b>{stop_text}</b> ({_esc(inv_text)})"
    else:
        stop_line = f"Стоп/инвалидация: <b>{stop_text}</b>"
    expires = parse_iso(sig.get("expires_at_utc"))
    cancel = f"Отмена: {_esc(inv_text or ('касание ' + stop_text))}"
    if expires is not None:
        cancel += f" · до {iso_utc(expires)}"
    src = str(sig.get("source") or "forward")
    status = str(sig.get("status") or "")
    return (
        f"{arrow} <b>{side_label} {_esc(symbol)} {_esc(tf)} · {_esc(setup)}</b>\n"
        f"Вход: <b>{_price(symbol, entry)}</b>\n"
        f"{stop_line}\n"
        f"Цели: {targets_text} · R:R {rr_text}\n"
        f"{_esc(_setup_stats(sig, signals))}\n"
        f"{cancel}\n"
        f"<i>Источник: {_esc(src)} · статус: {_esc(status)}</i>"
    )


def format_close_signal(sig: dict, message_id: int | None) -> str:
    side = str(sig.get("direction") or "").lower()
    side_label = "LONG" if side == "long" else "SHORT"
    symbol = str(sig.get("symbol") or "?")
    tf = str(sig.get("tf") or "")
    setup = str(sig.get("setup_name") or sig.get("rule_id") or "")
    outcome = sig.get("outcome") if isinstance(sig.get("outcome"), dict) else {}
    reason = str(outcome.get("reason") or sig.get("status") or "").lower()
    label = OUTCOME_LABELS.get(reason, reason.upper() or "CLOSE")
    r_val = outcome.get("r")
    r_net = _r(r_val) if finite(r_val) else "—"
    exit_price = _price(symbol, outcome.get("exit_price"))
    lines = [
        f"🔔 <b>ЗАКРЫТИЕ {side_label} {_esc(symbol)} {_esc(tf)} · {_esc(setup)}</b>",
        f"Исход: <b>{_esc(label)}</b> · R net <b>{_esc(r_net)}</b>",
        f"Цена выхода: {exit_price}",
    ]
    if message_id is not None:
        lines.append(f"↩ Исходное сообщение: #{int(message_id)}")
    src = str(sig.get("source") or "forward")
    lines.append(f"<i>Источник: {_esc(src)} · статус: {_esc(sig.get('status') or '')}</i>")
    return "\n".join(lines)


def _deliver(text: str, reply_to: int | None = None) -> tuple[str, int | None]:
    """Вернуть (mode, message_id): mode = sent | dry_run | failed."""
    if not telegram_alert.configured():
        telegram_alert.dry_run(text)
        return "dry_run", None
    ok, mid = telegram_alert.send_with_id(text, reply_to=reply_to)
    return ("sent", mid) if ok else ("failed", None)


def process_signals(signals: list[dict], state: dict, *, now: Any = None) -> dict:
    """Отправить новые алерты и follow-up при закрытии. Мутирует state["alerts"]."""
    summary = {"sent": 0, "dry_run": 0, "closed": 0, "failed": 0, "skipped": 0}
    if not enabled():
        summary["skipped"] = 1
        summary["disabled"] = True
        return summary
    alerts = state.setdefault("alerts", {})
    if not isinstance(alerts, dict):
        alerts = {}
        state["alerts"] = alerts
    now_dt = utc_now(now)
    now_iso = iso_utc(now_dt)
    ordered = sorted(
        [s for s in signals or [] if isinstance(s, dict) and s.get("id")],
        key=lambda s: (str(s.get("known_at_utc") or s.get("created_at_utc") or ""),
                       str(s.get("id"))))
    for sig in ordered:
        if _is_backtest(sig):
            continue
        sid = str(sig.get("id"))
        status = str(sig.get("status") or "")
        rec = alerts.get(sid)
        if rec is None:
            if status not in NEW_STATUSES:
                continue
            text = format_new_signal(sig, signals)
            mode, mid = _deliver(text)
            if mode == "failed":
                summary["failed"] += 1
                continue
            alerts[sid] = {
                "symbol": sig.get("symbol"), "rule_id": sig.get("rule_id"),
                "tf": sig.get("tf"), "source": sig.get("source"),
                "status": status, "sent_at_utc": now_iso,
                "message_id": mid, "dry_run": mode == "dry_run",
                "closed_sent": False,
            }
            if mode == "sent":
                summary["sent"] += 1
            else:
                summary["dry_run"] += 1
            continue
        if status in CLOSED_STATUSES and not rec.get("closed_sent"):
            text = format_close_signal(sig, rec.get("message_id"))
            reply_to = rec.get("message_id")
            mode, mid = _deliver(text, reply_to=reply_to)
            if mode == "failed":
                summary["failed"] += 1
                continue
            rec["closed_sent"] = True
            rec["closed_at_utc"] = now_iso
            rec["closed_status"] = status
            rec["closed_message_id"] = mid
            rec["closed_dry_run"] = mode == "dry_run"
            if mode == "sent":
                summary["closed"] += 1
            else:
                summary["dry_run"] += 1
    return summary


def notify_test() -> dict:
    """Проверочное сообщение через telegram_alert (или dry-run без кредов)."""
    now_iso = iso_utc(utc_now())
    text = (
        "🔔 <b>Liquidity Desk: тест алертов</b>\n"
        f"Транспорт Telegram работает · {_esc(now_iso)}\n"
        "<i>Это проверочное сообщение, не сигнал.</i>"
    )
    mode, mid = _deliver(text)
    return {"ok": mode in ("sent", "dry_run"), "mode": mode,
            "sent": mode == "sent", "dry_run": mode == "dry_run",
            "message_id": mid, "server_time_utc": now_iso}
