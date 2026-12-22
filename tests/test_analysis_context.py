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
