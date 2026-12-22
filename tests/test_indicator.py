"""Тесты композитного индикатора входа и /api/indicator."""
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.indicator as indicator  # noqa: E402


def _row(**over):
    base = {
        "ok": True,
        "direction": {
            "direction": "short", "conviction": 3, "agree_tf": 4,
            "trends": {"trend_w1": "bearish", "trend_d1": "bearish",
                       "trend_h4": "bearish", "trend_h1": "bearish"},
        },
        "levels": {
            "price": 1.10, "engine_signal": "neutral",
            "entry": None, "sl": None, "tp": None,
            "zone_above": 1.105, "zone_below": 1.09,
            "support": 1.09, "resistance": 1.105,
            "atr_h1": 0.002, "rsi_h1": 50.0,
        },
        "timing": {"veto": False, "kill_zone": True, "utc_hour": 9,
                   "kill_zone_name": "london"},
        "tier": "C",
        "validation": {"holdout_ok": True,
                       "holdout": {"exp": 1.2, "trades": 21, "winrate": 60.0}},
        "dist_atr": 0.4,
        "blocking": [],
        "sentiment": {"bias": "neutral", "buy_pct": 50.0},
        "news": "нет новостей",
        "headlines": [],
        "event": {"status": "no_upcoming", "mult": 1.0, "mult_source": "measured",
                  "n_measured": 5},
        "params": {"sl_buf": 0.995, "tp_buf": 1.008, "hold": 20},
    }
    base.update(over)
    return base


def _entry_row():
    return _row(
        tier="A",
        levels={
            "price": 1.102, "engine_signal": "sell",
            "entry": 1.105, "sl": 1.108, "tp": 1.099,
            "zone_above": 1.105, "zone_below": 1.09,
            "support": 1.09, "resistance": 1.105,
            "atr_h1": 0.002, "rsi_h1": 72.0,
        },
        sentiment={"bias": "sell", "buy_pct": 20.0},
        news="risk_off · знак -1 · 2 заг.",
    )


def _proj_row():
    return {
        "bias": "short", "holdout_ok": True,
        "conditional_entries": [
            {"side": "long", "trigger_level": 1.09, "sl": 1.085, "tp": 1.10,
             "rr": 2.0, "probability_pct": 58, "condition": "касание 1.09"},
            {"side": "short", "trigger_level": 209.488, "sl": 211.0, "tp": 205.441,
             "rr": 5.39, "probability_pct": 62, "distance_pct": 1.606,
             "condition": "касание 209.488 и закрытие H1 ниже"},
        ],
    }


def test_entry_ready_all_gates_and_score_100():
    row = indicator.score_symbol("EURUSD", _entry_row(), _proj_row(), {})
    assert row["action"] == "entry" and row["entry_ready"] is True
    assert row["side"] == "short"
    assert row["score"] == 100.0
    assert row["gates"] and all(row["gates"].values())
    assert row["missing_gates"] == []
    assert row["plan"]["source"] == "engine"
    assert row["plan"]["conditional"] is False
    assert row["plan"]["rr"] == 2.0
    # компоненты: тренд 25, холдаут 25, движок 20, зона 15, сессия 10, контекст +5
    assert row["components"]["trend"]["value"] == 25.0
    assert row["components"]["validation"]["value"] == 25.0
    assert row["components"]["engine"]["value"] == 20.0
    assert row["components"]["proximity"]["value"] == 15.0
    assert row["components"]["timing"]["value"] == 10.0
    assert row["components"]["context"]["value"] == 5.0
    assert row["news"]["match"] == "supports"
    assert row["sentiment"]["match"] == "supports"
    assert row["no_lookahead"] is True
    assert row["historical"]["verified_edge"] is False


def test_contradicting_context_is_penalized():
    row = indicator.score_symbol("EURUSD", _entry_row(), _proj_row(), {})
    bad = _row(
        tier="A",
        levels={**_entry_row()["levels"], "rsi_h1": 28.0},
        sentiment={"bias": "buy", "buy_pct": 80.0},
        news="risk_on · знак +1 · 2 заг.",
    )
    out = indicator.score_symbol("EURUSD", bad, _proj_row(), {})
    assert out["components"]["context"]["value"] == -5.0
    assert out["score"] == row["score"] - 10
    assert out["news"]["match"] == "contradicts"
    assert out["sentiment"]["match"] == "contradicts"
    assert out["action"] == "entry"


def test_watch_uses_projection_plan_when_engine_silent():
    row = _row(dist_atr=8.8, tier="C", news="нет новостей")
    out = indicator.score_symbol("GBPJPY", row, _proj_row(), {})
    assert out["action"] == "watch" and out["entry_ready"] is False
    assert out["score"] == 60.0
    assert out["plan"]["source"] == "projection"
    assert out["plan"]["side"] == "short"
    assert out["plan"]["trigger"] == 209.488
    assert out["plan"]["conditional"] is True
    assert out["plan"]["rr"] == pytest.approx(2.68, abs=0.02)
    assert "engine" in out["missing_gates"]


def test_observe_when_holdout_failed_and_veto(monkeypatch):
    import liquidity_desk.core.trading_gates as trading_gates
    monkeypatch.setattr(trading_gates, "holdout_override", lambda sym: None)
    row = _row(
        dist_atr=3.6,
        validation={"holdout_ok": False,
                    "holdout": {"exp": -0.87, "trades": 16, "winrate": 6.2}},
        timing={"veto": True, "veto_reason": "CPI через 30 мин",
                "kill_zone": False, "utc_hour": 12},
    )
    out = indicator.score_symbol("XAUUSD", row, _proj_row(), {})
    assert out["action"] == "observe" and out["entry_ready"] is False
    assert out["score"] == 27.0
    assert out["components"]["timing"]["value"] == 0.0
    assert out["components"]["proximity"]["value"] == 2.0
    assert any("CPI" in r["text"] for r in out["reasons"])
    assert out["gates"]["holdout"] is False and out["gates"]["no_veto"] is False


def test_holdout_override_unblocks_owner_enabled_symbol(monkeypatch):
    """Решение владельца снимает холдаут-блок, не подменяя данные грида."""
    import liquidity_desk.core.trading_gates as trading_gates
    monkeypatch.setattr(trading_gates, "holdout_override",
                        lambda sym: (True, "owner") if sym == "EURUSD" else None)
    row = _row(
        dist_atr=3.6,
        validation={"holdout_ok": False,
                    "holdout": {"exp": -0.87, "trades": 16, "winrate": 6.2}},
        timing={"veto": False, "veto_reason": None,
                "kill_zone": True, "utc_hour": 10},
    )
    out = indicator.score_symbol("EURUSD", row, _proj_row(), {})
    assert out["gates"]["holdout"] is True
    assert out["action"] in ("watch", "entry")


def test_no_direction_is_none_action():
    row = _row(
        direction={"direction": "none", "conviction": 0, "agree_tf": 0,
                   "trends": {"trend_w1": "bullish", "trend_d1": "bullish",
                              "trend_h4": "bearish", "trend_h1": "bearish"}},
        levels={"price": 161.2, "engine_signal": "neutral", "entry": None, "sl": None,
                "tp": None, "zone_above": 161.46, "zone_below": 160.748,
                "support": 160.748, "resistance": 161.46, "atr_h1": 0.215, "rsi_h1": 41.7},
        tier="D",
        validation={"holdout_ok": False},
        dist_atr=None,
    )
    out = indicator.score_symbol("USDJPY", row, None, {})
    assert out["side"] == "none"
    assert out["action"] == "none"
    assert out["score"] == 10.0
    assert out["entry_ready"] is False
    assert out["components"]["trend"]["value"] == 0.0
    assert out["components"]["proximity"]["value"] == 0.0


def test_imminent_event_blocks_entry_and_context():
    row = _entry_row()
    row["event"] = {
        "status": "ok", "mult": 1.4, "mult_source": "measured",
        "event": {"title": "NFP", "country": "USD", "mins_until": 25},
    }
    out = indicator.score_symbol("EURUSD", row, _proj_row(), {})
    assert out["entry_ready"] is False
    assert out["action"] == "watch"
    assert out["gates"]["no_imminent_event"] is False
    assert out["event"]["mins_until"] == 25
    assert out["event"]["title"] == "NFP"
    assert "no_imminent_event" in out["missing_gates"]


def test_news_sign_and_rr_validation():
    assert indicator._news_sign("risk_on · знак +1 · 3 заг.") == 1
    assert indicator._news_sign("risk_off · знак -1 · 2 заг.") == -1
    assert indicator._news_sign("нет новостей") is None
    assert indicator._news_sign({"asset_sign": 0}) == 0
    assert indicator._news_match("long", 1) == "supports"
    assert indicator._news_match("short", 1) == "contradicts"
    assert indicator._news_match("long", None) == "no_data"
    assert indicator._sentiment_match("long", "buy") == "supports"
    assert indicator._sentiment_match("long", "sell") == "contradicts"
    assert indicator._rr(1.105, 1.108, 1.099, "short") == 2.0
    assert indicator._rr(1.105, 1.108, 1.099, "long") is None  # не тот порядок
    assert indicator._rr(1.10, 1.10, 1.11, "long") is None


def test_verified_edge_requires_measured_costs_and_positive_net():
    sym_row = _row(validation={"holdout_ok": True})
    report_unmeasured = {
        "costs": {"measured": False, "note": "оценка"},
        "symbols": {"XAUUSD": {"breakout_h1": {
            "summary": {"n_closed": 510, "winrate_net": 44.1, "ci_low": 39.9,
                        "ci_high": 48.5, "gross_exp": 0.0262, "net_exp": 0.0101,
                        "measured": False},
            "kill": {"killed": False, "reasons": []},
        }}},
    }
    h = indicator._historical("XAUUSD", sym_row, report_unmeasured)
    assert h["verified_edge"] is False
    assert h["costs_measured"] is False
    assert h["best_setup"]["setup"] == "breakout_h1"

    report_measured = {
        "costs": {"measured": True},
        "symbols": {"XAUUSD": {"breakout_h1": {
            "summary": {"n_closed": 510, "winrate_net": 55.0, "ci_low": 50.5,
                        "ci_high": 59.0, "gross_exp": 0.12, "net_exp": 0.03,
                        "measured": True},
            "kill": {"killed": False, "reasons": []},
        }}},
    }
    h2 = indicator._historical("XAUUSD", sym_row, report_measured)
    assert h2["verified_edge"] is True

    report_measured["symbols"]["XAUUSD"]["breakout_h1"]["kill"]["killed"] = True
    h3 = indicator._historical("XAUUSD", sym_row, report_measured)
    assert h3["verified_edge"] is False


def test_build_ranking_counts_and_no_snapshot(monkeypatch):
    import liquidity_desk.core.trading_gates as trading_gates
    monkeypatch.setattr(trading_gates, "holdout_override", lambda sym: None)
    thesis = {"generated": "2026-12-18T08:00:00+00:00", "symbols": {
        "GBPJPY": _row(dist_atr=8.8),
        "EURUSD": _entry_row(),
        "XAUUSD": _row(dist_atr=3.6, validation={"holdout_ok": False},
                       timing={"veto": True, "kill_zone": False, "utc_hour": 12}),
    }}
    out = indicator.build(thesis, {"forecast_id": "f1", "symbols": {
        "GBPJPY": _proj_row(), "XAUUSD": _proj_row()}})
    assert out["status"] == "ok"
    assert out["summary"]["order"][0] == "EURUSD"
    assert out["summary"]["entry_ready"] == ["EURUSD"]
    assert out["summary"]["counts"]["entry"] == 1
    assert out["summary"]["counts"]["watch"] == 1
    assert out["summary"]["counts"]["observe"] == 1
    assert out["symbols"]["EURUSD"]["plan"]["source"] == "engine"
    assert out["symbols"]["GBPJPY"]["plan"]["source"] == "projection"
    assert out["symbols"]["XAUUSD"]["plan"]["source"] == "projection"
    assert out["disclaimer"] and "не вероятность" in out["disclaimer"]

    empty = indicator.build(None)
    assert empty["status"] == "no_snapshot" and empty["symbols"] == {}


def test_indicator_api_live_route(monkeypatch):
    import liquidity_desk.webui as webui
    proj = {"forecast_id": "f1", "status": "ok",
            "symbols": {"EURUSD": _proj_row()}}
    thesis = {"generated": "2026-12-18T08:00:00+00:00",
              "symbols": {"EURUSD": _entry_row()}}
    monkeypatch.setattr(webui, "_indicator_snapshot", lambda: thesis)
    monkeypatch.setattr(webui, "_latest_projection_cached", lambda: proj)
    monkeypatch.setattr(indicator, "load_report", lambda *a, **k: {})

    payload = webui.indicator_api()
    assert payload["status"] == "ok"
    assert payload["symbols"]["EURUSD"]["action"] == "entry"

    one = webui.indicator_api("eurusd")
    assert one["symbol"] == "EURUSD"
    assert one["disclaimer"] and one["weights"]["trend"] == 25
    assert one["forecast_id"] == "f1"

    with pytest.raises(HTTPException) as e:
        webui.indicator_api("NOPE")
    assert e.value.status_code == 404
    assert "/api/indicator" in {r.path for r in webui.app.routes}
