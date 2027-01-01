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


def test_slices_by_session():
    sigs = []
    idx = 0
    for _ in range(20):
        sigs.append(_slice_signal(idx, 8, hit=(idx % 2 == 0), r=2.0)); idx += 1
    for _ in range(12):
        sigs.append(_slice_signal(idx, 2, hit=False, r=-1.0)); idx += 1
    for _ in range(5):
        sigs.append(_slice_signal(idx, 14, hit=True, r=2.0)); idx += 1
    slices = accuracy.build_slices(sigs)
    assert slices["version"] == accuracy.SLICES_VERSION
    assert slices["min_n"] == 10
    by_s = slices["by_session"]
    assert set(by_s) == {"asia", "london", "ny"}
    lon = by_s["london"]
    assert lon["n"] == 20 and lon["hits"] == 10 and lon["hit"] == 0.5
    assert lon["avg_r_net"] == 0.5
    assert lon["oos_n"] == 6 and lon["low_sample"] is False
    assert by_s["asia"]["n"] == 12 and by_s["asia"]["hit"] == 0.0
    assert by_s["asia"]["avg_r_net"] == -1.0 and by_s["asia"]["low_sample"] is False
    assert by_s["ny"]["n"] == 5 and by_s["ny"]["low_sample"] is True
    assert by_s["ny"]["oos_n"] == 2
    # OOS — хронологический хвост корзины
    assert by_s["asia"]["oos_avg_r_net"] == -1.0


def test_slices_by_volatility_terciles():
    sigs = []
    for i in range(30):
        atr = 0.5 + i * 0.1
        sigs.append(_slice_signal(i, 8, atr=atr, price=100.0, hit=(i % 3 != 0)))
    slices = accuracy.build_slices(sigs)
    vol = slices["by_volatility"]
    assert slices["volatility_basis"] == "atr_pct_terciles"
    assert len(slices["volatility_cuts_pct"]) == 2
    assert set(vol) == {"low", "mid", "high"}
    assert sum(v["n"] for v in vol.values()) == 30
    assert all(v["low_sample"] is False for v in vol.values())
    assert vol["low"]["avg_r_net"] < vol["high"]["avg_r_net"]
    # нет ATR в контексте → срез пропущен, а не выдуман
    no_atr = [_slice_signal(i, 8, atr=None) for i in range(5)]
    s2 = accuracy.build_slices(no_atr)
    assert "by_volatility" not in s2 and "by_volatility" in s2["omitted"]


def test_slices_by_regime_from_context_or_omitted():
    sigs = []
    for i in range(12):
        sigs.append(_slice_signal(i, 8, regime="trend_up", hit=(i < 8)))
    for i in range(12, 24):
        sigs.append(_slice_signal(i, 8, regime="trend_down", hit=(i < 16)))
    for i in range(24, 36):
        sigs.append(_slice_signal(i, 8, regime="range", hit=(i < 30)))
    slices = accuracy.build_slices(sigs)
    reg = slices["by_regime"]
    assert set(reg) == {"trend_up", "trend_down", "range"}
    assert reg["trend_up"]["hit"] > reg["range"]["hit"]
    # htf_bias из контекста тоже понимается
    bias = accuracy.build_slices([_slice_signal(i, 8, bias="bullish") for i in range(4)])
    assert set(bias["by_regime"]) == {"trend_up"}
    # режима нет в журнале → срез отсутствует и помечен omitted
    plain = accuracy.build_slices([_slice_signal(i, 8) for i in range(4)])
    assert "by_regime" not in plain and "by_regime" in plain["omitted"]


def test_build_accuracy_payload_backward_compatible_with_slices():
    signals = _closed(40, 25)
    for i, sig in enumerate(signals):
        sig["context"] = {"atr": 1.0 + i * 0.01, "strategy": "orb_m15"}
        sig["entry"] = {"price": 100.0}
    res = accuracy.build_accuracy(signals)
    assert res["schema_version"] == accuracy.SCHEMA_VERSION
    g = res["groups"][0]
    # старые поля на месте
    for key in ("rule_id", "symbol", "tf", "n", "hit_rate", "hit_rate_ci", "oos_n",
                "oos_hit_rate", "avg_r", "avg_r_ci95", "oos_avg_r", "max_dd_r",
                "avg_time_to_target_bars", "false_rate", "max_losing_streak",
                "verdict", "caveat", "costs_measured"):
        assert key in g
    sl = g["slices"]
    assert sl["version"] == accuracy.SLICES_VERSION
    assert sl["by_session"] and sum(v["n"] for v in sl["by_session"].values()) == 40
    assert sl["by_volatility"] and sum(v["n"] for v in sl["by_volatility"].values()) == 40
    assert "by_regime" in sl["omitted"]
    bucket = next(iter(sl["by_session"].values()))
    for key in ("n", "hit", "avg_r_net", "oos_n", "oos_avg_r_net", "low_sample"):
        assert key in bucket
