"""digest.py — утренний/вечерний Telegram-дайджест деска и алерты статусов правил.

Утром (по умолчанию 07:00 UTC = 10:00 МСК) и вечером (17:00 UTC = 20:00 МСК)
собирает короткий текст: закрытые за окно сделки, открытые позиции, события
экономкалендаря (МСК), статус рынка, сводка правил active/probation/retired
с изменениями с прошлого снимка, выборка backtest vs forward (n, net R) и
статус издержек (measured или допущение). Один утренний и один вечерний
дайджест в день; состояние — var/desk_digest.json (атомарная запись).

Алерт смены статуса правила — короткое отдельное сообщение; проверка
статусов не чаще раза в час. Без кредов Telegram — dry-run (текст и причина
возвращаются, отправки нет). Секреты в текст и логи не попадают.

CLI:
  python -m liquidity_desk.desk.digest --dry-run [--kind morning|evening]
  python -m liquidity_desk.desk.digest --test [--kind ...] [--force]
  python -m liquidity_desk.desk.digest --tick [--force]
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from liquidity_desk.desk import context as context_mod
from liquidity_desk.desk import journal as journal_mod
from liquidity_desk.desk import notify as notify_mod
from liquidity_desk.desk.models import (
    CLOSED_STATUSES, finite, iso_utc, parse_iso, utc_now,
)

HERE = Path(__file__).resolve().parents[2]
DEFAULT_STATE = HERE / "var" / "desk_digest.json"
ENV_STATE = "LD_DESK_DIGEST_STATE"
ENV_ENABLED = "LD_DESK_DIGEST"
ENV_MORNING = "LD_DESK_DIGEST_MORNING_UTC"
ENV_EVENING = "LD_DESK_DIGEST_EVENING_UTC"
DEFAULT_MORNING_UTC = 7
DEFAULT_EVENING_UTC = 17
RULE_CHECK_SEC = 3600.0
MIN_FORWARD_N = 30
MAX_CLOSED = 2
MAX_OPEN = 3
MAX_EVENTS = 3
MAX_CHANGES = 3
MSK = timezone(timedelta(hours=3))
MONTHS = ("янв", "фев", "мар", "апр", "май", "июн",
          "июл", "авг", "сен", "окт", "ноя", "дек")
MARKET_LABELS = {"crypto": "крипта", "forex": "FX", "metal": "металлы",
                 "index": "индексы"}
MARKET_REASONS = {"full_closure": "полный выходной",
                  "early_close": "раннее закрытие",
                  "late_open": "позднее открытие"}
IMPACT_LABELS = {"high": "высокая", "medium": "средняя", "low": "низкая"}
_MARKET_REPS = (("crypto", "BTCUSD"), ("forex", "EURUSD"),
                ("metal", "XAUUSD"), ("index", "DAX"))
_UNSET = object()


def enabled() -> bool:
    raw = os.environ.get(ENV_ENABLED, "1").strip().lower()
    return raw not in ("0", "false", "off", "no")


def _hour_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = int(float(raw))
    except (TypeError, ValueError):
        return default
    return min(23, max(0, val))


def slot_hours() -> tuple[int, int]:
    return (_hour_env(ENV_MORNING, DEFAULT_MORNING_UTC),
            _hour_env(ENV_EVENING, DEFAULT_EVENING_UTC))


def state_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(ENV_STATE, "").strip()
    return Path(env) if env else DEFAULT_STATE


def lock_path() -> Path:
    return state_path().with_suffix(".lock")


def _load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp-{os.getpid()}-{time.time_ns()}")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def load_state() -> dict:
    blob = _load_json(state_path(), {})
    if not isinstance(blob, dict):
        blob = {}
    blob.setdefault("last_morning_date", None)
    blob.setdefault("last_evening_date", None)
    blob.setdefault("last_rule_status", {})
    blob.setdefault("last_rule_check_utc", None)
    blob.setdefault("last_sent_utc", None)
    blob.setdefault("last_kind", None)
    blob.setdefault("last_message_id", None)
    blob.setdefault("last_error", None)
    if not isinstance(blob.get("last_rule_status"), dict):
        blob["last_rule_status"] = {}
    return blob


def _acquire_lock() -> bool:
    p = lock_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        if p.is_file() and time.time() - p.stat().st_mtime > 600:
            p.unlink()
    except OSError:
        pass
    try:
        fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        return False
    except OSError:
        return True


def _release_lock() -> None:
    try:
        lock_path().unlink()
    except OSError:
        pass


def _esc(value: Any) -> str:
    return notify_mod._esc(value)


def _price(symbol: str, value: Any) -> str:
    return notify_mod._price(symbol, value)


def _r(value: Any) -> str:
    return notify_mod._r(value)


def _pct(value: Any) -> str:
    return notify_mod._pct(value)


def _is_backtest(sig: dict) -> bool:
    return str(sig.get("source") or "backtest") == "backtest"


def _outcome(sig: dict) -> dict:
    outcome = sig.get("outcome")
    return outcome if isinstance(outcome, dict) else {}


def _side(sig: dict) -> str:
    side = str(sig.get("direction") or "").lower()
    if side == "long":
        return "LONG"
    if side == "short":
        return "SHORT"
    return "?"


def _load_signals() -> list[dict]:
    try:
        return journal_mod.load_signals()
    except Exception:
        return []


def _load_rulebook(now_dt: datetime) -> dict | None:
    try:
        from liquidity_desk.desk import analytics_cache as analytics_mod
        ramp_stats = None
        try:
            from liquidity_desk.desk import ramp as ramp_mod
            ramp_stats = ramp_mod.ramp_stats_cached(allow_network=False,
                                                    now=now_dt)
        except Exception:
            ramp_stats = None
        return analytics_mod.rulebook_payload(ramp_stats=ramp_stats, now=now_dt)
    except Exception:
        return None


def _load_calendar_events(now_dt: datetime,
                          allow_network: bool = False) -> tuple[list[dict], bool]:
    try:
        from liquidity_desk.data import econ_calendar
        if allow_network:
            try:
                detail = econ_calendar.fetch_calendar_detail()
            except Exception:
                detail = None
            if isinstance(detail, dict):
                events = detail.get("events")
                if isinstance(events, list):
                    clean = [e for e in events if isinstance(e, dict)]
                    status = str(detail.get("status") or "ok")
                    return clean, (status != "error") or bool(clean)
        cached = econ_calendar._load_calendar_cache()
        if not cached:
            return [], False
        events = econ_calendar._cached_events(cached)
        ok = str(cached.get("status") or "ok") == "ok"
        return events, ok or bool(events)
    except Exception:
        return [], False


def _collect_market(now_dt: datetime) -> dict:
    out: dict[str, dict] = {}
    for cls, sym in _MARKET_REPS:
        try:
            st = context_mod.market_status(sym, now_dt)
        except Exception:
            st = {}
        out[cls] = {"closed": bool(st.get("market_closed")),
                    "reason": st.get("reason")}
    return out


def _market_summary(market: Any) -> str:
    if not isinstance(market, dict) or not market:
        return "Рынок: нет данных"
    statuses: dict[str, tuple[bool, str | None]] = {}
    for cls, val in market.items():
        key = str(cls)
        if isinstance(val, dict):
            closed = bool(val.get("closed") or val.get("market_closed"))
            reason = val.get("reason")
        else:
            raw = str(val or "").lower()
            closed = raw in ("closed", "full_closure", "early_close", "late_open")
            reason = raw if closed and raw != "closed" else None
        statuses[key] = (closed, str(reason) if reason else None)
    closed_keys = [k for k, (cl, _) in statuses.items() if cl]
    open_keys = [k for k, (cl, _) in statuses.items() if not cl]
    if not closed_keys:
        return "Рынок: открыт"
    if not open_keys:
        pass
    parts = []
    if closed_keys:
        labels = ", ".join(MARKET_LABELS.get(k, k) for k in closed_keys)
        reasons = sorted({r for k, (cl, r) in statuses.items()
                          if cl and r in MARKET_REASONS})
        reason_txt = ""
        if reasons:
            reason_txt = " (" + ", ".join(MARKET_REASONS[r] for r in reasons) + ")"
        verb = "закрыты"
        if len(closed_keys) == 1:
            verb = {"forex": "закрыт", "crypto": "закрыта"}.get(
                closed_keys[0], "закрыты")
        parts.append(f"{labels} — {verb}{reason_txt}")
    if open_keys:
        labels = ", ".join(MARKET_LABELS.get(k, k) for k in open_keys)
        verb = "открыты"
        if len(open_keys) == 1:
            verb = {"forex": "открыт", "crypto": "открыта"}.get(
                open_keys[0], "открыты")
        parts.append(f"{labels} — {verb}")
    return "Рынок: " + " · ".join(parts)


def _rule_rows(rulebook: Any) -> list[dict] | None:
    if isinstance(rulebook, dict):
        rules = rulebook.get("rules")
    elif isinstance(rulebook, list):
        rules = rulebook
    else:
        rules = None
    if not isinstance(rules, list):
        return None
    out = []
    for item in rules:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        rid = str(item.get("id"))
        out.append({
            "id": rid,
            "name": str(item.get("name") or rid),
            "status": str(item.get("status") or "probation"),
        })
    return out


def _status_counts(statuses: dict[str, str] | list[str]) -> dict[str, int]:
    if isinstance(statuses, dict):
        values = list(statuses.values())
    else:
        values = list(statuses)
    counts = {"active": 0, "probation": 0, "retired": 0}
    for value in values:
        key = str(value)
        if key in counts:
            counts[key] += 1
    return counts


def rule_status_changes(prev: Any, current: Any) -> list[str]:
    if not isinstance(prev, dict) or not prev or not isinstance(current, dict):
        return []
    out = []
    for rid in sorted(set(prev) | set(current)):
        old = prev.get(rid)
        new = current.get(rid)
        if old == new:
            continue
        if old is None:
            out.append(f"{rid}: новый → {new}")
        elif new is None:
            out.append(f"{rid}: {old} → удалён")
        else:
            out.append(f"{rid}: {old} → {new}")
    return out


def format_rule_alert(changes: list[str],
                      current: dict[str, str] | None = None) -> str:
    lines = ["🔔 <b>Liquidity Desk: статус правил</b>"]
    for change in changes[:MAX_CHANGES]:
        lines.append("• " + _esc(change))
    if len(changes) > MAX_CHANGES:
        lines.append(f"• ещё {len(changes) - MAX_CHANGES}")
    if isinstance(current, dict) and current:
        counts = _status_counts(current)
        lines.append(f"<i>active {counts['active']} · probation {counts['probation']}"
                     f" · retired {counts['retired']}</i>")
    return "\n".join(lines)


def _msk_day_start(now_dt: datetime, days_back: int = 0) -> datetime:
    local = now_dt.astimezone(MSK)
    start_local = datetime(local.year, local.month, local.day,
                           tzinfo=MSK) - timedelta(days=days_back)
    return start_local.astimezone(timezone.utc)


def _events_on(events: list[dict], target_date) -> list[tuple[datetime, dict]]:
    out = []
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        raw = ev.get("date") or ev.get("time_utc") or ev.get("time")
        dt = parse_iso(raw)
        if dt is None:
            continue
        if dt.astimezone(MSK).date() != target_date:
            continue
        out.append((dt, ev))
    out.sort(key=lambda item: item[0])
    return out


def _fmt_event(dt: datetime, ev: dict) -> str:
    local = dt.astimezone(MSK)
    country = str(ev.get("country") or ev.get("currency") or "—").upper()
    title = str(ev.get("title") or "событие")
    impact = str(ev.get("impact") or "high").lower()
    impact_txt = IMPACT_LABELS.get(impact, impact)
    return (f"• {local.strftime('%H:%M')} МСК · {_esc(country)} · "
            f"{_esc(title)} · {_esc(impact_txt)}")


def _fmt_closed(sig: dict) -> str:
    outcome = _outcome(sig)
    reason = str(outcome.get("reason") or sig.get("status") or "").lower()
    label = notify_mod.OUTCOME_LABELS.get(reason, reason.upper() or "CLOSE")
    symbol = str(sig.get("symbol") or "?")
    return (f"• {_esc(symbol)} {_esc(str(sig.get('tf') or ''))} {_side(sig)} "
            f"{_esc(str(sig.get('setup_name') or sig.get('rule_id') or ''))} · "
            f"{_esc(label)} · {_r(outcome.get('r'))}")


def _fmt_open(sig: dict, scen: dict | None = None) -> str:
    symbol = str(sig.get("symbol") or "?")
    entry_raw = sig.get("entry")
    entry = entry_raw.get("price") if isinstance(entry_raw, dict) else entry_raw
    entry_txt = _price(symbol, entry) if finite(entry) else "—"
    known = parse_iso(sig.get("known_at_utc") or sig.get("created_at_utc"))
    since = ""
    if known is not None:
        since = f" · с {known.astimezone(MSK).strftime('%d.%m %H:%M')} МСК"
    scen_txt = ""
    if isinstance(scen, dict) and scen.get("scenario_kind"):
        if scen.get("confirms"):
            scen_txt = f" · сценарий {scen.get('scenario_kind')} подтверждает"
        elif scen.get("now_text"):
            scen_txt = f" · сценарий {scen.get('scenario_kind')}: {scen.get('now_text')}"
    return (f"• {_esc(symbol)} {_esc(str(sig.get('tf') or ''))} {_side(sig)} "
            f"{_esc(str(sig.get('setup_name') or sig.get('rule_id') or ''))} · "
            f"вход {_esc(entry_txt)}{since}{_esc(scen_txt)}")


def _closed_summary(closed: list[dict]) -> str:
    if not closed:
        return "Закрыто: нет"
    rs = [float(_outcome(s).get("r")) for s in closed
          if finite(_outcome(s).get("r"))]
    net = sum(rs) if rs else None
    hits = sum(1 for s in closed if _outcome(s).get("reason") == "tp")
    hit = hits / len(closed)
    reason_counts: dict[str, int] = {}
    for s in closed:
        outcome = _outcome(s)
        reason = str(outcome.get("reason") or s.get("status") or "").lower()
        if reason.startswith("closed_"):
            reason = reason[len("closed_"):]
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
    parts = []
    for key, label in (("tp", "TP"), ("sl", "SL"),
                       ("timeout", "TIMEOUT"), ("invalidated", "INVALIDATED")):
        if reason_counts.get(key):
            parts.append(f"{label} {reason_counts[key]}")
    summary = f"Закрыто: {len(closed)}"
    if parts:
        summary += " · " + " / ".join(parts)
    summary += f" · R {_r(net)} · hit {_pct(hit)}"
    return summary


def _sample_stats(signals: list[dict], *, exclude_late: bool) -> dict:
    late = sum(1 for s in signals if s.get("late"))
    pool = [s for s in signals if not (exclude_late and s.get("late"))]
    closed = []
    for s in pool:
        if s.get("status") not in CLOSED_STATUSES:
            continue
        if not finite(_outcome(s).get("r")):
            continue
        closed.append(s)
    rs = [float(_outcome(s).get("r")) for s in closed]
    hits = sum(1 for s in closed if _outcome(s).get("reason") == "tp")
    n = len(closed)
    return {
        "n": n,
        "net": round(sum(rs), 4) if rs else None,
        "hit": round(hits / n, 4) if n else None,
        "late": late if exclude_late else 0,
    }


def _costs_status(signals: list[dict]) -> str:
    flags = []
    for sig in signals or []:
        if sig.get("status") not in CLOSED_STATUSES:
            continue
        outcome = _outcome(sig)
        val = outcome.get("costs_measured")
        if isinstance(val, bool):
            flags.append(val)
    if flags:
        if all(flags):
            return "измерены"
        if any(flags):
            return "частично измерены"
        return "допущение (measured=false)"
    try:
        from liquidity_desk.core import costs as costs_mod
        meta = costs_mod.load_costs().get("_meta") or {}
        if meta.get("measured") is True:
            return "измерены"
        coverage = meta.get("coverage") if isinstance(meta.get("coverage"), dict) else {}
        if coverage.get("measured_symbols"):
            return "частично измерены"
    except Exception:
        pass
    return "допущение (measured=false)"


def _header(now_dt: datetime, kind: str) -> str:
    local = now_dt.astimezone(MSK)
    label = "утро" if kind == "morning" else "вечер"
    month = MONTHS[local.month - 1]
    return (f"<b>Liquidity Desk · {label} · {local.day} {month} {local.year}, "
            f"{local.strftime('%H:%M')} МСК</b>")


def _load_scenarios_context(kind: str, now_dt: datetime,
                            scenarios: Any, since: Any) -> dict | None:
    if scenarios is None:
        return None
    if scenarios is not _UNSET:
        return scenarios if isinstance(scenarios, dict) else None
    try:
        from liquidity_desk.desk import scenarios as scenarios_mod
        return scenarios_mod.digest_context(kind, now_dt, since=since)
    except Exception:
        return None


def _render(kind: str, now_dt: datetime, *, signals: list[dict],
            events: list[dict], calendar_ok: bool, rulebook: Any,
            market: Any, prev_rule_status: Any,
            scenarios: Any = None, scen_since: Any = None) -> str:
    fwd = [s for s in signals if not _is_backtest(s)]
    backtest = [s for s in signals if _is_backtest(s)]
    lines = [_header(now_dt, kind), _market_summary(market), ""]
    scen_ctx = _load_scenarios_context(kind, now_dt, scenarios, scen_since)
    sig_scen: dict = {}
    for item in (scen_ctx or {}).get("signals") or []:
        if isinstance(item, dict) and item.get("signal_id"):
            sig_scen[item["signal_id"]] = item

    if kind == "morning":
        window_label = "Вчера и ночь"
        events_title = "События сегодня"
        open_title = "Открыто"
        window_start = _msk_day_start(now_dt, days_back=1)
        event_date = now_dt.astimezone(MSK).date()
    else:
        window_label = "Итог дня"
        events_title = "События завтра"
        open_title = "Открыто на ночь"
        window_start = _msk_day_start(now_dt, days_back=0)
        event_date = now_dt.astimezone(MSK).date() + timedelta(days=1)

    end_ts = now_dt.timestamp()
    start_ts = window_start.timestamp()
    closed: list[tuple[datetime, dict]] = []
    for sig in fwd:
        if sig.get("status") not in CLOSED_STATUSES:
            continue
        exit_dt = parse_iso(_outcome(sig).get("exit_at_utc"))
        if exit_dt is None:
            continue
        if start_ts <= exit_dt.timestamp() <= end_ts:
            closed.append((exit_dt, sig))
    closed.sort(key=lambda item: item[0], reverse=True)
    closed_sigs = [s for _, s in closed]

    hdr = f"<b>{window_label}</b>"
    if len(closed_sigs) > MAX_CLOSED:
        hdr += f" · показаны {MAX_CLOSED} из {len(closed_sigs)}"
    lines.append(hdr)
    lines.append(_closed_summary(closed_sigs))
    for sig in closed_sigs[:MAX_CLOSED]:
        lines.append(_fmt_closed(sig))

    open_sigs = [s for s in fwd if s.get("status") not in CLOSED_STATUSES]
    open_sigs.sort(
        key=lambda s: str(s.get("known_at_utc") or s.get("created_at_utc") or ""),
        reverse=True)
    lines.append("")
    if open_sigs:
        hdr = f"<b>{open_title}: {len(open_sigs)}</b>"
        if len(open_sigs) > MAX_OPEN:
            hdr += f" · показаны {MAX_OPEN} из {len(open_sigs)}"
        lines.append(hdr)
        for sig in open_sigs[:MAX_OPEN]:
            lines.append(_fmt_open(sig, sig_scen.get(sig.get("id"))))
    else:
        lines.append(f"<b>{open_title}: нет</b>")

    if scen_ctx:
        try:
            from liquidity_desk.desk import scenarios as scenarios_mod
            lines.extend(scenarios_mod.digest_lines(scen_ctx, kind, now_dt,
                                                    since=scen_since))
        except Exception:
            pass

    day_events = _events_on(events, event_date)
    lines.append("")
    if day_events:
        hdr = f"<b>{events_title}</b>"
        if len(day_events) > MAX_EVENTS:
            hdr += f" · показаны {MAX_EVENTS} из {len(day_events)}"
        lines.append(hdr)
        for dt, ev in day_events[:MAX_EVENTS]:
            lines.append(_fmt_event(dt, ev))
    elif not calendar_ok:
        lines.append(f"<b>{events_title}:</b> нет данных календаря")
    else:
        lines.append(f"<b>{events_title}:</b> нет событий высокой важности")

    lines.append("")
    rows = _rule_rows(rulebook)
    lines.append("<b>Правила</b>")
    if rows is None:
        lines.append("нет данных")
    elif not rows:
        lines.append("правил нет")
    else:
        current = {r["id"]: r["status"] for r in rows}
        counts = _status_counts(current)
        lines.append(f"active {counts['active']} · probation {counts['probation']}"
                     f" · retired {counts['retired']}")
        changes = rule_status_changes(prev_rule_status, current)
        if changes:
            shown = "; ".join(changes[:MAX_CHANGES])
            if len(changes) > MAX_CHANGES:
                shown += f" · ещё {len(changes) - MAX_CHANGES}"
            lines.append(f"Изменения: {_esc(shown)}")

    lines.append("")
    fwd_stats = _sample_stats(fwd, exclude_late=True)
    bt_stats = _sample_stats(backtest, exclude_late=False)
    fwd_line = (f"Форвард: n={fwd_stats['n']} · net R {_r(fwd_stats['net'])}"
                f" · hit {_pct(fwd_stats['hit'])}")
    if fwd_stats["n"] < MIN_FORWARD_N:
        fwd_line += " · выборка мала (n&lt;30)"
    if fwd_stats["late"]:
        fwd_line += f" · late {fwd_stats['late']} вне выборки"
    lines.append(fwd_line)
    if bt_stats["n"]:
        lines.append(f"Бэктест: n={bt_stats['n']} · net R {_r(bt_stats['net'])}"
                     f" · hit {_pct(bt_stats['hit'])}")
    else:
        lines.append("Бэктест: n=0")
    lines.append(f"Издержки: {_costs_status(signals)}")
    return "\n".join(lines)


def _resolve_and_render(kind: str, now: Any, *, signals: Any, events: Any,
                        rulebook: Any, market: Any, prev_rule_status: Any,
                        allow_network: bool, scenarios: Any = _UNSET,
                        scen_since: Any = None) -> str:
    now_dt = utc_now(now)
    sigs = _load_signals() if signals is _UNSET else list(signals or [])
    if events is _UNSET:
        ev_list, calendar_ok = _load_calendar_events(now_dt, allow_network=allow_network)
    elif events is None:
        ev_list, calendar_ok = [], False
    else:
        ev_list, calendar_ok = [e for e in events if isinstance(e, dict)], True
    book = _load_rulebook(now_dt) if rulebook is _UNSET else rulebook
    if market is _UNSET:
        mkt: Any = _collect_market(now_dt)
    elif market is None:
        mkt = {}
    else:
        mkt = market
    prev = None if prev_rule_status is _UNSET else prev_rule_status
    return _render(kind, now_dt, signals=sigs, events=ev_list,
                   calendar_ok=calendar_ok, rulebook=book, market=mkt,
                   prev_rule_status=prev, scenarios=scenarios,
                   scen_since=scen_since)


def build_digest(kind: str, now: Any = None, *, signals: Any = _UNSET,
                 events: Any = _UNSET, rulebook: Any = _UNSET,
                 market: Any = _UNSET, prev_rule_status: Any = _UNSET,
                 allow_network: bool = False, scenarios: Any = _UNSET,
                 scen_since: Any = None) -> str:
    k = str(kind or "morning").lower()
    if k not in ("morning", "evening"):
        raise ValueError(f"unknown digest kind: {kind!r}")
    return _resolve_and_render(k, now, signals=signals, events=events,
                               rulebook=rulebook, market=market,
                               prev_rule_status=prev_rule_status,
                               allow_network=allow_network,
                               scenarios=scenarios, scen_since=scen_since)


def build_morning(now: Any = None, **kwargs: Any) -> str:
    return build_digest("morning", now, **kwargs)


def build_evening(now: Any = None, **kwargs: Any) -> str:
    return build_digest("evening", now, **kwargs)


def default_kind(now: Any = None) -> str:
    now_dt = utc_now(now)
    _mh, eh = slot_hours()
    return "evening" if now_dt.hour >= eh else "morning"


def due_kind(now: Any, state: dict) -> str | None:
    now_dt = utc_now(now)
    day = str(now_dt.date())
    mh, eh = slot_hours()
    if now_dt.hour >= eh:
        return "evening" if state.get("last_evening_date") != day else None
    if now_dt.hour >= mh:
        return "morning" if state.get("last_morning_date") != day else None
    return None


def _rule_check_due(now_dt: datetime, state: dict) -> bool:
    last = parse_iso(state.get("last_rule_check_utc"))
    if last is None:
        return True
    return now_dt.timestamp() - last.timestamp() >= RULE_CHECK_SEC


def tick(now: Any = None, *, allow_network: bool = False, force: bool = False,
         kind: str | None = None, check_rules: bool = True,
         signals: Any = _UNSET, rulebook: Any = _UNSET,
         events: Any = _UNSET, market: Any = _UNSET,
         scenarios: Any = _UNSET) -> dict:
    now_dt = utc_now(now)
    now_iso = iso_utc(now_dt)
    res: dict[str, Any] = {
        "ran_at_utc": now_iso, "sent": 0, "dry_run": 0, "failed": 0,
        "alerts": 0, "kind": None, "mode": None, "message_id": None,
        "skipped": None,
    }
    if not enabled():
        res["skipped"] = "disabled"
        res["disabled"] = True
        return res
    if not _acquire_lock():
        res["skipped"] = "locked"
        return res
    try:
        state = load_state()
        day = str(now_dt.date())
        slot: str | None = None
        if kind:
            k = str(kind).lower()
            if k not in ("morning", "evening"):
                res["skipped"] = "bad_kind"
                return res
            if force or state.get(f"last_{k}_date") != day:
                slot = k
            else:
                res["skipped"] = "duplicate"
        else:
            slot = due_kind(now_dt, state)
        rule_due = bool(check_rules) and _rule_check_due(now_dt, state)
        if slot is None and not rule_due:
            if res["skipped"] is None:
                res["skipped"] = "not_due"
            return res

        errors: list[str] = []
        need_rules = bool(slot) or rule_due
        book = rulebook
        if need_rules and book is _UNSET:
            book = _load_rulebook(now_dt)
        rows = _rule_rows(book)
        current = ({r["id"]: r["status"] for r in rows}
                   if rows is not None else None)
        prev = state.get("last_rule_status")
        if not isinstance(prev, dict):
            prev = {}
        changes = rule_status_changes(prev, current) if current is not None else []

        delivered = False
        if slot:
            sigs = _load_signals() if signals is _UNSET else list(signals or [])
            if events is _UNSET:
                ev_list, calendar_ok = _load_calendar_events(
                    now_dt, allow_network=allow_network)
            elif events is None:
                ev_list, calendar_ok = [], False
            else:
                ev_list = [e for e in events if isinstance(e, dict)]
                calendar_ok = True
            if market is _UNSET:
                mkt: Any = _collect_market(now_dt)
            elif market is None:
                mkt = {}
            else:
                mkt = market
            text = _render(slot, now_dt, signals=sigs, events=ev_list,
                           calendar_ok=calendar_ok, rulebook=book, market=mkt,
                           prev_rule_status=prev, scenarios=scenarios,
                           scen_since=state.get("last_sent_utc"))
            mode, mid = notify_mod._deliver(text)
            res["kind"] = slot
            res["mode"] = mode
            res["message_id"] = mid
            if mode == "failed":
                res["failed"] = 1
                errors.append("telegram send failed")
            else:
                delivered = True
                if mode == "sent":
                    res["sent"] = 1
                else:
                    res["dry_run"] = 1
                    res["text"] = text
                    res["reason"] = "telegram не настроен — dry-run"
                state[f"last_{slot}_date"] = day
                state["last_sent_utc"] = now_iso
                state["last_kind"] = slot
                state["last_message_id"] = mid

        if current is not None:
            if delivered:
                state["last_rule_status"] = current
                state["last_rule_check_utc"] = now_iso
            elif rule_due:
                alert_needed = bool(prev) and bool(changes)
                if alert_needed:
                    alert_text = format_rule_alert(changes, current)
                    amode, amid = notify_mod._deliver(alert_text)
                    if amode == "failed":
                        res["failed"] += 1
                        errors.append("rule alert send failed")
                    else:
                        res["alerts"] = 1
                        res["alert_mode"] = amode
                        res["alert_message_id"] = amid
                        if amode == "dry_run":
                            res["alert_text"] = alert_text
                        state["last_rule_status"] = current
                else:
                    state["last_rule_status"] = current
                state["last_rule_check_utc"] = now_iso
        elif rule_due or delivered:
            state["last_rule_check_utc"] = now_iso

        state["last_error"] = "; ".join(errors[:3]) if errors else None
        state["updated_at_utc"] = now_iso
        _save_json(state_path(), state)
        return res
    finally:
        _release_lock()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Desk morning/evening digest")
    parser.add_argument("--dry-run", action="store_true",
                        help="напечатать текст дайджеста без отправки")
    parser.add_argument("--test", action="store_true",
                        help="отправить реальное сообщение (или dry-run) и выйти")
    parser.add_argument("--tick", action="store_true",
                        help="один тик планировщика (дедуп и слоты)")
    parser.add_argument("--kind", choices=("morning", "evening"), default=None)
    parser.add_argument("--force", action="store_true",
                        help="игнорировать дедуп (для теста)")
    args = parser.parse_args(argv)
    now_dt = utc_now()
    if args.dry_run:
        kind = args.kind or default_kind(now_dt)
        state = load_state()
        prev = state.get("last_rule_status")
        text = build_digest(kind, now_dt,
                            prev_rule_status=prev if isinstance(prev, dict) else None,
                            allow_network=False,
                            scen_since=state.get("last_sent_utc"))
        print(text)
        return 0
    if args.test:
        kind = args.kind or default_kind(now_dt)
        res = tick(now=now_dt, allow_network=False, force=args.force,
                   kind=kind, check_rules=False)
        keys = ("ran_at_utc", "kind", "mode", "message_id", "sent", "dry_run",
                "failed", "skipped", "reason", "text")
        out = {key: res.get(key) for key in keys if key in res}
        out["ok"] = res.get("mode") in ("sent", "dry_run")
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] else 1
    if args.tick:
        res = tick(now=now_dt, allow_network=False, force=args.force,
                   kind=args.kind, check_rules=True)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
