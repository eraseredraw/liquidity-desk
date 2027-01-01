# -*- coding: utf-8 -*-
"""Telegram bot: market/advice/status on demand. Long polling on requests (no deps).

Config: data_source.json -> "telegram": {"token": "...", "chat_id": 123}
Commands: /start /help /market /advice SYM /btc /status
Alerts still go via telegram_alert.py (sentinel).
"""

import html
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parents[2]


def _load_credentials():
    """Read token/chat_id without raising: import must work without a token."""
    try:
        cfg = json.loads((HERE / "config" / "data_source.json").read_text(encoding="utf-8"))
        if not isinstance(cfg, dict):
            cfg = {}
    except Exception:
        cfg = {}
    tg = cfg.get("telegram") if isinstance(cfg.get("telegram"), dict) else {}
    token = (os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
             or str(tg.get("token") or "").strip())
    raw_chat = (os.environ.get("TELEGRAM_CHAT_ID", "").strip()
                or tg.get("chat_id"))
    try:
        chat_id = int(raw_chat) if raw_chat not in (None, "") else None
    except (TypeError, ValueError):
        chat_id = None
    return token, chat_id, tg


CFG = {}
TOKEN, CHAT_ID, TG = _load_credentials()
API = f"https://api.telegram.org/bot{TOKEN}"
AUTHORIZED = {CHAT_ID} if CHAT_ID is not None else None
COMMANDS = (
    "/start - приветствие\n"
    "/market [SYM SYM...] - сводка: весь рынок или выбранные символы\n"
    "/advice SYM - совет по символу (см. /status: все инструменты снимка)\n"
    "/btc - статус битка\n"
    "/stats - тиражи сигналов: WR, Wilson CI, что мешает\n"
    "/d1 - последние сигналы D1 Breakout (вход/SL/TP/RR)\n"
    "/mtf - последние сигналы H4/H1/M15 (research/paper)\n"
    "/signals - последние D1 + MTF + сводка журнала\n"
    "/status - система: активные инструменты, процессы\n"
    "/help - это сообщение"
)


def send(chat_id: int, text: str) -> None:
    for chunk in (text[i:i + 4000] for i in range(0, len(text), 4000)):
        requests.post(f"{API}/sendMessage",
                      json={"chat_id": chat_id, "text": chunk, "parse_mode": "HTML"},
                      timeout=20)


def authorized(chat_id: int) -> bool:
    return AUTHORIZED is None or chat_id in AUTHORIZED


def run_advice(symbol: str) -> str:
    """Один symbols-анализ в дочернем advice.py, который сам пишет предикт."""
    p = subprocess.run([sys.executable, "-m", "liquidity_desk.trading.advice", "--symbol", symbol, "--no-mem"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=240, cwd=HERE)
    out = (p.stdout or "") + (p.stderr or "")
    out = out.split("DISCLAIMER")[0].strip()
    return out[-3500:] if out else "нет данных"


def cmd_market(symbols: list[str] | None = None) -> str:
    """Один анализ вселенной и обязательный предикт на каждый /market.
    symbols — явный список тикеров (например GBPJPY DAX); если None — все."""
    from datetime import datetime, timezone

    import liquidity_desk.core.analysis_context as ac
    import liquidity_desk.llm.assistant_forecast as assistant_forecast
    from liquidity_desk.trading.advice import write_market_now
    ctx = ac.AnalysisContext.build(force=True)
    assistant_forecast.record_for_context(ctx, entrypoint="telegram-market")
    wanted = [s.upper() for s in (symbols or [])]
    if wanted:
        unknown = [s for s in wanted if s not in ctx.symbols]
        if unknown:
            return ("Неизвестные символы: " + ", ".join(unknown)
                    + "\nДоступные: " + ", ".join(ctx.symbols))
    analysis = []
    for sym in (wanted or list(ctx.symbols)):
        rows = ctx.analysis_for(sym)
        if rows:
            analysis.extend(rows)
    m = HERE / "var" / "market_now.md"
    if analysis:
        now = datetime.now(timezone.utc)
        snapshot = {"generated": now.strftime("%Y%m%d_%H%M"), "data_as_of": now.isoformat(),
                    "analysis": analysis}
        write_market_now(analysis, snapshot)
    if not m.exists():
        return "market_now.md нет — запусти advice.py"
    # send() сам бьёт длинный текст на сообщения по 4000 символов — ничего не теряем.
    return m.read_text(encoding="utf-8").split("DISCLAIMER")[0].strip()


def cmd_status() -> str:
    """Один анализ вселенной и предикт на каждый /status."""
    import liquidity_desk.core.analysis_context as ac
    import liquidity_desk.llm.assistant_forecast as assistant_forecast
    ctx = ac.AnalysisContext.build(force=True)
    assistant_forecast.record_for_context(ctx, entrypoint="telegram-status")
    lines = ["<b>Система</b>", ""]
    from liquidity_desk.trading.strategy import SYMBOL_PARAMS
    active = [s for s, p in SYMBOL_PARAMS.items() if p]
    lines.append(f"Активные инструменты: {', '.join(active)}")
    lines.append(f"Отключены: {', '.join(s for s, p in SYMBOL_PARAMS.items() if not p)}")
    m = HERE / "var" / "market_now.md"
    lines.append(f"market_now: {'обновлён' if m.exists() else 'нет'} "
                 f"({time.strftime('%Y-%m-%d %H:%M', time.localtime(m.stat().st_mtime)) if m.exists() else ''})")
    for name in ("liquidity_desk.trading.sentinel", "liquidity_desk.webui", "liquidity_desk.trading.telegram_bot"):
        r = subprocess.run(["pgrep", "-af", name], capture_output=True, text=True, timeout=30)
        lines.append(f"{name.split('.')[-1]}.py: {'RUNNING' if r.stdout.strip() else 'stopped'}")
    return "\n".join(lines)


def cmd_stats() -> str:
    """Компактный отчёт тиражей из signals_log.report_text(): без новой логики."""
    import liquidity_desk.core.signals_log as signals_log
    return html.escape(signals_log.report_text() or "нет данных")


def cmd_d1() -> str:
    """Latest D1 Breakout signals from var/d1_signals.json (not orders)."""
    path = HERE / "var" / "d1_signals.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        rows = raw.get("signals") if isinstance(raw, dict) else raw
        rows = rows if isinstance(rows, list) else []
    except Exception:
        rows = []
    if not rows:
        return "D1 Breakout: сигналов пока нет."
    lines = ["<b>D1 Breakout · последние сигналы</b>", ""]
    for s in rows[:8]:
        side = "LONG" if s.get("direction") == "long" else "SHORT"
        lines.append(
            f"<b>{html.escape(str(s.get('symbol') or '?'))} {side}</b> · "
            f"вход {html.escape(str(s.get('entry')))} · SL {html.escape(str(s.get('sl')))} · "
            f"TP {html.escape(str(s.get('tp')))} · RR {html.escape(str(s.get('rr')))}"
        )
    lines.append("")
    lines.append("<i>Research/paper-кандидат, не исполненная сделка; издержки — assumption.</i>")
    return "\n".join(lines)


def cmd_mtf() -> str:
    """Latest H4/H1/M15 research/paper signals from var/mtf_signals.json."""
    path = HERE / "var" / "mtf_signals.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        rows = raw.get("signals") if isinstance(raw, dict) else raw
        rows = rows if isinstance(rows, list) else []
    except Exception:
        rows = []
    if not rows:
        return "MTF H4/H1/M15: сигналов пока нет."
    lines = ["<b>MTF H4/H1/M15 · последние сигналы</b>", ""]
    for s in rows[:10]:
        side = "LONG" if s.get("direction") == "long" else "SHORT"
        tf = html.escape(str(s.get("timeframe") or "MTF").upper())
        model = html.escape(str(s.get("model") or "mtf"))
        paper = s.get("paper_status")
        paper_txt = ""
        if paper:
            paper_txt = " · вирт: " + html.escape(str(paper))
            if s.get("paper_reason"):
                paper_txt += " (" + html.escape(str(s.get("paper_reason"))) + ")"
        lines.append(
            f"<b>{html.escape(str(s.get('symbol') or '?'))} {tf} {model} {side}</b> · "
            f"вход {html.escape(str(s.get('entry')))} · SL {html.escape(str(s.get('sl')))} · "
            f"TP {html.escape(str(s.get('tp')))} · RR {html.escape(str(s.get('rr')))}{paper_txt}"
        )
    lines.append("")
    lines.append("<i>Research/paper-кандидат, не live-сделка; издержки — assumption.</i>")
    return "\n".join(lines)


def cmd_signals() -> str:
    """D1 + MTF signals plus the signal-journal summary."""
    d1 = cmd_d1()
    mtf = cmd_mtf()
    try:
        import liquidity_desk.core.signals_log as signals_log
        journal = signals_log.report_text() or ""
    except Exception:
        journal = ""
    out = d1 + "\n\n" + mtf
    if journal:
        out += "\n\n<b>Журнал сигналов</b>\n" + html.escape(journal)
    return out


def handle(chat_id: int, text: str) -> None:
    parts = text.strip().split()
    cmd = parts[0].lower()
    if cmd in ("/start", "/help"):
        send(chat_id, f"Торговая система. Команды:\n{COMMANDS}")
    elif cmd == "/market":
        send(chat_id, cmd_market([p.upper() for p in parts[1:]]))
    elif cmd == "/status":
        send(chat_id, cmd_status())
    elif cmd in ("/btc",):
        send(chat_id, run_advice("BTCUSD"))
    elif cmd == "/stats":
        send(chat_id, cmd_stats())
    elif cmd == "/d1":
        send(chat_id, cmd_d1())
    elif cmd == "/mtf":
        send(chat_id, cmd_mtf())
    elif cmd == "/signals":
        send(chat_id, cmd_signals())
    elif cmd == "/advice":
        sym = (parts[1] if len(parts) > 1 else "").upper()
        from liquidity_desk.trading.strategy import YAHOO_SYMBOLS
        if sym not in YAHOO_SYMBOLS:
            send(chat_id, "Неизвестный символ. Доступные: " + ", ".join(YAHOO_SYMBOLS))
            return
        send(chat_id, f"Считаю {sym}... (до 4 минут)")
        try:
            send(chat_id, f"<b>{sym}</b>\n" + run_advice(sym))
        except subprocess.TimeoutExpired:
            send(chat_id, f"{sym}: таймаут 4 мин — попробуй позже")
    else:
        send(chat_id, f"Не знаю команду. /help")


def main() -> int:
    import liquidity_desk.core.heartbeat as heartbeat
    global TOKEN, CHAT_ID, TG, API, AUTHORIZED
    TOKEN, CHAT_ID, TG = _load_credentials()
    API = f"https://api.telegram.org/bot{TOKEN}"
    AUTHORIZED = {CHAT_ID} if CHAT_ID is not None else None
    if not TOKEN:
        print("No telegram token: set TELEGRAM_BOT_TOKEN or config/data_source.json. "
              "Create bot via @BotFather.")
        return 1
    offset = 0
    last_beat = 0.0
    print(f"Bot polling api.telegram.org (auth={AUTHORIZED})")
    while True:
        try:
            # heartbeat раз в цикл: /api/health видит живой long-polling,
            # а не только回落 по отсутствию апдейтов (offset может стоять часами).
            if time.time() - last_beat >= 60:
                heartbeat.beat("bot", interval_s=60)
                last_beat = time.time()
            r = requests.get(f"{API}/getUpdates", params={"offset": offset, "timeout": 30}, timeout=40)
            if r.status_code != 200:
                time.sleep(5)
                continue
            for upd in r.json().get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message") or {}
                chat_id = (msg.get("chat") or {}).get("id")
                text = msg.get("text") or ""
                if not chat_id or not text:
                    continue
                if not authorized(chat_id):
                    print(f"ignored unauthorized chat {chat_id}")
                    continue
                print(f"<- {chat_id}: {text[:80]}")
                try:
                    handle(chat_id, text)
                except Exception as exc:
                    send(chat_id, f"ошибка: {exc}")
                    print(f"error: {exc}")
        except requests.RequestException as exc:
            print(f"poll error: {exc}")
            time.sleep(5)


if __name__ == "__main__":
    raise SystemExit(main())