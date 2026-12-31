# -*- coding: utf-8 -*-
"""sentinel.py — background market sentinel with Agent Loop.

Переписан на Agent Loop:
  - Стратегии №1 (M5 BOS), №2 (NY Open), №3 (Zone) — через strategy_registry
  - Agent Loop — маршрутизация → план → шаг → оценка → стоп → синтез
  - alert_type = "signal" — сигнал от стратегии с указанием id
  - alert_type = "zone" — обратно-совместимый зонный алерт
  - alert_type = "signal_change" — смена сигнала (neutral->buy/sell)

Usage:
  python sentinel.py            # run forever
  python sentinel.py --once     # single check
"""

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

try:
    import winsound
except ImportError:
    winsound = None

sys.path.insert(0, str(Path(__file__).parent))
from liquidity_desk.trading.strategy import YAHOO_SYMBOLS, SYMBOL_PARAMS, analyze_all, in_kill_zone
from liquidity_desk.trading.agent_loop import run_loop
from liquidity_desk.trading.strategy_registry import list_strategies

HERE = Path(__file__).resolve().parents[2]
CONFIG = HERE / "config" / "sentinel_config.json"
STATE = HERE / "var" / "sentinel_state.json"
LOG = HERE / "var" / "sentinel.log"
DEFAULT_CONFIG = {
    "interval_min": 10,
    "zone_pct": 0.5,
    "zone_pct_atr_mult": 0.5,
    "symbols": ["XAUUSD", "GBPUSD", "EURUSD", "GBPJPY", "DAX"],
    "ny_open": {"enabled": True},
    "m5": {"enabled": False,
           "reason": "research NO-GO 31.12.2026: 86 trades avg -0.202R, OOS 21 avg -0.279R, paper replay -0.496R; see docs/M5_SNIPER_RESEARCH.md",
           "min_rr": 1.5, "max_rr": 6.0, "min_tp_dist": 0.0005, "dedup_h": 12},
    "zone": {"enabled": True, "zone_pct": 0.5, "min_rr": 1.0, "max_rr": 6.0},
}
ALERT_SOUNDS = {
    "zone": "msgbox",
    "signal": "beep",
    "signal_change": "beep",
}


def load_config() -> dict:
    if CONFIG.exists():
        try:
            with open(CONFIG, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return DEFAULT_CONFIG.copy()


def save_config(cfg: dict) -> None:
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def load_state() -> dict:
    if STATE.exists():
        try:
            return json.loads(STATE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def beep(alert_type: str) -> None:
    atype = ALERT_SOUNDS.get(alert_type, "msgbox")
    if winsound is None:
        return
    if atype == "beep":
        winsound.Beep(800, 300)
    elif atype == "msgbox":
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)


def _telegram(alert_type: str, **kw) -> bool:
    """Отправить сигнал в Telegram, не блокируя цикл sentinel.

    Без настоящего токена/chat_id (заглушки в data_source.json) не делаем
    сетевой запрос вообще; с настроенным каналом отправка идёт в фоне.
    """
    try:
        from liquidity_desk.trading import telegram_alert
        if not telegram_alert.configured():
            return False
        import threading

        def _send() -> None:
            try:
                telegram_alert.send_alert(alert_type, **kw)
            except Exception:
                pass

        threading.Thread(target=_send, daemon=True,
                         name=f"telegram-{alert_type}").start()
        return True
    except Exception:
        return False


def log(msg: str) -> None:
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def check(cfg: dict) -> dict:
    """Основной цикл: Agent Loop по каждому символу.

    Ровно один анализ вселенной на цикл: AnalysisContext.build() вызывает
    thesis.collect() и verdict.market_snapshot() по одному разу, дальше все
    стратегии получают уже посчитанный analysis из этого контекста.
    """
    import liquidity_desk.core.analysis_context as ac
    ctx = ac.AnalysisContext.build(force=True)
    import liquidity_desk.llm.assistant_forecast as assistant_forecast
    assistant_forecast.record_for_context(ctx, entrypoint="sentinel")
    alerts_dir = HERE / cfg.get("alerts_dir", "alerts")
    alerts_dir.mkdir(exist_ok=True)
    state = load_state()
    result = {"checked": dt.datetime.now(dt.timezone.utc).isoformat(),
              "symbols": {}, "alerts": []}

    # Автозапись журнала сигналов из sentinel: observe-режим обещает, что
    # сигналы всех наблюдаемых инструментов попадают в архив, а не только при
    # ручном нажатии кнопки. record() дедуплицирует по symbol/date/side.
    thesis = getattr(ctx, "thesis", None)
    if isinstance(thesis, dict):
        try:
            import liquidity_desk.core.signals_log as signals_log
            added, kept, added_ids = signals_log.record(thesis)
            result["signals_added"] = added
            result["signals_already"] = kept
            if added:
                log(f"[SIGNALS] записано в журнал: {added} ({'; '.join(added_ids)})")
        except Exception as exc:
            result["signals_error"] = f"{type(exc).__name__}: {exc}"
            log(f"[ERROR] signals_log.record: {type(exc).__name__}: {exc}")

    symbols = cfg.get("symbols", DEFAULT_CONFIG["symbols"])

    import liquidity_desk.core.trading_gates as trading_gates
    disabled = {s for s in symbols if not trading_gates.is_enabled(s)}
    off = {s for s in disabled if not trading_gates.is_observable(s)}
    observed = disabled - off
    if disabled:
        log(f"[GATES] {', '.join(sorted(disabled))} — не торгуем: "
            f"{trading_gates.gate_reason(sorted(disabled)[0])}")
    if observed:
        log(f"[OBSERVE] {', '.join(sorted(observed))} — сигналы пишутся в архив (holdout не пройден)")

    for sym in symbols:
        if sym in off:
            result["symbols"][sym] = {
                "last_check": dt.datetime.now(dt.timezone.utc).isoformat(),
                "gate": {"enabled": False, "reason": trading_gates.gate_reason(sym)},
            }
            continue
        yahoo = YAHOO_SYMBOLS.get(sym, sym)
        prev = state.get(sym, {})
        s = {"last_check": dt.datetime.now(dt.timezone.utc).isoformat()}

        # analysis_cache берётся из одного контекста цикла — повторного
        # analyze_all по символу больше нет (было 2–3 прогона на символ).
        analysis_cache = ctx.analysis_for(sym)
        loop_cfg = {**cfg, "_analysis": analysis_cache}
        loop_result = run_loop(sym, yahoo, loop_cfg, max_steps=6, trace=True)
        s["loop"] = {
            "strategies_run": loop_result["strategies_run"],
            "num_signals": len(loop_result["signals"]),
            "stop_reason": loop_result["stop_reason"],
        }
        # E3 trace is additive: the state file keeps the full routing →
        # planner → step → evaluator → synthesis trace, never editing signals.
        s["trace"] = loop_result.get("trace") or []
        s["evaluations"] = loop_result.get("evaluations") or []
        result["symbols"][sym] = s

        now = dt.datetime.now(dt.timezone.utc)
        now_iso = now.isoformat()

        # ── Обработка сигналов от стратегий ──
        for sid, sig in loop_result["signals"].items():
            key = f"{sid}_{sig['dir']}"
            last_sig = prev.get(key)
            dedup_h = cfg.get(sid, {}).get("dedup_h", 12) if sid != "zone" else 0
            dedup = dt.timedelta(hours=dedup_h)
            if not last_sig or dt.datetime.fromisoformat(last_sig) < now - dedup:
                kz_tag = (f"[KZ: {sig['kz_name']}]" if sig.get("kz_in")
                          else ("[24/7 крипта]" if sig.get("is_crypto") else ""))
                dir_tag = "ЛОНГ" if sig["dir"] == "buy" else "ШОР"
                sid_name = {"ny_open": "NYOPEN", "m5": "M5", "zone": "ZONE", "d1": "D1"}.get(sid, sid.upper())
                extra = sig.get("extra", {})
                extra_parts = []
                if extra.get("range_low"):
                    extra_parts.append(f"range {extra['range_low']}-{extra['range_high']}")
                if extra.get("swing"):
                    extra_parts.append(f"swing {extra['swing']}")
                if extra.get("zone_key"):
                    extra_parts.append(f"{extra['zone_key']} @ {extra['zone_level']}")
                extra_str = f" ({', '.join(extra_parts)})" if extra_parts else ""

                msg = (f"SIGNAL {sym} [{sid_name}]{kz_tag}: {dir_tag} @ {sig['entry']} "
                       f"SL {sig['sl']} TP {sig['tp']} RR {sig['rr']}{extra_str}")
                beep("signal")
                _telegram("signal", sym=sym, direction=sig["dir"], entry=sig["entry"],
                          sl=sig["sl"], tp=sig["tp"], rr=sig["rr"],
                          strategy=sid, kz_tag=kz_tag.strip(),
                          bar_date=extra.get("bar_date", ""))
                if sid == "d1":
                    try:
                        from liquidity_desk.trading import d1_breakout
                        d1_breakout.record_signal({**sig, "symbol": sym})
                    except Exception as exc:
                        log(f"[ERROR] d1 marker: {type(exc).__name__}: {exc}")
                log(f"[ALERT] {msg}")
                result["alerts"].append(msg)
                s[key] = now_iso
                s["alert_type"] = f"signal_{sid}"
                (alerts_dir / f"alert_{sym}_{sid}_{now.strftime('%Y%m%d_%H%M%S')}.txt").write_text(msg, encoding="utf-8")
            else:
                log(f"[INFO] {sym} [{sid}]: dedup (последний {last_sig})")

        state[sym] = s

    save_state(state)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Sentinel with Agent Loop")
    parser.add_argument("--once", action="store_true", help="single check")
    args = parser.parse_args()

    cfg = load_config()
    strats = [s["id"] for s in list_strategies()]
    log(f"Sentinel started. interval={cfg['interval_min']}min, "
        f"symbols={cfg['symbols']}, strategies={strats}")
    if args.once:
        check(cfg)
        return 0
    import liquidity_desk.core.heartbeat as heartbeat
    interval_s = max(1, int(cfg.get("interval_min") or 10) * 60)
    while True:
        started = time.time()
        err = None
        try:
            # Сначала «жив и проверяю»: первый сбор тезиса занимает десятки
            # секунд, и health не должен всё это время считать sentinel мёртвым.
            heartbeat.beat("sentinel", interval_s=interval_s,
                           meta={"phase": "checking"})
        except Exception:
            pass
        try:
            check(cfg)
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            log(f"[ERROR] {err}")
        try:
            heartbeat.beat("sentinel", interval_s=interval_s,
                           meta={"last_error": err, "phase": "sleeping",
                                 "duration_s": round(time.time() - started, 2)})
        except Exception:
            pass
        time.sleep(interval_s)


if __name__ == "__main__":
    main()