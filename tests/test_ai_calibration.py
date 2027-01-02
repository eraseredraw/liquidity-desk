# -*- coding: utf-8 -*-
"""Tests for the AI confidence calibration report."""
import json

from liquidity_desk.core.costs import symbol_costs
from liquidity_desk.llm import calibration


def _ai_record(record_id, symbol, conviction, confirmations, horizon_outcome,
               schema_version=2, combined="EXECUTE"):
    item = {
        "ai_conviction": conviction,
        "ai_verdict": "long" if combined == "EXECUTE" else "wait",
        "combined_verdict": combined,
        "schema_version": schema_version,
        "horizons": {"3": horizon_outcome},
    }
    if schema_version == 2:
        item["confirmations"] = [
            {"source": "market", "name": f"c{i}", "detail": "d"}
            for i in range(confirmations)
        ]
        item["confirmation_count"] = confirmations
        item["confirmation_sources"] = ["market"]
    return {
        "id": record_id, "record_type": "ai_verdict", "created_at": "2026-12-30T09:00:00+00:00",
        "schema_version": schema_version, "symbols": {symbol: item},
    }


def _write(path, records):
    path.write_text(json.dumps({"records": records}, ensure_ascii=False), encoding="utf-8")


def test_calibration_buckets_costs_random_baseline_and_dedupe(tmp_path):
    records = [
        _ai_record("r1", "XAUUSD", 4, 3,
                   {"status": "graded", "bias_return_pct": 2.0,
                    "direction_correct": True, "absolute_return_pct": 2.0}),
        _ai_record("r2", "EURUSD", 2, 0,
                   {"status": "graded", "bias_return_pct": -1.0,
                    "direction_correct": False, "absolute_return_pct": 1.0},
                   schema_version=1, combined="long"),
        _ai_record("r3", "XAUUSD", 3, 1,
                   {"status": "graded", "bias_return_pct": 0.5,
                    "direction_correct": True, "absolute_return_pct": 0.5}),
        _ai_record("r4", "GBPUSD", 2, 0,
                   {"status": "graded", "absolute_return_pct": 0.8,
                    "direction_correct": None}, schema_version=1, combined="WAIT"),
        {
            "id": "a1", "record_type": "assistant_forecast",
            "created_at": "2026-12-30T09:00:00+00:00", "forecast_horizon_hours": 36,
            "symbols": {"XAUUSD": {
                "ai_conviction": 2, "bias": "long",
                "hourly_outcome": {"status": "graded", "bias_return_pct": 0.4,
                                   "direction_hit": 1},
            }},
        },
    ]
    # r4 has horizon "3" without direction_correct -> abstention; add horizon 1 too
    records[3]["symbols"]["GBPUSD"]["horizons"]["1"] = {
        "status": "graded", "absolute_return_pct": 0.8, "direction_correct": None}
    p1 = tmp_path / "j1.json"
    p2 = tmp_path / "j2.json"
    _write(p1, records)
    _write(p2, records)  # rotated duplicate must not double count

    rows = calibration.collect_journal_rows([p1, p2])
    assert len(rows["ai_directional"]) == 3
    assert len(rows["ai_abstentions"]) == 2
    assert len(rows["assistant"]) == 1

    summary = calibration.summarize(rows)
    assert summary["totals"]["ai_directional_graded"] == 3
    assert summary["totals"]["ai_v2_with_confirmations"] == 2
    assert summary["sufficient"] is False
    assert any("n=3 < 30" in f for f in summary["flags"])
    assert summary["monotonic"]["conviction_net_increases"] is None

    b4 = summary["by_conviction"]["4"]
    assert b4["n"] == 1 and b4["accuracy_pct"] == 100.0
    cost_pct = (symbol_costs("XAUUSD")["spread_pct"]
                + symbol_costs("XAUUSD")["commission_pct"]
                + symbol_costs("XAUUSD")["swap_pct_per_day"] * 3) * 100.0
    assert abs(b4["mean_gross_pct"] - 2.0) < 1e-6
    assert abs(b4["mean_cost_pct"] - cost_pct) < 1e-3
    assert abs(b4["mean_net_pct"] - (2.0 - cost_pct)) < 1e-3
    assert abs(b4["random_net_pct"] - (-cost_pct)) < 1e-3
    assert abs(b4["excess_vs_random_pct"] - 2.0) < 1e-3
    assert b4["preliminary"] is True

    assert summary["by_conviction"]["2"]["accuracy_pct"] == 0.0
    assert summary["by_confirmations"]["3"]["n"] == 1
    assert summary["by_confirmations"]["1"]["n"] == 1
    assert summary["by_confirmations"]["legacy"]["n"] == 1
    assert summary["assistant_by_conviction"]["2"]["n"] == 1
    assert summary["assistant_by_conviction"]["2"]["accuracy_pct"] == 100.0

    report = calibration.render_markdown(summary)
    assert "n<30" in report or "недостаточно" in report
    assert "random net" in report
    assert "abstention" in report.lower()


def test_calibration_with_enough_rows_detects_monotonic(tmp_path):
    records = []
    for i in range(30):
        records.append(_ai_record(
            f"lo{i}", "XAUUSD", 2, 1,
            {"status": "graded", "bias_return_pct": 0.1,
             "direction_correct": True, "absolute_return_pct": 0.1}))
        records.append(_ai_record(
            f"hi{i}", "XAUUSD", 4, 4,
            {"status": "graded", "bias_return_pct": 0.5,
             "direction_correct": True, "absolute_return_pct": 0.5}))
    p = tmp_path / "j.json"
    _write(p, records)
    summary = calibration.calibrate([p])
    assert summary["totals"]["ai_directional_graded"] == 60
    assert summary["sufficient"] is True
    assert summary["monotonic"]["conviction_net_increases"] is True
    assert summary["monotonic"]["confirmations_net_increases"] is True
    assert summary["by_conviction"]["4"]["preliminary"] is False


def test_calibration_cli_writes_report(tmp_path, capsys):
    records = [_ai_record(
        "r1", "XAUUSD", 3, 2,
        {"status": "graded", "bias_return_pct": 1.0,
         "direction_correct": True, "absolute_return_pct": 1.0})]
    p = tmp_path / "j.json"
    _write(p, records)
    out = tmp_path / "report.md"
    rc = calibration.main(["--journal", str(p), "--out", str(out), "--json"])
    assert rc == 0
    assert out.is_file()
    assert "AI confidence calibration" in out.read_text(encoding="utf-8")
    payload = json.loads(capsys.readouterr().out)
    assert payload["totals"]["ai_directional_graded"] == 1


def test_empty_journal_is_honest(tmp_path):
    summary = calibration.calibrate([tmp_path / "missing.json"])
    assert summary["totals"]["ai_directional_graded"] == 0
    assert summary["sufficient"] is False
    report = calibration.render_markdown(summary)
    assert "n=0 < 30" in report
