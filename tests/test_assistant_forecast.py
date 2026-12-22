"""B: обязательный содержательный предикт после каждого анализа."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.analysis_context as ac  # noqa: E402
import liquidity_desk.llm.assistant_forecast as af  # noqa: E402
import liquidity_desk.llm.verdict as verdict  # noqa: E402
import liquidity_desk.core.verdict_log as vl  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(vl, "LOG_FILE", tmp_path / "verdict_journal.json")
    ac.reset_request_context()
    yield
    ac.reset_request_context()


def sample_thesis():
    return {
        "generated": "2026-12-08T21:58:00+00:00",
        "source": "test feed",
        "calendar": {"status": "ok", "uncovered": ["BTCUSD"]},
        "breadth": {"long": ["DAX"], "short": ["EURUSD"], "none": ["BTCUSD"]},
        "symbols": {
            "EURUSD": {
                "ok": True, "engine_signal": "neutral",
                "levels": {"price": 1.087, "engine_signal": "neutral", "rsi_h1": 52.7,
                           "atr_h1": 0.001, "zone_below": 1.079, "zone_above": 1.099,
                           "support": 1.079, "resistance": 1.099},
                "direction": {"direction": "short", "conviction": 3,
                              "trends": {"trend_w1": "bearish", "trend_d1": "bearish",
                                         "trend_h4": "bearish", "trend_h1": "bearish"}},
                "timing": {"veto": False}, "validation": {"holdout_ok": False},
                "backtest": {"holdout_ok": False},
            },
            "BTCUSD": {
                "ok": True,
                "levels": {"price": 47000.0, "atr_h1": 500.0},
                "direction": {"direction": "short", "conviction": 3, "trends": {}},
                "timing": {"veto": True,
                           "veto_reason": "economic-calendar coverage unknown"},
                "validation": {}, "backtest": None,
            },
        },
    }


def make_ctx(monkeypatch, override=None, force=True):
    th = override or sample_thesis()
    monkeypatch.setattr("liquidity_desk.data.thesis.collect", lambda force=False: th)
    return ac.AnalysisContext.build(force=force)


def test_forecast_is_substantive_and_skip_stays_skip(monkeypatch):
    ctx = make_ctx(monkeypatch)
    forecast = af.build_forecast(ctx)
    eu = forecast["symbols"]["EURUSD"]
    assert eu["bias"] == "short"  # из direction снимка, не захардкожено
    assert sum(eu["scenario_probabilities"].values()) == 100
    assert all(isinstance(v, int) for v in eu["scenario_probabilities"].values())
    assert len(eu["reversal_zones"]) >= 1
    candidates = {(c["basis"], c["level"]) for c in ctx.snapshot["symbols"]["EURUSD"]["candidate_reversal_levels"]}
    assert all((z["basis"], z["level"]) in candidates for z in eu["reversal_zones"])
    btc = forecast["symbols"]["BTCUSD"]
    assert btc["verdict"] == "skip" and btc["bias"] == "none"
    assert btc["scenario_probabilities"] is None and btc["reversal_zones"] == []


def test_two_runs_same_snapshot_are_one_record(monkeypatch):
    ctx = make_ctx(monkeypatch)
    first = af.record_for_context(ctx, entrypoint="webui")
    second = af.record_for_context(ctx, entrypoint="sentinel")
    assert first["id"] == second["id"]
    assert vl.list_records()["assistant_count"] == 1
    stored = vl.get_record(first["id"])
    assert set(stored["confirmed_entrypoints"]) == {"webui", "sentinel"}
    assert stored["last_confirmed_at"] >= stored["created_at"]


def test_new_snapshot_creates_new_record(monkeypatch):
    first_ctx = make_ctx(monkeypatch)
    af.record_for_context(first_ctx, entrypoint="webui")
    changed = sample_thesis()
    changed["generated"] = "2026-12-08T22:58:00+00:00"
    changed["symbols"]["EURUSD"]["levels"]["price"] = 1.089
    second_ctx = make_ctx(monkeypatch, override=changed)
    second = af.record_for_context(second_ctx, entrypoint="webui")
    assert second["id"] != first_ctx.snapshot_sha256[:0] + ""  # простое сравнение ниже
    assert vl.list_records()["assistant_count"] == 2
    assert vl.get_record(second["id"])["market_snapshot_sha256"] != vl.get_record(
        af.record_for_context(first_ctx, entrypoint="webui")["id"])["market_snapshot_sha256"]


def test_every_webui_entrypoint_records_once(monkeypatch):
    import liquidity_desk.webui as webui
    make_ctx(monkeypatch)
    assert vl.list_records()["assistant_count"] == 0
    monkeypatch.setattr(verdict, "get_verdict", lambda t, force=False: {"ok": True, "symbols": {}})
    webui.thesis_api()
    webui.verdict_api()
    webui.analysis("EURUSD")
    assert vl.list_records()["assistant_count"] == 1
    assert set(vl.get_record(vl.list_records()["records"][0]["id"])["confirmed_entrypoints"]) == {"webui"}


def test_sentinel_and_advice_entrypoints_record(monkeypatch, tmp_path):
    import liquidity_desk.core.signals_log as signals_log
    import liquidity_desk.trading.sentinel as sentinel
    ctx = make_ctx(monkeypatch)
    monkeypatch.setattr(sentinel, "run_loop", lambda *a, **k: {
        "strategies_run": [], "signals": {}, "stop_reason": "test", "trace": [], "evaluations": []})
    # Автозапись signals_log/state/log не должна трогать боевые var/ при тесте.
    monkeypatch.setattr(signals_log, "LOG_FILE", tmp_path / "signals_log.json")
    monkeypatch.setattr(sentinel, "STATE", tmp_path / "sentinel_state.json")
    monkeypatch.setattr(sentinel, "log", lambda _msg: None)
    sentinel.check({"symbols": ["EURUSD"], "alerts_dir": str(tmp_path / "alerts")})
    assert vl.list_records()["assistant_count"] == 1
    rec = vl.list_records()["records"][0]
    assert rec["entrypoint"] == "sentinel"
    assert "EURUSD" in rec["symbols"]


def _zones_from(candidates, price=205.97, direction="short", trends=None):
    market = {"price": price, "candidate_reversal_levels": candidates,
              "direction": direction, "trends": trends or {}}
    return af._zones(market)


def test_zones_include_structural_and_nearest_m15_both_sides():
    # The 205.90 M15 reversal the user watches must appear alongside the
    # structural zone; the old selector ignored mtf.m15 entirely.
    candidates = [
        {"basis": "price", "level": 205.97},
        {"basis": "zone_below", "level": 205.441},
        {"basis": "zone_above", "level": 209.488},
        {"basis": "mtf.m15", "level": 205.892},
        {"basis": "mtf.m15", "level": 206.669},
    ]
    zones = _zones_from(candidates)
    pairs = [(z["basis"], z["level"]) for z in zones]
    assert ("zone_below", 205.441) in pairs
    assert ("zone_above", 209.488) in pairs
    assert ("mtf.m15", 205.892) in pairs
    assert ("mtf.m15", 206.669) in pairs
    assert all((z["basis"], z["level"]) in {(c["basis"], c["level"]) for c in candidates}
               for z in zones)
    assert len(pairs) == len(set(pairs))  # no duplicates
    by_level = {z["level"]: z["direction_after_touch"] for z in zones}
    assert by_level[205.441] == "up" and by_level[205.892] == "up"
    assert by_level[209.488] == "down" and by_level[206.669] == "down"


def test_zones_include_all_m15_levels_not_only_nearest():
    # Live snapshot 2026-12-22T11:43: price 206.647, BOTH M15 levels sit
    # below price. The nearest-only rule picked 206.638 and silently dropped
    # 205.89 — the very 205.90 reversal the user complained about.
    candidates = [
        {"basis": "price", "level": 206.647},
        {"basis": "zone_below", "level": 205.441},
        {"basis": "zone_above", "level": 209.488},
        {"basis": "mtf.m15", "level": 206.638},
        {"basis": "mtf.m15", "level": 205.89},
    ]
    zones = _zones_from(candidates, price=206.647)
    pairs = [(z["basis"], z["level"]) for z in zones]
    assert ("mtf.m15", 205.89) in pairs      # must not be hidden by 206.638
    assert ("mtf.m15", 206.638) in pairs
    assert ("zone_below", 205.441) in pairs and ("zone_above", 209.488) in pairs
    assert len(pairs) == len(set(pairs))
    by_level = {z["level"]: z["direction_after_touch"] for z in zones}
    assert by_level[205.89] == "up" and by_level[206.638] == "up"


def test_zones_skip_m15_level_at_current_price():
    candidates = [
        {"basis": "price", "level": 206.0},
        {"basis": "zone_below", "level": 205.441},
        {"basis": "zone_above", "level": 209.488},
        {"basis": "mtf.m15", "level": 206.0},
    ]
    zones = _zones_from(candidates, price=206.0)
    assert all(z["level"] != 206.0 or z["basis"] != "mtf.m15" for z in zones)


def test_grade_assistant_tests_are_unchanged():
    from liquidity_desk.core.verdict_log import (ZONE_POST_TOUCH_BARS, ZONE_BAND_ATR,
                             SCENARIO_SIGMA_ATR, MIN_ZONE_BARS, SETTLE_GRACE_HOURS)
    assert (ZONE_POST_TOUCH_BARS, ZONE_BAND_ATR, SCENARIO_SIGMA_ATR,
            MIN_ZONE_BARS, SETTLE_GRACE_HOURS) == (6, 0.5, 0.5, 24, 6)
