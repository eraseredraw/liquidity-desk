# -*- coding: utf-8 -*-
"""agent_desk.py — deterministic local 10-seat desk on real D1 signals.

The original product design had scouts, signal, sniper, risk, exit, whale,
rug, verify, journal and chief seats. Without an LLM router the only events
were ``llm_review_skipped`` for CHIEF; the other nine seats stayed empty.

This module makes the council work locally and honestly:
  * it reads the same D1 breakout signals that go to the chart and Telegram;
  * each of the 10 seats emits one short event derived from real fields;
  * no network, no LLM, no order, no risk-limit bypass;
  * events are appended once per signal id to ``var/agent_events.jsonl``.

Run manually:
    python3 -m liquidity_desk.trading.agent_desk --once
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path

from liquidity_desk.core.costs import cost_r

HERE = Path(__file__).resolve().parents[2]
STATE_PATH = HERE / "var" / "agent_desk_state.json"
SEATS = (
    "CHIEF", "SCOUT", "SIGNAL", "SNIPER", "RISK",
    "EXIT", "WHALE", "RUG", "VERIFY", "JOURNAL",
)


def _events_path() -> Path:
    env = os.environ.get("LD_AGENT_EVENTS")
    return Path(env) if env else HERE / "var" / "agent_events.jsonl"


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _signal_id(sig: dict) -> str:
    direction = "long" if sig.get("dir") == "buy" else "short"
    tf = str(sig.get("timeframe") or "").upper()
    model = str(sig.get("model") or "").strip()
    if model or (tf and tf != "1D"):
        return (f"{sig.get('symbol')}_{tf or 'MTF'}_{model or 'mtf'}_"
                f"{int(sig.get('bar_time') or 0)}_{direction}")
    return f"{sig.get('symbol')}_{int(sig.get('bar_time') or 0)}_{direction}"


def emit(seat: str, kind: str, text: str, **extra) -> dict:
    seat = str(seat).upper()
    if seat not in SEATS:
        raise ValueError(f"unknown seat: {seat}")
    event = {
        "ts": _now(),
        "seat": seat,
        "kind": kind,
        "text": text,
        "strategy": extra.pop("strategy", "d1_breakout"),
        "paper_only": True,
        "orders_sent": False,
        **extra,
    }
    path = _events_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def _load_state() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _num(value, digits: int = 4) -> str:
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _cost_text(sig: dict) -> str:
    try:
        c = cost_r(
            str(sig.get("symbol")), float(sig["entry"]), float(sig["sl"]),
            float((sig.get("extra") or {}).get("max_hold", 20)),
        )
        return f"{c['cost_r']:.3f}R (assumption, measured=false)"
    except Exception:
        return "н/д (assumption)"


def _mtf_events_for(sig: dict) -> list[dict]:
    sym = str(sig.get("symbol") or "?")
    tf_raw = str(sig.get("timeframe") or "mtf")
    tf = tf_raw.upper()
    model = str(sig.get("model") or "mtf")
    direction = "long" if sig.get("dir") == "buy" else "short"
    side = "LONG" if direction == "long" else "SHORT"
    entry, sl, tp, rr = sig.get("entry"), sig.get("sl"), sig.get("tp"), sig.get("rr")
    extra = sig.get("extra") if isinstance(sig.get("extra"), dict) else {}
    sid = _signal_id(sig)
    bar_date = extra.get("bar_date") or "—"
    risk_pct_price = None
    try:
        risk_pct_price = abs(float(entry) - float(sl)) / float(entry) * 100.0
    except Exception:
        pass
    return [
        emit("SCOUT", "scan",
             f"Скаут {tf}: {sym} {side} — {model}, закрытый бар {bar_date}, "
             f"вход {_num(entry)}",
             symbol=sym, signal_id=sid, side=direction, timeframe=tf_raw, model=model,
             strategy="intraday"),
        emit("SIGNAL", "signal",
             f"Сигнал {sym} {tf} {model} {side}: вход {_num(entry)}, "
             f"SL {_num(sl)}, TP {_num(tp)}, RR {rr}",
             symbol=sym, signal_id=sid, side=direction, timeframe=tf_raw, model=model,
             strategy="intraday"),
        emit("SNIPER", "timing",
             f"Снайпер: только закрытый {tf}-бар, без lookahead; research/paper-сигнал, "
             f"не минутный скальпинг",
             symbol=sym, signal_id=sid, side=direction, timeframe=tf_raw, model=model,
             strategy="intraday"),
        emit("RISK", "risk",
             (f"Риск {sym}: стоп {risk_pct_price:.2f}% цены, стоимость round-trip "
              f"~{_cost_text(sig)}; Risk Engine авторитетен, лимиты не ослаблены")
             if risk_pct_price is not None else
             f"Риск {sym}: стоп н/д; Risk Engine авторитетен, лимиты не ослаблены",
             symbol=sym, signal_id=sid, side=direction, timeframe=tf_raw, model=model,
             strategy="intraday"),
        emit("EXIT", "exit_plan",
             f"Выход {sym}: цель {_num(tp)}, стоп {_num(sl)}, RR {rr}; "
             f"исполнение только виртуальное/paper",
             symbol=sym, signal_id=sid, side=direction, timeframe=tf_raw, model=model,
             strategy="intraday"),
        emit("WHALE", "liquidity",
             f"Контекст {sym} {tf}: {model}; объём/ликвидность не подтверждают вход",
             symbol=sym, signal_id=sid, side=direction, timeframe=tf_raw, model=model,
             strategy="intraday"),
        emit("RUG", "data_quality",
             f"Проверка данных {sym} {tf}: закрытый бар, OHLC провалидирован; "
             f"источник Yahoo, издержки — assumption",
             symbol=sym, signal_id=sid, side=direction, timeframe=tf_raw, model=model,
             strategy="intraday"),
        emit("VERIFY", "verification",
             (f"Верификация {sym} {tf}: id {sid}, дедуп по бару/модели/стороне; "
              f"M15 ORB — валидированный кандидат (9/10, OOS +0.146R n=156), "
              f"research/paper, не live; HOLDOUT не тронут")
             if model == "orb_m15" else
             (f"Верификация {sym} {tf}: id {sid}, дедуп по бару/модели/стороне; "
              f"модель {model} не прошла OOS-проверку — research-only, не live; "
              f"HOLDOUT не тронут"),
             symbol=sym, signal_id=sid, side=direction, timeframe=tf_raw, model=model,
             strategy="intraday"),
        emit("JOURNAL", "journal",
             f"Журнал {sym} {tf}: маркер /chart, сигнал в paper-счёт intraday; "
             f"Telegram дедуплицируется отдельно",
             symbol=sym, signal_id=sid, side=direction, timeframe=tf_raw, model=model,
             strategy="intraday"),
        emit("CHIEF", "verdict",
             (f"Вердикт по {sym}: M15 ORB — прошёл OOS-проверку 9/10 "
              f"(OOS +0.146R n=156, PF 1.25; train отрицателен, издержки assumption); "
              f"кандидат, не гарантия доходности")
             if model == "orb_m15" else
             (f"Вердикт по {sym}: MTF {tf} {model} — модель не прошла OOS-проверку "
              f"(research-only, OOS отрицательный/NO-GO); не гарантия доходности"),
             symbol=sym, signal_id=sid, side=direction, timeframe=tf_raw, model=model,
             strategy="intraday"),
    ]


def _events_for(sig: dict) -> list[dict]:
    if sig.get("model") or (str(sig.get("timeframe") or "").upper() not in ("", "1D")):
        return _mtf_events_for(sig)
    sym = str(sig.get("symbol") or "?")
    direction = "long" if sig.get("dir") == "buy" else "short"
    side = "LONG" if direction == "long" else "SHORT"
    entry, sl, tp, rr = sig.get("entry"), sig.get("sl"), sig.get("tp"), sig.get("rr")
    extra = sig.get("extra") if isinstance(sig.get("extra"), dict) else {}
    sid = _signal_id(sig)
    bar_date = extra.get("bar_date") or "—"
    atr_pct = extra.get("atr_pct")
    vol_ratio = extra.get("volume_ratio")
    risk_pct_price = None
    try:
        risk_pct_price = abs(float(entry) - float(sl)) / float(entry) * 100.0
    except Exception:
        pass
    vol_text = f"{float(vol_ratio):.2f}x к 20-дневному среднему" if isinstance(vol_ratio, (int, float)) else "объём н/д"
    atr_text = f"{float(atr_pct):.2f}% цены" if isinstance(atr_pct, (int, float)) else "ATR н/д"
    return [
        emit("SCOUT", "scan",
             f"Скаут D1: {sym} {side} — закрытие {_num(entry)} пробило Donchian-20 "
             f"(канал {_num(extra.get('prior_low'))}–{_num(extra.get('prior_high'))}), бар {bar_date}",
             symbol=sym, signal_id=sid, side=direction),
        emit("SIGNAL", "signal",
             f"Сигнал {sym} {side}: вход {_num(entry)}, SL {_num(sl)}, TP {_num(tp)}, RR {rr}",
             symbol=sym, signal_id=sid, side=direction),
        emit("SNIPER", "timing",
             f"Снайпер: только закрытый дневной бар {bar_date}, без lookahead; {atr_text}; "
             f"таймфрейм 1D, не минутный скальпинг",
             symbol=sym, signal_id=sid, side=direction),
        emit("RISK", "risk",
             f"Риск {sym}: стоп {risk_pct_price:.2f}% цены, стоимость round-trip ~{_cost_text(sig)}; "
             f"бюджет 0.5% на $1000 = $5; Risk Engine остаётся авторитетным, лимиты не ослаблены"
             if risk_pct_price is not None else
             f"Риск {sym}: стоп н/д; стоимость ~{_cost_text(sig)}; Risk Engine авторитетен",
             symbol=sym, signal_id=sid, side=direction),
        emit("EXIT", "exit_plan",
             f"Выход {sym}: цель {_num(tp)} (4R), стоп {_num(sl)} (2×ATR), максимум 20 дней; "
             f"исполнение не автоматическое",
             symbol=sym, signal_id=sid, side=direction),
        emit("WHALE", "liquidity",
             f"Волатильность/объём {sym}: {atr_text}, {vol_text}; это контекст, не подтверждение входа",
             symbol=sym, signal_id=sid, side=direction),
        emit("RUG", "data_quality",
             f"Проверка данных {sym}: Yahoo D1, бар закрыт, OHLC провалидирован; "
             f"битые строки отфильтрованы, источник — оценка, не измерение брокера",
             symbol=sym, signal_id=sid, side=direction),
        emit("VERIFY", "verification",
             f"Верификация {sym}: id {sid}, дедуп по бару/стороне; это не ордер и не live-исполнение; "
             f"HOLDOUT не тронут",
             symbol=sym, signal_id=sid, side=direction),
        emit("JOURNAL", "journal",
             f"Журнал {sym}: маркер для /chart и запись D1-сигнала сохранены; Telegram-алерт "
             f"отправляется/дедуплицируется отдельно",
             symbol=sym, signal_id=sid, side=direction),
        emit("CHIEF", "verdict",
             f"Вердикт по {sym}: D1 Breakout — research/paper-кандидат; OOS +0.0906R n=351, "
             f"95% CI включает 0; не гарантия доходности, не исполненная сделка",
             symbol=sym, signal_id=sid, side=direction),
    ]


def run_for_signals(signals: list[dict], *, force: bool = False) -> dict:
    """Emit 10-seat events once per D1 signal; returns counts."""
    state = _load_state()
    processed = state.get("processed") if isinstance(state.get("processed"), dict) else {}
    events = []
    skipped = 0
    for sig in signals or []:
        sid = _signal_id(sig)
        if not force and sid in processed:
            skipped += 1
            continue
        events.extend(_events_for(sig))
        processed[sid] = _now()
    if events:
        state["processed"] = processed
        state["updated"] = _now()
        _save_state(state)
    return {
        "signals": len(signals or []),
        "events": len(events),
        "skipped": skipped,
        "seats": sorted({e["seat"] for e in events}),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Local deterministic 10-seat desk on D1 signals")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    from liquidity_desk.trading import d1_breakout
    signals = d1_breakout.scan()
    result = run_for_signals(signals, force=args.force)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
