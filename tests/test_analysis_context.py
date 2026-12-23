"""A: один анализ вселенной на обращение и один packs снимок."""

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.analysis_context as ac  # noqa: E402
import liquidity_desk.trading.strategy as strategy  # noqa: E402
import liquidity_desk.data.thesis as thesis  # noqa: E402
import liquidity_desk.llm.verdict as verdict  # noqa: E402
import liquidity_desk.core.verdict_log as verdict_log  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    ac.reset_request_context()
    monkeypatch.setattr(verdict_log, "LOG_FILE", tmp_path / "verdict_journal.json")
    yield
    ac.reset_request_context()


def sample_thesis():
    return {
        "generated": "2026-12-08T21:58:00+00:00",
        "source": "test feed",
        "symbols": {
            "EURUSD": {
                "ok": True,
                "engine_signal": "neutral",
                "levels": {"price": 1.087, "engine_signal": "neutral", "rsi_h1": 52.7,
                           "atr_h1": 0.001, "zone_below": 1.079, "zone_above": 1.099,
                           "support": 1.079, "resistance": 1.099},
                "direction": {"direction": "short", "conviction": 3,
                              "trends": {"trend_d1": "bearish", "trend_h4": "bearish"}},
                "timing": {"veto": False}, "validation": {"holdout_ok": False},
            },
            "BTCUSD": {
                "ok": True,
                "levels": {"price": 47000.0, "atr_h1": 500.0},
                "direction": {"direction": "short", "conviction": 3, "trends": {}},
                "timing": {"veto": True}, "validation": {},
            },
        },
    }


def test_context_builds_one_thesis_and_one_snapshot(monkeypatch):
    calls = {"collect": 0, "snapshot": 0}
    th = sample_thesis()
    monkeypatch.setattr(thesis, "collect", lambda force=False: (
        calls.__setitem__("collect", calls["collect"] + 1) or th))
    real_pack = verdict.market_snapshot
    monkeypatch.setattr(verdict, "market_snapshot", lambda t: (
        calls.__setitem__("snapshot", calls["snapshot"] + 1) or real_pack(t)))

    ctx = ac.AnalysisContext.build(force=True)
    assert calls == {"collect": 1, "snapshot": 1}
    assert ctx.calls == {"collect": 1, "market_snapshot": 1}
    assert ctx.generated == th["generated"]
    assert set(ctx.symbols) == {"EURUSD", "BTCUSD"}
    assert len(ctx.snapshot_sha256) == 64
    # повторное чтение из того же контекста не считает заново
    assert set(ctx.symbols) == {"EURUSD", "BTCUSD"}
    assert calls == {"collect": 1, "snapshot": 1}


def test_webui_thesis_and_verdict_reuse_one_collection_in_cycle(monkeypatch):
    th = sample_thesis()
    calls = {"collect": 0, "verdict": 0}
    monkeypatch.setattr(thesis, "collect", lambda force=False: (
        calls.__setitem__("collect", calls["collect"] + 1) or th))
    monkeypatch.setattr(verdict, "get_verdict", lambda t, force=False: (
        calls.__setitem__("verdict", calls["verdict"] + 1) or {"ok": True, "symbols": {}}))
    first = webui.thesis_api()
    second = webui.thesis_api()
    vd = webui.verdict_api()
    assert first == second == th
    assert vd["ok"] is True
    assert calls == {"collect": 1, "verdict": 1}


def test_refresh_rebuilds_context_once(monkeypatch):
    th = sample_thesis()
    calls = {"collect": 0}
    monkeypatch.setattr(thesis, "collect", lambda force=False: (
        calls.__setitem__("collect", calls["collect"] + 1) or th))
    webui.thesis_api()
    webui.thesis_api(refresh=True)
    webui.thesis_api()
    assert calls["collect"] == 2


def test_agent_loop_passes_cached_analysis_to_strategy_checks(monkeypatch):
    import liquidity_desk.trading.agent_loop as agent_loop
    import liquidity_desk.trading.strategy_registry as registry

    captured = {}

    def fake_zone(yahoo_symbol, sym, cfg, _analysis=None):
        captured["analysis"] = _analysis
        return None

    monkeypatch.setitem(registry.STRATEGIES, "zone", {
        "id": "zone", "name": "zone", "check": fake_zone,
        "defaults": {}, "enabled": True})
    cached = [{"symbol": "EURUSD", "last_price": 1.08}]
    agent_loop.run_loop(
        "EURUSD", "EURUSD=X",
        {"zone": {"enabled": True}, "m5": {"enabled": False},
         "fxssi": {"enabled": False}, "_analysis": cached},
        trace=False)
    assert captured["analysis"] == cached


def test_analysis_for_symbol_never_calls_analyze_symbol_again(monkeypatch):
    th = sample_thesis()
    calls = []
    monkeypatch.setattr(thesis, "collect", lambda force=False: th)
    monkeypatch.setattr(strategy, "analyze_symbol", lambda *a, **k: calls.append(a))
    ctx = ac.AnalysisContext.build(force=True)
    row = ctx.analysis_for("EURUSD")[0]
    assert row["symbol"] == "EURUSD"
    assert row["last_price"] == 1.087
    assert calls == []


def test_document_minimum_two_bar_requests_per_symbol():
    """1d/6mo + 1h/2mo; H4/W1 ресемплируются, без третьего запроса."""
    # Документированный минимум strategy.analyze_symbol: уникальные TФ-ленты
    # 1d/6mo, 1h/2mo, 5m/1mo, 15m/60d, 1wk/2y (H4/W1 ресемплируются из
    # дневной/часовой, 30m из 15m). Главное — НЕ ×2–3: каждая лента ровно один
    # раз. Раньше analyze_all по символу вызывался 2–3 раза и давал 10–15 запросов.
    calls = []

    def fetcher(symbol, interval, range_):
        calls.append((symbol, interval, range_))
        key = (interval, range_)
        if key == ("1d", "6mo"):
            return pd.DataFrame(
                {"open": [100 + i for i in range(260)],
                 "high": [101 + i for i in range(260)],
                 "low": [99 + i for i in range(260)],
                 "close": [100 + i for i in range(260)],
                 "volume": [1] * 260},
                index=pd.date_range("2025-11-01", periods=260, freq="D", tz="UTC"))
        if key == ("1h", "2mo"):
            return pd.DataFrame(
                {"open": [100.0] * 1500, "high": [101.0] * 1500,
                 "low": [99.0] * 1500, "close": [100.5] * 1500,
                 "volume": [1] * 1500},
                index=pd.date_range("2025-12-01", periods=1500, freq="h", tz="UTC"))
        n = 200
        return pd.DataFrame(
            {"open": [100.0] * n, "high": [101.0] * n,
             "low": [99.0] * n, "close": [100.5] * n,
             "volume": [1] * n},
            index=pd.date_range("2025-12-01", periods=n, freq=interval, tz="UTC"))

    strategy.analyze_symbol("EURUSD", "EURUSD=X", fetcher=fetcher)
    assert len(calls) == len(set(calls)), f"дублирующий запрос: {calls}"
    assert set(calls) == {
        ("EURUSD=X", "1d", "6mo"), ("EURUSD=X", "1h", "2mo"),
        ("EURUSD=X", "5m", "1mo"), ("EURUSD=X", "15m", "60d"),
        ("EURUSD=X", "1wk", "2y"),
    }


def _full_analysis():
    return {
        "symbol": "EURUSD", "last_price": 1.087, "params": strategy.SYMBOL_PARAMS["EURUSD"],
        "trend_w1": "bullish", "trend_d1": "bullish", "trend_h4": "bullish", "trend_h1": "bullish",
        "h1_ema200": 1.085, "h4_ema50": 1.083,
        "h4_support": 1.075, "h4_resistance": 1.105,
        "nearest_support": 1.079, "nearest_resistance": 1.099,
        "liquidity_pool_below": 1.079, "liquidity_pool_above": 1.099,
        "equilibrium": 1.089, "d1_range": {"high": 1.1, "low": 1.078},
        "fib": {"0.382": 1.092, "0.5": 1.089, "0.618": 1.086},
        "fib_swing": {"high": 1.1, "low": 1.078},
        "mtf_levels": {"m15": [1.088], "h4": [1.099, 1.075]},
        "tline_support": 1.08, "tline_resistance": 1.095,
        "tline_break": "bullish", "tline_break_value": 1.09,
        "rsi_h1": 55.0, "atr_h1": 0.0012, "volume_z_d1": 1.2, "confluence": True,
    }


ADVICE_REQUIRED_KEYS = {
    "atr_h1", "confluence", "equilibrium", "fib", "fib_swing", "h1_ema200",
    "h4_ema50", "h4_resistance", "h4_support", "last_price",
    "liquidity_pool_above", "liquidity_pool_below", "mtf_levels",
    "nearest_resistance", "nearest_support", "params", "rsi_h1", "signal",
    "symbol", "tline_break", "tline_break_value", "tline_resistance",
    "tline_support", "trend_d1", "trend_h1", "trend_h4",
}


def test_thesis_levels_and_analysis_for_keep_full_strategy_contract():
    """Regression: thesis._levels dropped fields and analysis_for omitted
    confluence/fib/fib_swing/mtf_levels/tline_* -> advice.build_advice crashed
    with KeyError('confluence') on every CLI/Telegram /advice run."""
    ana = _full_analysis()
    lv = thesis._levels(ana)
    for key in ("h1_ema200", "h4_ema50", "h4_support", "h4_resistance",
                "fib_swing", "tline_support", "tline_resistance",
                "tline_break", "tline_break_value", "confluence"):
        assert lv[key] == ana[key], key
    th = {"generated": "2026-12-08T21:58:00+00:00", "source": "test",
          "symbols": {"EURUSD": {"ok": True, "levels": lv,
                                 "direction": thesis._direction(ana),
                                 "params": ana["params"]}}}
    ctx = ac.AnalysisContext(thesis=th, snapshot={"symbols": {}}, snapshot_sha256="0" * 64)
    row = ctx.analysis_for("EURUSD")[0]
    assert ADVICE_REQUIRED_KEYS <= set(row)
    assert row["confluence"] is True
    assert row["h4_resistance"] == 1.105 and row["h4_support"] == 1.075
    assert row["nearest_resistance"] == 1.099 and row["nearest_support"] == 1.079
    assert row["mtf_levels"] == {"m15": [1.088], "h4": [1.099, 1.075]}
    assert row["fib_swing"] == {"high": 1.1, "low": 1.078}
    assert row["fib"] == ana["fib"]
    assert row["tline_break"] == "bullish" and row["tline_break_value"] == 1.09


def test_analysis_for_legacy_cache_has_complete_advice_contract():
    """Warm thesis_cache.json from before the fix lacks new fields: fallback
    must still expose every key build_advice reads (and derive confluence)."""
    ctx = ac.AnalysisContext(thesis=sample_thesis(), snapshot={"symbols": {}},
                             snapshot_sha256="0" * 64)
    row = ctx.analysis_for("EURUSD")[0]
    assert ADVICE_REQUIRED_KEYS <= set(row)
    assert row["confluence"] is False  # no trend_h1 in legacy fixture
    assert row["h4_resistance"] == 1.099 and row["h4_support"] == 1.079
    assert row["fib_swing"] == {} and row["mtf_levels"] is None


def test_build_advice_accepts_analysis_for_row(monkeypatch):
    from liquidity_desk.research import m5_sniper
    from liquidity_desk.trading import advice

    ana = _full_analysis()
    lv = thesis._levels(ana)
    th = {"generated": "2026-12-08T21:58:00+00:00", "source": "test",
          "symbols": {"EURUSD": {"ok": True, "levels": lv,
                                 "direction": thesis._direction(ana),
                                 "params": ana["params"]}}}
    ctx = ac.AnalysisContext(thesis=th, snapshot={"symbols": {}}, snapshot_sha256="0" * 64)
    row = ctx.analysis_for("EURUSD")[0]
    monkeypatch.setattr(advice, "atr_risk_factor", lambda sym, atr, update=True: (1.0, atr))
    monkeypatch.setattr(advice, "asian_range", lambda *a, **k: {"bias": "neutral"})
    monkeypatch.setattr(advice, "m5_break_of_structure",
                        lambda *a, **k: {"confirmed": False, "detail": "test"})
    monkeypatch.setattr(advice, "check_news_veto", None)
    monkeypatch.setattr(m5_sniper, "check", lambda *a, **k: None)
    report = advice.build_advice(row, {"symbols": []}, {}, [], False, 1000.0)
    assert report.startswith("# ADVICE EURUSD")
    assert "confluence=" in report
    assert "Фибо (свинг 1.1/1.078): 0.382: 1.092" in report
    assert "H1 EMA200: 1.085 | H4 EMA50: 1.083" in report
    assert "Уровни по таймфреймам" in report
