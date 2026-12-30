"""Phase 3 Autonomous Research Lab: reproducible offline paper-only runs."""

import json
import math
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.research_lab as lab  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


def make_bars(n=600, symbol="GBPJPY"):
    out = []
    t0 = 1_700_000_000
    for i in range(n):
        px = 2000 + 60 * math.sin(i / 37) + i * 0.05
        if symbol == "EURUSD":
            px = 1.10 + 0.02 * math.sin(i / 37) + i * 0.0001
        span = max(0.0005, px * 0.002)
        out.append({"time": t0 + i * 3600, "open": px,
                    "high": px + span, "low": px - span, "close": px + span / 2})
    return out


def provenance(symbol="GBPJPY"):
    return {"symbol": symbol, "provider": "yahoo",
            "source_symbol": "GBPJPY=X" if symbol == "GBPJPY" else "EURUSD=X",
            "instrument_fidelity": "exact", "interval": "1h"}


def reversal_spec(experiment_id="exp-rev-1", **over):
    spec = {
        "experiment_id": experiment_id, "kind": "reversal_payoff",
        "symbol": "GBPJPY", "hypothesis": "donchian 24 payoff in paper",
        "split": "paper", "seed": 7, "n_boot": 50,
        "params": {"rule": "donch24", "tp": 2.0, "sl": 1.0, "horizon": 60,
                   "cost_mult": 1.0},
    }
    spec.update(over)
    return spec


def reversion_spec(experiment_id="exp-rev-2"):
    return {
        "experiment_id": experiment_id, "kind": "reversion_forward",
        "symbol": "GBPJPY", "hypothesis": "extension reverts in paper",
        "split": "paper", "seed": 3, "n_boot": 50,
        "params": {"m": 12, "n": 1.0, "k": 12, "cost_mult": 1.0},
    }


def regime_spec(experiment_id="exp-regime-1"):
    return {
        "experiment_id": experiment_id, "kind": "regime_profile",
        "symbol": "GBPJPY", "hypothesis": "regime distribution diagnostic",
        "split": "paper", "seed": 1, "n_boot": 10,
        "params": {"window": 120, "step": 120},
    }


def test_reversal_experiment_is_deterministic_idempotent_and_honest(tmp_path):
    path = tmp_path / "results.jsonl"
    bars = {"GBPJPY": make_bars()}
    prov = {"GBPJPY": provenance()}
    first = lab.run_experiment(reversal_spec(), bars, prov, results_path=path,
                               now=1_800_000_000)
    assert first["ok"] is True and first["status"] == "completed"
    result = first["result"]
    assert result["status"] == "completed"
    assert len(result["run_id"]) == 24 and len(result["dataset_fingerprint"]) == 24
    assert result["kind"] == "reversal_payoff" and result["symbol"] == "GBPJPY"
    assert result["paper_only"] is True
    assert result["auto_order_execution"] is False and result["broker_execution"] is False
    assert result["budget_usd"] == 0.0
    assert result["costs_measured"] is False and "measured=false" in result["cost_model"]
    prov_cost = result["cost_provenance"]
    assert prov_cost["measured"] is False and prov_cost["source"] == "assumption"
    assert prov_cost["operator_export_used"] is False
    assert prov_cost["operator_export_env"] == "LD_MEASURED_COSTS"
    assert "assumption" in prov_cost["caveat"].lower()
    assert result["provenance"]["provider"] == "yahoo"
    assert result["created_at"] == "2027-01-15T08:00:00+00:00"
    assert result["unit"] == "ATR_R"
    assert isinstance(result["n"], int)
    assert "bootstrap_95" in result["metrics"]
    assert result["verdict"] in (
        "NO_TRADES", "INSUFFICIENT_SAMPLE",
        "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED",
        "NO_EDGE_PROVEN_PAPER_ONLY")
    assert "not a profitability claim" in result["note"]

    again = lab.run_experiment(reversal_spec(), bars, prov, results_path=path)
    assert again["ok"] is True and again["status"] == "skipped_duplicate"
    assert again["run_id"] == first["run_id"]
    assert len(path.read_text(encoding="utf-8").splitlines()) == 1

    # Different seed is a distinct preregistered run, not an overwrite.
    changed = lab.run_experiment(reversal_spec(seed=8), bars, prov, results_path=path)
    assert changed["ok"] is True and changed["run_id"] != first["run_id"]
    assert len(lab.load_results(path)) == 2
    # Same seed again is still deterministic (identical metrics).
    repeated = lab.run_experiment(reversal_spec(seed=8), bars, prov, results_path=tmp_path / "r2.jsonl")
    assert repeated["result"]["metrics"] == changed["result"]["metrics"]


def test_reversion_and_regime_evaluators(tmp_path):
    path = tmp_path / "results.jsonl"
    bars = {"GBPJPY": make_bars()}
    prov = {"GBPJPY": provenance()}
    rev = lab.run_experiment(reversion_spec(), bars, prov, results_path=path)
    assert rev["ok"] is True
    res = rev["result"]
    assert res["n"] > 0 and res["n"] <= res["n_signals"]
    assert res["metrics"]["mean_atr"] is not None
    assert res["metrics"]["bootstrap_95"] is not None
    assert res["verdict"] in (
        "INSUFFICIENT_SAMPLE",
        "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED",
        "NO_EDGE_PROVEN_PAPER_ONLY")

    reg = lab.run_experiment(regime_spec(), bars, prov, results_path=path)
    assert reg["ok"] is True
    rres = reg["result"]
    assert rres["n"] == 5 and rres["unit"] == "diagnostic"
    assert sum(rres["metrics"]["regime_counts"].values()) == 5
    assert rres["verdict"] == "DIAGNOSTIC_ONLY_NO_TRADING_SIGNAL"
    assert rres["n_signals"] == 0 and rres["cost_mult"] is None
    assert rres["cost_provenance"]["measured"] is False
    assert rres["cost_provenance"]["source"] == "none"
    assert res["cost_provenance"]["source"] == "assumption"

    summary = lab.results_summary(path=path)
    assert summary["runs"] == 2 and summary["budget_usd"] == 0.0
    assert summary["by_kind"] == {"regime_profile": 1, "reversion_forward": 1}
    assert summary["by_verdict"][rres["verdict"]] == 1
    assert summary["costs_measured"] is False
    assert summary["costs_measured_runs"] == 0
    assert summary["assumption_cost_runs"] == 2
    synthetic = lab.results_summary([
        dict(res, run_id="measured-1", costs_measured=True)])
    assert synthetic["costs_measured"] is True
    assert synthetic["costs_measured_runs"] == 1
    assert synthetic["assumption_cost_runs"] == 0


def test_lab_fails_closed_on_invalid_data_provenance_and_holdout(tmp_path):
    path = tmp_path / "results.jsonl"
    good_bars = {"GBPJPY": make_bars()}
    good_prov = {"GBPJPY": provenance()}

    cases = [
        (reversal_spec(), {"GBPJPY": make_bars(n=100)}, good_prov, "invalid_data"),
        (reversal_spec(), {"GBPJPY": []}, good_prov, "invalid_data"),
        (reversal_spec(), good_bars, {}, "invalid_provenance"),
        (reversal_spec(), good_bars,
         {"GBPJPY": dict(provenance(), provider="unknown")}, "invalid_provenance"),
        (reversal_spec(), good_bars,
         {"GBPJPY": dict(provenance(), instrument_fidelity="proxy")}, "invalid_provenance"),
        (reversal_spec(), good_bars,
         {"GBPJPY": dict(provenance(), source_symbol="")}, "invalid_provenance"),
        (reversal_spec(), good_bars,
         {"GBPJPY": dict(provenance(), symbol="EURUSD")}, "invalid_provenance"),
        (reversal_spec(split="HOLDOUT"), good_bars, good_prov, "rejected"),
        (reversal_spec(split="sealed_holdout"), good_bars, good_prov, "rejected"),
        (reversal_spec(kind="other"), good_bars, good_prov, "rejected"),
        (reversal_spec(symbol="NOPE"), good_bars, good_prov, "rejected"),
        (reversal_spec(hypothesis=""), good_bars, good_prov, "rejected"),
        (reversal_spec(params={"rule": "no-such-rule"}), good_bars, good_prov, "rejected"),
        (reversal_spec(params={"rule": "donch24", "tp": -1}), good_bars, good_prov, "rejected"),
        (reversal_spec(params={"rule": "donch24", "horizon": 2}), good_bars, good_prov, "rejected"),
    ]
    for spec, bars, prov, expected in cases:
        res = lab.run_experiment(spec, bars, prov, results_path=path)
        assert res["ok"] is False, spec
        assert res["status"] == expected, (spec, res)
    assert not path.exists()

    broken = make_bars(n=200)
    broken[50]["high"] = 1.0  # impossible OHLC geometry
    bad = lab.run_experiment(reversal_spec(), {"GBPJPY": broken}, good_prov,
                             results_path=path)
    assert bad["ok"] is False and bad["status"] == "invalid_data"
    assert not path.exists()


def test_autonomous_cycle_is_opt_in_resumable_and_deferred_retry(tmp_path, monkeypatch):
    path = tmp_path / "cycle.jsonl"
    monkeypatch.delenv(lab.LAB_AUTO_ENV, raising=False)
    bars = {"GBPJPY": make_bars()}
    prov = {"GBPJPY": provenance()}
    specs = [reversal_spec("exp-a"), reversion_spec("exp-b"),
             reversal_spec("exp-bad", split="HOLDOUT")]

    disabled = lab.autonomous_cycle(specs, bars, prov, results_path=path)
    assert disabled["status"] == "disabled" and disabled["ran"] == []
    assert not path.exists()

    first = lab.autonomous_cycle(specs, bars, prov, results_path=path, enabled=True)
    assert first["ok"] is True and first["status"] == "completed"
    assert len(first["ran"]) == 2 and len(first["rejected"]) == 1
    assert first["budget_usd"] == 0.0
    lines_after_first = path.read_text(encoding="utf-8").splitlines()
    assert len(lines_after_first) == 2

    # Resume: deterministic run_ids make completed work a no-op.
    second = lab.autonomous_cycle(specs, bars, prov, results_path=path, enabled=True)
    assert second["ran"] == []
    assert len(second["skipped_duplicate"]) == 2
    assert len(second["rejected"]) == 1
    assert path.read_text(encoding="utf-8").splitlines() == lines_after_first

    # Missing attributed data is deferred, then retried once supplied.
    extra = reversal_spec("exp-eur", symbol="EURUSD")
    deferred = lab.autonomous_cycle([extra], bars, prov, results_path=path, enabled=True)
    assert deferred["ran"] == [] and len(deferred["deferred"]) == 1
    assert deferred["deferred"][0]["status"] == "invalid_data"
    retry_bars = {**bars, "EURUSD": make_bars(symbol="EURUSD")}
    retry_prov = {**prov, "EURUSD": provenance("EURUSD")}
    retried = lab.autonomous_cycle([extra], retry_bars, retry_prov,
                                   results_path=path, enabled=True)
    assert len(retried["ran"]) == 1 and retried["deferred"] == []

    # Env opt-in works, explicit False overrides it.
    monkeypatch.setenv(lab.LAB_AUTO_ENV, "1")
    assert lab.auto_research_enabled() is True
    forced_off = lab.autonomous_cycle([extra], retry_bars, retry_prov,
                                      results_path=path, enabled=False)
    assert forced_off["status"] == "disabled"
    env_on = lab.autonomous_cycle([reversal_spec("exp-env")], retry_bars, retry_prov,
                                  results_path=path)
    assert len(env_on["ran"]) == 1


def test_results_file_corrupt_schema_fails_loud(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text("{broken\n", encoding="utf-8")
    with pytest.raises(ValueError):
        lab.load_results(path)
    path.write_text(json.dumps({"experiment_id": "no-run-id"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        lab.load_results(path)
    assert lab.load_results(tmp_path / "missing.jsonl") == []


def test_research_results_route_serves_lab_output(tmp_path, monkeypatch):
    path = tmp_path / "route_results.jsonl"
    monkeypatch.setattr(lab, "RESULTS_FILE", path)
    empty = webui.research_results()
    assert empty["results"] == []
    assert empty["summary"]["runs"] == 0
    assert empty["summary"]["by_verdict"] == {}
    assert empty["summary"]["by_kind"] == {}
    assert empty["summary"]["by_strategy"] == {}
    assert empty["summary"]["budget_usd"] == 0.0
    assert empty["summary"]["note"] == lab.NOTE
    assert empty["summary"]["multiple_testing"]["k_tests"] == 0

    ran = lab.run_experiment(reversal_spec("exp-route"),
                             {"GBPJPY": make_bars()},
                             {"GBPJPY": provenance()}, results_path=path)
    assert ran["ok"] is True
    payload = webui.research_results()
    assert payload["summary"]["runs"] == 1
    assert payload["results"][0]["experiment_id"] == "exp-route"
    assert payload["results"][0]["paper_only"] is True

    path.write_text("{broken\n", encoding="utf-8")
    with pytest.raises(HTTPException):
        webui.research_results()


def test_cli_runner_executes_offline_cycle(tmp_path):
    import subprocess

    dataset = tmp_path / "dataset.json"
    dataset.write_text(json.dumps({
        "data": {"GBPJPY": make_bars()},
        "provenance": {"GBPJPY": provenance()},
    }), encoding="utf-8")
    specs = tmp_path / "specs.json"
    specs.write_text(json.dumps({"specs": [reversal_spec("exp-cli")]}), encoding="utf-8")
    results = tmp_path / "cli_results.jsonl"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "research_lab.py"),
         "--dataset", str(dataset), "--specs", str(specs),
         "--results", str(results)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    outcome = json.loads(proc.stdout)
    assert outcome["ok"] is True and len(outcome["ran"]) == 1
    assert outcome["ran"][0]["experiment_id"] == "exp-cli"
    rows = lab.load_results(results)
    assert len(rows) == 1 and rows[0]["paper_only"] is True

    # Second explicit run is idempotent.
    proc2 = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "research_lab.py"),
         "--dataset", str(dataset), "--specs", str(specs),
         "--results", str(results)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    assert proc2.returncode == 0, proc2.stderr
    outcome2 = json.loads(proc2.stdout)
    assert outcome2["ran"] == [] and len(outcome2["skipped_duplicate"]) == 1
