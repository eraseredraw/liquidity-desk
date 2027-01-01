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










def _slice_signal(i, hour, *, atr=1.0, price=100.0, regime=None, bias=None,
                  hit=True, r=1.5, rule="orb_m15", symbol="BTCUSD", tf="15m"):
    day = 1 + i // 24
    ctx = {"strategy": rule}
    if atr is not None:
        ctx["atr"] = atr
    if regime is not None:
        ctx["regime"] = regime
    if bias is not None:
        ctx["htf_bias"] = bias
    return {
        "id": f"s{i}", "rule_id": rule, "rule_version": "1", "setup_name": "ORB M15",
        "symbol": symbol, "tf": tf,
        "status": "closed_tp" if hit else "closed_sl",
        "known_at_utc": f"2027-01-{day:02d}T{hour:02d}:00:00Z",
        "entry": {"price": price},
        "context": ctx,
        "outcome": {"reason": "tp" if hit else "sl", "r": r if hit else -1.0,
                    "gross_r": r if hit else -1.0, "cost_r": 0.05,
                    "costs_measured": False, "bars_to_target": 4 if hit else None},
    }
