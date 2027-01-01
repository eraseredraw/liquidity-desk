# -*- coding: utf-8 -*-
"""P0: OHLC hygiene, unified sessions, advice/indicator honesty, CLI guards,
telegram import/escaping, flat /api/health, missing-vs-corrupt samples, deps."""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.sessions as sessions  # noqa: E402
import liquidity_desk.data.providers as providers  # noqa: E402
import liquidity_desk.trading.strategy as strategy  # noqa: E402


def _daily_frame(n=120, start="2026-06-01", price=3500.0, bad_rows=()):
    idx = pd.date_range(start, periods=n, freq="D", tz="UTC")
    base = [price + i for i in range(n)]
    df = pd.DataFrame({
        "open": base, "high": [p + 5 for p in base],
        "low": [p - 5 for p in base], "close": [p + 1 for p in base],
        "volume": [1000] * n,
    }, index=idx)
    for pos, row in bad_rows:
        for col, val in row.items():
            df.iloc[pos, df.columns.get_loc(col)] = val
    return df


# --------------------------------------------------------------------- OHLC


def test_zero_bar_never_reaches_d1_range_fib_or_equilibrium(monkeypatch):
    d1 = _daily_frame(n=130)
    d1.iloc[-1] = [0.0, 0.0, 0.0, 3588.9, 1000]
    h1_idx = pd.date_range("2026-09-01", periods=400, freq="h", tz="UTC")
    h1 = pd.DataFrame({
        "open": [3500.0] * 400, "high": [3505.0] * 400,
        "low": [3495.0] * 400, "close": [3501.0] * 400,
        "volume": [10] * 400,
    }, index=h1_idx)

    def fetcher(symbol, interval, range_):
        if interval == "1d":
            return d1.copy()
        if interval == "1h":
            return h1.copy()
        return h1.iloc[:80].copy()

    monkeypatch.setattr(strategy, "fetch_candles", lambda *a, **k: h1)
    res = strategy.analyze_symbol("XAUUSD", "GC=F", fetcher=fetcher)
    assert res["d1_range"]["low"] > 0
    assert res["fib_swing"]["low"] > 0
    assert res["fib_swing"]["high"] > res["fib_swing"]["low"]
    assert abs(res["equilibrium"] - res["last_price"]) < res["last_price"] * 0.2
    assert all(v > 0 for v in res["fib"].values())


def test_providers_sanitize_drops_bad_bars_and_duplicates():
    df = pd.DataFrame({
        "open": [100.0, 100.0, 0.0, 101.0],
        "high": [102.0, 102.0, 0.0, 103.0],
        "low": [99.0, 99.0, 0.0, 100.0],
        "close": [101.0, 101.0, 3588.9, 102.0],
        "volume": [10, 10, 10, 10],
    }, index=pd.to_datetime(["2026-12-01", "2026-12-01", "2026-12-02",
                             "2026-12-03"], utc=True))
    now = dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc).timestamp()
    clean = providers.sanitize_ohlc(df, interval="1d", now=now)
    assert len(clean) == 2
    assert (clean[["open", "high", "low", "close"]] > 0).all().all()
    assert clean.index.is_unique


def test_providers_sanitize_drops_future_and_forming_daily_bar():
    now = dt.datetime(2026, 12, 5, 12, 0, tzinfo=dt.timezone.utc)
    idx = pd.date_range("2026-12-01", periods=6, freq="D", tz="UTC")
    df = pd.DataFrame({
        "open": [1.0] * 6, "high": [1.1] * 6, "low": [0.9] * 6,
        "close": [1.05] * 6, "volume": [1] * 6,
    }, index=idx)
    clean = providers.sanitize_ohlc(df, interval="1d", now=now.timestamp())
    assert list(clean.index.date) == [dt.date(2026, 12, 1), dt.date(2026, 12, 2),
                                      dt.date(2026, 12, 3), dt.date(2026, 12, 4)]


def test_providers_fetch_sanitizes_yahoo_instead_of_fallback(monkeypatch):
    providers._failures.clear()
    good = pd.DataFrame({
        "open": [1.0, 1.1, 1.2], "high": [1.2, 1.3, 1.4],
        "low": [0.9, 1.0, 1.1], "close": [1.05, 1.15, 1.25],
        "volume": [10, 10, 10],
    }, index=pd.date_range("2026-12-01", periods=3, tz="UTC"))
    dirty = good.copy()
    dirty.loc[pd.Timestamp("2026-12-02", tz="UTC")] = [0, 0, 0, 3588.9, 10]
    calls = []

    def yahoo(*_a):
        calls.append("yahoo")
        return dirty

    def kraken(*_a):
        calls.append("kraken")
        return good

    monkeypatch.setattr(providers, "load_config",
                        lambda: {"twelvedata_key": "YOUR_KEY", "finnhub_key": ""})
    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo)
    monkeypatch.setattr(providers, "kraken", kraken)
    out = providers.fetch("GC=F", "1h", "2mo")
    assert calls == ["yahoo"]
    assert out.attrs["provider"] == "yahoo"
    assert len(out) == 2 and float(out["low"].min()) > 0


def test_fetch_candles_yahoo_filters_zero_bar(monkeypatch):
    payload = {"chart": {"result": [{
        "timestamp": [1764547200, 1764633600, 1764720000],
        "indicators": {"quote": [{
            "open": [100.0, 0.0, 102.0], "high": [102.0, 0.0, 104.0],
            "low": [99.0, 0.0, 101.0], "close": [101.0, 3588.9, 103.0],
            "volume": [1, 1, 1],
        }]},
    }]}}

    class Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return payload

    monkeypatch.setattr(strategy.requests, "get", lambda *a, **k: Resp())
    df = strategy.fetch_candles_yahoo("GC=F", "1d", "6mo")
    assert len(df) == 2
    assert float(df["low"].min()) > 0
    assert (df["close"] < 200).all()


def test_closed_daily_drops_yesterday_zero_bar():
    from liquidity_desk.trading import d1_breakout
    idx = pd.date_range("2026-12-01", periods=30, freq="D", tz="UTC")
    df = pd.DataFrame({
        "open": [100.0] * 30, "high": [101.0] * 30,
        "low": [99.0] * 30, "close": [100.0] * 30, "volume": [1] * 30,
    }, index=idx)
    df.iloc[-1] = [0.0, 0.0, 0.0, 3588.9, 1]
    now = dt.datetime(2026, 12, 31, 12, tzinfo=dt.timezone.utc)
    bars = d1_breakout.closed_daily(df, now=now)
    assert len(bars) == 29
    assert float(bars["low"].min()) > 0
    assert bars.index[-1].date() == dt.date(2026, 12, 29)


# ----------------------------------------------------------------- sessions


def test_sessions_single_source_at_0428_utc():
    at = dt.datetime(2026, 12, 31, 4, 28, tzinfo=dt.timezone.utc)
    expected_kz = (True, "london_setup")
    assert sessions.kill_zone(at) == expected_kz
    assert strategy.in_kill_zone(at) == expected_kz
    assert strategy.KILL_ZONES_UTC is sessions.KILL_ZONES_UTC

    from liquidity_desk.trading import advice
    assert advice.session_label(at, "XAUUSD") == sessions.session_label(at, "XAUUSD")
    assert "Азия" in sessions.session_label(at, "XAUUSD")
    assert "Лондон-сетап" in sessions.kill_zone_label(expected_kz[1])

    import liquidity_desk.trading.indicator as indicator
    assert indicator._effective_kill_zone(
        {"kill_zone": True, "kill_zone_name": "london_setup", "utc_hour": 4},
        "XAUUSD") == (True, "london_setup")


def test_crypto_is_24_7():
    at = dt.datetime(2026, 12, 31, 4, 28, tzinfo=dt.timezone.utc)
    assert sessions.kill_zone(at, "BTCUSD") == (True, "24/7")
    assert "24/7" in sessions.session_label(at, "BTCUSD")
    assert sessions.is_crypto_symbol("BTC-USD") is True


# ------------------------------------------------------- advice / indicator


def _analysis(signal="neutral"):
    return {
        "symbol": "EURUSD", "last_price": 1.10,
        "trend_w1": "bullish", "trend_d1": "bullish",
        "trend_h4": "bullish", "trend_h1": "bullish", "confluence": True,
        "signal": signal, "params": strategy.SYMBOL_PARAMS["EURUSD"],
        "liquidity_pool_below": 1.0995, "liquidity_pool_above": 1.2,
        "h4_support": 1.09, "h4_resistance": 1.2,
        "nearest_support": 1.09, "nearest_resistance": 1.2,
        "equilibrium": 1.10, "atr_h1": 0.001, "rsi_h1": 50.0,
        "h1_ema200": 1.09, "h4_ema50": 1.085,
        "fib": {"0.382": 1.09}, "fib_swing": {"high": 1.2, "low": 1.0},
        "mtf_levels": {}, "tline_support": None, "tline_resistance": None,
        "tline_break": None, "tline_break_value": None,
    }


def _patch_advice(monkeypatch):
    from liquidity_desk.research import m5_sniper
    from liquidity_desk.trading import advice
    monkeypatch.setattr(advice, "atr_risk_factor", lambda sym, atr, update=True: (1.0, atr))
    monkeypatch.setattr(advice, "asian_range", lambda *a, **k: {"bias": "neutral"})
    monkeypatch.setattr(advice, "m5_break_of_structure",
                        lambda *a, **k: {"confirmed": False, "detail": "test"})
    monkeypatch.setattr(advice, "check_news_veto", None)
    monkeypatch.setattr(m5_sniper, "check", lambda *a, **k: None)
    monkeypatch.setattr(advice, "_symbol_is_tradable", lambda sym: True)
    return advice


def test_advice_neutral_never_says_strong_entry(monkeypatch):
    advice = _patch_advice(monkeypatch)
    bt_map = {"symbols": [{"symbol": "EURUSD", "trades_closed": 40,
                           "winrate": 28.6, "expectancy_r": 0.74}]}
    report = advice.build_advice(_analysis("neutral"), bt_map, {}, [], False)
    assert "СИЛЬНЫЙ ВХОД" not in report
    assert "Сигнал: NEUTRAL" in report
    assert "ЖДАТЬ" in report
    assert "бэктест слабый" not in report
    assert "нестабильный" in report


def test_advice_confidence_and_label_are_consistent(monkeypatch):
    advice = _patch_advice(monkeypatch)
    bt_map = {"symbols": [{"symbol": "EURUSD", "trades_closed": 40,
                           "winrate": 28.6, "expectancy_r": 0.74}]}
    report = advice.build_advice(_analysis("buy"), bt_map, {}, [], False)
    assert "Уверенность: НИЗКАЯ" in report
    assert "СИЛЬНЫЙ ВХОД" not in report
    assert "УМЕРЕННЫЙ ВХОД" in report


def test_advice_prints_multipliers_not_percent(monkeypatch):
    advice = _patch_advice(monkeypatch)
    report = advice.build_advice(_analysis("neutral"), {"symbols": []}, {}, [], False)
    assert "Параметры стратегии (множители, не проценты)" in report
    assert "зона входа 101.5%" not in report
    assert "SL 0.7%" not in report
    assert "×1.005" in report and "×0.998" in report


def test_indicator_gates_holdout_matches_holdout_ok(monkeypatch):
    import liquidity_desk.core.trading_gates as trading_gates
    import liquidity_desk.trading.indicator as indicator
    monkeypatch.setattr(trading_gates, "holdout_override", lambda sym: (True, "owner"))
    row = {
        "ok": True,
        "direction": {"direction": "short", "conviction": 3,
                      "trends": {"trend_w1": "bearish", "trend_d1": "bearish",
                                 "trend_h4": "bearish", "trend_h1": "bearish"}},
        "levels": {"price": 1.10, "engine_signal": "neutral", "entry": None,
                   "sl": None, "tp": None, "zone_above": 1.105, "zone_below": 1.09,
                   "atr_h1": 0.002, "rsi_h1": 50.0},
        "timing": {"veto": False, "kill_zone": True, "utc_hour": 9,
                   "kill_zone_name": "london"},
        "tier": "C", "validation": {"holdout_ok": False}, "dist_atr": 3.0,
        "blocking": [], "sentiment": {"bias": "neutral", "buy_pct": 50.0},
        "news": "нет новостей", "headlines": [], "event": {"status": "no_upcoming"},
    }
    out = indicator.score_symbol("EURUSD", row, None, {})
    assert out["holdout_ok"] == out["gates"]["holdout"] is True
    assert out["holdout_raw_ok"] is False and out["holdout_override"] is True

    monkeypatch.setattr(trading_gates, "holdout_override", lambda sym: None)
    out2 = indicator.score_symbol("EURUSD", row, None, {})
    assert out2["holdout_ok"] == out2["gates"]["holdout"] is False


def test_indicator_no_timing_bonus_outside_kill_zone():
    import liquidity_desk.trading.indicator as indicator
    row = {
        "ok": True,
        "direction": {"direction": "short", "conviction": 3,
                      "trends": {"trend_w1": "bearish", "trend_d1": "bearish",
                                 "trend_h4": "bearish", "trend_h1": "bearish"}},
        "levels": {"price": 1.10, "engine_signal": "neutral", "entry": None,
                   "sl": None, "tp": None, "zone_above": 1.105, "zone_below": 1.09,
                   "atr_h1": 0.002, "rsi_h1": 50.0},
        "timing": {"veto": False, "kill_zone": True, "utc_hour": 10,
                   "kill_zone_name": "london"},
        "tier": "C", "validation": {"holdout_ok": False}, "dist_atr": 3.0,
        "blocking": [], "sentiment": {"bias": "neutral", "buy_pct": 50.0},
        "news": "нет новостей", "headlines": [], "event": {"status": "no_upcoming"},
    }
    out = indicator.score_symbol("EURUSD", row, None, {})
    assert out["components"]["timing"]["value"] == 3.0
    assert out["gates"]["kill_zone"] is False


# ------------------------------------------------------------------ CLI


def test_backtest_help_does_not_touch_reports_or_network():
    reports = ROOT / "reports"
    before = {p.name: p.stat().st_mtime_ns for p in reports.iterdir() if p.is_file()}
    env = dict(os.environ)
    for mod in ("liquidity_desk.research.backtest", "liquidity_desk.research.grid_backtest"):
        proc = subprocess.run([sys.executable, "-m", mod, "--help"],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, proc.stderr
        assert "usage:" in proc.stdout
        assert "--dry-run" in proc.stdout and "--out" in proc.stdout
    after = {p.name: p.stat().st_mtime_ns for p in reports.iterdir() if p.is_file()}
    assert before == after


def test_backtest_refuses_overwrite_without_write_force(tmp_path, monkeypatch):
    import liquidity_desk.research.backtest as bt
    import liquidity_desk.research.grid_backtest as gb
    monkeypatch.setattr(bt, "YAHOO_SYMBOLS", {})
    monkeypatch.setattr(bt, "HERE", tmp_path)
    monkeypatch.setattr(gb, "YAHOO_SYMBOLS", {})
    monkeypatch.setattr(gb, "HERE", tmp_path)
    reports = tmp_path / "reports"
    reports.mkdir()
    canon_bt = reports / "backtest_stats.json"
    canon_gb = reports / "backtest_grid.json"
    canon_bt.write_text('{"keep": true}', encoding="utf-8")
    canon_gb.write_text('{"keep": true}', encoding="utf-8")

    assert bt.main(["--dry-run", "--write"]) == 0
    assert bt.main(["--write"]) == 2
    assert canon_bt.read_text(encoding="utf-8") == '{"keep": true}'
    assert bt.main(["--write", "--force"]) == 0
    assert "keep" not in canon_bt.read_text(encoding="utf-8")
    assert bt.main([]) == 0
    assert (reports / "_draft" / "backtest_stats.json").is_file()

    assert gb.main(["--dry-run", "--write"]) == 0
    assert gb.main(["--write"]) == 2
    assert canon_gb.read_text(encoding="utf-8") == '{"keep": true}'
    assert gb.main(["--write", "--force"]) == 0
    assert gb.main([]) == 0
    assert (reports / "_draft" / "backtest_grid.json").is_file()


# -------------------------------------------------------------- telegram


def test_telegram_bot_imports_without_token():
    env = dict(os.environ)
    env.pop("TELEGRAM_BOT_TOKEN", None)
    env.pop("TELEGRAM_CHAT_ID", None)
    proc = subprocess.run(
        [sys.executable, "-c", "import liquidity_desk.trading.telegram_bot as b; print(b.TOKEN)"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr


def test_telegram_alert_escapes_html_and_uses_symbol_decimals(monkeypatch):
    import liquidity_desk.trading.telegram_alert as ta
    sent = []
    monkeypatch.setattr(ta, "send", lambda msg: sent.append(msg) or True)
    ta.alert_zone("XAUUSD", 3600.126, "<script>&zone", "buy", 60)
    assert "&lt;script&gt;&amp;zone" in sent[0]
    assert "<script>" not in sent[0]
    assert "3600.13" in sent[0]
    ta.alert_signal_change("USDJPY", "neutral", "buy", 150.12345)
    assert "150.123" in sent[1] and "150.1234" not in sent[1]
    ta.alert_d1_entry("BTCUSD", "buy", 87363.75, 85000.4, 95000.9, 4, "2026-12-30")
    assert "87364" in sent[2]
    ta.alert_m5_entry("GBPJPY", "sell", 206.6123, 207.1234, 205.5, 2.0, "<kz>")
    assert "206.612" in sent[3] and "&lt;kz&gt;" in sent[3]


def test_alerts_test_command_typo_fixed():
    src = (ROOT / "liquidity_desk/trading/alerts.py").read_text(encoding="utf-8")
    assert "канал проверен, alerts работают." in src
    assert "проверен,alerts" not in src


# -------------------------------------------------------- health / samples


def test_health_feeds_are_flat_and_provider_has_code_and_label(monkeypatch):
    import liquidity_desk.data.thesis as thesis
    import liquidity_desk.webui as webui
    monkeypatch.setattr(thesis, "pick_source",
                        lambda: (None, "Yahoo Finance (test)", 1, lambda y: "exact"))
    data = webui.health()
    feeds = data["feeds"]
    assert "feeds" not in feeds
    assert {"thesis", "yahoo", "calendar", "news", "alerts", "ok",
            "signals", "services"} <= set(feeds)
    assert data["provider"] == "yahoo"
    assert data["provider_label"] == "Yahoo Finance (test)"


def test_paper_samples_distinguish_missing_from_corrupt(tmp_path):
    from liquidity_desk.trading import paper_samples
    missing = paper_samples.summary(path=tmp_path / "nope.jsonl")
    assert missing["exists"] is False
    assert missing["integrity"]["ok"] is True
    assert missing["integrity"]["missing"] is True
    assert missing["integrity"]["issues"] == []

    broken = tmp_path / "broken.jsonl"
    broken.write_text("{not json\n", encoding="utf-8")
    corrupt = paper_samples.summary(path=broken)
    assert corrupt["exists"] is True
    assert corrupt["integrity"]["ok"] is False
    assert any("invalid JSON" in i for i in corrupt["integrity"]["issues"])
    assert not any("FileNotFoundError" in i for i in corrupt["integrity"]["issues"])


def test_paper_samples_audit_cli_missing_vs_corrupt(tmp_path):
    script = ROOT / "scripts" / "paper_samples_audit.py"
    missing = subprocess.run(
        [sys.executable, str(script), str(tmp_path / "nope.jsonl")],
        cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert missing.returncode == 0, missing.stderr
    assert "ещё не создан" in missing.stdout
    broken = tmp_path / "broken.jsonl"
    broken.write_text("{not json\n", encoding="utf-8")
    corrupt = subprocess.run(
        [sys.executable, str(script), str(broken)],
        cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert corrupt.returncode == 1
    assert "AUDIT FAILED" in corrupt.stderr


# -------------------------------------------------------------- deps/doctor


def test_dependencies_declare_numpy_and_optional_matplotlib():
    req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "numpy" in req
    assert "matplotlib" in req
    py = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "numpy>=1.26" in py
    assert "[project.optional-dependencies]" in py
    assert "matplotlib>=3.8" in py


def test_doctor_checks_real_imports_and_optional_matplotlib():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/doctor.py"), "--json", "--port", "9"],
        cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    checks = {c["id"]: c for c in data["checks"]}
    assert "all required imports work" in checks["dependencies"]["detail"]
    assert checks["dependencies"]["status"] == "ok"
    assert "optional_dependencies" in checks
    assert "matplotlib" in checks["optional_dependencies"]["detail"]
