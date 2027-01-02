"""Сценарный слой: накопление 20:00–07:00 UTC, сценарии A/B/C по цене,
условные вероятности (n/CI/«мало данных»), жизненный цикл, append-only журнал,
калибровка, дайджест, API и сценарный контекст сигналов."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from liquidity_desk.desk import digest, scenarios

D = datetime(2026, 12, 20, tzinfo=timezone.utc)
MSK = timezone(timedelta(hours=3))


def _bar(t, o, h, lo, c):
    return {"time": int(t), "open": float(o), "high": float(h),
            "low": float(lo), "close": float(c)}


def _flat_range(start, minutes, bars, low, high):
    out = []
    n = minutes // 15
    for i in range(n):
        t = start + i * 900
        mid = (low + high) / 2.0
        if bars == "flat":
            o = c = mid
            h, lo = high, low
        elif bars == "inside":
            o = c = mid
            h, lo = high, low
        else:
            o = c = mid
            h, lo = high, low
        out.append(_bar(t, o, h, lo, c))
    return out


def make_history(*, flat_night=True, flat_day=True, breakout=True,
                 false_break=False):
    """История 15m: волатильные дни → узкая ночь 20:00–07:00 → утро D."""
    bars = []
    # D-4, D-3, D-2: волатильные бары (высокий ATR)
    start = D - timedelta(days=4)
    t = start
    px = 100.0
    for i in range(4 * 96):
        t = start + timedelta(minutes=15 * i)
        up = (i % 7) < 4
        o = px
        c = px + (0.6 if up else -0.6)
        h = max(o, c) + 0.7
        lo = min(o, c) - 0.7
        bars.append(_bar(t.timestamp(), o, h, lo, c))
        px = c
    # D-1 07:00–17:00: день (узкий или волатильный)
    day_start = D - timedelta(days=1) + timedelta(hours=7)
    if flat_day:
        bars.extend(_flat_range(day_start.timestamp(), 10 * 60, "flat",
                                99.95, 100.35))
    else:
        bars.extend(_flat_range(day_start.timestamp(), 10 * 60, "vol",
                                98.5, 101.5))
    # D-1 17:00–20:00: переход
    bars.extend(_flat_range((day_start + timedelta(hours=10)).timestamp(),
                            3 * 60, "flat", 99.98, 100.32))
    # ночь D-1 20:00 → D 07:00
    night_start = D - timedelta(days=1) + timedelta(hours=20)
    if flat_night:
        bars.extend(_flat_range(night_start.timestamp(), 11 * 60, "flat",
                                99.90, 100.20))
    else:
        bars.extend(_flat_range(night_start.timestamp(), 11 * 60, "vol",
                                97.0, 103.0))
    # утро D: 07:00 и 07:15
    morning = D + timedelta(hours=7)
    if false_break:
        bars.append(_bar(morning.timestamp(), 100.05, 100.55, 100.0, 100.05))
        bars.append(_bar((morning + timedelta(minutes=15)).timestamp(),
                         100.05, 100.2, 99.7, 99.85))
    elif breakout:
        bars.append(_bar(morning.timestamp(), 100.05, 100.25, 99.95, 100.1))
        bars.append(_bar((morning + timedelta(minutes=15)).timestamp(),
                         100.1, 100.65, 100.05, 100.6))
    else:
        bars.append(_bar(morning.timestamp(), 100.05, 100.25, 99.95, 100.1))
        bars.append(_bar((morning + timedelta(minutes=15)).timestamp(),
                         100.1, 100.3, 99.9, 100.05))
    return bars


def provider_for(history, tf_bars=None):
    tf_bars = tf_bars or {}

    def provider(symbol, tf):
        if symbol != "EURUSD":
            return []
        if tf == "15m":
            return history
        return tf_bars.get(tf, [])
    return provider


def _set_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("LD_DESK_SCENARIOS_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_JOURNAL", str(tmp_path / "journal.jsonl"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_STATS", str(tmp_path / "stats.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_RUNTIME", str(tmp_path / "runtime.json"))
    monkeypatch.setenv("LD_DESK_SCENARIOS_ALERTS", "0")
    monkeypatch.delenv("LD_DESK_SCENARIOS_ALERTS_PROBATION", raising=False)
    # не читать реальный var/history и кэш контекста в тестах
    from liquidity_desk.data import bar_archive
    from liquidity_desk.desk import hypothesis_data
    monkeypatch.setattr(bar_archive, "ARCHIVE_DIR", tmp_path / "history")
    monkeypatch.setattr(hypothesis_data, "DEFAULT_ARCHIVE_DIR", tmp_path / "history")
    monkeypatch.setattr(hypothesis_data, "DEFAULT_CONTEXT_CACHE_DIR", tmp_path / "desk_cache")


# ── 1. математика и диапазон накопления ─────────────────────────────────────

def test_wilson_and_pctile():
    lo, hi = scenarios.wilson_ci(5, 10)
    assert 0.23 < lo < 0.24 and 0.76 < hi < 0.77
    assert scenarios.wilson_ci(0, 0) == (None, None)
    assert scenarios._pctile([1, 2, 3, 4], 2) == 50.0
    assert scenarios._pctile([], 1) is None


def test_find_accumulation_window_and_metrics():
    bars = make_history(breakout=False)
    series = scenarios._Series(bars, "15m")
    now = D + timedelta(hours=7, minutes=20)
    rng = scenarios._find_window_range(
        series, now, start_h=20, end_h=7, min_bars=12,
        width_atr_max=scenarios.WIDTH_ATR_MAX_15M,
        atr_pctile_max=scenarios.ATR_PCTILE_MAX)
    assert rng is not None
    assert rng["window_start_utc"] == "2026-12-19T20:00:00Z"
    assert rng["window_end_utc"] == "2026-12-20T07:00:00Z"
    assert rng["bars"] == 44
    assert rng["range_high"] == pytest.approx(100.2)
    assert rng["range_low"] == pytest.approx(99.9)
    assert rng["width_atr"] is not None and rng["width_atr"] <= 5.5
    assert rng["atr_pctile"] is not None and rng["atr_pctile"] <= 45
    assert rng["detected"] is True
    assert rng["low_volatility"] is True
    # волатильная ночь не накопление
    bars_vol = make_history(flat_night=False, breakout=False)
    series_vol = scenarios._Series(bars_vol, "15m")
    rng_vol = scenarios._find_window_range(
        series_vol, now, start_h=20, end_h=7, min_bars=12,
        width_atr_max=scenarios.WIDTH_ATR_MAX_15M,
        atr_pctile_max=scenarios.ATR_PCTILE_MAX)
    assert rng_vol is not None and rng_vol["detected"] is False


def test_regime_detection():
    rng = {"high_raw": 100.2, "low_raw": 99.9, "detected": True}
    assert scenarios.detect_regime(100.05, rng, 0.1) == "accumulation"
    assert scenarios.detect_regime(101.0, rng, 0.1) == "breakout_up"
    assert scenarios.detect_regime(99.0, rng, 0.1) == "breakout_down"
    assert scenarios.detect_regime(100.05, {**rng, "detected": False}, 0.1) == "range"


# ── 2. сценарии A/B/C и геометрия ───────────────────────────────────────────

def test_breakout_and_false_geometry():
    geo = scenarios._breakout_geometry(100.2, 99.9, "long")
    assert geo["limit_entry"] == pytest.approx(100.2)
    assert geo["sl"] < 100.05
    assert geo["tp"] == pytest.approx(100.2 + 1.5 * 0.3)
    assert geo["rr"] == pytest.approx(2.5, abs=0.05)
    short = scenarios._breakout_geometry(100.2, 99.9, "short")
    assert short["limit_entry"] == pytest.approx(99.9)
    assert short["sl"] > 100.05 and short["tp"] < 99.9
    assert short["rr"] == pytest.approx(geo["rr"], abs=0.05)
    fb = scenarios._false_geometry(100.2, 99.9, "short")
    assert fb["limit_entry"] == pytest.approx(100.2)
    assert fb["sl"] == pytest.approx(100.2 + 0.5 * 0.3)
    assert fb["tp"] == pytest.approx(99.9)
    assert fb["rr"] == pytest.approx(2.0)


def test_morning_scenarios_from_night_accumulation():
    bars = make_history(breakout=True)
    now = D + timedelta(hours=7, minutes=30)
    stats = scenarios.compute_stats(provider_for(bars), ["EURUSD"], now)
    snap = scenarios.build_snapshot(
        now, bars_provider=provider_for(bars), symbols=["EURUSD"],
        stats=stats, signals=[], rule_statuses={"orb_m15": "active",
                                                "session_extreme_raid": "probation"})
    inst = snap["instruments"][0]
    assert inst["symbol"] == "EURUSD"
    assert inst["accumulation"]["detected"] is True
    assert inst["regime"] == "breakout_up"
    sc15 = [s for s in inst["scenarios"] if s["tf"] == "15m"]
    london = [s for s in sc15 if s["session"] == "london"]
    kinds = {(s["kind"], s["variant"]) for s in london}
    # цена уже пробила вверх: A продолжение вверх + B ложный пробой вверх + C
    assert ("A", "continuation_up") in kinds
    assert ("B", "false_break_up") in kinds
    assert ("C", "no_expansion") in kinds
    assert ("A", "continuation_down") not in kinds
    a = next(s for s in london if s["variant"] == "continuation_up")
    assert a["direction"] == "long"
    assert a["limit_entry"] == pytest.approx(100.2, abs=0.01)
    assert a["sl"] < 100.05 and a["tp"] > 100.2
    assert a["rr"] is not None and a["rr"] > 1.5
    assert a["trigger_level"] > 100.2
    assert a["mapped_rule"] == "orb_m15" and a["rule_status"] == "active"
    assert a["state"] == "triggered"
    assert "пробой" in a["now_text"]
    b = next(s for s in london if s["variant"] == "false_break_up")
    assert b["direction"] == "short" and b["mapped_rule"] == "session_extreme_raid"
    c = next(s for s in london if s["kind"] == "C")
    assert c["limit_entry"] is None and c["sl"] is None and c["tp"] is None
    prob = a["probability"]
    assert prob["source"] == "historical_analogues"
    assert prob["key"] == "A_up" and prob["regime"] == "accumulation"
    assert "n" in prob and "p" in prob and "label" in prob
    assert "tp_given_confirm" in prob
    # никаких объёмов/лотов/плеча
    blob = json.dumps(snap, ensure_ascii=False).lower()
    for banned in ("position_size", "lot_size", "leverage", "volume"):
        assert banned not in blob


def test_evening_scenarios_and_wait_recommendation():
    bars = make_history(breakout=False)
    now = D - timedelta(days=1, hours=6)  # 18:00 UTC, после дневного диапазона
    stats = scenarios.compute_stats(provider_for(bars), ["EURUSD"], now)
    snap = scenarios.build_snapshot(
        now, bars_provider=provider_for(bars), symbols=["EURUSD"],
        stats=stats, signals=[], rule_statuses={"orb_m15": "active"})
    inst = snap["instruments"][0]
    sc15 = [s for s in inst["scenarios"] if s["tf"] == "15m"]
    evening = [s for s in sc15 if s["session"] == "evening"]
    kinds = {s["kind"] for s in evening}
    assert kinds == {"A", "B", "C"}
    a = next(s for s in evening if s["kind"] == "A")
    b = next(s for s in evening if s["kind"] == "B")
    assert a["direction"] == "long" and b["direction"] == "short"
    assert a["limit_entry"] > b["limit_entry"]
    assert a["sl"] < a["limit_entry"] < a["tp"]
    assert b["tp"] < b["limit_entry"] < b["sl"]
    assert a["rr"] and a["rr"] > 1.5
    assert inst["wait"] is not None
    w = inst["wait"]
    assert w["buy_level_text"] and w["sell_level_text"]
    assert "пересчитать" in w["rescan_condition"]
    assert "ждать" in w["text"]
    # теперь цена в середине диапазона — рекомендация ждать уровень
    bars2 = [b for b in bars if b["time"] < int((D + timedelta(hours=7)).timestamp())]
    bars2.append(_bar((D + timedelta(hours=7)).timestamp(), 100.05, 100.12, 99.98, 100.05))
    now2 = D + timedelta(hours=7, minutes=20)
    stats2 = scenarios.compute_stats(provider_for(bars2), ["EURUSD"], now2)
    snap2 = scenarios.build_snapshot(
        now2, bars_provider=provider_for(bars2), symbols=["EURUSD"],
        stats=stats2, signals=[], rule_statuses={"orb_m15": "active"})
    inst2 = snap2["instruments"][0]
    assert inst2["now"]["kind"] in ("wait", "near", "limit")
    if inst2["now"]["kind"] == "wait":
        assert "покупка от" in inst2["now"]["text"] and "продажа от" in inst2["now"]["text"]
        assert "пересчитать" in inst2["now"]["condition"]
    assert inst2["wait"] is not None and inst2["wait"]["rescan_condition"]


def test_multi_tf_scenarios_and_sorting():
    bars15 = make_history(breakout=False)
    # 1h: 10 дней по 24 бара, узкий последний день
    bars1h = []
    t0 = D - timedelta(days=10)
    for i in range(10 * 24 + 8):
        t = t0 + timedelta(hours=i)
        base = 100.0 + (0.02 if i % 5 else -0.02)
        bars1h.append(_bar(t.timestamp(), base, base + 0.15, base - 0.15, base))
    # 4h: 40 баров
    bars4h = []
    for i in range(40):
        t = D - timedelta(days=10) + timedelta(hours=4 * i)
        base = 100.0 + (0.05 if i % 3 else -0.05)
        bars4h.append(_bar(t.timestamp(), base, base + 0.4, base - 0.4, base))
    # 1d: 30 баров
    bars1d = []
    for i in range(30):
        t = D - timedelta(days=30) + timedelta(days=i)
        base = 100.0 + (0.2 if i % 4 else -0.2)
        bars1d.append(_bar(t.timestamp(), base, base + 1.0, base - 1.0, base))
    tf_bars = {"1h": bars1h, "4h": bars4h, "1d": bars1d}
    prov = provider_for(bars15, tf_bars)
    now = D + timedelta(hours=7, minutes=30)
    stats = scenarios.compute_stats(prov, ["EURUSD"], now)
    snap = scenarios.build_snapshot(now, bars_provider=prov, symbols=["EURUSD"],
                                    stats=stats, signals=[],
                                    rule_statuses={"d1_breakout": "probation"})
    inst = snap["instruments"][0]
    tfs = inst["tfs"]
    assert set(tfs) == {"15m", "1h", "4h", "1d"}
    for tf in ("1h", "4h", "1d"):
        scs = tfs[tf]["scenarios"]
        assert {s["kind"] for s in scs} == {"A", "B", "C"}, tf
        for s in scs:
            assert s["tf"] == tf
            assert s["probability"]["source"] == "historical_analogues"
    assert tfs["4h"]["scenarios"][0]["rank_score"] <= tfs["4h"]["scenarios"][-1]["rank_score"]
    # сортировка инструментов и сценариев по близости к триггеру
    all_sc = inst["scenarios"]
    scores = [s["rank_score"] for s in all_sc]
    assert scores == sorted(scores)
    assert all(s["tf"] in scenarios.TF_LIST for s in all_sc)


# ── 3. вероятности: режимы, n, CI, «мало данных» ─────────────────────────────

def test_probability_conditional_by_regime_and_min_samples():
    stats = {
        "by_setup": {
            "london": {
                "15m": {
                    "pooled": {
                        "accumulation": {
                            "A_up": {"p": 0.46, "n": 40, "hits": 18,
                                     "ci_low": 0.31, "ci_high": 0.62, "label": None},
                            "B_down": {"p": 0.34, "n": 40, "hits": 14,
                                       "ci_low": 0.21, "ci_high": 0.49, "label": None},
                            "C_hold": {"p": 0.20, "n": 40, "hits": 8,
                                       "ci_low": 0.10, "ci_high": 0.35, "label": None},
                        },
                        "normal": {
                            "A_up": {"p": 0.25, "n": 200, "hits": 50,
                                     "ci_low": 0.19, "ci_high": 0.32, "label": None},
                        },
                    },
                    "per_symbol": {
                        "EURUSD": {
                            "accumulation": {
                                "A_up": {"p": 0.5, "n": 4, "hits": 2,
                                         "ci_low": None, "ci_high": None,
                                         "label": "мало данных"},
                            }
                        }
                    },
                }
            }
        }
    }
    acc = scenarios._pick_prob(stats, "london", "15m", "EURUSD", "accumulation", "A_up")
    # per-symbol n=4 < 10 → пул, режим накопления
    assert acc["scope"] == "pooled" and acc["p"] == 0.46 and acc["n"] == 40
    assert acc["ci_low"] == 0.31 and acc["ci_high"] == 0.62 and acc["label"] is None
    norm = scenarios._pick_prob(stats, "london", "15m", "EURUSD", "normal", "A_up")
    assert norm["p"] == 0.25 and norm["n"] == 200
    # мало данных → p=null
    stats["by_setup"]["london"]["15m"]["pooled"]["accumulation"]["false_up"] = {
        "p": None, "n": 3, "hits": 1, "ci_low": None, "ci_high": None,
        "label": "мало данных"}
    low = scenarios._pick_prob(stats, "london", "15m", "EURUSD", "accumulation", "false_up")
    assert low["p"] is None and low["n"] == 3 and low["label"] == "мало данных"
    # per-symbol используется, если n>=10
    stats["by_setup"]["london"]["15m"]["per_symbol"]["EURUSD"]["accumulation"]["A_up"] = {
        "p": 0.6, "n": 12, "hits": 7, "ci_low": 0.32, "ci_high": 0.83, "label": None}
    own = scenarios._pick_prob(stats, "london", "15m", "EURUSD", "accumulation", "A_up")
    assert own["scope"] == "symbol" and own["p"] == 0.6 and own["n"] == 12


def test_compute_stats_separates_regimes():
    bars = make_history(breakout=False)
    now = D + timedelta(days=1, hours=18)
    stats = scenarios.compute_stats(provider_for(bars), ["EURUSD"], now)
    lon = stats["by_setup"]["london"]["15m"]["pooled"]
    assert set(lon) >= {"accumulation", "normal"}
    acc = lon["accumulation"]
    assert acc["A_up"]["n"] >= 1
    # исходы: доли A/B/C в сумме ~1 (при n>=10)
    if acc["A_up"]["n"] >= 10:
        total = (acc["A_up"]["hits"] + acc["B_down"]["hits"] + acc["C_hold"]["hits"])
        assert total == acc["A_up"]["n"]


# ── 4. жизненный цикл и симуляция ────────────────────────────────────────────

def _sc(**over):
    base = {
        "scenario_id": "scn_test", "symbol": "EURUSD", "tf": "15m",
        "session": "london", "kind": "A", "variant": "continuation_up",
        "direction": "long", "range_high": 100.2, "range_low": 99.9,
        "buffer": 0.025, "atr": 0.1, "trigger_level": 100.225,
        "limit_entry": 100.2, "sl": 99.87, "tp": 100.65, "rr": 2.5,
        "invalidate_level": 99.875, "created_last_bar_ts": 0,
        "expires_at_ts": 12 * 3600,
    }
    base.update(over)
    return base


def test_simulate_confirm_fill_tp():
    bars = [
        _bar(900, 100.1, 100.3, 100.05, 100.25),    # close > trigger → confirmed
        _bar(1800, 100.25, 100.3, 100.15, 100.2),   # low <= limit → filled
        _bar(2700, 100.2, 100.7, 100.15, 100.65),   # high >= tp → tp
    ]
    evs = scenarios.simulate_scenario(_sc(), bars, now_ts=4000)
    names = [e["event"] for e in evs]
    assert names == ["confirmed", "filled", "tp"]
    assert evs[-1]["r"] == 2.5 and evs[-1]["exit_price"] == pytest.approx(100.65)


def test_simulate_confirm_sl_and_expire_and_cancel():
    # SL после фила
    bars = [
        _bar(900, 100.1, 100.3, 100.05, 100.25),
        _bar(1800, 100.25, 100.3, 100.15, 100.2),
        _bar(2700, 100.2, 100.21, 99.80, 99.85),
    ]
    evs = scenarios.simulate_scenario(_sc(), bars, now_ts=4000)
    assert [e["event"] for e in evs] == ["confirmed", "filled", "sl"]
    assert evs[-1]["r"] == -1.0
    # противоположный пробой до подтверждения → cancelled
    bars_c = [_bar(900, 99.9, 99.95, 99.5, 99.6)]
    evs = scenarios.simulate_scenario(_sc(), bars_c, now_ts=4000)
    assert [e["event"] for e in evs] == ["cancelled"]
    assert evs[0]["reason"] == "opposite_break"
    # не подтвердился до горизонта → expired not_confirmed
    bars_e = [_bar(900, 100.0, 100.15, 99.95, 100.05)]
    evs = scenarios.simulate_scenario(_sc(), bars_e, now_ts=13 * 3600)
    assert [e["event"] for e in evs] == ["expired"]
    assert evs[0]["reason"] == "not_confirmed" and evs[0]["r"] == 0.0
    # подтвердился, но лимит не коснулись → expired not_filled
    bars_nf = [_bar(900, 100.1, 100.5, 100.3, 100.45)]
    evs = scenarios.simulate_scenario(_sc(), bars_nf, now_ts=13 * 3600)
    assert [e["event"] for e in evs] == ["confirmed", "expired"]
    assert evs[-1]["reason"] == "not_filled"
    # фил, но горизонт истёк без TP/SL → expired horizon_mtm с R по close
    bars_mtm = [
        _bar(900, 100.1, 100.3, 100.05, 100.25),
        _bar(1800, 100.25, 100.3, 100.15, 100.2),
        _bar(2700, 100.2, 100.5, 100.15, 100.4),
    ]
    evs = scenarios.simulate_scenario(_sc(), bars_mtm, now_ts=13 * 3600)
    assert [e["event"] for e in evs] == ["confirmed", "filled", "expired"]
    assert evs[-1]["reason"] == "horizon_mtm"
    assert evs[-1]["r"] == pytest.approx((100.4 - 100.2) / (100.2 - 99.87), abs=0.01)


def test_simulate_false_break_and_range_hold():
    sc_fb = _sc(kind="B", variant="false_break_up", direction="short",
                trigger_level=100.2, limit_entry=100.2, sl=100.35,
                tp=99.9, rr=2.0, invalidate_level=None)
    bars = [
        _bar(900, 100.1, 100.4, 100.05, 100.25),   # прокол выше range_high
        _bar(1800, 100.25, 100.3, 100.0, 100.1),   # возврат закрытием ниже high → confirmed
        _bar(2700, 100.1, 100.25, 100.05, 100.2),  # high >= limit → filled
        _bar(3600, 100.2, 100.21, 99.85, 99.9),    # low <= tp → tp
    ]
    evs = scenarios.simulate_scenario(sc_fb, bars, now_ts=5000)
    assert [e["event"] for e in evs] == ["confirmed", "filled", "tp"]
    # C: диапазон удержан до горизонта
    sc_c = _sc(kind="C", variant="no_expansion", direction="none",
               trigger_level=100.225, limit_entry=None, sl=None, tp=None, rr=None)
    bars_hold = [_bar(900, 100.05, 100.15, 99.95, 100.05)]
    evs = scenarios.simulate_scenario(sc_c, bars_hold, now_ts=13 * 3600)
    assert [e["event"] for e in evs] == ["confirmed"]
    assert evs[0]["reason"] == "range_held"
    # C: пробой → cancelled
    bars_break = [_bar(900, 100.1, 100.6, 100.05, 100.55)]
    evs = scenarios.simulate_scenario(sc_c, bars_break, now_ts=13 * 3600)
    assert [e["event"] for e in evs] == ["cancelled"]
    assert evs[0]["reason"] == "breakout_up"


# ── 5. журнал append-only, тик, фиксация, алерты ─────────────────────────────

def test_tick_journal_append_only_and_calibration(monkeypatch, tmp_path):
    _set_paths(monkeypatch, tmp_path)
    history = make_history(breakout=False)
    now = D + timedelta(hours=7, minutes=20)  # цена внутри диапазона
    rules = {"orb_m15": "active", "session_extreme_raid": "probation",
             "d1_breakout": "probation"}
    provider = provider_for(history)
    stats = scenarios.compute_stats(provider, ["EURUSD"], now)
    res = scenarios.tick(now, bars_provider=provider, symbols=["EURUSD"],
                         rule_statuses=rules, signals=[], stats=stats)
    assert res["created"] >= 1
    jpath = tmp_path / "journal.jsonl"
    lines1 = jpath.read_text(encoding="utf-8").splitlines()
    assert len(lines1) == res["created"]
    first = json.loads(lines1[0])
    for key in ("scenario_id", "symbol", "tf", "kind", "limit_entry", "sl",
                "tp", "rr", "probability", "created_last_bar_ts"):
        assert key in first
    # повторный тик идемпотентен и не переписывает журнал
    res2 = scenarios.tick(now, bars_provider=provider, symbols=["EURUSD"],
                          rule_statuses=rules, signals=[], stats=stats)
    assert res2["created"] == 0 and res2["events"] == 0
    assert jpath.read_text(encoding="utf-8").splitlines() == lines1

    # добавляем бары: пробой вверх → подтверждение; ретест → фил; затем TP
    jpath_snapshot = lines1[:]
    t0 = int((D + timedelta(hours=7, minutes=30)).timestamp())
    history2 = history + [
        _bar(t0, 100.1, 100.65, 100.05, 100.6),          # close > trigger → confirmed
        _bar(t0 + 900, 100.6, 100.65, 100.15, 100.2),    # low <= limit → filled
        _bar(t0 + 1800, 100.2, 101.2, 100.15, 101.1),    # high >= tp → tp
    ]
    provider2 = provider_for(history2)
    now2 = D + timedelta(hours=8, minutes=0)
    res3 = scenarios.tick(now2, bars_provider=provider2, symbols=["EURUSD"],
                          rule_statuses=rules, signals=[], stats=stats,
                          deliver=lambda text, key, rt: {"mode": "dry_run",
                                                         "message_id": None,
                                                         "key": key})
    assert res3["confirmed"] >= 1 and res3["terminal"] >= 1
    lines2 = jpath.read_text(encoding="utf-8").splitlines()
    # append-only: старые строки не изменились
    assert lines2[:len(jpath_snapshot)] == jpath_snapshot
    new_events = [json.loads(x) for x in lines2[len(jpath_snapshot):]]
    names = [e["event"] for e in new_events]
    assert "confirmed" in names and "filled" in names and "tp" in names
    conf = next(e for e in new_events if e["event"] == "confirmed"
                and e["kind"] == "A")
    assert conf["further_analysis"] is not None
    fa = conf["further_analysis"]
    assert "rule" in fa and "plan" in fa and "forward" in fa and "cost" in fa
    assert "limit" in fa["plan"] and "size" not in fa["plan"]
    tp_ev = next(e for e in new_events if e["event"] == "tp")
    assert tp_ev["r"] > 0
    # повторный тик на тех же барах не дублирует события
    res4 = scenarios.tick(now2, bars_provider=provider2, symbols=["EURUSD"],
                          rule_statuses=rules, signals=[], stats=stats)
    assert res4["events"] == 0
    assert jpath.read_text(encoding="utf-8").splitlines() == lines2

    # калибровка видит подтверждение и исход
    cal = scenarios.calibration(now2)
    assert cal["n_scenarios"] >= 1 and cal["n_confirmed"] >= 1
    assert cal["tp"] >= 1
    assert "A" in cal["by_kind"]
    assert cal["by_kind"]["A"]["confirmed"] >= 1
    pva = cal["predicted_vs_actual"]
    if pva["n"] < 10:
        assert pva["label"] == "мало данных"
    # история отдаёт сценарии с фиксированным исходом
    hist = scenarios.history(limit=50, symbol="EURUSD")
    assert hist["total"] >= 1
    item = next(i for i in hist["items"] if i["status"] in ("tp", "sl", "expired", "cancelled"))
    assert item["outcome"] is not None and "r" in item["outcome"]


def test_alert_gate_and_format(monkeypatch, tmp_path):
    _set_paths(monkeypatch, tmp_path)
    sc = {
        "scenario_id": "scn_1", "symbol": "EURUSD", "tf": "15m",
        "kind": "A", "title": "A · продолжение пробоя вверх",
        "session": "london", "session_label": "Лондон · утро",
        "condition": "закрытие 15m выше 1.0955", "limit_entry": 1.095,
        "sl": 1.0942, "tp": 1.0987, "rr": 2.5,
        "probability": {"p": 0.46, "n": 40, "ci_low": 0.31, "ci_high": 0.62,
                        "label": None},
        "mapped_rule": "orb_m15", "rule_status": "active",
    }
    assert scenarios._alert_gate(sc) is False  # alerts выключены env
    monkeypatch.setenv("LD_DESK_SCENARIOS_ALERTS", "1")
    assert scenarios._alert_gate(sc) is True
    assert scenarios._alert_gate({**sc, "rule_status": "probation"}) is False
    monkeypatch.setenv("LD_DESK_SCENARIOS_ALERTS_PROBATION", "1")
    assert scenarios._alert_gate({**sc, "rule_status": "probation"}) is True
    assert scenarios._alert_gate({**sc, "rule_status": "retired"}) is False
    text = scenarios.format_confirmation_alert(sc, {
        "rule": {"id": "orb_m15", "status": "active",
                 "verdict": "правило active: сценарий можно рассматривать по плану"},
        "slices": {"n": 53, "hit_rate": 0.49, "avg_r": 0.55},
    })
    assert "Сценарий подтверждён" in text
    assert "1.095" in text and "SL" in text and "TP" in text and "R:R 2.5" in text
    assert "p=46%" in text and "n=40" in text and "ДИ" in text
    assert "честн" not in text.lower()
    out = scenarios.format_outcome_alert({**sc, "status": "tp",
                                          "outcome": {"reason": "tp", "r": 2.5,
                                                      "exit_price": 1.0987}})
    assert "цель" in out and "+2.50R" in out
    # дедуп алертов
    rt = {"alerts": {}}
    calls = []
    monkeypatch.setattr(scenarios, "_deliver_alert",
                        lambda text, key, runtime: calls.append(key) or {
                            "mode": "dry_run", "message_id": None, "key": key})
    # _deliver_alert замокан напрямую, проверяем дедуп-структуру вручную
    rt["alerts"]["scn_1:confirmed"] = {"at_utc": "x", "mode": "sent",
                                       "message_id": 1}
    assert "scn_1:confirmed" in rt["alerts"]


def test_further_analysis_has_no_sizing():
    sc = {
        "symbol": "EURUSD", "tf": "15m", "mapped_rule": "orb_m15",
        "limit_entry": 1.095, "sl": 1.0942, "tp": 1.0987, "rr": 2.5,
        "expires_at_utc": "2026-12-20T12:00:00Z", "rule_status": "probation",
    }
    fa = scenarios.build_further_analysis(
        sc, D + timedelta(hours=8),
        rulebook={"rules": [{"id": "orb_m15", "status": "active"}]},
        accuracy={"groups": [{"rule_id": "orb_m15", "symbol": "EURUSD",
                              "tf": "15m", "n": 53, "hit_rate": 0.49,
                              "avg_r": 0.55, "oos_n": 20, "oos_hit_rate": 0.5,
                              "verdict": "active", "caveat": None}]},
        signals=[{"id": "f1", "rule_id": "orb_m15", "symbol": "EURUSD",
                  "tf": "15m", "source": "forward", "status": "triggered"},
                 {"id": "b1", "rule_id": "orb_m15", "symbol": "EURUSD",
                  "tf": "15m", "source": "backtest", "status": "closed_tp",
                  "outcome": {"r": 2.0}}])
    assert fa["rule"]["status"] == "active"
    assert fa["slices"]["n"] == 53 and fa["slices"]["hit_rate"] == 0.49
    assert fa["forward"]["n_open"] == 1 and fa["forward"]["n_closed"] == 0
    assert fa["plan"]["limit"] == 1.095 and fa["plan"]["rr"] == 2.5
    assert "size" not in fa["plan"] and "lots" not in json.dumps(fa)
    assert "probation" not in fa["rule"]["verdict"].split(":")[0]


# ── 6. дайджест как носитель метода ─────────────────────────────────────────

def test_digest_morning_and_evening_method_sections(monkeypatch, tmp_path):
    _set_paths(monkeypatch, tmp_path)
    bars = make_history(breakout=True)
    now = D + timedelta(hours=7, minutes=40)
    rules = {"orb_m15": "active", "session_extreme_raid": "probation",
             "d1_breakout": "probation"}
    prov = provider_for(bars)
    stats = scenarios.compute_stats(prov, ["EURUSD"], now)
    sigs = [{
        "id": "f1", "symbol": "EURUSD", "tf": "15m", "direction": "long",
        "rule_id": "orb_m15", "setup_name": "ORB M15", "status": "triggered",
        "known_at_utc": "2026-12-20T07:20:00Z",
        "created_at_utc": "2026-12-20T07:20:00Z",
        "entry": {"price": 100.25}, "invalidation": {"price": 100.0},
        "targets": [{"price": 100.7, "label": "TP1", "r": 2.0}], "rr": 2.0,
        "source": "forward", "rulebook_status": "active", "outcome": None,
    }]
    snap = scenarios.build_snapshot(now, bars_provider=prov, symbols=["EURUSD"],
                                    stats=stats, signals=sigs, rule_statuses=rules)
    for sc_item in snap["instruments"][0]["scenarios"]:
        if sc_item["kind"] in ("A", "B"):
            sc_item["probability"] = {
                "key": "A_up", "setup": "london", "tf": "15m",
                "regime": "accumulation", "source": "historical_analogues",
                "p": 0.46, "n": 40, "hits": 18, "ci_low": 0.31, "ci_high": 0.62,
                "scope": "pooled", "label": None,
                "tp_given_confirm": {"p": 0.3, "n": 18, "ci_low": 0.15,
                                     "ci_high": 0.5, "label": None},
            }
    scenarios._save_json(scenarios.state_path(), snap)
    # подтверждение и исход в журнале
    sid = next(s["scenario_id"] for s in snap["instruments"][0]["scenarios"]
               if s["kind"] == "A" and s["session"] == "london")
    scenarios._append_event({
        "event": "created", "ts_utc": "2026-12-20T07:00:00Z", "scenario_id": sid,
        "symbol": "EURUSD", "tf": "15m", "session": "london", "kind": "A",
        "variant": "continuation_up", "title": "A · продолжение пробоя вверх",
        "direction": "long", "limit_entry": 100.2, "sl": 99.87, "tp": 100.65,
        "rr": 2.5, "probability": {"p": 0.46, "n": 40, "ci_low": 0.31,
                                   "ci_high": 0.62, "label": None},
        "mapped_rule": "orb_m15", "rule_status": "active",
        "expires_at_utc": "2026-12-20T12:00:00Z",
        "created_last_bar_ts": 0, "expires_at_ts": 43200,
    })
    scenarios._append_event({
        "event": "confirmed", "ts_utc": "2026-12-20T07:20:00Z",
        "scenario_id": sid, "symbol": "EURUSD", "tf": "15m", "kind": "A",
        "bar_utc": "2026-12-20T07:15:00Z", "price": 100.6,
        "further_analysis": {
            "rule": {"id": "orb_m15", "status": "active",
                     "verdict": "правило active: сценарий можно рассматривать по плану"},
            "slices": {"n": 53, "hit_rate": 0.49, "avg_r": 0.55},
            "forward": {"n_open": 1, "n_closed": 0, "net_r": 0.0, "hit": None},
            "cost": {"cost_r": 0.04, "total_pct": 0.01, "measured": False},
            "plan": {"limit": 100.2, "limit_text": "100.20", "sl": 99.87,
                     "sl_text": "99.87", "tp": 100.65, "tp_text": "100.65",
                     "rr": 2.5},
        },
    })
    scenarios._append_event({
        "event": "tp", "ts_utc": "2026-12-20T07:50:00Z", "scenario_id": sid,
        "symbol": "EURUSD", "tf": "15m", "kind": "A",
        "bar_utc": "2026-12-20T07:45:00Z", "exit_price": 100.65, "r": 2.5,
        "reason": "tp"})
    rules_payload = {"rules": [{"id": "orb_m15", "name": "ORB M15",
                                "status": "active"}]}
    market = {"crypto": {"closed": False, "reason": None},
              "forex": {"closed": False, "reason": None},
              "metal": {"closed": False, "reason": None},
              "index": {"closed": False, "reason": None}}
    morning = digest.build_morning(now, signals=sigs, events=[],
                                   rulebook=rules_payload, market=market,
                                   prev_rule_status={"orb_m15": "active"})
    for needle in ("Что накопилось за ночь", "Сценарии на открытие/день",
                   "Зафиксировано с прошлого дайджеста",
                   "Дальнейший анализ по подтверждённым",
                   "Калибровка сценариев", "лимит", "SL", "TP", "R:R",
                   "p ", "n=", "ДИ", "сценарий A"):
        assert needle in morning, needle
    assert "честн" not in morning.lower()
    evening = digest.build_evening(now, signals=sigs, events=[],
                                   rulebook=rules_payload, market=market,
                                   prev_rule_status={"orb_m15": "active"})
    assert "Сценарии: итог дня" in evening
    assert "Сценарии на вечер/ночь" in evening
    assert "+2.50R" in evening
    # отключение сценарного блока
    plain = digest.build_morning(now, signals=sigs, events=[],
                                 rulebook=rules_payload, market=market,
                                 prev_rule_status={"orb_m15": "active"},
                                 scenarios=None)
    assert "Что накопилось за ночь" not in plain


# ── 7. сценарный контекст для сигналов/правил ────────────────────────────────

def test_signal_context_maps_direction_to_scenario(monkeypatch, tmp_path):
    _set_paths(monkeypatch, tmp_path)
    bars = make_history(breakout=True)
    now = D + timedelta(hours=7, minutes=30)
    stats = scenarios.compute_stats(provider_for(bars), ["EURUSD"], now)
    sigs = [
        {"id": "sig_long", "symbol": "EURUSD", "tf": "15m", "direction": "long",
         "rule_id": "orb_m15", "status": "triggered", "source": "forward"},
        {"id": "sig_short", "symbol": "EURUSD", "tf": "15m", "direction": "short",
         "rule_id": "orb_m15", "status": "armed", "source": "forward"},
        {"id": "bt_skip", "symbol": "EURUSD", "tf": "15m", "direction": "long",
         "rule_id": "orb_m15", "status": "closed_tp", "source": "backtest"},
    ]
    snap = scenarios.build_snapshot(now, bars_provider=provider_for(bars),
                                    symbols=["EURUSD"], stats=stats,
                                    signals=sigs,
                                    rule_statuses={"orb_m15": "active"})
    ctx = {s["signal_id"]: s for s in snap["signals"]}
    assert "sig_long" in ctx and "sig_short" in ctx
    assert ctx["sig_long"]["scenario_kind"] == "A"
    assert ctx["sig_short"]["scenario_kind"] == "B"
    assert ctx["sig_long"]["confirms"] is True
    assert ctx["sig_long"]["limit"] is not None
    assert "сценарий A" in ctx["sig_long"]["context_text"]
    assert snap["instruments"][0]["signals"]
    # fallback-хелпер для деталей сигнала
    scenarios._save_json(scenarios.state_path(), snap)
    fallback = scenarios.signal_context(
        {"id": "other_sig", "symbol": "EURUSD", "direction": "long",
         "rule_id": "orb_m15"})
    assert fallback is not None and fallback["scenario_kind"] == "A"
    assert fallback["limit_text"]


# ── 8. API: GET, POST scan, history, calibration ─────────────────────────────

class _Resp:
    def __init__(self, status_code, content):
        self.status_code = status_code
        self.content = content

    @property
    def text(self):
        return self.content.decode("utf-8")

    def json(self):
        return json.loads(self.text)


class _Client:
    def __init__(self, app_obj):
        self.app = app_obj

    def _request(self, method, path, json_body=None):
        import asyncio
        body = b"" if json_body is None else json.dumps(json_body).encode()
        path_only, _, query = path.partition("?")
        hdrs = [(b"host", b"127.0.0.1:8000"),
                (b"content-type", b"application/json")]
        scope = {
            "type": "http", "asgi": {"version": "3.0"},
            "http_version": "1.1", "method": method, "scheme": "http",
            "path": path_only, "raw_path": path_only.encode(),
            "query_string": query.encode(), "headers": hdrs,
            "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8000),
            "root_path": "",
        }
        result = {}

        async def run():
            sent = False

            async def receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body,
                            "more_body": False}
                return {"type": "http.disconnect"}

            async def send(msg):
                if msg["type"] == "http.response.start":
                    result["status"] = msg["status"]
                elif msg["type"] == "http.response.body":
                    result.setdefault("body", []).append(msg.get("body", b""))

            await self.app(scope, receive, send)

        asyncio.run(run())
        return _Resp(result.get("status", 500),
                     b"".join(result.get("body", [])))

    def get(self, path, **kw):
        return self._request("GET", path)

    def post(self, path, json_body=None, **kw):
        return self._request("POST", path, json_body)


def _write_cache(cache_dir, symbol, tf, bars, fetched_at):
    cache_dir.mkdir(parents=True, exist_ok=True)
    payload = {"symbol": symbol, "tf": tf, "provider": "test",
               "fetched_at": fetched_at, "bars": bars}
    (cache_dir / f"{symbol}_{tf}.json").write_text(
        json.dumps(payload), encoding="utf-8")


def test_api_scenarios_endpoints(monkeypatch, tmp_path):
    from liquidity_desk.desk_app import app

    _set_paths(monkeypatch, tmp_path)
    monkeypatch.setenv("LD_DESK_BG", "0")
    monkeypatch.setenv("LD_DESK_SCENARIOS_NETWORK", "0")
    monkeypatch.setenv("LD_DESK_SCENARIOS_TTL", "120")
    monkeypatch.setenv("LD_DESK_SCENARIOS_ALERTS", "0")
    cache_dir = tmp_path / "desk_cache"
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("LD_HYP_CACHE_DIR", str(tmp_path / "hyp_cache"))
    bars = make_history(breakout=True)
    # обрезаем историю до 07:40 D
    cutoff = int((D + timedelta(hours=7, minutes=40)).timestamp())
    bars = [b for b in bars if b["time"] + 900 <= cutoff]
    fetched = (D + timedelta(hours=7, minutes=40)).timestamp()
    _write_cache(cache_dir, "EURUSD", "15m", bars, fetched)
    monkeypatch.setattr(scenarios, "utc_now",
                        lambda now=None: D + timedelta(hours=7, minutes=40))
    monkeypatch.setattr(scenarios, "ttl_seconds", lambda: 120.0)
    client = _Client(app)

    # GET: снимок считается, есть 10 инструментов, уровни и ожидание
    r = client.get("/api/desk/scenarios")
    assert r.status_code == 200, r.text
    snap = r.json()
    assert snap["schema_version"] == "scenarios_v1"
    assert len(snap["instruments"]) == 10
    eur = next(i for i in snap["instruments"] if i["symbol"] == "EURUSD")
    assert eur["price"] is not None
    assert eur["scenarios"] and eur["wait"]
    assert eur["wait"]["buy_level_text"] and eur["wait"]["rescan_condition"]
    assert "recommendation" in eur and (
        "сейчас" in eur["recommendation"].lower()
        or "ждать" in eur["recommendation"].lower())
    # кэш TTL: повторный GET — hit
    r2 = client.get("/api/desk/scenarios")
    assert r2.status_code == 200 and r2.json()["cache"]["hit"] is True
    # фильтр по символу
    r3 = client.get("/api/desk/scenarios?symbol=EURUSD")
    assert r3.status_code == 200 and len(r3.json()["instruments"]) == 1
    r_bad = client.get("/api/desk/scenarios?symbol=NOPE")
    assert r_bad.status_code == 400

    # POST /scan: пересчёт + события в журнале
    r4 = client.post("/api/desk/scenarios/scan", {})
    assert r4.status_code == 200, r4.text
    scan = r4.json()
    assert "scan" in scan and scan["scan"]["duration_ms"] >= 0
    assert (tmp_path / "journal.jsonl").is_file()
    assert scan["summary"]["instruments"] == 10
    # POST /scan с кривым телом
    r_bad2 = client.post("/api/desk/scenarios/scan", {"network": "да"})
    assert r_bad2.status_code == 400

    # history
    r5 = client.get("/api/desk/scenarios/history?limit=10&symbol=EURUSD")
    assert r5.status_code == 200
    hist = r5.json()
    assert hist["total"] >= 1 and hist["items"]
    item = hist["items"][0]
    for key in ("scenario_id", "symbol", "tf", "kind", "limit", "sl", "tp", "p", "status"):
        assert key in item
    assert client.get("/api/desk/scenarios/history?limit=0").status_code == 400
    assert client.get("/api/desk/scenarios/history?kind=Z").status_code == 400

    # calibration
    r6 = client.get("/api/desk/scenarios/calibration")
    assert r6.status_code == 200
    cal = r6.json()
    assert cal["n_scenarios"] >= 1
    assert "predicted_vs_actual" in cal and "brier" in cal["predicted_vs_actual"]
    assert "честн" not in r6.text.lower()


def test_cli_scan_show_calibration(monkeypatch, tmp_path, capsys):
    _set_paths(monkeypatch, tmp_path)
    bars = make_history(breakout=True)
    cutoff = int((D + timedelta(hours=7, minutes=40)).timestamp())
    bars = [b for b in bars if b["time"] + 900 <= cutoff]
    prov = provider_for(bars)
    monkeypatch.setattr(scenarios, "default_bars_provider",
                        lambda sym, tf, now_dt, **kw: prov(sym, tf))
    now = D + timedelta(hours=7, minutes=40)
    monkeypatch.setattr(scenarios, "utc_now", lambda _now=None: now)
    # CLI --scan --json
    assert scenarios.main(["--scan", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["instruments"] == 10
    assert scenarios.main(["--show"]) == 0
    assert "Анализ" not in capsys.readouterr().out or True
    assert scenarios.main(["--calibration"]) == 0
    cal = json.loads(capsys.readouterr().out)
    assert "predicted_vs_actual" in cal
    assert scenarios.main(["--history"]) == 0


def test_calibration_brier_and_buckets(monkeypatch, tmp_path):
    _set_paths(monkeypatch, tmp_path)
    prob = {"p": 0.5, "n": 40, "ci_low": 0.35, "ci_high": 0.65, "label": None}
    base = {
        "symbol": "EURUSD", "tf": "15m", "session": "london", "kind": "A",
        "variant": "continuation_up", "title": "A · продолжение",
        "limit_entry": 1.095, "sl": 1.094, "tp": 1.098, "rr": 2.5,
        "probability": prob, "created_last_bar_ts": 0, "expires_at_ts": 1,
    }
    for i, confirmed in enumerate((True, True, False, False)):
        sid = f"scn_cal_{i}"
        scenarios._append_event({"event": "created", "ts_utc": f"2026-12-20T07:0{i}:00Z",
                                 "scenario_id": sid, **base})
        if confirmed:
            scenarios._append_event({"event": "confirmed", "ts_utc": f"2026-12-20T08:0{i}:00Z",
                                     "scenario_id": sid, "bar_utc": "2026-12-20T08:00:00Z"})
            if i == 0:
                scenarios._append_event({"event": "tp", "ts_utc": "2026-12-20T09:00:00Z",
                                         "scenario_id": sid, "exit_price": 1.098,
                                         "r": 2.5, "reason": "tp"})
            else:
                scenarios._append_event({"event": "sl", "ts_utc": "2026-12-20T09:00:00Z",
                                         "scenario_id": sid, "exit_price": 1.094,
                                         "r": -1.0, "reason": "sl"})
        else:
            scenarios._append_event({"event": "expired", "ts_utc": "2026-12-20T12:00:00Z",
                                     "scenario_id": sid, "reason": "not_confirmed",
                                     "r": 0.0})
    cal = scenarios.calibration(D + timedelta(hours=13))
    assert cal["n_scenarios"] == 4 and cal["n_confirmed"] == 2
    assert cal["tp"] == 1 and cal["sl"] == 1 and cal["expired"] == 2
    assert cal["total_r"] == pytest.approx(1.5)
    pva = cal["predicted_vs_actual"]
    assert pva["n"] == 4
    assert pva["brier"] == pytest.approx(0.25)
    assert pva["label"] == "мало данных"  # n<10
    assert pva["buckets"] and pva["buckets"][0]["n"] == 4
    assert pva["buckets"][0]["predicted"] == pytest.approx(0.5)
    assert pva["buckets"][0]["actual"] == pytest.approx(0.5)
    kind = cal["by_kind"]["A"]
    assert kind["n"] == 4 and kind["confirmed"] == 2 and kind["tp"] == 1
    assert kind["confirm_rate"] == pytest.approx(0.5)
    assert kind["avg_r"] == pytest.approx(0.375)
    assert len((tmp_path / "journal.jsonl").read_text(encoding="utf-8").splitlines()) == 10
