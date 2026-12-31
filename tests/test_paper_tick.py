"""Autonomous paper execution S4: deterministic tick, cache gate, opt-in auto.

The tick never fetches or invents bars: it reads cached closed H1 data, runs
the existing fail-closed quality/integrity gate, optionally feeds confirmed
signals through strategy_intelligence.build_signal + paper_engine.process_signal
only when LD_PAPER_AUTO is enabled, then marks orders on closed H1 bars.
"""

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.paper_engine as pe  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402
from liquidity_desk.core.symbols import SYMBOL_PARAMS  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.delenv(pe.PAPER_AUTO_ENV, raising=False)
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)
    monkeypatch.setattr(webui, "_last_paper_tick",
                        {"at": 0.0, "error": None, "ticked": 0,
                         "sample_error": None})
    monkeypatch.setattr(webui, "PAPER_SAMPLES_PATH",
                        tmp_path / "paper_samples.jsonl")
    from liquidity_desk.data import bar_archive
    monkeypatch.setattr(bar_archive, "ARCHIVE_DIR", tmp_path / "history")


def _cache(symbol="GBPJPY", *, price=206.2, now=None, live=False):
    now = int(time.time()) if now is None else int(now)
    closed = now // 3600 * 3600 - 3600
    source_symbols = {"GBPJPY": "GBPJPY=X", "EURUSD": "EURUSD=X"}
    candles = [{"time": closed, "open": price, "high": price + 0.2,
                "low": price - 0.2, "close": price}]
    if live:
        candles.append({"time": closed + 3600, "open": price, "high": price + 2.0,
                        "low": price - 2.0, "close": price + 1.5})
    return {
        "symbol": symbol, "interval": "1h", "fetched_at": now,
        "provider": "yahoo", "source_symbol": source_symbols[symbol],
        "instrument_fidelity": "exact", "candles": candles,
    }


def _prices(price=206.2):
    return {"GBPJPY": {"price": price}, "USDJPY": {"price": 150.0},
            "EURUSD": {"price": 1.1}}


def _buy_analysis(price=206.2):
    return {
        "symbol": "GBPJPY", "last_price": price, "signal": "buy", "tradable": True,
        "params": dict(SYMBOL_PARAMS["GBPJPY"]), "h1_ema200": price + 3.0,
        "trend_h4": "bullish", "trend_d1": "bullish", "trend_w1": "bullish",
        "liquidity_pool_below": price - 0.2, "liquidity_pool_above": price + 10.0,
        "nearest_support": price - 6.0, "nearest_resistance": price + 4.0,
        "atr_h1": 0.4, "rsi_h1": 40.0, "volume_z_d1": 1.1,
        "confluence": True, "gate_mode": "trade",
    }


def test_tick_uses_only_quality_ok_closed_bars_and_cache_only(monkeypatch):
    monkeypatch.setattr(webui, "YAHOO_SYMBOLS", {"GBPJPY": "GBPJPY=X"})
    monkeypatch.setattr(webui, "_paper_prices", lambda: _prices())
    monkeypatch.setattr(webui, "_candles_peek", lambda sym, *a, **kw: (
        _cache("GBPJPY", live=True) if sym == "GBPJPY" else None))
    captured = {}

    def fake_mark(candles, prices, account=None, **kwargs):
        captured.update(candles=candles, prices=prices, account=account, **kwargs)
        return {"ok": True, "touched": 0, "filled": 0, "expired": 0,
                "equity": 100000.0, "open": 0, "equity_updated": True}

    monkeypatch.setattr(pe, "mark_to_bars", fake_mark)

    def must_not_analyze(*a, **kw):
        raise AssertionError("auto analysis must stay disabled without LD_PAPER_AUTO")

    monkeypatch.setattr(webui, "_paper_tick_analysis", must_not_analyze)

    result = webui.paper_tick()

    assert result["ok"] is True
    assert result["auto_lifecycle"]["enabled"] is False
    assert captured["account"] == "all"
    assert set(captured["candles"]) == {"GBPJPY"}
    assert set(captured["account_candles"]) == set(pe.ACCOUNTS)
    assert captured["account_timeframes"]["d1_breakout"] == "1d"
    assert captured["account_timeframes"]["intraday"] == "15m"
    quality = result["data_quality"]["GBPJPY"]
    assert quality["ok"] is True
    # The live last bar must never reach mark_to_bars.
    assert [bar["time"] for bar in captured["candles"]["GBPJPY"]] == [quality["bar_time"]]
    assert result["snapshot"]["status"] == "ok"
    assert webui._last_paper_tick["ticked"] == 1
    assert webui._last_paper_tick["error"] is None
    assert not pe.STATE.exists()


def test_tick_integrity_gate_excludes_bad_symbol_but_reports_it(monkeypatch):
    monkeypatch.setattr(webui, "YAHOO_SYMBOLS",
                        {"GBPJPY": "GBPJPY=X", "EURUSD": "EURUSD=X"})
    monkeypatch.setattr(webui, "_paper_prices", lambda: _prices())
    stale = _cache("EURUSD", price=1.1)
    stale["fetched_at"] = 1
    caches = {"GBPJPY": _cache("GBPJPY"), "EURUSD": stale}
    monkeypatch.setattr(webui, "_candles_peek",
                        lambda sym, *a, **kw: caches.get(sym))
    captured = {}

    def fake_mark(candles, prices, account=None, **kwargs):
        captured.update(candles=candles, account=account)
        return {"ok": True, "touched": 0, "filled": 0, "expired": 0,
                "equity": 100000.0, "open": 0, "equity_updated": True}

    monkeypatch.setattr(pe, "mark_to_bars", fake_mark)

    result = webui.paper_tick()

    assert result["ok"] is True
    assert result["data_quality"]["GBPJPY"]["ok"] is True
    assert result["data_quality"]["EURUSD"]["ok"] is False
    assert "устарел" in result["data_quality"]["EURUSD"]["reason"]
    assert set(captured["candles"]) == {"GBPJPY"}
    assert captured["account"] == "all"


def test_tick_auto_path_opens_only_confirmed_signal_and_is_idempotent(monkeypatch):
    monkeypatch.setattr(pe, "STATE", pe.STATE)
    monkeypatch.setattr(webui, "YAHOO_SYMBOLS", {"GBPJPY": "GBPJPY=X"})
    cache = _cache("GBPJPY")
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: cache)
    monkeypatch.setattr(webui, "_paper_prices", lambda: _prices())
    monkeypatch.setenv(pe.PAPER_AUTO_ENV, "1")
    analysis = _buy_analysis()
    monkeypatch.setattr(webui, "_paper_tick_analysis",
                        lambda sym, cached, q: (analysis, ""))

    first = webui.paper_tick()

    auto = first["auto_lifecycle"]
    assert auto["enabled"] is True and auto["account"] == "single_entry"
    assert auto["attempted"] == 1
    assert auto["results"][0]["status"] == "opened"
    assert auto["results"][0]["ok"] is True
    snap = pe.snapshot()
    assert snap["stats"]["open"] == 1
    assert snap["stats"]["signals"]["opened"] == 1
    order = snap["orders"][0]
    assert order["strategy"] == "single_entry"
    assert order["plan_source"] == "auto:single_entry"
    bar_time = int(cache["candles"][0]["time"])
    assert order["signal_id"] == f"paper-tick:GBPJPY:{bar_time}"
    assert order["entry"] == pytest.approx(206.2)

    # Same closed bar replayed: duplicate signal, no second order.
    second = webui.paper_tick()
    replay = second["auto_lifecycle"]["results"][0]
    assert replay["status"] == "duplicate"
    assert replay["opened"] is False
    snap = pe.snapshot()
    assert snap["stats"]["open"] == 1
    assert snap["stats"]["signals"]["total"] == 1
    assert webui._last_paper_tick["ticked"] == 2


def test_tick_auto_path_respects_engine_veto_for_unconfirmed_signal(monkeypatch):
    monkeypatch.setattr(webui, "YAHOO_SYMBOLS", {"GBPJPY": "GBPJPY=X"})
    cache = _cache("GBPJPY")
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: cache)
    monkeypatch.setattr(webui, "_paper_prices", lambda: _prices())
    monkeypatch.setenv(pe.PAPER_AUTO_ENV, "1")
    # WAIT/NO TRADE: build_signal returns None and nothing is sent to the engine.
    wait = _buy_analysis()
    wait.update(signal="neutral", trend_w1="bearish")
    monkeypatch.setattr(webui, "_paper_tick_analysis",
                        lambda sym, cached, q: (wait, ""))

    result = webui.paper_tick()

    auto = result["auto_lifecycle"]
    assert auto["enabled"] is True and auto["attempted"] == 0
    assert auto["skipped"][0]["symbol"] == "GBPJPY"
    assert "WAIT/NO TRADE" in auto["skipped"][0]["reason"]
    assert pe.snapshot()["stats"]["open"] == 0
    assert pe.snapshot()["stats"]["signals"]["total"] == 0


def test_tick_auto_path_stops_emitting_when_single_entry_demoted(monkeypatch):
    import json
    closed = [{"id": f"o{i}", "symbol": "GBPJPY", "status": "closed",
               "closed_r": -0.2, "costs_measured": False} for i in range(20)]
    state = {"version": pe.STATE_VERSION, "accounts": {}, "orders": closed,
             "signals": [], "events": []}
    pe.STATE.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(webui, "YAHOO_SYMBOLS", {"GBPJPY": "GBPJPY=X"})
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: _cache("GBPJPY"))
    monkeypatch.setattr(webui, "_paper_prices", lambda: _prices())
    monkeypatch.setenv(pe.PAPER_AUTO_ENV, "1")

    def must_not_analyze(*a, **kw):
        raise AssertionError("demoted single_entry must not analyze or open")

    monkeypatch.setattr(webui, "_paper_tick_analysis", must_not_analyze)
    result = webui.paper_tick()
    auto = result["auto_lifecycle"]
    assert auto["enabled"] is True and auto["account"] == "single_entry"
    assert auto["attempted"] == 0
    assert auto["model_status"]["status"] == "demoted"
    assert "demoted" in auto["blocked"]
    assert pe.snapshot()["stats"]["open"] == 0


def test_paper_tick_analysis_reads_cache_only_and_overrides_entry_after_analysis(monkeypatch):
    now = int(time.time())
    closed = now // 3600 * 3600 - 3600
    cached_h1 = {"candles": [
        {"time": closed - 3600, "open": 206.0, "high": 206.4,
         "low": 205.8, "close": 206.1},
        {"time": closed, "open": 206.1, "high": 206.4,
         "low": 206.0, "close": 206.2},
        {"time": closed + 3600, "open": 206.2, "high": 208.0,
         "low": 206.0, "close": 207.5},
    ]}
    d1 = {"candles": [{"time": closed - 86400, "open": 205.0, "high": 207.0,
                        "low": 204.0, "close": 206.2}]}
    monkeypatch.setattr(webui, "_candles_peek",
                        lambda sym, interval, range_: d1 if (sym, interval, range_)
                        == ("GBPJPY", "1d", "6mo") else None)
    captured = {}
    original = {"symbol": "GBPJPY", "last_price": 999.0, "signal": "neutral",
                "params": dict(SYMBOL_PARAMS["GBPJPY"]), "tradable": True}

    def fake_analyze(name, yahoo, fetcher=None):
        captured["fetcher"] = fetcher
        h1 = fetcher(yahoo, "1h", "2mo")
        d = fetcher(yahoo, "1d", "6mo")
        captured["h1_len"] = len(h1)
        captured["d1_len"] = len(d)
        with pytest.raises(RuntimeError, match="cache only"):
            fetcher(yahoo, "4h", "3mo")
        return original

    monkeypatch.setattr(webui, "analyze_symbol", fake_analyze)

    analysis, error = webui._paper_tick_analysis(
        "GBPJPY", cached_h1, {"bar_time": closed, "price": 206.2})

    assert error == ""
    assert captured["h1_len"] == 2  # live bar above quality.bar_time excluded
    assert captured["d1_len"] == 1
    assert analysis["last_price"] == 206.2
    assert original["last_price"] == 999.0  # engine result copied, not mutated


def test_paper_tick_analysis_reports_missing_or_malformed_cache_honestly(monkeypatch):
    now = int(time.time())
    closed = now // 3600 * 3600 - 3600
    valid_h1 = {"candles": [{"time": closed, "open": 206.0, "high": 206.4,
                              "low": 205.8, "close": 206.2}]}
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: None)

    missing_d1, err = webui._paper_tick_analysis(
        "GBPJPY", valid_h1, {"bar_time": closed, "price": 206.2})
    assert missing_d1 is None and "D1" in err

    broken_h1 = {"candles": [{"time": "not-a-number", "open": 206.0,
                              "high": 206.4, "low": 205.8, "close": 206.2}]}
    broken, err = webui._paper_tick_analysis(
        "GBPJPY", broken_h1, {"bar_time": closed, "price": 206.2})
    assert broken is None and "H1" in err


def test_tick_route_and_health_fields_are_registered():
    routes = {getattr(route, "path", None): getattr(route, "methods", set())
              for route in webui.app.routes}
    assert "POST" in routes["/api/paper/tick"]
    assert webui.PAPER_TICK_MIN_INTERVAL_S == 3600
    assert webui.PAPER_TICK_REFRESH_WAIT_S < webui.PAPER_TICK_MIN_INTERVAL_S
    health = webui.health()
    for key in ("paper_tick_interval_s", "paper_tick_min_interval_s",
                "last_paper_tick_at", "last_paper_tick_count",
                "last_paper_tick_error"):
        assert key in health


def test_tick_records_error_state_when_mark_fails(monkeypatch):
    monkeypatch.setattr(webui, "YAHOO_SYMBOLS", {"GBPJPY": "GBPJPY=X"})
    monkeypatch.setattr(webui, "_paper_prices", lambda: _prices())
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: _cache("GBPJPY"))

    def broken_mark(*a, **kw):
        raise RuntimeError("mark exploded")

    monkeypatch.setattr(pe, "mark_to_bars", broken_mark)

    with pytest.raises(RuntimeError, match="mark exploded"):
        webui.paper_tick()
    assert "RuntimeError" in webui._last_paper_tick["error"]
    assert webui._last_paper_tick["ticked"] == 0


def test_tick_bad_data_blocks_auto_lifecycle_without_false_signal(monkeypatch):
    monkeypatch.setattr(webui, "YAHOO_SYMBOLS", {"BTCUSD": "BTC-USD"})
    now = int(time.time())
    live = now // 3600 * 3600
    cache = {**_cache("GBPJPY", price=206.2, now=now),
             "symbol": "BTCUSD", "source_symbol": "BTC-USD",
             "candles": [
                 {"time": live - 3 * 3600, "open": 206.0, "high": 206.4,
                  "low": 205.8, "close": 206.1},
                 {"time": live - 3600, "open": 206.1, "high": 206.5,
                  "low": 205.9, "close": 206.2},  # live-2h slot missing
                 {"time": live, "open": 206.2, "high": 206.6,
                  "low": 206.0, "close": 206.3},
             ]}
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: cache)
    monkeypatch.setattr(webui, "_paper_prices", lambda: _prices())
    monkeypatch.setenv(pe.PAPER_AUTO_ENV, "1")
    called = []

    def must_not_analyze(*a, **kw):
        called.append(True)
        raise AssertionError("no analysis on integrity-rejected data")

    monkeypatch.setattr(webui, "_paper_tick_analysis", must_not_analyze)
    captured = {}

    def fake_mark(candles, prices, account=None, **kwargs):
        captured["candles"] = candles
        return {"ok": True, "touched": 0, "filled": 0, "expired": 0,
                "equity": 100000.0, "open": 0, "equity_updated": True}

    monkeypatch.setattr(pe, "mark_to_bars", fake_mark)

    result = webui.paper_tick()

    quality = result["data_quality"]["BTCUSD"]
    assert quality["ok"] is False
    assert "целостность данных" in quality["reason"]
    assert "missing candles" in quality["reason"]
    auto = result["auto_lifecycle"]
    assert auto["enabled"] is True
    assert auto["attempted"] == 0 and auto["results"] == []
    assert any(item["symbol"] == "BTCUSD" and "качество данных" in item["reason"]
               for item in auto["skipped"])
    assert captured["candles"] == {}
    assert called == []
    snap = pe.snapshot()
    assert snap["stats"]["open"] == 0
    assert snap["stats"]["signals"]["total"] == 0


def test_tick_appends_immutable_sample_observation_and_exposes_route(monkeypatch):
    import json
    import liquidity_desk.trading.paper_samples as ps

    monkeypatch.setattr(webui, "YAHOO_SYMBOLS", {"GBPJPY": "GBPJPY=X"})
    monkeypatch.setattr(webui, "_paper_prices", lambda: _prices())
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: _cache("GBPJPY"))
    monkeypatch.setattr(pe, "mark_to_bars", lambda *a, **kw: {
        "ok": True, "touched": 0, "filled": 0, "expired": 0,
        "equity": 100000.0, "open": 0, "equity_updated": True})

    first = webui.paper_tick()
    second = webui.paper_tick()
    path = webui.PAPER_SAMPLES_PATH
    assert path.exists()
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [r["seq"] for r in lines] == [1, 2]
    assert lines[0]["ticked_at"] and lines[1]["ticked_at"]
    assert lines[0]["quality"]["GBPJPY"]["ok"] is True
    assert lines[0]["auto_enabled"] is False
    assert lines[0]["equity"] == 100000.0
    assert lines[0]["orders"] == [] and lines[0]["signals"] == []
    assert not pe.STATE.exists()  # samples never mutate paper_state.json

    route = webui.paper_samples_route(limit=1)
    assert route["count"] == 2
    assert len(route["records"]) == 1
    assert route["records"][0]["seq"] == 2
    assert webui.health()["paper_samples_count"] == 2
    assert webui.health()["paper_samples_path"] == str(path)

    # New process / path switch resumes seq from the last written line.
    monkeypatch.setattr(ps, "_STATE", {"path": None, "seq": 0})
    ps.append_tick({"snapshot": {}}, path=path)
    assert ps.count_samples(path=path) == 3


def test_sample_write_failure_never_loses_settled_tick(monkeypatch):
    monkeypatch.setattr(webui, "YAHOO_SYMBOLS", {"GBPJPY": "GBPJPY=X"})
    monkeypatch.setattr(webui, "_paper_prices", lambda: _prices())
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: _cache("GBPJPY"))
    monkeypatch.setattr(pe, "mark_to_bars", lambda *a, **kw: {
        "ok": True, "touched": 0, "filled": 0, "expired": 0,
        "equity": 100000.0, "open": 0, "equity_updated": True})

    def broken_append(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(webui.paper_samples, "append_tick", broken_append)
    result = webui.paper_tick()
    assert result["ok"] is True
    assert "disk full" in result["sample_error"]
    assert "disk full" in webui._last_paper_tick["sample_error"]


def test_paper_d1_fallback_resamples_validated_h1_6mo_without_network(monkeypatch):
    import pandas as pd

    now = int(time.time())
    closed = now // 3600 * 3600 - 3600
    # 70 consecutive days of hourly bars, exact H1 boundary cadence.
    rows = []
    for day in range(70):
        for hour in range(24):
            t = closed - (69 * 24 + 23 - (day * 24 + hour)) * 3600
            price = 100.0 + day * 0.05
            rows.append({"time": t, "open": price, "high": price + 0.2,
                         "low": price - 0.2, "close": price + 0.1})
    base = _cache("GBPJPY", price=206.2, now=now)
    h1_6mo = {**base, "candles": rows, "fetched_at": now}
    seen = []

    def fake_peek(sym, interval, range_):
        seen.append((interval, range_))
        if (interval, range_) == ("1h", "6mo"):
            return h1_6mo
        return None

    monkeypatch.setattr(webui, "_candles_peek", fake_peek)
    df, source, diag = webui._paper_d1_for_analysis("GBPJPY")
    assert source == "resampled_h1_6mo"
    assert df is not None and len(df) >= 60
    assert float(df["close"].iloc[-1]) > float(df["close"].iloc[0])
    assert ("1d", "6mo") in seen and ("1h", "6mo") in seen
    assert isinstance(diag.get("gap_count"), int)

    # Pick a weekday open block so the synthetic gap is not swallowed by the
    # FX weekend calendar, independent of the wall-clock day this test runs on.
    midweek = next(
        idx for idx in range(1, len(rows) - 8)
        if all(time.gmtime(rows[idx + k]["time"]).tm_wday < 4
               for k in range(8))
    )

    # Reject fallback when holiday-gap tolerance is exceeded (>6 H1 slots).
    broken = {**h1_6mo, "candles": rows[:midweek] + rows[midweek + 8:]}
    monkeypatch.setattr(webui, "_candles_peek",
                        lambda *a, **kw: broken if a[1:] == ("1h", "6mo") else None)
    df2, source2, diag2 = webui._paper_d1_for_analysis("GBPJPY")
    assert df2 is None and source2 == "" and diag2["gap_count"] == 8

    # A small holiday gap (<6) is tolerated but reported in diagnostics.
    slight = {**h1_6mo, "candles": rows[:midweek] + rows[midweek + 2:]}
    monkeypatch.setattr(webui, "_candles_peek",
                        lambda *a, **kw: slight if a[1:] == ("1h", "6mo") else None)
    df3, source3, diag3 = webui._paper_d1_for_analysis("GBPJPY")
    assert source3 == "resampled_h1_6mo" and diag3["gap_count"] == 2


def test_tick_records_signal_features_and_sample_summary(monkeypatch):
    import liquidity_desk.trading.paper_samples as ps

    monkeypatch.setattr(webui, "YAHOO_SYMBOLS", {"GBPJPY": "GBPJPY=X"})
    monkeypatch.setattr(webui, "_paper_prices", lambda: _prices())
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: _cache("GBPJPY"))
    monkeypatch.setattr(pe, "mark_to_bars", lambda *a, **kw: {
        "ok": True, "touched": 0, "filled": 0, "expired": 0,
        "equity": 100000.0, "open": 0, "equity_updated": True})
    monkeypatch.setenv(pe.PAPER_AUTO_ENV, "1")
    monkeypatch.setattr(
        webui, "_paper_tick_analysis",
        lambda *a, **kw: ({**_buy_analysis(), "d1_source": "native_d1"}, ""))
    import liquidity_desk.trading.strategy_intelligence as si
    # Force a confirmed signal so auto_results carries features too.
    monkeypatch.setattr(si, "build_signal", lambda *a, **kw: {
        "signal_id": "paper-tick:GBPJPY:1", "symbol": "GBPJPY",
        "side": "buy", "strategy": "single_entry", "bar_time": 1,
        "entry": 206.2, "stop": 205.0, "target": 209.0, "lots": 0.1})
    monkeypatch.setattr(pe, "process_signal", lambda *a, **kw: {
        "ok": True, "status": "opened", "opened": True, "order_id": "o-1"})

    result = webui.paper_tick()
    assert result["auto_lifecycle"]["results"][0]["features"]["signal"] == "buy"
    assert result["auto_lifecycle"]["results"][0]["features"]["d1_source"] == "native_d1"
    summary = webui.paper_samples_summary_route()
    assert summary["ticks"] == 1
    assert summary["auto_attempts"] == 1
    assert summary["quality_ok"] == 1
    assert summary["equity_first"] == 100000.0
    assert summary["d1_sources"] == {"native_d1": 1}
    assert summary["signals"] == {"total": 0, "by_status": {}}
    ep = summary["latest_entry_points"]["GBPJPY"]
    assert ep["state"] == "signal" and ep["signal"] == "buy"
    assert ep["last_price"] == 206.2

    # WAIT branch also records canonical features.
    monkeypatch.setattr(si, "build_signal", lambda *a, **kw: None)
    result2 = webui.paper_tick()
    wait = result2["auto_lifecycle"]["skipped"][0]
    assert "WAIT/NO TRADE" in wait["reason"]
    assert wait["features"]["signal"] == "buy"
    summary2 = ps.summary(path=webui.PAPER_SAMPLES_PATH)
    assert summary2["ticks"] == 2 and summary2["auto_wait"] == 1
    assert summary2["auto_wait_by_symbol"] == {"GBPJPY": 1}
    ep2 = summary2["latest_entry_points"]["GBPJPY"]
    assert ep2["state"] == "wait" and "WAIT/NO TRADE" in ep2["reason"]
    assert ep2["signal"] == "buy"


def test_sample_summary_aggregates_diagnostics(tmp_path):
    import json
    import liquidity_desk.trading.paper_samples as ps

    path = tmp_path / "diag.jsonl"
    rec = lambda seq: {"seq": seq, "ticked_at": "2026-12-25T00:00:00+00:00",
                       "quality": {
                           "AUDUSD": {"ok": True, "reason": ""},
                           "EURUSD": {"ok": False, "reason": "последняя H1-свеча устарела (36000 с)"},
                       }, "mark": {}, "equity": 100000.0,
                       "auto_results": [],
                       "auto_skipped": [{"symbol": "AUDUSD",
                                         "reason": "WAIT/NO TRADE (сигнал не подтверждён)"}]}
    path.write_text("\n".join(json.dumps(r) for r in (rec(1), rec(2))), encoding="utf-8")
    s = ps.summary(path=path)
    assert s["auto_wait"] == 2
    assert s["auto_wait_by_symbol"] == {"AUDUSD": 2}
    assert s["latest_entry_points"]["AUDUSD"]["state"] == "wait"
    assert s["quality_reject_reasons"] == {
        "последняя H1-свеча устарела (N с)": {"EURUSD": 2}}
    assert s["integrity"]["ok"] is True


def test_health_surfaces_and_clears_sample_write_error(monkeypatch):
    monkeypatch.setattr(webui, "YAHOO_SYMBOLS", {"GBPJPY": "GBPJPY=X"})
    monkeypatch.setattr(webui, "_paper_prices", lambda: _prices())
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: _cache("GBPJPY"))
    monkeypatch.setattr(pe, "mark_to_bars", lambda *a, **kw: {
        "ok": True, "touched": 0, "filled": 0, "expired": 0,
        "equity": 100000.0, "open": 0, "equity_updated": True})

    def broken_append(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(webui.paper_samples, "append_tick", broken_append)
    webui.paper_tick()
    assert "disk full" in webui.health()["last_paper_tick_sample_error"]

    # Next successful write clears the stale error without erasing the tick count.
    monkeypatch.setattr(webui.paper_samples, "append_tick",
                        lambda *a, **kw: {"seq": 1})
    webui.paper_tick()
    assert webui.health()["last_paper_tick_sample_error"] is None
    assert webui.health()["last_paper_tick_count"] == 2


def test_sample_summary_detects_broken_seq_and_invalid_json(tmp_path):
    import json
    import liquidity_desk.trading.paper_samples as ps

    path = tmp_path / "samples.jsonl"
    rec = lambda seq: {"seq": seq, "ticked_at": "2026-12-25T00:00:00+00:00",
                       "quality": {}, "mark": {}, "equity": 100000.0,
                       "auto_results": [], "auto_skipped": []}
    path.write_text("\n".join(json.dumps(r) for r in (rec(1), rec(2))), encoding="utf-8")
    ok = ps.summary(path=path)
    assert ok["integrity"]["ok"] is True and ok["integrity"]["seq_ok"] is True
    assert ok["ticks"] == 2

    path.write_text("\n".join([
        json.dumps(rec(1)), "{not json", json.dumps(rec(3))]), encoding="utf-8")
    bad = ps.summary(path=path)
    assert bad["integrity"]["ok"] is False
    assert bad["integrity"]["seq_ok"] is False
    assert bad["integrity"]["issue_count"] == 2
    assert bad["ticks"] == 2  # valid records still aggregated


def test_sample_summary_survives_malformed_fields(tmp_path):
    import json
    import liquidity_desk.trading.paper_samples as ps

    path = tmp_path / "samples.jsonl"
    records = [
        {"seq": 1, "ticked_at": "2026-12-25T00:00:00+00:00",
         "quality": ["bad"], "mark": {}, "equity": float("nan"),
         "auto_results": {"x": 1}, "auto_skipped": [], "signals": {}, "orders": {}},
        {"seq": 2, "ticked_at": "2026-12-25T01:00:00+00:00",
         "quality": {}, "mark": {}, "equity": 100000.0,
         "auto_results": [], "auto_skipped": [
             {"symbol": "EURUSD", "reason": "WAIT/NO TRADE", "features": "bad"}],
         "signals": ["bad"], "orders": [{"id": "o1", "status": "closed",
                                             "pnl_usd": float("nan")}]},
    ]
    path.write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
    out = ps.summary(path=path)
    assert out["ticks"] == 2
    assert out["equity_last"] == 100000.0
    assert out["equity_min"] == 100000.0
    assert out["auto_wait"] == 1
    assert out["latest_entry_points"]["EURUSD"]["state"] == "wait"
    assert "signal" not in out["latest_entry_points"]["EURUSD"]
    assert out["closed_trades"] == 1
    assert out["net_pnl_usd"] == 0.0
    assert out["integrity"]["ok"] is False
    assert out["integrity"]["issue_count"] >= 4


def test_account_exit_candles_admit_only_final_bars_from_fresh_snapshots(monkeypatch):
    now = int(time.time())
    slot = now // 900 * 900
    today = now // 86400 * 86400
    m15 = {"fetched_at": now, "candles": [
        {"time": slot - 1800, "open": 206.0, "high": 206.4, "low": 205.8, "close": 206.2},
        {"time": slot - 900, "open": 206.2, "high": 206.5, "low": 206.0, "close": 206.3},
        {"time": slot, "open": 206.3, "high": 206.6, "low": 206.1, "close": 206.4},
    ]}
    d1 = {"fetched_at": now, "candles": [
        {"time": today - 86400, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0},
        {"time": today, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0},
    ]}
    caches = {"15m": m15, "1d": d1}
    monkeypatch.setattr(webui, "_candles_peek",
                        lambda sym, interval, range_: caches.get(interval))
    account_candles, timeframes = webui._paper_account_candles(
        ["GBPUSD"], {}, {"GBPUSD": {"ok": False, "reason": "missing candles"}})
    assert timeframes["intraday"] == "15m" and timeframes["d1_breakout"] == "1d"
    assert [b["time"] for b in account_candles["intraday"]["GBPUSD"]] == [
        slot - 1800, slot - 900]
    assert [b["time"] for b in account_candles["d1_breakout"]["GBPUSD"]] == [
        today - 86400]
    assert account_candles["single_entry"] == {}


def test_account_exit_candles_fail_closed_on_stale_snapshot_and_use_archive(monkeypatch):
    from liquidity_desk.data import bar_archive
    now = int(time.time())
    slot = now // 900 * 900
    stale_at = now - webui.PAPER_MAX_BAR_AGE_S - 60
    stale = {"fetched_at": stale_at, "candles": [
        {"time": slot - 1800, "open": 206.0, "high": 206.4, "low": 205.8, "close": 206.2},
        {"time": slot - 900, "open": 206.2, "high": 206.5, "low": 206.0, "close": 206.3},
    ]}
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: stale)
    archived = {"time": slot - 900, "open": 206.2, "high": 206.5,
                "low": 206.0, "close": 206.3}
    bar_archive.archive_rows("GBPUSD", "15m", [archived], source="scanner:15m")
    account_candles, _ = webui._paper_account_candles(
        ["GBPUSD"], {}, {"GBPUSD": {"ok": False}})
    # Stale cache snapshot is ignored; only the scanner archive row is used.
    assert [b["time"] for b in account_candles["intraday"]["GBPUSD"]] == [slot - 900]
    # No fresh D1/H1-6mo snapshot -> D1 exits fail closed rather than guess.
    assert "GBPUSD" not in account_candles["d1_breakout"]


def test_daily_h1_fallback_requires_final_hour_in_snapshot(monkeypatch):
    day = 1_800_000_000 // 86400 * 86400
    fixed_now = day + 86400 + 600  # 00:10 UTC next day
    monkeypatch.setattr(webui.time, "time", lambda: fixed_now)
    base = {"open": 1.0, "high": 1.01, "low": 0.99, "close": 1.0}
    rows = [{"time": day + h * 3600, **base} for h in range(23)]
    partial = {"fetched_at": day + 23 * 3600 + 20 * 60, "candles": rows}
    caches = {"1h": partial}
    monkeypatch.setattr(webui, "_candles_peek",
                        lambda sym, interval, range_: caches.get(interval)
                        if range_ == "6mo" else None)
    account_candles, _ = webui._paper_account_candles(
        ["GBPUSD"], {}, {"GBPUSD": {"ok": False}})
    # 23:20 snapshot lacks the 23:00-24:00 H1 bar -> day D not admitted
    assert "GBPUSD" not in account_candles["d1_breakout"]
    full = {"fetched_at": day + 86400 + 60,
            "candles": rows + [{"time": day + 23 * 3600, **base}]}
    caches["1h"] = full
    account_candles, _ = webui._paper_account_candles(
        ["GBPUSD"], {}, {"GBPUSD": {"ok": False}})
    assert [b["time"] for b in account_candles["d1_breakout"]["GBPUSD"]] == [day]


def test_daily_h1_fallback_requires_expected_final_hour_bar(monkeypatch):
    # Monday 2027-01-18 UTC: forex session's expected final hour is 23:00
    day = 1_800_000_000 // 86400 * 86400 + 3 * 86400
    fixed_now = day + 86400 + 600
    monkeypatch.setattr(webui.time, "time", lambda: fixed_now)
    base = {"open": 1.0, "high": 1.01, "low": 0.99, "close": 1.0}
    rows = [{"time": day + h * 3600, **base} for h in range(23)]
    caches = {"1h": {"fetched_at": day + 86400 + 60, "candles": rows}}
    monkeypatch.setattr(webui, "_candles_peek",
                        lambda sym, interval, range_: caches.get(interval)
                        if range_ == "6mo" else None)
    account_candles, _ = webui._paper_account_candles(
        ["GBPUSD"], {}, {"GBPUSD": {"ok": False}})
    # Provider lag: 23:00 bar is missing even though fetched_at > midnight.
    assert "GBPUSD" not in account_candles["d1_breakout"]
    caches["1h"] = {"fetched_at": day + 86400 + 60,
                    "candles": rows + [{"time": day + 23 * 3600, **base}]}
    account_candles, _ = webui._paper_account_candles(
        ["GBPUSD"], {}, {"GBPUSD": {"ok": False}})
    assert [b["time"] for b in account_candles["d1_breakout"]["GBPUSD"]] == [day]


def test_daily_h1_fallback_uses_request_start_not_response_time(monkeypatch):
    day = 1_800_000_000 // 86400 * 86400 + 3 * 86400
    fixed_now = day + 86400 + 60
    monkeypatch.setattr(webui.time, "time", lambda: fixed_now)
    base = {"open": 1.0, "high": 1.01, "low": 0.99, "close": 1.0}
    rows = [{"time": day + h * 3600, **base} for h in range(24)]
    # Request started 23:59:50 and returned 00:00:20; the 23:00 bar was still
    # forming at request time even though its end <= response fetched_at.
    caches = {"1h": {"request_started_at": day + 23 * 3600 + 3590,
                     "fetched_at": day + 86400 + 20,
                     "candles": rows}}
    monkeypatch.setattr(webui, "_candles_peek",
                        lambda sym, interval, range_: caches.get(interval)
                        if range_ == "6mo" else None)
    account_candles, _ = webui._paper_account_candles(
        ["GBPUSD"], {}, {"GBPUSD": {"ok": False}})
    assert "GBPUSD" not in account_candles["d1_breakout"]
    caches["1h"] = {**caches["1h"], "request_started_at": day + 86400 + 1,
                    "fetched_at": day + 86400 + 30}
    account_candles, _ = webui._paper_account_candles(
        ["GBPUSD"], {}, {"GBPUSD": {"ok": False}})
    assert [b["time"] for b in account_candles["d1_breakout"]["GBPUSD"]] == [day]


def test_daily_h1_fallback_index_uses_actual_session_close(monkeypatch):
    import datetime as _dt
    day = int(_dt.datetime(2026, 1, 15, tzinfo=_dt.timezone.utc).timestamp())
    fixed_now = day + 86400 + 600
    monkeypatch.setattr(webui.time, "time", lambda: fixed_now)
    base = {"open": 1.0, "high": 1.01, "low": 0.99, "close": 1.0}
    # DAX winter session: Yahoo H1 bars 08:00..16:00 UTC (no 17:00 bar).
    rows = [{"time": day + h * 3600, **base} for h in range(8, 17)]
    cache = {"asset_class": "index", "provider": "yahoo",
             "fetched_at": day + 86400 + 60, "candles": rows}
    monkeypatch.setattr(webui, "_candles_peek",
                        lambda sym, interval, range_: cache
                        if range_ == "6mo" else None)
    account_candles, _ = webui._paper_account_candles(
        ["DAX"], {}, {"DAX": {"ok": False}})
    assert [b["time"] for b in account_candles["d1_breakout"]["DAX"]] == [day]
    # Missing the actual 16:00 final bar -> fail closed instead of partial day.
    cache["candles"] = rows[:-1]
    account_candles, _ = webui._paper_account_candles(
        ["DAX"], {}, {"DAX": {"ok": False}})
    assert "DAX" not in account_candles["d1_breakout"]
