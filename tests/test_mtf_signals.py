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


def test_scan_only_emits_validated_orb_model(monkeypatch):
    """H4 EMA, H1 Zone and M15 EMA failed OOS and must not emit live signals."""
    seen = []
    monkeypatch.setattr(mtf_signals, "scan_m15",
                        lambda *a, **k: seen.append("15m") or [_sig()])
    out, prices = mtf_signals.scan(symbols=["EURUSD"], fetcher=lambda *a: None,
                                   now=dt.datetime(2026, 1, 2, tzinfo=dt.timezone.utc),
                                   return_prices=True)
    assert seen == ["15m"]
    assert {s["timeframe"] for s in out} == {"15m"}
    assert {s["model"] for s in out} == {"orb_m15"}
    assert prices == {}
    assert not hasattr(mtf_signals, "scan_h4")
    assert not hasattr(mtf_signals, "scan_h1")
    assert mtf_signals.DEFAULTS["15m"]["models"] == ("orb_m15",)
    assert "4h" not in mtf_signals.DEFAULTS and "1h" not in mtf_signals.DEFAULTS
    # Requesting a research-only timeframe yields nothing rather than a signal.
    out2 = mtf_signals.scan(symbols=["EURUSD"], fetcher=lambda *a: None,
                            now=dt.datetime(2026, 1, 2, tzinfo=dt.timezone.utc),
                            timeframes=["4h", "1h"])
    assert out2 == []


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
    assert "M15 ORB" in chief["text"] and "9/10" in chief["text"] and "не гарантия" in chief["text"]
    again = agent_desk.run_for_signals([_sig()])
    assert again["events"] == 0 and again["skipped"] == 1


def _grade_rows(start=1767225600, n=40, step=900, high=100.5, low=99.5, close=100.0):
    return [{"time": start + i * step, "open": 100.0, "high": high,
             "low": low, "close": close} for i in range(n)]


def test_grade_signals_hit_miss_and_time(tmp_path, monkeypatch):
    monkeypatch.setattr(mtf_signals, "SIGNALS_PATH", tmp_path / "mtf_signals.json")
    start = 1767225600
    markers = [
        {"id": "h", "symbol": "EURUSD", "timeframe": "15m", "direction": "long",
         "status": "pending", "bar_time": start, "entry": 100.0, "sl": 95.0,
         "tp": 110.0, "rr": 2.0},
        {"id": "m", "symbol": "USDJPY", "timeframe": "15m", "direction": "short",
         "status": "pending", "bar_time": start, "entry": 100.0, "sl": 105.0,
         "tp": 90.0, "rr": 2.0},
        {"id": "t", "symbol": "GBPUSD", "timeframe": "15m", "direction": "long",
         "status": "pending", "bar_time": start, "entry": 100.0, "sl": 95.0,
         "tp": 110.0, "rr": 2.0},
        {"id": "done", "symbol": "EURUSD", "timeframe": "15m", "direction": "long",
         "status": "hit", "bar_time": start, "entry": 100.0, "sl": 95.0,
         "tp": 110.0, "rr": 2.0, "outcome_r": 2.0},
    ]
    mtf_signals.SIGNALS_PATH.write_text(json.dumps({"signals": markers}))
    bars = {
        ("EURUSD", "15m"): _grade_rows(high=111.0),
        ("USDJPY", "15m"): _grade_rows(high=106.0),
        ("GBPUSD", "15m"): _grade_rows(n=40, high=100.4, low=99.6, close=102.0),
    }
    now = dt.datetime(2026, 1, 3, tzinfo=dt.timezone.utc)
    out = mtf_signals.grade_signals(bars_by_symbol=bars, now=now)
    assert out == {"graded": 3, "pending": 0, "hits": 1, "misses": 1, "time": 1}
    saved = {m["id"]: m for m in json.loads(mtf_signals.SIGNALS_PATH.read_text())["signals"]}
    assert saved["h"]["status"] == "hit" and saved["h"]["outcome_r"] == 2.0
    assert saved["h"]["outcome_reason"] == "target" and saved["h"]["graded_at"]
    assert saved["m"]["status"] == "miss" and saved["m"]["outcome_r"] == -1.0
    assert saved["m"]["outcome_reason"] == "stop"
    assert saved["t"]["status"] == "time" and saved["t"]["outcome_r"] == 0.4
    assert saved["done"]["status"] == "hit"


def test_scan_m15_archives_scanner_fetched_closed_bars(tmp_path, monkeypatch):
    import pandas as pd
    from liquidity_desk.data import bar_archive

    monkeypatch.setattr(bar_archive, "ARCHIVE_DIR", tmp_path / "history")
    t0 = 1767225600
    idx = pd.to_datetime([t0 + i * 900 for i in range(70)], unit="s", utc=True)
    df = pd.DataFrame({"open": [100.0] * 70, "high": [100.5] * 70,
                       "low": [99.5] * 70, "close": [100.0] * 70}, index=idx)
    now = dt.datetime.fromtimestamp(t0 + 70 * 900, tz=dt.timezone.utc)
    out = mtf_signals.scan_m15(
        ["EURUSD"], lambda yahoo, interval, range_: df.copy(), now, archive=True)
    assert isinstance(out, list)
    data = bar_archive.load_archive("EURUSD", "15m")
    assert len(data["rows"]) == 70
    assert data["rows"][0]["time"] == t0
    assert data["rows"][-1]["time"] == t0 + 69 * 900
    assert data["source"] == "scanner:15m"
