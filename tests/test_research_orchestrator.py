"""Phase 3 Autonomous Research Lab: orchestrator, hypotheses, UI and safety."""

import copy
import json
import os
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.research_lab as lab  # noqa: E402
import liquidity_desk.research.research_orchestrator as orch  # noqa: E402
import liquidity_desk.trading.paper_engine as paper_engine  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


def make_bars(n=600, symbol="GBPJPY", seed=5):
    """Deterministic pseudo-random 1h bars that actually trigger breakout rules."""
    rng = random.Random(seed)
    px = 1.10 if symbol == "EURUSD" else 2000.0
    vol = 0.0012 if symbol == "EURUSD" else 2.5
    out = []
    t0 = 1_700_000_000
    for i in range(n):
        drift = vol * 0.012 * (i % 160 - 80) / 80.0
        px = max(0.01, px + drift + rng.gauss(0, vol))
        span = px * 0.004
        o = px + rng.gauss(0, vol * 0.4)
        c = px + rng.gauss(0, vol * 0.4)
        h = max(o, c) + abs(rng.gauss(0, span))
        l = min(o, c) - abs(rng.gauss(0, span))
        out.append({"time": t0 + i * 3600, "open": round(o, 5),
                    "high": round(h, 5), "low": round(l, 5),
                    "close": round(c, 5)})
    return out


def provenance(symbol="GBPJPY"):
    return {"symbol": symbol, "provider": "yahoo",
            "source_symbol": "GBPJPY=X" if symbol == "GBPJPY" else "EURUSD=X",
            "instrument_fidelity": "exact", "interval": "1h"}


def reversal_spec(experiment_id="exp-orch-1", **over):
    spec = {
        "experiment_id": experiment_id, "kind": "reversal_payoff",
        "symbol": "GBPJPY", "hypothesis": "donchian 24 payoff on attributed paper bars",
        "split": "paper", "seed": 7, "n_boot": 50,
        "params": {"rule": "bos5", "tp": 2.0, "sl": 1.0, "horizon": 60,
                   "cost_mult": 1.0},
    }
    spec.update(over)
    return spec


def make_order(i, closed_r):
    t = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(hours=i)
    return {
        "id": f"ord-{i}", "symbol": "GBPJPY", "side": "buy", "status": "closed",
        "opened_at": (t - timedelta(hours=2)).isoformat(),
        "closed_at": t.isoformat(), "entry": 2000.0, "exit": 2010.0,
        "lots": 0.1, "gross_r": round(closed_r + 0.1, 4),
        "closed_r": round(closed_r, 4), "cost_r": 0.1,
        "gross_pnl_usd": round((closed_r + 0.1) * 100, 2),
        "cost_money": 10.0, "pnl_usd": round(closed_r * 100, 2),
        "costs_measured": False, "costs_source": "assumption",
    }


def make_snapshot(strategy, r_values, *, signals=None):
    orders = [make_order(i, r) for i, r in enumerate(r_values)]
    return {
        "status": "ok", "account": strategy, "strategy": strategy,
        "strategy_version": "test-v1", "equity": 10000.0, "cash": 9900.0,
        "initial_equity": 10000.0, "realized_pnl": -100.0,
        "realized_r": round(sum(r_values), 4),
        "stats": {"closed": len(orders), "open": 0,
                  "signals": signals or {"total": 20, "opened": 12, "pending": 0,
                                         "expired": 1, "missed": 2, "rejected": 5}},
        "orders": list(reversed(orders)),
        "signals": [], "events": [],
        "accounts": {},
    }


def test_evidence_and_hypotheses_are_observed_independent_and_testable():
    single = make_snapshot("single_entry", [-1.0] * 22 + [0.6] * 13,
                           signals={"total": 20, "opened": 9, "pending": 0,
                                    "expired": 2, "missed": 3, "rejected": 6})
    lot = make_snapshot("lot_acceleration", [-0.8] * 8 + [0.2, 0.3],
                        signals={"total": 4, "opened": 4, "rejected": 0,
                                 "missed": 0, "expired": 0})
    evidence = orch.analyze_evidence(single, lot, results=[])
    assert evidence["observed_only"] is True
    assert evidence["accounts"]["single_entry"]["diagnostics"]["n"] == 35
    assert evidence["accounts"]["lot_acceleration"]["diagnostics"]["n"] == 10
    cats = {(w["strategy"], w["category"]) for w in evidence["weaknesses"]}
    assert ("single_entry", "NEGATIVE_EXPECTANCY") in cats
    assert ("single_entry", "SIGNAL_ATTRITION") in cats
    assert ("lot_acceleration", "INSUFFICIENT_SAMPLE") in cats
    assert all(f["observed"] is True for f in evidence["facts"])
    tasks = evidence["tasks"]
    assert {t["strategy"] for t in tasks} == {"single_entry", "lot_acceleration"}
    # priority ordering is deterministic
    assert tasks == orch.prioritize_tasks(tasks)
    scores = [t["priority_score"] for t in tasks]
    assert scores == sorted(scores, reverse=True)

    hyps = orch.generate_hypotheses(evidence)
    assert {h["strategy"] for h in hyps} == {"single_entry", "lot_acceleration"}
    required = ("hypothesis_id", "research_question", "supporting_observations",
                "observed_facts", "assumptions", "expected_effect", "instruments",
                "timeframes", "proposed_methodology", "required_data",
                "evaluation_metrics", "confounds", "acceptance_criteria",
                "rejection_criteria", "production_change_allowed")
    for hyp in hyps:
        for key in required:
            assert key in hyp and hyp[key] not in (None, [], ""), (key, hyp)
        assert hyp["production_change_allowed"] is False
        assert hyp["validation_required"] is True
        assert all(obs["observed"] is True for obs in hyp["observed_facts"])

    # Missing snapshot produces a no-data fact, not invented performance.
    only_single = orch.analyze_evidence(single, None, results=[])
    assert "lot_acceleration" not in only_single["accounts"]
    assert any(f["kind"] == "no_paper_snapshot" and f["observed"] is False
               and f["strategy"] == "lot_acceleration" for f in only_single["facts"])
    missing_hyps = [h for h in orch.generate_hypotheses(only_single)
                    if h["strategy"] == "lot_acceleration"]
    lot_cats = {t["category"] for t in only_single["tasks"]
                if t["strategy"] == "lot_acceleration"}
    assert missing_hyps and "MISSING_PAPER_EVIDENCE" in lot_cats


def test_registry_append_only_conflict_and_audit(tmp_path):
    reg = tmp_path / "registry.jsonl"
    evidence = orch.analyze_evidence(make_snapshot("single_entry", [-0.5] * 31),
                                      make_snapshot("lot_acceleration", [0.1] * 31),
                                      results=[])
    hyps = orch.generate_hypotheses(evidence)
    first = orch.save_hypotheses(hyps, reg, now=1_800_000_000)
    assert first["saved"] == len(hyps) and first["skipped"] == 0
    again = orch.save_hypotheses(hyps, reg, now=1_800_000_100)
    assert again["saved"] == 0 and again["skipped"] == len(hyps)

    updated = copy.deepcopy(hyps[0])
    updated["status"] = "TESTED"
    updated["experiment_ids"] = ["run-x"]
    upd = orch.save_hypotheses([updated], reg, now=1_800_000_200)
    assert upd["saved"] == 1
    latest = {h["hypothesis_id"]: h
              for h in orch.latest_registry("hypothesis", "hypothesis_id", reg)}
    assert latest[updated["hypothesis_id"]]["status"] == "TESTED"

    conflict = copy.deepcopy(hyps[0])
    conflict["research_question"] = "changed question"
    with pytest.raises(ValueError):
        orch.save_hypotheses([conflict], reg)

    orch.append_audit("cycle_completed", {"ran": 0}, reg)
    assert orch.load_registry("audit", reg)[-1]["event"] == "cycle_completed"

    bad = tmp_path / "bad.jsonl"
    bad.write_text("{broken\n", encoding="utf-8")
    with pytest.raises(ValueError):
        orch.load_registry("hypothesis", bad)
    bad.write_text(json.dumps({"no_type": 1}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        orch.load_registry("hypothesis", bad)


def test_dev_oos_split_and_spec_safety(tmp_path):
    bars = {"GBPJPY": make_bars(600)}
    prov = {"GBPJPY": provenance()}
    path = tmp_path / "split.jsonl"
    dev = lab.run_experiment(reversal_spec("exp-dev", split="dev"), bars, prov,
                             results_path=path)
    oos = lab.run_experiment(reversal_spec("exp-oos", split="oos"), bars, prov,
                             results_path=path)
    assert dev["ok"] is True and oos["ok"] is True
    d, o = dev["result"], oos["result"]
    assert d["data_range"]["bars"] == 420 and d["data_range"]["source_bars"] == 600
    assert o["data_range"]["bars"] == 180
    assert d["dataset_fingerprint"] != o["dataset_fingerprint"]
    assert d["strategy"] == "single_entry" and d["timeframe"] == "1h"

    lot = lab.run_experiment(reversal_spec("exp-lot", strategy="lot_acceleration"),
                             bars, prov, results_path=path)
    assert lot["ok"] is True and lot["result"]["strategy"] == "lot_acceleration"

    for bad in (reversal_spec(split="mystery"), reversal_spec(split="HOLDOUT"),
                reversal_spec(strategy="other")):
        res = lab.run_experiment(bad, bars, prov, results_path=path)
        assert res["ok"] is False and res["status"] == "rejected"
    # Short dataset cannot produce a valid OOS slice.
    short = {"GBPJPY": make_bars(140)}
    res = lab.run_experiment(reversal_spec("exp-short-oos", split="oos"),
                             short, prov, results_path=path)
    assert res["ok"] is False and res["status"] == "invalid_data"
    assert "split=oos" in res["reason"]


def test_metrics_include_risk_statistics_cost_stress_and_holm(tmp_path):
    path = tmp_path / "metrics.jsonl"
    bars = {"GBPJPY": make_bars()}
    prov = {"GBPJPY": provenance()}
    first = lab.run_experiment(reversal_spec("exp-m1", hypothesis_id="H-x",
                                             design={"role": "control",
                                                     "pair_id": "pair-x",
                                                     "factor": "cost_mult"}),
                               bars, prov, results_path=path)
    assert first["ok"] is True
    res = first["result"]
    m = res["metrics"]
    for key in ("exp_atr", "bootstrap_95", "p_value_one_sided", "profit_factor",
                "max_drawdown_r", "recovery_factor", "consecutive_losses_max",
                "trade_frequency_per_1000_bars", "cost_2x_exp_atr",
                "cost_2x_positive", "stability_halves", "by_regime_diagnostic",
                "by_instrument", "by_timeframe", "bars_used"):
        assert key in m, key
    assert res["design"]["role"] == "control" and res["hypothesis_id"] == "H-x"
    assert res["regime_breakdown_diagnostic_only"] is True
    assert isinstance(m["stability_halves"], dict)

    second = lab.run_experiment(reversal_spec("exp-m2", seed=9), bars, prov,
                                results_path=path)
    assert second["ok"] is True
    summary = lab.results_summary(path=path)
    assert summary["runs"] == 2
    assert summary["by_strategy"] == {"single_entry": 2}
    assert summary["multiple_testing"]["k_tests"] == 2
    assert len(summary["multiple_testing"]["adjusted"]) == 2
    assert summary["multiple_testing"]["method"] == "holm_bonferroni"
    assert set(summary["by_kind"]) == {"reversal_payoff"}


def test_experiment_pair_design_comparison_and_challenges(tmp_path):
    path = tmp_path / "pair.jsonl"
    bars = {"GBPJPY": make_bars()}
    prov = {"GBPJPY": provenance()}
    base = reversal_spec("exp-base", split="dev")
    base.pop("experiment_id")
    designed = orch.design_experiment_pair(
        base, "cost_mult", 2.0, experiment_id="exp-cost-pair", hypothesis_id="H-c")
    assert designed["ok"] is True
    ctrl, exp = designed["control"], designed["experimental"]
    assert ctrl["design"]["role"] == "control"
    assert exp["design"]["role"] == "experimental"
    assert ctrl["experiment_id"] == "exp-cost-pair-control"
    assert orch.validate_experiment_pair(ctrl, exp)["ok"] is True

    bad = copy.deepcopy(exp)
    bad["params"]["tp"] = 3.0
    assert orch.validate_experiment_pair(ctrl, bad)["ok"] is False
    same = copy.deepcopy(exp)
    same["params"]["cost_mult"] = ctrl["params"]["cost_mult"]
    assert orch.validate_experiment_pair(ctrl, same)["ok"] is False

    r1 = lab.run_experiment(ctrl, bars, prov, results_path=path)
    r2 = lab.run_experiment(exp, bars, prov, results_path=path)
    assert r1["ok"] and r2["ok"]
    cmp = orch.compare_runs(r1["result"], r2["result"])
    assert cmp["ok"] is True and cmp["same_dataset"] is True
    assert cmp["factor"] == "cost_mult" and cmp["changed_fields"] == ["cost_mult"]
    assert cmp["production_change_allowed"] is False
    assert cmp["verdict"] in (
        "INCONCLUSIVE_INSUFFICIENT_SAMPLE", "CANDIDATE_IMPROVEMENT_PAPER_ONLY_NOT_APPROVED",
        "IMPROVEMENT_NOT_STATISTICALLY_CREDIBLE", "NO_IMPROVEMENT_PROVEN")
    pairs = orch.compare_paired_results(lab.load_results(path))
    assert len(pairs) == 1 and pairs[0]["pair_id"] == "exp-cost-pair"

    # Different dataset cannot be compared.
    other = lab.run_experiment(ctrl, {"GBPJPY": make_bars(620)}, prov,
                               results_path=tmp_path / "other.jsonl")
    assert other["ok"] is True
    assert orch.compare_runs(r1["result"], other["result"])["ok"] is False

    challenges = orch.challenge_results(lab.load_results(path))
    assert len(challenges) == 2
    assert all(c["challenged"] and c["production_change_allowed"] is False
               for c in challenges)
    assert any("not out-of-sample" in c for ch in challenges
               for c in ch["caveats"]) or any(
        "out-of-sample" in c for ch in challenges for c in ch["caveats"])
    assert all(any("measured=false" in c for c in ch["caveats"]) for ch in challenges)


def test_proposals_are_advisory_and_evidence_backed():
    single = make_snapshot("single_entry", [0.3] * 18 + [-1.0] * 17)
    lot = make_snapshot("lot_acceleration", [-1.0] * 10 + [0.2] * 20)
    evidence = orch.analyze_evidence(single, lot, results=[])
    hyps = orch.generate_hypotheses(evidence)
    candidate = {
        "run_id": "run-c", "experiment_id": "exp-c", "strategy": "single_entry",
        "verdict": "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED",
        "n": 40, "costs_measured": False, "split": "dev",
    }
    proposals = orch.build_proposals(evidence, [candidate], hyps, now=1_800_000_000)
    assert {p["strategy"] for p in proposals} == {"single_entry", "lot_acceleration"}
    for prop in proposals:
        assert prop["production_change_allowed"] is False
        assert prop["requires_human_review"] is True
        assert prop["status"] == "PROPOSED_NOT_APPLIED"
        assert prop["supporting_evidence"]
    single_kinds = {p["kind"] for p in proposals if p["strategy"] == "single_entry"}
    assert "independent_oos_validation" in single_kinds
    # save_proposals refuses auto-apply attempts
    auto = copy.deepcopy(proposals[0])
    auto["production_change_allowed"] = True
    with pytest.raises(ValueError):
        orch.save_proposals([auto], path=None)


def test_degradation_lifecycle_reaches_advisory_governance_task(tmp_path, monkeypatch):
    single = make_snapshot("single_entry", [0.25] * 25 + [-1.0] * 7)
    lot = make_snapshot("lot_acceleration", [0.1] * 31)
    evidence = orch.analyze_evidence(single, lot, results=[])
    assert evidence["accounts"]["single_entry"]["degradation"]["state"] == "DEGRADED"
    assert evidence["accounts"]["lot_acceleration"]["degradation"]["state"] == "HEALTHY"
    single_weak = [w for w in evidence["weaknesses"]
                   if w["strategy"] == "single_entry"
                   and w["category"] == "STRATEGY_DEGRADATION"]
    assert len(single_weak) == 1 and single_weak[0]["severity"] == "high"
    assert not [w for w in evidence["weaknesses"]
                if w["strategy"] == "lot_acceleration"
                and w["category"] == "STRATEGY_DEGRADATION"]
    tasks = [t for t in evidence["tasks"]
             if t["strategy"] == "single_entry"
             and t["category"] == "STRATEGY_DEGRADATION"]
    assert len(tasks) == 1 and tasks[0]["hypothesis_type"] == "degradation_review"
    hyps = [h for h in orch.generate_hypotheses(evidence)
            if h["strategy"] == "single_entry"
            and h["hypothesis_type"] == "degradation_review"]
    assert len(hyps) == 1 and hyps[0]["production_change_allowed"] is False
    retest = orch.suggest_experiment_specs(hyps[0], evidence)
    assert len(retest) == 2
    assert {s["design"]["role"] for s in retest} == {"control", "experimental"}
    assert retest[0]["kind"] == "reversal_payoff"
    assert retest[0]["params"]["cost_mult"] == 1.0
    assert retest[1]["params"]["cost_mult"] == 2.0
    assert retest[0]["design"]["pair_id"] == retest[1]["design"]["pair_id"]
    assert orch.validate_experiment_pair(retest[0], retest[1])["ok"] is True
    proposals = orch.build_proposals(evidence, [], hyps, now=1_800_000_000)
    deg_props = [p for p in proposals
                 if p["kind"] == "degradation_governance_review"]
    assert len(deg_props) == 1 and deg_props[0]["strategy"] == "single_entry"
    assert deg_props[0]["production_change_allowed"] is False
    assert deg_props[0]["requires_human_review"] is True
    assert deg_props[0]["status"] == "PROPOSED_NOT_APPLIED"
    assert deg_props[0]["supporting_evidence"]

    reg = tmp_path / "registry.jsonl"
    results = tmp_path / "results.jsonl"
    ctl = tmp_path / "control.json"
    monkeypatch.setattr(orch, "REGISTRY_FILE", reg)
    monkeypatch.setattr(orch, "CONTROL_FILE", ctl)
    first = orch.research_cycle(
        [], {}, {}, results_path=results, registry_path=reg, control_path=ctl,
        single_snapshot=single, lot_snapshot=lot, enabled=True,
        max_experiments=1, now=1_800_000_100)
    assert first["ok"] is True
    deg_events = [a for a in orch.load_registry("audit", reg)
                  if a["event"] == "degradation_governance_task"]
    assert len(deg_events) == 1
    payload = deg_events[0]["payload"]
    assert payload["strategy"] == "single_entry"
    assert payload["state"] == "DEGRADED"
    assert payload["status"] == "PROPOSED_NOT_APPLIED"
    assert payload["production_change_allowed"] is False
    orch.research_cycle(
        [], {}, {}, results_path=results, registry_path=reg, control_path=ctl,
        single_snapshot=single, lot_snapshot=lot, enabled=True,
        max_experiments=1, now=1_800_000_200)
    assert len([a for a in orch.load_registry("audit", reg)
                if a["event"] == "degradation_governance_task"]) == 1


def test_research_cycle_opt_in_pause_limits_resume_and_fail_closed(tmp_path, monkeypatch):
    reg = tmp_path / "registry.jsonl"
    results = tmp_path / "results.jsonl"
    ctl = tmp_path / "control.json"
    monkeypatch.setattr(orch, "REGISTRY_FILE", reg)
    monkeypatch.setattr(orch, "CONTROL_FILE", ctl)
    bars = {"GBPJPY": make_bars()}
    prov = {"GBPJPY": provenance()}
    single = make_snapshot("single_entry", [0.2] * 18 + [-0.6] * 17)
    lot = make_snapshot("lot_acceleration", [-0.5] * 12 + [0.1] * 20)
    single_before = copy.deepcopy(single)
    lot_before = copy.deepcopy(lot)

    monkeypatch.delenv(lab.LAB_AUTO_ENV, raising=False)
    disabled = orch.research_cycle([], bars, prov, results_path=results,
                                   registry_path=reg, control_path=ctl,
                                   single_snapshot=single, lot_snapshot=lot)
    assert disabled["status"] == "disabled" and not results.exists()

    orch.set_research_paused(True, "maintenance", path=ctl, now=1_800_000_000)
    paused = orch.research_cycle([], bars, prov, results_path=results,
                                 registry_path=reg, control_path=ctl,
                                 single_snapshot=single, lot_snapshot=lot,
                                 enabled=True)
    assert paused["status"] == "paused" and not results.exists()
    orch.set_research_paused(False, "resume", path=ctl, now=1_800_000_010)

    holdout = reversal_spec("exp-holdout", split="HOLDOUT")
    outcome = orch.research_cycle(
        [holdout], bars, prov, results_path=results, registry_path=reg,
        control_path=ctl, single_snapshot=single, lot_snapshot=lot,
        enabled=True, max_experiments=2, now=1_800_000_100)
    assert outcome["ok"] is True
    assert len(outcome["ran"]) == 1 and len(outcome["rejected"]) == 1
    assert outcome["rejected"][0]["experiment_id"] == "exp-holdout"
    assert outcome["budget_usd"] == 0.0 and outcome["research_only"] is True
    assert outcome["production_change_allowed"] is False
    recorded = lab.load_results(results)
    assert len(recorded) == 1 and recorded[0]["hypothesis_id"]
    assert recorded[0]["strategy"] == "single_entry"
    rejected_rows = orch.load_registry("rejected_experiment", reg)
    assert len(rejected_rows) == 1
    assert rejected_rows[0]["experiment_id"] == "exp-holdout"
    assert "HOLDOUT" in rejected_rows[0]["reason"]
    events = [a["event"] for a in orch.load_registry("audit", reg)]
    assert "hypotheses_generated" in events and "cycle_completed" in events
    assert orch.latest_registry("hypothesis", "hypothesis_id", reg)
    assert orch.latest_registry("proposal", "proposal_id", reg)
    assert orch.latest_registry("recommendation", "recommendation_id", reg)
    assert any(c["run_id"] == recorded[0]["run_id"] for c in outcome["challenges"])
    # Inputs are read-only snapshots; nothing mutated.
    assert single == single_before and lot == lot_before

    # Resume/idempotence: already completed run is skipped, no new result line.
    lines_before = results.read_text(encoding="utf-8").splitlines()
    again = orch.research_cycle(
        [holdout], bars, prov, results_path=results, registry_path=reg,
        control_path=ctl, single_snapshot=single, lot_snapshot=lot,
        enabled=True, max_experiments=2, now=1_800_000_200)
    assert again["ok"] is True
    first_run_id = recorded[0]["run_id"]
    assert all(row["run_id"] != first_run_id for row in again["ran"])
    lines_after = results.read_text(encoding="utf-8").splitlines()
    assert lines_after[:len(lines_before)] == lines_before

    with pytest.raises(ValueError):
        orch.research_cycle([], bars, prov, results_path=results,
                            registry_path=reg, control_path=ctl,
                            enabled=True, max_experiments=0)


def test_overview_page_and_control_route(tmp_path, monkeypatch):
    reg = tmp_path / "registry.jsonl"
    results = tmp_path / "results.jsonl"
    ctl = tmp_path / "control.json"
    state = tmp_path / "paper_state.json"
    monkeypatch.setattr(orch, "REGISTRY_FILE", reg)
    monkeypatch.setattr(orch, "CONTROL_FILE", ctl)
    monkeypatch.setattr(lab, "RESULTS_FILE", results)
    monkeypatch.setattr(paper_engine, "STATE", state)
    bars = {"GBPJPY": make_bars()}
    prov = {"GBPJPY": provenance()}
    ran = lab.run_experiment(reversal_spec("exp-overview", split="dev"), bars,
                             prov, results_path=results)
    assert ran["ok"] is True

    page = webui.research_page()
    assert page.status_code == 200
    html = page.body.decode("utf-8")
    for asset in ("/tokens.css", "/components.css", "/i18n.js", "/mode.js",
                  "/shell.js", "/strip.js", 'data-ld-strip'):
        assert asset in html
    assert ":root" not in html

    overview = webui.research_overview()
    assert overview["paper_only"] is True and overview["budget_usd"] == 0.0
    assert overview["production_change_allowed"] is False
    assert overview["overview"]["runs"] == 1
    assert overview["hypotheses"] and overview["tasks"]
    assert overview["proposals"] and overview["experiments"]
    assert overview["failed_experiments"] is not None
    assert "limitations" in overview
    assert isinstance(overview["triggers"], list)
    assert overview["reports"][0]["paper_only"] is True
    assert overview["reports"][0]["production_change_allowed"] is False
    assert "Production-approved strategies: 0" in overview["reports"][0]["markdown"]
    assert overview["roles"]["critical_reviewer"] == "challenges"
    assert "data-ld-strip" in html and 'id="reports"' in html
    assert 'id="degradation"' in html and "DEGRADATION / GOVERNANCE LIFECYCLE" in html

    paused = webui.research_control({"paused": True, "reason": "review"})
    assert paused["ok"] is True and paused["paused"] is True
    overview2 = webui.research_overview()
    assert overview2["control"]["paused"] is True
    assert [a["event"] for a in orch.load_registry("audit", reg)][-1] == "control_paused"
    resumed = webui.research_control({"paused": False, "reason": "ok"})
    assert resumed["paused"] is False
    with pytest.raises(HTTPException):
        webui.research_control({"paused": "yes"})
    with pytest.raises(HTTPException):
        webui.research_control("nope")

    reg.write_text("{broken\n", encoding="utf-8")
    with pytest.raises(HTTPException):
        webui.research_overview()


def test_cli_overview_and_orchestrate_are_opt_in_and_offline(tmp_path):
    import subprocess

    dataset = tmp_path / "dataset.json"
    dataset.write_text(json.dumps({
        "data": {"GBPJPY": make_bars()},
        "provenance": {"GBPJPY": provenance()},
    }), encoding="utf-8")
    specs = tmp_path / "specs.json"
    specs.write_text(json.dumps({"specs": [
        reversal_spec("exp-cli", hypothesis_id="H-cli")]}), encoding="utf-8")
    single = tmp_path / "single.json"
    single.write_text(json.dumps(make_snapshot(
        "single_entry", [0.2] * 18 + [-0.6] * 17)), encoding="utf-8")
    lot = tmp_path / "lot.json"
    lot.write_text(json.dumps(make_snapshot(
        "lot_acceleration", [0.2] * 12 + [-0.5] * 20)), encoding="utf-8")
    results = tmp_path / "results.jsonl"
    reg = tmp_path / "registry.jsonl"
    ctl = tmp_path / "control.json"
    script = str(ROOT / "scripts" / "research_lab.py")

    proc = subprocess.run(
        [sys.executable, script, "--orchestrate", "--dataset", str(dataset),
         "--specs", str(specs), "--single-snapshot", str(single),
         "--lot-snapshot", str(lot), "--results", str(results),
         "--registry", str(reg), "--control", str(ctl),
         "--max-experiments", "1"],
        cwd=str(ROOT), capture_output=True, encoding="utf-8", timeout=120,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["ok"] is True and out["research_only"] is True
    assert out["budget_usd"] == 0.0 and out["production_change_allowed"] is False
    assert len(out["ran"]) == 1
    assert any(t["strategy"] == "lot_acceleration" for t in out["triggers"])

    proc2 = subprocess.run(
        [sys.executable, script, "--overview", "--results", str(results),
         "--registry", str(reg), "--control", str(ctl)],
        cwd=str(ROOT), capture_output=True, encoding="utf-8", timeout=120,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert proc2.returncode == 0, proc2.stderr
    overview = json.loads(proc2.stdout)
    assert overview["paper_only"] is True and overview["budget_usd"] == 0.0
    assert overview["reports"][0]["markdown"].startswith("# Research Lab Report")
    assert overview["overview"]["runs"] == 1


def test_results_summary_lists_failed_preserved(tmp_path):
    path = tmp_path / "failed.jsonl"
    # Construct bars where signals exist but maybe sample insufficient; verdict is honest.
    res = lab.run_experiment(reversal_spec("exp-failed", n_boot=20), 
                             {"GBPJPY": make_bars(150)},
                             {"GBPJPY": provenance()}, results_path=path)
    assert res["ok"] is True
    row = res["result"]
    assert row["verdict"] in ("NO_TRADES", "INSUFFICIENT_SAMPLE",
                              "CANDIDATE_EDGE_PAPER_ONLY_NOT_INDEPENDENTLY_VALIDATED",
                              "NO_EDGE_PROVEN_PAPER_ONLY")
    assert row["note"] == lab.NOTE
    summary = lab.results_summary(path=path)
    assert summary["runs"] == 1
    if row["verdict"] in ("NO_TRADES", "INSUFFICIENT_SAMPLE"):
        assert row["run_id"] in summary["failed_or_inconclusive_run_ids"]
