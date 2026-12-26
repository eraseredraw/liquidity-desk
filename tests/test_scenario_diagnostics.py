"""Deterministic tests for explicit bull/bear/neutral scenario diagnostics."""

import sys
from pathlib import Path


ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.analysis_context as ac  # noqa: E402
import liquidity_desk.core.scenario_diagnostics as sd  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


def _context():
    thesis = {
        "generated": "2026-12-23T14:00:00+00:00",
        "symbols": {
            "GBPJPY": {
                "ok": True, "tradable": True,
                "direction": {
                    "direction": "long", "conviction": 3,
                    "trends": {"trend_w1": "bullish", "trend_d1": "bullish",
                               "trend_h4": "bullish", "trend_h1": "bullish"},
                    "reasons": ["W1/D1/H4 совпадают"], "risks": ["календарь в 15:00"],
                },
                "levels": {"price": 206.0, "support": 204.0, "resistance": 209.0,
                           "zone_below": 205.5, "zone_above": 209.5,
                           "equilibrium": 206.5, "dist_atr": 1.1},
                "timing": {"kill_zone": False, "veto": False},
                "quality": {"issues": []},
                "sentiment": {"retail": "short"},
                "dist_atr": 1.1,
            },
            "EURUSD": {
                "ok": True, "tradable": False, "blocking": True,
                "stale": True,
                "direction": {
                    "direction": "short", "conviction": 0,
                    "trends": {"trend_w1": "bullish", "trend_d1": "bearish",
                               "trend_h4": "bullish", "trend_h1": "bearish"},
                    "reasons": ["D1 медвежий"], "risks": ["W1 бычий"],
                },
                "levels": {"price": 1.10, "support": 1.095, "resistance": 1.105,
                           "zone_below": 1.094, "zone_above": 1.106},
                "timing": {"kill_zone": True, "veto": True,
                           "veto_reason": "high impact news"},
                "quality": {"issues": ["свежий снимок не подтверждён"]},
            },
            "USDJPY": {
                "ok": False,
                "direction": {"direction": "none", "trends": {}},
                "levels": {},
                "quality": {"issues": ["свечи не получены"]},
            },
        },
    }
    snapshot = {
        "market_meta": {"candle_finality": "unknown_from_provider",
                        "generated": thesis["generated"]},
        "symbols": {
            "GBPJPY": {"symbol": "GBPJPY", "ok": True, "price": 206.0,
                       "direction": "long", "support": 204.0, "resistance": 209.0,
                       "zone_below": 205.5, "zone_above": 209.5,
                       "data_quality": []},
            "EURUSD": {"symbol": "EURUSD", "ok": True, "direction": "short",
                       "support": 1.095, "resistance": 1.105,
                       "data_quality": ["свежий снимок не подтверждён"]},
            "USDJPY": {"symbol": "USDJPY", "ok": False},
        },
    }
    analysis = {
        "GBPJPY": [{"symbol": "GBPJPY", "confluence": 4,
                    "trend_w1": "bullish", "trend_d1": "bullish",
                    "trend_h4": "bullish", "trend_h1": "bullish"}],
        "EURUSD": [{"symbol": "EURUSD", "confluence": 1,
                    "trend_w1": "bullish", "trend_d1": "bearish",
                    "trend_h4": "bullish", "trend_h1": "bearish"}],
    }

    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.thesis = thesis
    ctx.snapshot = snapshot
    ctx.snapshot_sha256 = "abc123"
    ctx.analysis_for = lambda sym: analysis.get(sym)
    return ctx


def test_scenarios_grounded_in_evidence_with_concrete_invalidation():
    ctx = _context()
    out = sd.build_scenario_diagnostics(ctx)
    assert out["diagnostic_only"] is True
    assert out["production_change_allowed"] is False
    assert out["signal_from_features_used"] is False
    assert out["not_calibrated_probability"] is True
    assert out["snapshot_sha256"] == "abc123"
    assert set(out["summary"]["by_selection"]) == {"bull", "wait"}
    assert out["summary"]["insufficient_data"] == ["USDJPY"]

    gbp = out["symbols"]["GBPJPY"]
    assert gbp["selected_scenario"] == "bull"
    assert set(gbp["scenarios"]) == {"bull", "bear", "neutral"}
    assert gbp["scenarios"]["bull"]["selected"] is True
    assert gbp["scenarios"]["bear"]["selected"] is False
    assert gbp["scenarios"]["bull"]["confidence_label"] == "heuristic_high"
    assert gbp["scenarios"]["bull"]["maturity"] == "evidence_supported"
    assert gbp["scenarios"]["bear"]["maturity"] == "possible"
    assert gbp["scenarios"]["bull"]["market_structure"]["agree_tf"] == 4
    assert gbp["scenarios"]["bull"]["invalidation"] == {
        "timeframe": "H1", "trigger": "close_below", "basis": "support",
        "level": 204.0, "observable": True,
    }
    assert gbp["scenarios"]["bear"]["invalidation"]["trigger"] == "close_above"
    assert gbp["scenarios"]["bear"]["invalidation"]["level"] == 209.0
    assert gbp["scenarios"]["neutral"]["invalidation"]["trigger"] == "close_outside_range"
    assert gbp["scenarios"]["bull"]["liquidity_context"]["confirmed_sweep"] is False
    sources = {e["source"] for e in gbp["scenarios"]["bull"]["supporting"]}
    assert {"mtf.w1", "mtf.d1", "mtf.h4", "mtf.h1", "thesis.direction.reasons"} <= sources
    assert "календарное/kill-zone" not in " ".join(gbp["selection_rationale"])
    assert gbp["rejected_reasons"]["bear"] and gbp["rejected_reasons"]["neutral"]
    assert "выбран bull" in " ".join(gbp["rejected_reasons"]["bear"])

    # Never emits trade fields, calibrated probabilities or forbidden maturities.
    for row in gbp["scenarios"].values():
        assert row["confidence_is_probability"] is False
        assert row["calibrated"] is False
        assert row["maturity"] not in ("confirmed_setup", "risk_approved_trade")
        assert not ({"signal", "entry", "sl", "tp", "probability", "up_pct"}
                    & set(row))


def test_conflicts_quality_and_veto_force_wait():
    ctx = _context()
    eur = sd.build_scenario_diagnostics(ctx)["symbols"]["EURUSD"]
    assert eur["selected_scenario"] == "wait"
    assert eur["selected"] is None and eur["wait_reason"]
    assert eur["data_quality"]["ok"] is False
    assert eur["data_quality"]["veto"] is True
    assert eur["mtf_confluence"]["conflicting"] is True
    assert all(r["confidence_label"] == "heuristic_low" for r in eur["scenarios"].values())
    assert all(r["maturity"] == "possible" for r in eur["scenarios"].values())
    veto_text = " ".join(str(e["text"]) for e in eur["scenarios"]["bear"]["contradicting"])
    assert "high impact news" in veto_text
    assert "выбран" not in eur["selection_rationale"]


def test_missing_levels_and_regime_integration():
    ctx = _context()
    out = sd.build_scenario_diagnostics(
        ctx, regime_by_symbol={"GBPJPY": {"regime": "trend_up",
                                          "confidence_label": "high",
                                          "confidence_is_probability": False}})
    usd = out["symbols"]["USDJPY"]
    assert usd["insufficient_data"] is True
    assert all(r["invalidation"] is None
               and r["invalidation_status"] == "insufficient_levels"
               for r in usd["scenarios"].values())
    gbp = out["symbols"]["GBPJPY"]
    assert gbp["scenarios"]["bull"]["market_regime"] == "trend_up"
    assert any(e["source"] == "regime.classification"
               for e in gbp["scenarios"]["bull"]["supporting"])
    assert any(e["source"] == "regime.classification"
               for e in gbp["scenarios"]["bear"]["contradicting"])


def test_deterministic_and_readonly_api(monkeypatch):
    ctx = _context()
    a = sd.build_scenario_diagnostics(ctx, now=1)
    b = sd.build_scenario_diagnostics(ctx, now=999999)
    assert a == b
    monkeypatch.setattr(ac, "request_context", lambda **kw: ctx)
    api = webui.scenario_diagnostics_api()
    assert api == a


def test_empty_context_returns_no_scenarios():
    out = sd.build_scenario_diagnostics({})
    assert out["symbols"] == {}
    assert out["summary"] == {"n_symbols": 0, "by_selection": {},
                              "insufficient_data": []}
    empty = sd.diagnose_symbol("GBPJPY")
    assert empty["selected_scenario"] == "wait"
    assert empty["insufficient_data"] is True
