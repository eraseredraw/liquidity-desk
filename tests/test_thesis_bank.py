"""Банк успешных тезисов: свежий сбор обязателен, банк — только фолбэк."""

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.thesis as thesis  # noqa: E402


def test_read_good_uses_ts_and_filters_expired(tmp_path, monkeypatch):
    cache = tmp_path / "thesis_cache.json"
    monkeypatch.setattr(thesis, "CACHE_FILE", cache)
    now = time.time()
    cache.write_text(json.dumps({
        "ts": now,
        "data": {},
        "good": {
            "EURUSD": {"symbol": "EURUSD", "ok": True, "_ts": now - 60},
            "GBPUSD": {"symbol": "GBPUSD", "ok": True, "_ts": now - 10_000},
            "DAX": {"symbol": "DAX", "ok": False, "_ts": now},
            "XAUUSD": {"symbol": "XAUUSD", "ok": True, "ts": now - 30},
        },
    }), encoding="utf-8")
    good = thesis.read_good()
    assert set(good) == {"EURUSD", "XAUUSD"}
    assert good["EURUSD"]["_ts"] == now - 60
    assert "ts" not in good["XAUUSD"]


def test_force_collect_refreshes_all_and_uses_bank_only_on_failure(
        tmp_path, monkeypatch):
    cache = tmp_path / "thesis_cache.json"
    monkeypatch.setattr(thesis, "CACHE_FILE", cache)
    old_ts = time.time() - 1200
    cache.write_text(json.dumps({
        "ts": old_ts,
        "data": {},
        "good": {
            "EURUSD": {"symbol": "EURUSD", "ok": True, "levels": {"price": 1.0},
                       "_ts": old_ts},
            "GBPUSD": {"symbol": "GBPUSD", "ok": True, "levels": {"price": 99.0},
                       "_ts": old_ts},
        },
    }), encoding="utf-8")

    # Отвязать свежий сбор от сети.
    monkeypatch.setattr(thesis, "validation_table", lambda: {})
    monkeypatch.setattr(thesis, "_calendar_guards", lambda *a, **k: ({}, []))
    import liquidity_desk.data.fxssi as fxssi
    monkeypatch.setattr(fxssi, "fetch_sentiment", lambda: {})
    import liquidity_desk.trading.trade_signal as trade_signal
    monkeypatch.setattr(trade_signal, "fetch_news_detail",
                        lambda *a, **k: {"items": [], "feeds": {}})
    monkeypatch.setattr(trade_signal, "news_bias",
                        lambda news, sym: {"n_items": 0, "bias": "neutral",
                                           "asset_sign": 0, "items": []})
    import liquidity_desk.data.econ_calendar as econ_calendar
    monkeypatch.setattr(econ_calendar, "fetch_calendar_detail",
                        lambda: {"status": "ok", "stale": False, "events": []})
    import liquidity_desk.data.events as events
    monkeypatch.setattr(events, "update_history", lambda evs: None)
    monkeypatch.setattr(events, "expectation",
                        lambda sym, evs: {"status": "no_upcoming"})

    monkeypatch.setattr(thesis, "pick_source", lambda: (
        thesis.fetch_candles_yahoo, "test", 2, lambda y: "exact"))
    attempted = []

    def fake_analyze(sym, yahoo, fetcher=None):
        attempted.append(sym)
        if sym == "GBPUSD":
            raise RuntimeError("Yahoo timeout")
        return {"params": {}}

    monkeypatch.setattr(thesis, "analyze_symbol", fake_analyze)

    def fake_build(sym, ctx):
        return {"symbol": sym, "ok": True,
                "direction": {"direction": "long"},
                "levels": {"price": 1.0},
                "quality": {"n_issues": 0, "issues": []}}

    monkeypatch.setattr(thesis, "build_thesis", fake_build)

    data = thesis.collect(force=True, workers=2)
    assert set(attempted) == set(thesis.YAHOO_SYMBOLS)
    # свежий сбор обязателен даже для символа из банка
    eur = data["symbols"]["EURUSD"]
    assert not eur.get("stale")
    # упавший символ получил прошлый банк с честной пометкой возраста
    gbp = data["symbols"]["GBPUSD"]
    assert gbp["ok"] is True and gbp["stale"] is True
    assert gbp["stale_age_min"] >= 19
    assert "_ts" not in gbp
    assert gbp["error"] == "RuntimeError: Yahoo timeout"

    blob = json.loads(cache.read_text(encoding="utf-8"))
    assert set(blob["good"]) >= {"EURUSD", "GBPUSD"}
    assert blob["good"]["EURUSD"]["_ts"] > old_ts
    assert blob["good"]["GBPUSD"]["_ts"] == old_ts
