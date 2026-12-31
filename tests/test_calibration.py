"""Калибровка по закрытым H1-барам: Brier, conviction-корзины, reliability, Wilson."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.trading.calibration as calibration  # noqa: E402
import liquidity_desk.data.events as events  # noqa: E402
import liquidity_desk.core.signals_log as sl  # noqa: E402
import liquidity_desk.core.verdict_log as vl  # noqa: E402


def item(*, bias="long", conviction=3, probs=None, hourly=None, scenario=None,
         zones=None):
    return {
        "bias": bias,
        "ai_conviction": conviction,
        "scenario_probabilities": probs,
        "hourly_outcome": hourly or {"status": "pending", "horizon_hours": 36},
        "scenario_outcome": scenario,
        "reversal_zones": zones or [],
    }


def record(symbols):
    return {"record_type": "assistant_forecast", "timestamp_order_valid": True,
            "symbols": symbols}


def test_brier_and_reliability_exact_from_raw_probabilities():
    # up=50, down=30, sideways=20; факт up
    # ((.5-1)^2 + .3^2 + .2^2)/3 = .38/3 = .126666...
    r = calibration.calibration_from_records([record({
        "EURUSD": item(
            probs={"up_pct": 50, "down_pct": 30, "sideways_pct": 20},
            hourly={"status": "graded", "direction_hit": 1, "bias_return_pct": 1.2},
            scenario={"status": "graded", "realized_class": "up"},
        )
    })], source="test")
    assert r["brier"]["n"] == 1
    assert r["brier"]["mean"] == round(0.38 / 3, 5)
    assert r["brier"]["low_data"] is True  # n=1 < 10
    assert r["brier"]["uniform_reference"] == round(2 / 9, 5)

    rel = {row["bin"]: row for row in r["reliability"]["scenario"]}
    assert rel["50-60"]["n"] == 1 and rel["50-60"]["observed_pct"] == 100.0
    assert rel["30-40"]["observed_pct"] == 0.0
    assert rel["20-30"]["observed_pct"] == 0.0
    assert all(row["low_data"] for row in r["reliability"]["scenario"])

    confusion = r["scenario"]["confusion_declared_class_to_realized"]
    assert confusion["up"] == {"up": 1, "down": 0, "sideways": 0}
    assert confusion["down"] == {"up": 0, "down": 0, "sideways": 0}
    assert confusion["sideways"] == {"up": 0, "down": 0, "sideways": 0}


def test_conviction_bins_hit_rate_wilson_and_low_data_flag():
    symbols = {}
    # 12 прогнозов conviction=2: 9 попаданий, 3 промаха
    for i in range(12):
        symbols[f"S{i}"] = item(
            conviction=2,
            hourly={"status": "graded", "direction_hit": 1 if i < 9 else -1},
        )
    # 2 прогноза conviction=3: 0 попаданий
    for i in range(2):
        symbols[f"T{i}"] = item(
            conviction=3,
            hourly={"status": "graded", "direction_hit": -1},
        )
    # bias=none не попадает в hit-rate направления
    symbols["N"] = item(bias="none", conviction=4,
                        hourly={"status": "graded", "direction_hit": None})
    # pending не считается graded
    symbols["P"] = item(conviction=1)

    r = calibration.calibration_from_records([record(symbols)], source="test")
    assert r["meta"]["pending_direction"] == 1
    d = r["direction"]
    assert d["n"] == 14 and d["hits"] == 9
    assert d["hit_rate_pct"] == round(9 / 14 * 100, 1)
    lo, hi = sl.wilson(9, 14)
    assert d["ci_low"] == round(lo * 100, 1)
    assert d["ci_high"] == round(hi * 100, 1)
    assert d["low_data"] is False

    c2 = d["by_conviction"]["2"]
    assert c2["n"] == 12 and c2["hits"] == 9 and c2["hit_rate_pct"] == 75.0
    assert c2["low_data"] is False
    lo2, hi2 = sl.wilson(9, 12)
    assert (c2["ci_low"], c2["ci_high"]) == (round(lo2 * 100, 1), round(hi2 * 100, 1))

    c3 = d["by_conviction"]["3"]
    assert c3["n"] == 2 and c3["hit_rate_pct"] == 0.0
    assert c3["low_data"] is True
    for empty in ("1", "4", "5"):
        assert d["by_conviction"][empty]["n"] == 0
        assert d["by_conviction"][empty]["hit_rate_pct"] is None
        assert d["by_conviction"][empty]["low_data"] is True


def test_zone_reaction_uses_registered_outcome_and_declared_probability():
    zones = [
        {"reaction_probability_pct": 60,
         "outcome": {"status": "touched_reacted", "reaction_hit": True}},
        {"reaction_probability_pct": 40,
         "outcome": {"status": "touched_failed", "reaction_hit": False}},
        {"reaction_probability_pct": 55,
         "outcome": {"status": "not_touched"}},
        {"reaction_probability_pct": 50,
         "outcome": {"status": "pending"}},
    ]
    r = calibration.calibration_from_records([record({
        "EURUSD": item(zones=zones)
    })], source="test")
    z = r["zones"]
    assert z["n"] == 2 and z["hits"] == 1 and z["reaction_rate_pct"] == 50.0
    assert z["declared_mean_pct"] == 50.0
    assert z["pending"] == 1
    assert z["low_data"] is True
    assert z["brier"] == pytest.approx((0.4 ** 2 + 0.4 ** 2) / 2, abs=1e-5)


def test_event_tier_and_driver_are_separate_and_measurable(monkeypatch, tmp_path):
    monkeypatch.setattr(sl, "LOG_FILE", tmp_path / "signals_log.json")
    rows = []
    for i in range(10):
        rows.append({
            "id": f"e{i}", "symbol": "EURUSD", "setup": "event",
            "status": "win" if i < 7 else "loss", "r": 1.5 if i < 7 else -1.0,
            "tier": "A"})
    # один base-сигнал: должен считаться отдельно
    rows.append({"id": "b1", "symbol": "GBPJPY", "setup": "base",
                 "status": "loss", "r": -1.0, "tier": "A"})
    sl.save(rows)

    hist = {"schema": events.SCHEMA, "records": (
        [{"symbol": "EURUSD", "date": f"2026-01-{i + 1:02d}",
          "title": "CPI", "country": "US", "mult": 2.0 if i < 6 else 0.8}
         for i in range(10)] +
        [{"symbol": "GBPUSD", "date": f"2026-02-{i + 1:02d}",
          "title": "NFP", "country": "US", "mult": 1.2}
         for i in range(4)]
    )}
    monkeypatch.setattr(events, "HISTORY_FILE", tmp_path / "event_history.json")
    events._save_history(hist)

    result = calibration.event_analysis()
    et = result["event_tier"]
    assert et["event"]["n_closed"] == 10 and et["event"]["wins"] == 7
    assert et["event"]["low_data"] is False
    assert et["base"]["n_closed"] == 1 and et["base"]["low_data"] is True
    assert et["event"]["winrate"] != et["base"]["winrate"]

    ed = result["event_driver"]
    assert ed["n"] == 14 and ed["low_data"] is False
    assert ed["by_symbol"]["EURUSD"]["n"] == 10
    assert ed["by_symbol"]["EURUSD"]["median_mult"] == 2.0
    assert ed["by_symbol"]["GBPUSD"]["low_data"] is True
    assert ed["by_symbol"]["GBPUSD"]["median_mult"] == 1.2


def test_report_reads_live_and_replay_separately(monkeypatch, tmp_path):
    live = {"records": [record({
        "EURUSD": item(
            probs={"up_pct": 50, "down_pct": 30, "sideways_pct": 20},
            hourly={"status": "graded", "direction_hit": 1},
            scenario={"status": "graded", "realized_class": "up"},
        )
    })]}
    live_path = tmp_path / "verdict_journal.json"
    live_path.write_text(json.dumps(live), encoding="utf-8")
    monkeypatch.setattr(vl, "LOG_FILE", live_path)

    replay_path = tmp_path / "replay_journal_test.json"
    replay_path.write_text(json.dumps({"records": [record({
        "GBPJPY": item(
            probs={"up_pct": 20, "down_pct": 60, "sideways_pct": 20},
            hourly={"status": "graded", "direction_hit": -1},
            scenario={"status": "graded", "realized_class": "up"},
        )
    })]}), encoding="utf-8")

    calibration._REPLAY_CACHE.clear()
    out = calibration.report(include_replay=True, replay_path=replay_path)
    assert out["live"]["source"] == "live"
    assert out["live"]["brier"]["n"] == 1
    assert out["replay"]["status"] == "ok"
    assert out["replay"]["calibration"]["source"] == "replay"
    assert out["replay"]["calibration"]["brier"]["n"] == 1
    assert out["replay"]["calibration"]["brier"]["mean"] == round(1.04 / 3, 5)
    assert "event" in out


def test_malformed_probabilities_and_outcomes_are_ignored_not_crashing():
    bad = record({
        "EURUSD": item(
            probs={"up_pct": float("nan"), "down_pct": 30, "sideways_pct": 20},
            hourly=["broken"],
            scenario={"status": "graded", "realized_class": "up"},
            zones=[{"reaction_probability_pct": float("nan"),
                    "outcome": {"status": "touched_reacted"}},
                   {"reaction_probability_pct": float("inf"),
                    "outcome": {"status": "touched_failed"}}],
        ),
        "GBPUSD": {"bias": "long", "scenario_probabilities": [1, 2, 3],
                   "hourly_outcome": {"status": "graded", "direction_hit": 1},
                   "scenario_outcome": {"status": "graded", "realized_class": "up"},
                   "reversal_zones": [{"reaction_probability_pct": 50,
                                       "outcome": ["broken"]}]},
    })
    bad["symbols"]["JPY"] = "not-a-dict"
    r = calibration.calibration_from_records([bad], source="test")
    assert r["brier"]["n"] == 0
    assert r["brier"]["mean"] is None
    assert r["scenario"]["n"] == 0
    assert r["zones"]["n"] == 2
    assert r["zones"]["declared_mean_pct"] is None
    assert r["zones"]["brier"] is None
    assert r["reliability"]["zones"] == []
    assert r["direction"]["n"] == 1
    assert r["meta"]["symbol_forecasts"] == 2
