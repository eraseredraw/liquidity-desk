# -*- coding: utf-8 -*-
"""Offline tests for the H4/H1/M15 paper/research signal scanner."""
import datetime as dt
import json

from liquidity_desk.trading import mtf_signals, telegram_alert


def _m15_rows(n=60, start="2026-01-01T07:00:00+00:00"):
    t0 = int(dt.datetime.fromisoformat(start).timestamp())
    rows = []
    for i in range(n):
        rows.append({
            "time": t0 + i * 900,
            "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0,
        })
    rows[0]["high"] = 101.0
    rows[0]["low"] = 99.0
    rows[-1]["open"] = 101.0
    rows[-1]["high"] = 102.5
    rows[-1]["low"] = 101.0
    rows[-1]["close"] = 102.0
    return rows


def _sig(symbol="EURUSD", timeframe="15m", model="orb_m15", bar_time=1767225600):
    return {
        "symbol": symbol, "dir": "buy", "entry": 1.06, "sl": 1.05,
        "tp": 1.10, "rr": 4.0, "strategy": "intraday", "model": model,
        "timeframe": timeframe, "bar_time": bar_time,
        "ts": "2026-12-31T00:00:00+00:00",
        "extra": {"basis": "M15 ORB", "bar_date": "2026-12-30"},
    }


def test_m15_orb_signal_from_latest_closed_bar():
    rows = _m15_rows()
    now = dt.datetime(2026, 1, 2, 0, tzinfo=dt.timezone.utc)
    out = mtf_signals.signals_from_rows(
        rows, "EURUSD", "15m", ["orb_m15"], now=now,
        params_by_model={"orb_m15": {"session_hours": 24.0}},
    )
    assert len(out) == 1
    sig = out[0]
    assert sig["model"] == "orb_m15" and sig["timeframe"] == "15m"
    assert sig["dir"] == "buy"
    assert sig["entry"] == 102.0
    assert sig["sl"] == 99.0
    assert sig["tp"] > sig["entry"] and sig["rr"] == 2.0
    assert sig["bar_time"] == rows[-1]["time"]
    assert sig["extra"]["costs_measured"] is False


def test_scan_combines_timeframes(monkeypatch):
    seen = []
    monkeypatch.setattr(mtf_signals, "scan_h4", lambda *a, **k: seen.append("4h") or [_sig(timeframe="4h", model="ema_pullback_m15")])
    monkeypatch.setattr(mtf_signals, "scan_h1", lambda *a, **k: seen.append("1h") or [_sig(timeframe="1h", model="zone_liquidity")])
    monkeypatch.setattr(mtf_signals, "scan_m15", lambda *a, **k: seen.append("15m") or [_sig()])
    out, prices = mtf_signals.scan(symbols=["EURUSD"], fetcher=lambda *a: None,
                                   now=dt.datetime(2026, 1, 2, tzinfo=dt.timezone.utc),
                                   return_prices=True)
    assert seen == ["4h", "1h", "15m"]
    assert {s["timeframe"] for s in out} == {"4h", "1h", "15m"}
    assert prices == {}


def test_place_mtf_paper_orders_records_signal_and_dedupes(tmp_path, monkeypatch):
    from liquidity_desk.trading import paper_engine as pe
    monkeypatch.setattr(mtf_signals, "PAPER_STATE", tmp_path / "mtf_paper_state.json")
    monkeypatch.setattr(mtf_signals, "SIGNALS_PATH", tmp_path / "mtf_signals.json")
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    sig = _sig()
    mtf_signals.record_signal(sig)
    first = mtf_signals.place_paper_orders([sig], {"EURUSD": 1.06})
    assert first[0]["ok"] is True and first[0]["account"] == "intraday"
    assert first[0]["order_id"]
    mtf_signals._attach_paper_results(first)
    marker = json.loads((tmp_path / "mtf_signals.json").read_text())["signals"][0]
    assert marker["paper_status"] == "open"
    assert marker["paper_order_id"] == first[0]["order_id"]
    snap = pe.snapshot("intraday")
    assert snap["stats"]["open"] == 1
    assert snap["orders"][0]["strategy"] == "intraday"
    assert snap["orders"][0]["plan_source"] == "mtf:15m:orb_m15"
    assert snap["orders"][0]["signal"]["model"] == "orb_m15"
    assert snap["signals"][0]["status"] == "opened"
    assert pe.snapshot("d1_breakout")["stats"]["open"] == 0
    second = mtf_signals.place_paper_orders([sig], {"EURUSD": 1.06})
    assert second[0]["skipped"] == "already_ordered"
    assert pe.snapshot("intraday")["stats"]["open"] == 1


def test_run_once_records_and_notifies_but_dry_skips_paper(tmp_path, monkeypatch):
    from liquidity_desk.trading import paper_engine as pe
    monkeypatch.setattr(mtf_signals, "PAPER_STATE", tmp_path / "mtf_paper_state.json")
    monkeypatch.setattr(mtf_signals, "SIGNALS_PATH", tmp_path / "mtf_signals.json")
    monkeypatch.setattr(mtf_signals, "ALERTS_STATE", tmp_path / "mtf_alerts_state.json")
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    sig = _sig()
    monkeypatch.setattr(mtf_signals, "scan", lambda **kw: ([sig], {"EURUSD": 1.06}))
    res = mtf_signals.run_once(symbols=["EURUSD"], notify_tg=False, paper=True, dry=False)
    assert res["paper"][0]["ok"] is True
    assert pe.snapshot("intraday")["stats"]["open"] == 1
    assert len(json.loads((tmp_path / "mtf_signals.json").read_text())["signals"]) == 1
    dry = mtf_signals.run_once(symbols=["EURUSD"], notify_tg=False, paper=True, dry=True)
    assert dry["paper"] is None
    assert pe.snapshot("intraday")["stats"]["open"] == 1


def test_notify_dedupes_and_formats_mtf(tmp_path, monkeypatch):
    monkeypatch.setattr(mtf_signals, "ALERTS_STATE", tmp_path / "alerts.json")
    monkeypatch.setattr(telegram_alert, "configured", lambda: True)
    sent = []
    monkeypatch.setattr(telegram_alert, "send", lambda text: sent.append(text) or True)
    sig = _sig()
    first = mtf_signals.notify([sig])
    second = mtf_signals.notify([sig])
    assert first[0]["sent"] is True and second[0]["skipped"] == "already_notified"
    assert len(sent) == 1
    assert "MTF 15M orb_m15 LONG EURUSD" in sent[0]
    assert "Research/paper" in sent[0]


def test_h1_zone_signal_uses_engine_result(monkeypatch):
    from liquidity_desk.trading import strategy, strategy_registry as sr
    rows_h1 = [{"time": 1767225600 + i * 3600, "open": 1.0, "high": 1.01,
                "low": 0.99, "close": 1.0} for i in range(230)]
    rows_d1 = [{"time": 1767225600 + i * 86400, "open": 1.0, "high": 1.01,
                "low": 0.99, "close": 1.0} for i in range(65)]
    monkeypatch.setattr(strategy, "analyze_symbol", lambda *a, **k: {"signal": "sell"})
    monkeypatch.setattr(sr, "check_strategy", lambda *a, **k: {
        "dir": "sell", "entry": 1.0, "sl": 1.01, "tp": 0.98, "rr": 2.0,
        "extra": {"zone_key": "liquidity_pool_above"},
    })
    now = dt.datetime(2026, 1, 2, tzinfo=dt.timezone.utc)
    sig = mtf_signals._h1_zone_signal("EURUSD", "EURUSD=X", rows_h1, rows_d1, now)
    assert sig is not None
    assert sig["timeframe"] == "1h" and sig["model"] == "zone_liquidity"
    assert sig["dir"] == "sell" and sig["tp"] < sig["entry"] < sig["sl"]


def test_mtf_signals_api_enriches_paper_order(tmp_path, monkeypatch):
    from liquidity_desk import webui
    from liquidity_desk.trading import paper_engine as pe
    monkeypatch.setattr(webui, "HERE", tmp_path)
    monkeypatch.setattr(mtf_signals, "PAPER_STATE", tmp_path / "mtf_paper_state.json")
    monkeypatch.setattr(mtf_signals, "SIGNALS_PATH", tmp_path / "var" / "mtf_signals.json")
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    sig = _sig()
    mtf_signals.record_signal(sig)
    mtf_signals.place_paper_orders([sig], {"EURUSD": 1.06})
    resp = webui.mtf_signals_api()
    data = json.loads(resp.body)
    assert data["count"] == 1
    assert data["signals"][0]["paper_status"] == "open"
    assert data["signals"][0]["paper_account"] == "intraday"
    assert data["paper"]["account"] == "intraday"
    assert data["paper"]["open"] == 1


def test_telegram_bot_mtf_command(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:test")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    from liquidity_desk.trading import telegram_bot
    importlib.reload(telegram_bot)
    monkeypatch.setattr(telegram_bot, "HERE", tmp_path)
    var = tmp_path / "var"
    var.mkdir()
    (var / "mtf_signals.json").write_text(json.dumps({"signals": [{
        "symbol": "USDJPY", "timeframe": "15m", "model": "ema_pullback_m15",
        "direction": "short", "entry": 162.3, "sl": 162.4, "tp": 162.1,
        "rr": 2.0, "paper_status": "open",
    }]}), encoding="utf-8")
    text = telegram_bot.cmd_mtf()
    assert "USDJPY 15M ema_pullback_m15 SHORT" in text
    assert "вирт: open" in text
    assert "/mtf" in telegram_bot.COMMANDS


def test_agent_desk_emits_ten_mtf_events_once(tmp_path, monkeypatch):
    from liquidity_desk.trading import agent_desk
    events_path = tmp_path / "agent_events.jsonl"
    monkeypatch.setattr(agent_desk, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setenv("LD_AGENT_EVENTS", str(events_path))
    result = agent_desk.run_for_signals([_sig()])
    assert result["events"] == 10 and result["skipped"] == 0
    rows = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    assert all(r.get("timeframe") == "15m" and r.get("model") == "orb_m15" for r in rows)
    chief = next(r for r in rows if r["seat"] == "CHIEF")
    assert "MTF 15M orb_m15" in chief["text"] and "не гарантия" in chief["text"]
    again = agent_desk.run_for_signals([_sig()])
    assert again["events"] == 0 and again["skipped"] == 1
