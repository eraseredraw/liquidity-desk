"""desk accuracy: verdicts, Wilson CI, chronological OOS, calibration."""
from __future__ import annotations

from liquidity_desk.desk import accuracy


def _closed(n, hits, *, rule="orb_m15", symbol="BTCUSD", tf="15m",
            start_day=1, r_hit=2.0, r_miss=-1.0, strength=None):
    out = []
    for i in range(n):
        hit = i < hits
        day = start_day + i // 24
        hour = i % 24
        sig = {
            "id": f"{rule}_{symbol}_{tf}_{i}", "rule_id": rule, "rule_version": "1",
            "setup_name": "ORB M15", "symbol": symbol, "tf": tf,
            "status": "closed_tp" if hit else "closed_sl",
            "known_at_utc": f"2027-01-{day:02d}T{hour:02d}:00:00Z",
            "entry": {"price": 100.0}, "invalidation": {"price": 90.0},
            "outcome": {
                "reason": "tp" if hit else "sl",
                "r": r_hit if hit else r_miss,
                "gross_r": (r_hit + 0.05) if hit else (r_miss + 0.05),
                "cost_r": 0.05, "costs_measured": False,
                "bars_to_target": 4 if hit else None,
                "exit_at_utc": f"2027-01-{day:02d}T{hour:02d}:30:00Z",
            },
        }
        if strength is not None:
            sig["strength"] = strength[i]
        out.append(sig)
    return out


def test_wilson_interval_bounds():
    lo, hi = accuracy.wilson(5, 10)
    assert 0 < lo < 0.5 < hi < 1
    assert accuracy.wilson(0, 0) == (0.0, 1.0)


def test_verdict_rules():
    assert accuracy.verdict_for(0, 0, None, None, None) == "insufficient"
    assert accuracy.verdict_for(29, 9, 0.5, 0.6, 0.6) == "insufficient"
    assert accuracy.verdict_for(30, 9, 0.5, 0.6, 0.6) == "insufficient"
    assert accuracy.verdict_for(30, 10, 0.5, 0.6, 0.6) == "probation"
    assert accuracy.verdict_for(40, 12, 0.0, 0.6, 0.6) == "no_edge"
    assert accuracy.verdict_for(40, 12, -0.1, 0.6, 0.2) == "no_edge"
    assert accuracy.verdict_for(
        40, 12, 0.2, 0.6, 0.5, oos_avg_r=0.1, avg_r_ci_low=0.05) == "active"
    # hit_rate=0, OOS<=0 или CI<=0 не дают active
    assert accuracy.verdict_for(
        40, 12, 0.2, 0.0, 0.5, oos_avg_r=0.1, avg_r_ci_low=0.05) == "probation"
    assert accuracy.verdict_for(
        40, 12, 0.2, 0.6, 0.5, oos_avg_r=0.0, avg_r_ci_low=0.05) == "probation"
    assert accuracy.verdict_for(
        40, 12, 0.2, 0.6, 0.5, oos_avg_r=0.1, avg_r_ci_low=0.0) == "probation"
    assert accuracy.verdict_for(
        40, 12, 0.2, 0.6, 0.5, oos_avg_r=0.1, avg_r_ci_low=None) == "probation"


def test_build_accuracy_insufficient_for_small_sample():
    signals = _closed(10, 6)
    res = accuracy.build_accuracy(signals)
    assert len(res["groups"]) == 1
    g = res["groups"][0]
    assert g["rule_id"] == "orb_m15" and g["symbol"] == "BTCUSD" and g["tf"] == "15m"
    assert g["n"] == 10
    assert g["hit_rate"] == 0.6
    assert g["verdict"] == "insufficient"
    assert "n=10" in g["caveat"] and "OOS" in g["caveat"]
    assert g["false_rate"] == 0.4
    assert g["avg_time_to_target_bars"] == 4.0
    assert len(g["hit_rate_ci"]) == 2
    assert "measured=false" in g["caveat"]


def test_oos_is_chronological_tail():
    # 40 сигналов: первые 28 выигрышные, последние 12 проигрышные
    signals = []
    for i in range(40):
        hit = i < 28
        signals.append({
            "id": f"s{i}", "rule_id": "r", "rule_version": "1", "setup_name": "R",
            "symbol": "BTCUSD", "tf": "15m",
            "status": "closed_tp" if hit else "closed_sl",
            "known_at_utc": f"2027-01-01T{i // 24:02d}:{i % 24:02d}:00:00Z",
            "outcome": {"reason": "tp" if hit else "sl",
                        "r": 2.0 if hit else -1.0, "gross_r": 2.0 if hit else -1.0,
                        "cost_r": 0.05, "costs_measured": False,
                        "bars_to_target": 3 if hit else None},
        })
    res = accuracy.build_accuracy(signals)
    g = res["groups"][0]
    assert g["n"] == 40 and g["oos_n"] == 12
    assert g["hit_rate"] == 0.7
    assert g["oos_hit_rate"] == 0.0
    assert g["verdict"] == "probation"
    assert g["max_losing_streak"] == 12


def test_max_losing_streak_chronological():
    signals = _closed(6, 6)
    for i, s in enumerate(signals):
        if i in (1, 2, 3):
            s["outcome"].update({"reason": "sl", "r": -1.0})
            s["status"] = "closed_sl"
    g = accuracy.group_stats(signals)
    assert g["max_losing_streak"] == 3


def test_positive_active_verdict():
    signals = _closed(40, 40)
    for i, sig in enumerate(signals):
        if i % 5 >= 3:
            sig["status"] = "closed_sl"
            sig["outcome"].update({"reason": "sl", "r": -1.0, "gross_r": -0.95})
    res = accuracy.build_accuracy(signals)
    g = res["groups"][0]
    assert g["oos_n"] == 12
    assert g["verdict"] == "active"
    assert g["avg_r"] > 0


def test_filters_and_calibration():
    strong = _closed(20, 16, rule="r1", strength=[5] * 20)
    weak = _closed(20, 8, rule="r1", strength=[2] * 20, start_day=3)
    res = accuracy.build_accuracy(strong + weak)
    g = res["groups"][0]
    assert g["n"] == 40
    cal = res["calibration"][0]
    assert cal["strong_hit_rate"] > cal["weak_hit_rate"]
    assert cal["calibrated"] is True
    filtered = accuracy.build_accuracy(strong + weak, rule_id="nope")
    assert filtered["groups"] == []


def test_empty_signals_returns_no_groups():
    res = accuracy.build_accuracy([])
    assert res["groups"] == [] and res["calibration"] == []
    assert res["generated_at_utc"].endswith("Z")
