"""notify.py — Telegram-алерты деска по forward/paper/live сигналам.

Один сигнал = одно сообщение о появлении (triggered/active) и один follow-up
при закрытии (tp/sl/timeout/invalidated). Backtest никогда не отправляется.
message_id и флаги доставки хранятся в desk_forward.json (state["alerts"]).
Без кредов — dry-run в var/alerts/outbox.log; выключатель LD_DESK_ALERTS=0.

Режим реальной торговли: по умолчанию алертятся только правила со статусом
active по rulebook (и их закрытия). Probation — только при
LD_DESK_ALERTS_PROBATION=1 и с явной пометкой «не торговать, только
наблюдение»; retired не алертится никогда. Статус правила берётся из
rulebook с кэшем по версии закрытых backtest-записей; неизвестный статус —
без алерта, причина пишется в результат (suppressed_reasons).
"""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from typing import Any

from liquidity_desk.desk import accuracy as accuracy_mod
from liquidity_desk.desk import rulebook as rulebook_mod
from liquidity_desk.desk.models import (
    ACTIVE_STATUSES, CLOSED_STATUSES, finite, iso_utc, parse_iso, utc_now,
)
from liquidity_desk.trading import telegram_alert

ENV_ALERTS = "LD_DESK_ALERTS"
ENV_ALERTS_PROBATION = "LD_DESK_ALERTS_PROBATION"
ENV_ALERT_COOLDOWN_SEC = "LD_DESK_ALERT_COOLDOWN_SEC"
ENV_NETWORK = "LD_DESK_NETWORK"
NEW_STATUSES = ("triggered", "active")
NEWS_VETO_WINDOW_MINUTES = 120
DEFAULT_ALERT_COOLDOWN_SEC = 1800.0
OUTCOME_LABELS = {
    "tp": "TP", "sl": "SL", "timeout": "TIMEOUT", "invalidated": "INVALIDATED",
}
WARNING_NOT_TRADE = "не торговать, только наблюдение"
RULEBOOK_CACHE_TTL_S = 300.0
_RULEBOOK_LOCK = threading.RLock()
_RULEBOOK_CACHE: dict[str, Any] = {"key": None, "ts": 0.0, "map": None}


def enabled() -> bool:
    raw = os.environ.get(ENV_ALERTS, "1").strip().lower()
    return raw not in ("0", "false", "off", "no")


def probation_enabled() -> bool:
    raw = os.environ.get(ENV_ALERTS_PROBATION, "0").strip().lower()
    return raw in ("1", "true", "on", "yes")


def alert_cooldown_sec() -> float:
    raw = os.environ.get(ENV_ALERT_COOLDOWN_SEC, "").strip()
    if not raw:
        return DEFAULT_ALERT_COOLDOWN_SEC
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_ALERT_COOLDOWN_SEC
    return val if val >= 0 else DEFAULT_ALERT_COOLDOWN_SEC


def _network_enabled() -> bool:
    return os.environ.get(ENV_NETWORK, "1").strip() != "0"


def check_news_veto(symbol: str, *, now: Any = None) -> dict:
    """Вето на новый вход-алерт: high-impact событие в окне 120 минут.

    Календарь — data/econ_calendar.check_news_veto (fail-open: ошибка
    источника не блокирует алерты). При LD_DESK_NETWORK=0 сеть не трогаем,
    используем только дисковый кэш календаря.
    """
    try:
        from liquidity_desk.data import econ_calendar
        res = econ_calendar.check_news_veto(
            symbol, window_minutes=NEWS_VETO_WINDOW_MINUTES, now=now,
            allow_network=_network_enabled())
    except Exception as exc:
        return {"veto": False, "reason": None, "error": f"{type(exc).__name__}: {exc}"}
    if not isinstance(res, dict):
        return {"veto": False, "reason": None}
    return res


def _alert_key(sig: dict) -> tuple[str, str, str, str]:
    return (
        str(sig.get("symbol") or "").upper(),
        str(sig.get("rule_id") or ""),
        str(sig.get("direction") or "").lower(),
        str(sig.get("tf") or "").lower(),
    )


def _cooldown_reason(sig: dict, alerts: dict, now_dt: datetime) -> str | None:
    cooldown = alert_cooldown_sec()
    if cooldown <= 0:
        return None
    symbol, rule_id, direction, tf = _alert_key(sig)
    now_ts = now_dt.timestamp()
    for rec in (alerts or {}).values():
        if not isinstance(rec, dict) or rec.get("suppressed"):
            continue
        if str(rec.get("symbol") or "").upper() != symbol:
            continue
        if str(rec.get("rule_id") or "") != rule_id:
            continue
        if str(rec.get("tf") or "").lower() != tf:
            continue
        rec_dir = str(rec.get("direction") or "").lower()
        if rec_dir and direction and rec_dir != direction:
            continue
        sent = parse_iso(rec.get("sent_at_utc"))
        if sent is None:
            continue
        age = now_ts - sent.timestamp()
        if 0 <= age < cooldown:
            return (f"cooldown: {symbol} {rule_id} {direction or '?'} {tf} — "
                    f"повтор через {cooldown - age:.0f} с "
                    f"(последний алерт {age:.0f} с назад)")
    return None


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


def clear_rulebook_cache() -> None:
    with _RULEBOOK_LOCK:
        _RULEBOOK_CACHE["key"] = None
        _RULEBOOK_CACHE["ts"] = 0.0
        _RULEBOOK_CACHE["map"] = None


def _rulebook_signature(signals: list[dict]) -> tuple[int, int]:
    """Дешёвая подпись закрытых backtest-записей, от которых зависит rulebook."""
    items = []
    for sig in signals or []:
        if not isinstance(sig, dict) or not _is_backtest(sig):
            continue
        if sig.get("status") not in CLOSED_STATUSES:
            continue
        outcome = sig.get("outcome")
        if not isinstance(outcome, dict):
            continue
        if not finite(outcome.get("r")) or not outcome.get("reason"):
            continue
        items.append((
            str(sig.get("id") or ""), str(sig.get("rule_id") or ""),
            str(sig.get("symbol") or "").upper(), str(sig.get("tf") or "").lower(),
            str(sig.get("status") or ""), str(outcome.get("reason") or ""),
            str(outcome.get("r")),
            str(sig.get("known_at_utc") or sig.get("created_at_utc") or ""),
            str(outcome.get("exit_at_utc") or ""),
        ))
    items.sort()
    return (len(items), hash(tuple(items)))


def rulebook_status_map(signals: list[dict], *, now: Any = None) -> dict[str, dict]:
    """rule_id -> {status, name, stats} из rulebook с кэшем по подписи журнала."""
    key = _rulebook_signature(signals)
    with _RULEBOOK_LOCK:
        entry = _RULEBOOK_CACHE
        if (entry.get("map") is not None and entry.get("key") == key
                and time.monotonic() - float(entry.get("ts") or 0.0) <= RULEBOOK_CACHE_TTL_S):
            return entry["map"]
    book = rulebook_mod.get_rulebook(signals, now=now)
    status_map: dict[str, dict] = {}
    for rule in book.get("rules") or []:
        if not isinstance(rule, dict) or not rule.get("id"):
            continue
        status_map[str(rule["id"])] = {
            "status": str(rule.get("status") or ""),
            "name": rule.get("name") or str(rule["id"]),
            "stats": rule.get("stats") if isinstance(rule.get("stats"), dict) else {},
        }
    with _RULEBOOK_LOCK:
        _RULEBOOK_CACHE["key"] = key
        _RULEBOOK_CACHE["ts"] = time.monotonic()
        _RULEBOOK_CACHE["map"] = status_map
    return status_map


def _closed_for_rule(signals: list[dict], rule_id: str, *,
                     backtest: bool) -> list[dict]:
    out = []
    for sig in signals or []:
        if not isinstance(sig, dict):
            continue
        if str(sig.get("rule_id") or "") != rule_id:
            continue
        if _is_backtest(sig) != backtest:
            continue
        if sig.get("status") not in CLOSED_STATUSES:
            continue
        outcome = sig.get("outcome")
        if not isinstance(outcome, dict):
            continue
        if not finite(outcome.get("r")) or not outcome.get("reason"):
            continue
        out.append(sig)
    return out


def rule_sample(signals: list[dict], rule_id: str) -> dict:
    """Выборка правила: backtest (n, hit, avg R, OOS) и forward (закрытые)."""
    bt_records = _closed_for_rule(signals, rule_id, backtest=True)
    fwd_records = _closed_for_rule(signals, rule_id, backtest=False)
    bt = accuracy_mod.group_stats(bt_records, source="backtest") if bt_records else None
    fwd = accuracy_mod.group_stats(fwd_records, source="forward") if fwd_records else None
    measured = bool(bt.get("costs_measured")) if bt else False
    return {
        "n": int(bt["n"]) if bt else 0,
        "hit": bt.get("hit_rate") if bt else None,
        "avg_r_net": bt.get("avg_r") if bt else None,
        "oos_n": int(bt.get("oos_n") or 0) if bt else 0,
        "oos_avg_r_net": bt.get("oos_avg_r") if bt else None,
        "forward_n_closed": int(fwd["n"]) if fwd else 0,
        "forward_avg_r_net": fwd.get("avg_r") if fwd else None,
        "costs_measured": measured,
        "costs_source": "measured" if measured else "assumption",
    }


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


def _rule_status_line(rule_status: str | None, rule_name: str | None,
                      rule_id: Any = None) -> str:
    label = rule_status or "неизвестен"
    name = rule_name or str(rule_id or "")
    line = f"Правило: <b>{_esc(label)}</b>"
    if name:
        line += f" · {_esc(name)}"
    if rule_id:
        line += f" · id {_esc(rule_id)}"
    return line


def _cost_line(symbol: str, entry: Any, stop: Any, targets: list,
               rr: Any) -> str:
    """Стоимость входа в R (core.costs.cost_r, days=0) и ожидаемый net R."""
    cost = None
    source = None
    try:
        from liquidity_desk.core import costs as costs_mod
        c = costs_mod.cost_r(symbol, float(entry), float(stop), days=0.0)
        cost = float(c.get("cost_r") or 0.0)
        source = "measured" if c.get("measured") else "assumption"
    except Exception:
        cost = None
        source = None
    target_r = None
    for t in targets:
        if isinstance(t, dict) and finite(t.get("r")):
            target_r = float(t["r"])
            break
    if target_r is None and finite(rr):
        target_r = float(rr)
    if cost is None:
        return "Издержки: — · ожидаемый net R: — · безубыточный WR: —"
    net = (target_r - cost) if target_r is not None else None
    net_text = _r(net) if net is not None else "—"
    if net is not None and net > 0:
        be_text = f"{100.0 / (1.0 + net):.0f}%"
    else:
        be_text = "—"
    return (f"Издержки: <b>{_num(cost, 2)}R</b> ({_esc(source)}) · "
            f"ожидаемый net R: <b>{_esc(net_text)}</b> · "
            f"безубыточный WR: <b>{_esc(be_text)}</b>")


def _reason_line(sig: dict) -> str:
    rationale = sig.get("rationale") if isinstance(sig.get("rationale"), dict) else {}
    summary = str(rationale.get("rule_summary") or "").strip()
    mechanism = str(rationale.get("mechanism") or "").strip()
    parts = []
    if summary:
        parts.append(summary)
    if mechanism and mechanism != summary:
        parts.append(mechanism)
    text = " · ".join(parts) or "—"
    facts = rationale.get("facts") if isinstance(rationale.get("facts"), list) else []
    fact_parts = []
    for item in facts[:6]:
        if isinstance(item, dict) and item.get("label"):
            fact_parts.append(f"{item.get('label')}={item.get('value')}")
    if fact_parts:
        text += " · факты: " + "; ".join(fact_parts)
    return f"Причина: {_esc(text)}"


def _time_line(sig: dict) -> str:
    known = sig.get("known_at_utc") or sig.get("created_at_utc") or "—"
    detected = sig.get("detected_at_utc") or sig.get("created_at_utc") or "—"
    expires = sig.get("expires_at_utc") or "—"
    return (f"Время: сигнал <b>{_esc(known)}</b> · обнаружен {_esc(detected)} · "
            f"до {_esc(expires)}")


def _sample_line(sample: dict | None) -> str:
    if not isinstance(sample, dict):
        return ""
    n = sample.get("n")
    oos_n = sample.get("oos_n")
    fwd_n = sample.get("forward_n_closed")
    parts = [
        f"n={int(n) if finite(n) else 0}",
        f"OOS n={int(oos_n) if finite(oos_n) else 0}",
        f"forward n={int(fwd_n) if finite(fwd_n) else 0}",
    ]
    if finite(sample.get("avg_r_net")):
        parts.append(f"avg R {_r(sample.get('avg_r_net'))}")
    parts.append("издержки: measured" if sample.get("costs_measured") is True
                 else "издержки: assumption (не измерены)")
    line = "Выборка правила: " + ", ".join(parts)
    if not finite(n) or float(n) < 30 or (finite(oos_n) and float(oos_n) < 10):
        line += " · мало данных"
    return line


def format_new_signal(sig: dict, signals: list[dict], *,
                      rule_status: str | None = None,
                      rule_name: str | None = None,
                      sample: dict | None = None) -> str:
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
    rule_id = sig.get("rule_id")
    if rule_status == "active":
        sample_line = _sample_line(
            sample if isinstance(sample, dict)
            else rule_sample(signals, str(rule_id or "")))
        status_lines = [
            _rule_status_line(rule_status, rule_name, rule_id),
            _esc(sample_line) if sample_line else "",
        ]
    elif rule_status:
        status_lines = [
            _rule_status_line(rule_status, rule_name, rule_id),
            f"⚠ Не торговать, только наблюдение (правило {_esc(rule_status)}).",
        ]
    else:
        status_lines = [
            _rule_status_line(None, rule_name, rule_id),
            "⚠ Не торговать, только наблюдение (статус правила неизвестен).",
        ]
    strength = sig.get("strength")
    lines = [
        f"{arrow} <b>{side_label} {_esc(symbol)} {_esc(tf)} · {_esc(setup)}</b>",
        f"Вход: <b>{_price(symbol, entry)}</b>",
        stop_line,
        f"Цели: {targets_text} · R:R {rr_text}",
        _cost_line(symbol, entry, stop, targets, rr),
        _reason_line(sig),
    ]
    if finite(strength):
        lines.append(f"Уверенность: <b>{float(strength):g}/5</b>")
    lines.extend([
        _time_line(sig),
        _esc(_setup_stats(sig, signals)),
        *[line for line in status_lines if line],
        cancel,
        f"<i>Источник: {_esc(src)} · статус: {_esc(status)}</i>",
    ])
    return "\n".join(lines)


def format_close_signal(sig: dict, message_id: int | None, *,
                        rule_status: str | None = None,
                        rule_name: str | None = None) -> str:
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
    if rule_status is not None:
        status_line = _rule_status_line(rule_status, rule_name, sig.get("rule_id"))
        if rule_status != "active":
            status_line += f" · {WARNING_NOT_TRADE}"
        lines.append(status_line)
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


def _suppression_reason(rule_id: str, info: Any, allow_probation: bool) -> str | None:
    if not rule_id:
        return "unknown_rule_status: rule_id отсутствует"
    if not isinstance(info, dict) or not info.get("status"):
        return f"unknown_rule_status: {rule_id}"
    status = str(info.get("status"))
    if status == "active":
        return None
    if status == "probation":
        if allow_probation:
            return None
        return (f"probation: {rule_id} — не алертить "
                "(LD_DESK_ALERTS_PROBATION=1 включает наблюдение)")
    if status == "retired":
        return f"retired: {rule_id} — не алертить"
    return f"unknown_rule_status: {rule_id}={status}"


def process_signals(signals: list[dict], state: dict, *, now: Any = None) -> dict:
    """Отправить новые алерты и follow-up при закрытии. Мутирует state["alerts"]."""
    summary = {"sent": 0, "dry_run": 0, "closed": 0, "failed": 0, "skipped": 0,
               "suppressed": 0, "suppressed_reasons": {}}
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
    try:
        status_map = rulebook_status_map(signals, now=now_dt)
    except Exception as exc:
        status_map = {}
        summary["rulebook_error"] = f"{type(exc).__name__}: {exc}"
    allow_probation = probation_enabled()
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
        rule_id = str(sig.get("rule_id") or "")
        info = status_map.get(rule_id) if isinstance(status_map, dict) else None
        rule_status = str(info.get("status") or "") if isinstance(info, dict) else None
        rule_name = info.get("name") if isinstance(info, dict) else None
        if rec is None:
            if status not in NEW_STATUSES:
                continue
            reason = _suppression_reason(rule_id, info, allow_probation)
            if reason:
                summary["suppressed"] += 1
                summary["suppressed_reasons"][sid] = reason
                continue
            cool = _cooldown_reason(sig, alerts, now_dt)
            if cool:
                summary["suppressed"] += 1
                summary["suppressed_reasons"][sid] = cool
                alerts[sid] = {
                    "symbol": sig.get("symbol"), "rule_id": sig.get("rule_id"),
                    "direction": sig.get("direction"), "tf": sig.get("tf"),
                    "source": sig.get("source"), "status": status,
                    "sent_at_utc": None, "suppressed": "cooldown",
                    "suppressed_reason": cool, "message_id": None,
                    "dry_run": False, "closed_sent": True,
                }
                continue
            veto = check_news_veto(str(sig.get("symbol") or ""), now=now_dt)
            if veto.get("veto"):
                veto_reason = (f"news_veto_{NEWS_VETO_WINDOW_MINUTES}m: "
                               f"{veto.get('reason') or 'high-impact event'}")
                summary["suppressed"] += 1
                summary["suppressed_reasons"][sid] = veto_reason
                alerts[sid] = {
                    "symbol": sig.get("symbol"), "rule_id": sig.get("rule_id"),
                    "direction": sig.get("direction"), "tf": sig.get("tf"),
                    "source": sig.get("source"), "status": status,
                    "sent_at_utc": None, "suppressed": "news_veto",
                    "suppressed_reason": veto_reason, "message_id": None,
                    "dry_run": False, "closed_sent": True,
                }
                continue
            sample = rule_sample(signals, rule_id)
            text = format_new_signal(sig, signals, rule_status=rule_status,
                                     rule_name=rule_name, sample=sample)
            mode, mid = _deliver(text)
            if mode == "failed":
                summary["failed"] += 1
                continue
            alerts[sid] = {
                "symbol": sig.get("symbol"), "rule_id": sig.get("rule_id"),
                "direction": sig.get("direction"), "tf": sig.get("tf"),
                "source": sig.get("source"), "status": status,
                "sent_at_utc": now_iso,
                "rule_status": rule_status,
                "rule_status_at_utc": now_iso,
                "message_id": mid, "dry_run": mode == "dry_run",
                "closed_sent": False,
            }
            if mode == "sent":
                summary["sent"] += 1
            else:
                summary["dry_run"] += 1
            continue
        if status in CLOSED_STATUSES and not rec.get("closed_sent"):
            close_status = rule_status or rec.get("rule_status")
            text = format_close_signal(sig, rec.get("message_id"),
                                       rule_status=close_status,
                                       rule_name=rule_name)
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
