"""Deterministic tests for controlled advisory-agent A/B evaluation."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.research.agent_ab as ab  # noqa: E402


def _candidates(n_per_split: int = 60, **overrides) -> list[dict]:
    out = []
    for split in ("dev", "oos"):
        for i in range(n_per_split):
            winner = (i % 2 == 0)
            judge_vote = "AGREED" if winner or i % 4 == 3 else "DISAGREE"
            bull_vote = "DISAGREE" if (winner and i % 4 == 2) else "AGREED"
            row = {
                "candidate_id": f"{split}-{i:03d}",
                "symbol": "EURUSD" if i % 2 == 0 else "GBPJPY",
                "entry_ts": f"2026-12-{(i // 24) + 1:02d}T{i % 24:02d}:00:00+00:00",
                "regime": "trend_up" if i < n_per_split // 2 else "range",
                "split": split,
                "net_r": 1.2 if winner else -1.0,
                "agents": {
                    "judge": judge_vote,
                    "bull": bull_vote,
                    "bear": "NEUTRAL",
                },
                "cost_model": "assumption_v1",
                "entry_exit_model": "fixed_1_5atr_tp_1atr_sl",
                "dataset_fingerprint": "fp-agent-ab-v1",
            }
            row.update(overrides)
            out.append(row)
    return out


def _arm(family: dict, arm: str) -> dict:
    for r in family["arms"]:
        if r["arm"] == arm:
            return r
    raise AssertionError(f"arm {arm} missing")


def test_controlled_agent_ab_holm_oos_and_complexity():
    profile = {
        "judge": {"latency_ms": 120, "cost_usd": 0.002},
        "bull": {"latency_ms": 100, "cost_usd": 0.002},
        "bear": {"latency_ms": 80, "cost_usd": 0.002},
    }
    out = ab.evaluate_agent_ab(_candidates(), agent_profile=profile)
    assert out["ok"] is True
    assert out["diagnostic_only"] is True
    assert out["advisory_agents_only"] is True
    assert out["no_llm_or_network_calls"] is True
    assert out["production_change_allowed"] is False
    assert out["independent_validation"] is False
    assert out["costs_measured"] is False
    assert out["sealed_holdout_rejected"] is True
    assert out["budget_usd"] == 0.0
    assert out["shared_context"]["dataset_fingerprint"] == "fp-agent-ab-v1"
    assert out["shared_context"]["n_dev"] == 60
    assert out["shared_context"]["n_oos"] == 60
    assert out["decision_basis"] == "oos"
    assert out["full"]["multiple_testing"]["k_tests"] == 7
    assert out["oos"]["multiple_testing"]["k_tests"] == 7
    assert out["dev"]["multiple_testing"]["k_tests"] == 7
    assert len(out["full"]["arms"]) == 8

    judge = _arm(out["oos"], "judge")
    assert judge["signals_removed"] == 15
    assert judge["false_positives_prevented"] == 15
    assert judge["good_signals_rejected"] == 0
    assert judge["delta_exp_r"] > 0
    assert judge["holm_rejected"] is True
    assert judge["verdict"] == "CANDIDATE_VALUE_PAPER_ONLY"
    assert judge["latency_ms_total"] == 120.0
    assert judge["cost_usd_total"] == 0.002
    assert judge["complexity_measured"] is True
    assert set(judge["stability_by_symbol"]) == {"EURUSD", "GBPJPY"}
    assert set(judge["stability_by_regime"]) == {"range", "trend_up"}

    bull = _arm(out["oos"], "bull")
    assert bull["good_signals_rejected"] == 15
    assert bull["false_positives_prevented"] == 0
    assert bull["delta_exp_r"] < 0
    assert bull["verdict"] == "CANDIDATE_HARM"
    assert "bull" in out["candidate_harm_arms"]

    bear = _arm(out["oos"], "bear")
    assert bear["signals_removed"] == 0
    assert bear["delta_exp_r"] == 0.0
    assert bear["verdict"] == "NO_MEASURABLE_VALUE"
    assert "bear" not in out["candidate_value_arms"]

    assert "judge" in out["candidate_value_arms"]
    assert out["recommendation"] == "RECOMMEND_SIMPLIFY_TO_MINIMAL_ARM_PAPER_ONLY"
    for family in (out["full"], out["dev"], out["oos"]):
        assert _arm(family, "baseline")["agents"] == []
        for r in family["arms"]:
            assert r["production_change_allowed"] is False
            if r["arm"] != "baseline":
                assert r["holm_p_adjusted"] is not None
                assert r["holm_rejected"] is not None


def test_deterministic_neutral_abstention_and_unmeasured_complexity():
    rows = _candidates()
    a = ab.evaluate_agent_ab(rows, seed=17, n_boot=300)
    b = ab.evaluate_agent_ab(rows, seed=17, n_boot=300)
    assert a == b
    assert _arm(a["full"], "bear")["signals_removed"] == 0
    assert _arm(a["full"], "bear")["complexity_measured"] is False
    assert _arm(a["full"], "bear")["latency_ms_total"] == 0.0
    assert a["recommendation"] == "RECOMMEND_SIMPLIFY_TO_MINIMAL_ARM_PAPER_ONLY"


def test_fail_closed_holdout_and_inconsistent_inputs():
    holdout = [dict(r, split="HOLDOUT") for r in _candidates()]
    assert ab.evaluate_agent_ab(holdout)["status"] == "holdout_rejected"
    assert ab.evaluate_agent_ab(_candidates(), cost_model="HOLDOUT_v1")["status"] == "holdout_rejected"

    bad = _candidates()
    bad[0]["agents"]["judge"] = "MAYBE"
    assert "AGREED" in ab.evaluate_agent_ab(bad)["reason"]
    missing = _candidates()
    del missing[0]["agents"]["bear"]
    assert "агентов" in ab.evaluate_agent_ab(missing)["reason"]
    mixed = _candidates()
    mixed[0]["cost_model"] = "different"
    assert "cost_model" in ab.evaluate_agent_ab(mixed)["reason"]
    dup = _candidates()
    dup[1]["candidate_id"] = dup[0]["candidate_id"]
    assert "дублированный" in ab.evaluate_agent_ab(dup)["reason"]
    bad_prof = ab.evaluate_agent_ab(_candidates(), agent_profile={"judge": {"latency_ms": -1}})
    assert "отрицательным" in bad_prof["reason"]
    assert ab.evaluate_agent_ab([])["status"] == "invalid_data"
    tiny = ab.evaluate_agent_ab(_candidates(n_per_split=1))
    assert tiny["ok"] is True
    assert all(r["verdict"] == "INSUFFICIENT_SAMPLE"
               for r in tiny["full"]["arms"] if r["arm"] != "baseline")
