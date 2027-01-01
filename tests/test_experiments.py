"""Форвардные paper-эксперименты: геометрия, грейдер, дедуп, изоляция, отчёт."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import pytest

from liquidity_desk.desk import context as context_mod
from liquidity_desk.desk import experiments as exp_mod
from liquidity_desk.desk import forward, grader, journal
from liquidity_desk.desk.models import iso_utc

try:
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover
    TestClient = None


def _ts(year, month, day, hour=0, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp())


def _dt(ts):
    return datetime.fromtimestamp(ts, timezone.utc)


def _orb_bars():
    """62 закрытых M15-бара (последний 07:15 UTC — пробой ORB) + формирующийся 07:30."""
    start = _ts(2026, 11, 30, 16, 0)
    bars = []
    for i in range(62):
        t = start + i * 900
        if i < 60:
            o, c, h, l = 100.0, (100.05 if i % 2 else 99.95), 100.2, 99.8
        elif i == 60:
            o, h, l, c = 100.0, 100.5, 99.5, 100.0
        else:
            o, h, l, c = 100.0, 101.5, 99.9, 101.2
        bars.append({"time": t, "open": o, "high": h, "low": l,
                     "close": c, "volume": 100.0})
    bars.append({"time": start + 62 * 900, "open": 101.4, "high": 101.6,
                 "low": 101.2, "close": 101.5, "volume": 100.0})
    return bars


def _eqh_bars():
    """62 закрытых M15-бара с двумя равными хаями и свипом на последнем баре."""
    start = _ts(2026, 11, 30, 16, 0)
    bars = []
    for i in range(62):
        t = start + i * 900
        h = 100.0 + (0.1 if i % 2 else 0.0)
        l = 99.0 - (0.1 if i % 2 else 0.0)
        o, c = 99.6, 99.6
        if i == 50:
            h = 100.5
        elif i == 56:
            h = 100.55
        elif i == 60:
            o, h, l, c = 100.6, 100.8, 99.6, 100.7
        elif i == 61:
            o, h, l, c = 100.1, 101.0, 99.2, 100.2
        bars.append({"time": t, "open": o, "high": h, "low": l,
                     "close": c, "volume": 100.0})
    bars.append({"time": start + 62 * 900, "open": 100.1, "high": 100.3,
                 "low": 100.0, "close": 100.2, "volume": 100.0})
    return bars


def _write_cache(cache_dir, symbol, tf, bars, fetched_at):
    cache_dir.mkdir(parents=True, exist_ok=True)
    payload = {"symbol": symbol, "tf": tf, "provider": "test",
               "fetched_at": fetched_at, "bars": bars}
    (cache_dir / f"{symbol}_{tf}.json").write_text(
        json.dumps(payload), encoding="utf-8")


@pytest.fixture
def exp_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_EXPERIMENTS", str(tmp_path / "desk_experiments.jsonl"))
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "desk_predictions.jsonl"))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "desk_settings.json"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LD_DESK_BG", "0")
    monkeypatch.setenv("LD_DESK_FORWARD", "0")
    monkeypatch.setenv("LD_DESK_NETWORK", "0")
    monkeypatch.setenv("LD_DESK_ALERTS", "0")
    monkeypatch.setenv("LD_DESK_REPLAY", str(tmp_path / "desk_replay.json"))
    monkeypatch.setenv("LD_DESK_REPLAY_JOURNAL", str(tmp_path / "replay_journal.jsonl"))
    monkeypatch.setenv("LD_DESK_FORWARD_STATE", str(tmp_path / "forward.json"))
    monkeypatch.setenv("LD_DESK_FORWARD_DAILY", str(tmp_path / "forward_daily.json"))
    monkeypatch.setenv("LD_DESK_FORWARD_INTERVAL_SEC", "60")
    monkeypatch.setenv("LD_DESK_FORWARD_SYMBOLS", "EURUSD")
    monkeypatch.setenv("LD_PAPER_STATE", str(tmp_path / "paper_state.json"))
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "agent_events.jsonl"))
    monkeypatch.setenv("LD_D1_SIGNALS", str(tmp_path / "d1_signals.json"))
    monkeypatch.setenv("LD_MTF_SIGNALS", str(tmp_path / "mtf_signals.json"))
    monkeypatch.setenv("LD_SIGNALS_LOG", str(tmp_path / "signals_log.json"))
    (tmp_path / "desk_settings.json").write_text(
        json.dumps({"watchlist": ["EURUSD"], "timeframes": ["15m", "1d"],
                    "locale": "ru"}), encoding="utf-8")
    return tmp_path


def _write_base_forward(path, *, sid, symbol="EURUSD", rule_id="orb_m15",
                        bar_time=0, known_at=None, r=1.0, reason="tp",
                        late=False):
    sig = {
        "id": sid, "symbol": symbol, "tf": "15m", "direction": "long",
        "rule_id": rule_id, "rule_version": "1", "setup_name": rule_id,
        "status": "closed_tp" if reason == "tp" else "closed_sl",
        "created_at_utc": known_at, "known_at_utc": known_at,
        "expires_at_utc": known_at, "window_bars": 32,
        "entry": {"price": 100.0, "zone": None},
        "invalidation": {"price": 99.0, "reason": "stop"},
        "targets": [{"price": 102.0, "label": "TP1", "r": 2.0}],
        "rr": 2.0, "rationale": {"facts": [], "mechanism": "m",
                                 "rule_summary": "r", "invalidation_text": "i"},
        "stats": None, "context": None, "source": "forward",
        "rulebook_status": "probation", "bar_time": bar_time,
        "forward_run_id": "fwd_test", "detected_at_utc": known_at,
        "late": late, "outcome": {
            "r": r, "gross_r": r + 0.05, "cost_r": 0.05, "reason": reason,
            "exit_at_utc": known_at, "exit_price": 102.0, "mfe_r": 2.0,
            "mae_r": -0.2, "bars_to_target": 4, "costs_measured": False,
            "costs_source": "assumption",
        },
    }
    journal.record_signal(sig, path=path, now=known_at)


def _closed_experiment_record(exp_id, i, *, symbol="EURUSD", rule_id="orb_m15",
                              r=0.5, reason="tp", bar_time=None, late=False,
                              base_rule_id=None):
    base_rule_id = base_rule_id or ("orb_m15" if exp_id == "exp_orb_wide_maker"
                                    else "equal_highs_lows_sweep")
    bar_time = bar_time if bar_time is not None else 1796108400 + i * 900
    return {
        "schema_version": exp_mod.SCHEMA_VERSION,
        "id": f"exp_{exp_id}_{i}",
        "experiment_id": exp_id, "base_rule_id": base_rule_id,
        "rule_id": exp_id, "rule_version": "exp1", "setup_name": exp_id,
        "tf": "15m", "symbol": symbol, "direction": "long",
        "status": "closed_tp" if reason == "tp" else "closed_sl",
        "created_at_utc": iso_utc(bar_time + 905),
        "known_at_utc": iso_utc(bar_time + 905),
        "expires_at_utc": iso_utc(bar_time + 900 + 32 * 900),
        "window_bars": 32, "bar_time": bar_time,
        "entry": {"price": 100.0, "zone": None},
        "invalidation": {"price": 94.0, "reason": "stop ×3"},
        "targets": [{"price": 112.0, "label": "TP1", "r": 2.0}],
        "rr": 2.0, "risk": 6.0, "risk_base": 2.0, "base_stop": 98.0,
        "stop_mult": 3.0, "cost_model": exp_mod.COST_MODEL,
        "cost_r": 0.04, "costs_source": "maker_both_v1:assumption",
        "costs_measured": False, "source": "experiment",
        "rulebook_status": "experiment", "late": late, "late_sec": 0.0,
        "outcome": {
            "r": r, "gross_r": r + 0.04, "cost_r": 0.04, "reason": reason,
            "exit_at_utc": iso_utc(bar_time + 900 + 2 * 900),
            "exit_price": 112.0, "mfe_r": 2.0, "mae_r": -0.2,
            "bars_to_target": 2, "costs_measured": False,
            "costs_source": "maker_both_v1:assumption",
            "cost_model": exp_mod.COST_MODEL,
        },
    }


def _grade_with_experiment_cost(sig, bars, now):
    graded = grader.grade_signal(sig, bars, now=now)
    assert graded is not None
    return exp_mod._apply_experiment_cost(graded)


# ── геометрия и издержки ─────────────────────────────────────────────────────

def test_variants_defined():
    ids = [v["experiment_id"] for v in exp_mod.VARIANTS]
    assert ids == ["exp_orb_wide_maker", "exp_eqh_wide_maker"]
    assert exp_mod.VARIANTS[0]["base_rule_id"] == "orb_m15"
    assert exp_mod.VARIANTS[1]["base_rule_id"] == "equal_highs_lows_sweep"
    assert all(v["stop_mult"] == 3.0 for v in exp_mod.VARIANTS)
    assert exp_mod.COST_MODEL_DOC["fills_measured"] is False
    assert "0.5*spread_pct" in exp_mod.COST_MODEL_DOC["formula"]


def test_geometry_matches_entry_analysis():
    from liquidity_desk.research import entry_analysis as ea

    long_geo = exp_mod.variant_geometry(100.0, 98.0, 1, 2.0)
    assert long_geo["risk_base"] == pytest.approx(2.0)
    assert long_geo["risk"] == pytest.approx(6.0)
    assert long_geo["stop"] == pytest.approx(94.0)
    assert long_geo["target"] == pytest.approx(112.0)

    short_geo = exp_mod.variant_geometry(100.0, 102.0, -1, 1.5)
    assert short_geo["risk_base"] == pytest.approx(2.0)
    assert short_geo["risk"] == pytest.approx(6.0)
    assert short_geo["stop"] == pytest.approx(106.0)
    assert short_geo["target"] == pytest.approx(91.0)

    assert exp_mod.variant_geometry(100.0, 101.0, 1, 2.0) is None
    assert exp_mod.variant_geometry(100.0, 98.0, 1, 0.0) is None

    start = _ts(2026, 12, 1)
    bars_stop = [
        {"time": start, "open": 100.0, "high": 100.1, "low": 99.9, "close": 100.0},
        {"time": start + 900, "open": 100.0, "high": 101.0, "low": 93.0, "close": 94.5},
    ]
    bars_tp = [
        {"time": start, "open": 100.0, "high": 100.1, "low": 99.9, "close": 100.0},
        {"time": start + 900, "open": 100.0, "high": 112.5, "low": 99.0, "close": 112.0},
    ]
    variant = exp_mod.VARIANTS[0]
    sig = exp_mod._build_signal(variant, "EURUSD", 1, 100.0, 98.0, 2.0, 2,
                                start, _dt(start + 905), "run_test")
    assert sig["risk"] == pytest.approx(6.0)
    assert sig["invalidation"]["price"] == pytest.approx(94.0)
    assert sig["targets"][0]["price"] == pytest.approx(112.0)

    now = _dt(start + 1805)
    sim_stop = ea._simulate(bars_stop, start, 900, 100.0, 98.0, 1, 2.0, 1,
                            stop_mult=3.0)
    graded_stop = _grade_with_experiment_cost(sig, bars_stop, now)
    assert sim_stop["reason"] == graded_stop["outcome"]["reason"] == "sl"
    assert sim_stop["gross_r"] == pytest.approx(-1.0)
    assert graded_stop["outcome"]["gross_r"] == pytest.approx(-1.0)
    assert graded_stop["status"] == "closed_sl"

    sim_tp = ea._simulate(bars_tp, start, 900, 100.0, 98.0, 1, 2.0, 1,
                          stop_mult=3.0)
    graded_tp = _grade_with_experiment_cost(sig, bars_tp, now)
    assert sim_tp["reason"] == graded_tp["outcome"]["reason"] == "tp"
    assert sim_tp["gross_r"] == pytest.approx(2.0)
    assert graded_tp["outcome"]["gross_r"] == pytest.approx(2.0)
    assert graded_tp["status"] == "closed_tp"


def test_cost_model_matches_entry_analysis_maker_both():
    from liquidity_desk.research import entry_analysis as ea

    store = ea.BarsStore("/nonexistent")
    params = ea._cost_params(store)
    for sym in ("EURUSD", "BTCUSD", "XAUUSD", "DAX"):
        rec = {"symbol": sym, "entry": 50000.0 if sym == "BTCUSD" else 100.0}
        for risk in (500.0 if sym == "BTCUSD" else 6.0,):
            for days in (0.0, 0.5):
                ea_cost = ea._variant_cost(rec, days, risk, params, "maker_both")
                ours = exp_mod.cost_for_signal(sym, rec["entry"], risk, days)
                assert ours["cost_r"] == pytest.approx(ea_cost, abs=1e-12), sym
    eur = exp_mod.cost_for_signal("EURUSD", 100.0, 6.0, 0.0)
    assert eur["measured"] is False
    assert eur["source"] == "maker_both_v1:assumption"
    btc = exp_mod.cost_for_signal("BTCUSD", 50000.0, 500.0, 0.0)
    assert btc["measured"] is True
    assert btc["source"].startswith("maker_both_v1:")
    assert "binance" in btc["source"]


# ── грейдер ──────────────────────────────────────────────────────────────────

def test_stop_first_and_outcome_fields():
    start = _ts(2026, 12, 1, 7, 0)
    variant = exp_mod.VARIANTS[0]
    sig = exp_mod._build_signal(variant, "EURUSD", 1, 100.0, 98.0, 2.0, 2,
                                start, _dt(start + 905), "run_test")
    now = _dt(start + 1805)
    both = [
        {"time": start, "open": 100.0, "high": 100.1, "low": 99.9, "close": 100.0},
        {"time": start + 900, "open": 100.0, "high": 113.0, "low": 93.0, "close": 100.0},
    ]
    graded = _grade_with_experiment_cost(sig, both, now)
    assert graded["outcome"]["reason"] == "sl"
    assert graded["outcome"]["gross_r"] == pytest.approx(-1.0)
    assert graded["outcome"]["cost_r"] > 0
    assert graded["outcome"]["r"] == pytest.approx(
        -1.0 - graded["outcome"]["cost_r"], abs=1e-4)
    assert graded["outcome"]["costs_measured"] is False
    assert graded["outcome"]["costs_source"] == "maker_both_v1:assumption"
    assert graded["outcome"]["cost_model"] == exp_mod.COST_MODEL
    assert graded["cost_r"] == graded["outcome"]["cost_r"]

    timeout_bars = [
        {"time": start, "open": 100.0, "high": 100.1, "low": 99.9, "close": 100.0},
        {"time": start + 900, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
        {"time": start + 1800, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5},
    ]
    graded_to = _grade_with_experiment_cost(sig, timeout_bars, _dt(start + 2705))
    assert graded_to["outcome"]["reason"] == "timeout"
    assert graded_to["status"] == "closed_timeout"
    assert graded_to["outcome"]["gross_r"] == pytest.approx(0.5 / 6.0, abs=1e-4)
    assert graded_to["outcome"]["r"] == pytest.approx(
        graded_to["outcome"]["gross_r"] - graded_to["outcome"]["cost_r"], abs=1e-4)


# ── сканирование, дедуп, грейдинг ────────────────────────────────────────────

def test_scan_orb_creates_signal_geometry_and_dedup(exp_env):
    bars = _orb_bars()
    now = datetime(2026, 12, 1, 7, 35, tzinfo=timezone.utc)
    _write_cache(exp_env / "cache", "EURUSD", "15m", bars, now.timestamp())

    res = exp_mod.tick(now=now, allow_network=False, symbols=["EURUSD"])
    assert res["created"] == 1
    assert res["scanned"] == 1
    assert res["open"] == 1
    assert res["graded"] == 0
    assert res["errors"] == []
    assert not exp_mod.lock_path().exists()

    sigs = exp_mod.load_signals()
    assert len(sigs) == 1
    sig = sigs[0]
    assert sig["experiment_id"] == "exp_orb_wide_maker"
    assert sig["base_rule_id"] == "orb_m15"
    assert sig["source"] == "experiment"
    assert sig["rulebook_status"] == "experiment"
    assert sig["direction"] == "long"
    assert sig["status"] == "triggered"
    assert sig["entry"]["price"] == pytest.approx(101.4)
    assert sig["base_stop"] == pytest.approx(99.5)
    assert sig["risk_base"] == pytest.approx(1.9)
    assert sig["risk"] == pytest.approx(5.7)
    assert sig["invalidation"]["price"] == pytest.approx(95.7)
    assert sig["targets"][0]["price"] == pytest.approx(101.4 + 2.0 * 5.7)
    assert sig["rr"] == pytest.approx(2.0)
    assert sig["window_bars"] == 32
    assert sig["bar_time"] == bars[61]["time"]
    assert sig["known_at_utc"] == iso_utc(bars[61]["time"] + 900 + 5)
    assert sig["late"] is False
    assert sig["late_sec"] == 300.0
    assert sig["cost_model"] == exp_mod.COST_MODEL
    assert sig["cost_r"] > 0
    assert sig["costs_source"] == "maker_both_v1:assumption"
    assert sig["costs_measured"] is False
    assert sig["fill_assumption"]["fills_measured"] is False
    assert sig["outcome"] is None

    path = exp_mod.experiments_path()
    lines_before = len(path.read_text(encoding="utf-8").splitlines())
    res2 = exp_mod.tick(now=now, allow_network=False, symbols=["EURUSD"])
    assert res2["created"] == 0
    assert res2["skipped_reasons"].get("duplicate") == 1
    assert len(path.read_text(encoding="utf-8").splitlines()) == lines_before
    assert len(exp_mod.load_signals()) == 1


def test_scan_eqh_variant_geometry(exp_env):
    bars = _eqh_bars()
    now = datetime(2026, 12, 1, 7, 35, tzinfo=timezone.utc)
    _write_cache(exp_env / "cache", "EURUSD", "15m", bars, now.timestamp())
    res = exp_mod.tick(now=now, allow_network=False, symbols=["EURUSD"])
    assert res["created"] == 1
    sig = exp_mod.load_signals()[0]
    assert sig["experiment_id"] == "exp_eqh_wide_maker"
    assert sig["base_rule_id"] == "equal_highs_lows_sweep"
    assert sig["direction"] == "short"
    assert sig["entry"]["price"] == pytest.approx(100.1)
    assert sig["rr"] == pytest.approx(1.5)
    assert sig["window_bars"] == 24
    assert sig["risk_base"] > 0
    assert sig["base_stop"] > 101.0
    assert sig["risk"] == pytest.approx(sig["risk_base"] * 3.0)
    assert sig["invalidation"]["price"] == pytest.approx(
        sig["entry"]["price"] + sig["risk"])
    assert sig["targets"][0]["price"] == pytest.approx(
        sig["entry"]["price"] - 1.5 * sig["risk"])


def test_grading_closes_tp_and_report(exp_env):
    bars = _orb_bars()
    now = datetime(2026, 12, 1, 7, 35, tzinfo=timezone.utc)
    _write_cache(exp_env / "cache", "EURUSD", "15m", bars, now.timestamp())
    res = exp_mod.tick(now=now, allow_network=False, symbols=["EURUSD"])
    assert res["created"] == 1
    sig = exp_mod.load_signals()[0]
    target = sig["targets"][0]["price"]

    later_bars = list(bars[:62])
    later_bars.append({"time": bars[62]["time"], "open": 101.4, "high": 102.0,
                       "low": 101.2, "close": 101.5, "volume": 100.0})
    later_bars.append({"time": bars[62]["time"] + 900, "open": 101.5, "high": 113.0,
                       "low": 101.3, "close": 112.5, "volume": 100.0})
    later_bars.append({"time": bars[62]["time"] + 1800, "open": 112.5, "high": 113.0,
                       "low": 112.0, "close": 112.8, "volume": 100.0})
    now2 = datetime(2026, 12, 1, 8, 5, tzinfo=timezone.utc)
    _write_cache(exp_env / "cache", "EURUSD", "15m", later_bars, now2.timestamp())
    res2 = exp_mod.tick(now=now2, allow_network=False, symbols=["EURUSD"])
    assert res2["graded"] == 1
    assert res2["open"] == 0
    closed = exp_mod.load_signals()[0]
    assert closed["status"] == "closed_tp"
    out = closed["outcome"]
    assert out["reason"] == "tp"
    assert out["gross_r"] == pytest.approx(2.0)
    assert out["exit_price"] == pytest.approx(target)
    assert out["cost_r"] > 0
    assert out["r"] == pytest.approx(2.0 - out["cost_r"], abs=1e-4)
    assert out["costs_source"] == "maker_both_v1:assumption"
    assert out["cost_model"] == exp_mod.COST_MODEL

    rep = exp_mod.report(now=now2)
    assert rep["experiment"] is True
    assert rep["affects_production"] is False
    v = next(x for x in rep["variants"] if x["experiment_id"] == "exp_orb_wide_maker")
    assert v["n"] == 1 and v["closed"] == 1 and v["open"] == 0
    assert v["hit"] == 1
    assert v["hit_rate"] == pytest.approx(1.0)
    assert v["avg_r_net"] == pytest.approx(out["r"])
    assert v["total_r"] == pytest.approx(out["r"])
    assert v["small_sample"] is True
    assert "эксперимент, выборка мала" in v["caveat"]
    assert v["costs_measured"] is False
    assert v["costs_sources"] == ["maker_both_v1:assumption"]
    assert v["base_rule"]["rule_id"] == "orb_m15"

    res3 = exp_mod.tick(now=now2, allow_network=False, symbols=["EURUSD"])
    assert res3["graded"] == 0
    assert exp_mod.load_signals()[0]["outcome"] == out


def test_next_open_missing_skips_and_respects_allow_network(exp_env, monkeypatch):
    bars = _orb_bars()[:62]
    now = datetime(2026, 12, 1, 7, 35, tzinfo=timezone.utc)
    _write_cache(exp_env / "cache", "EURUSD", "15m", bars, now.timestamp())
    res = exp_mod.tick(now=now, allow_network=False, symbols=["EURUSD"])
    assert res["created"] == 0
    assert res["skipped_reasons"].get("next_open_missing") == 2
    assert exp_mod.load_signals() == []

    calls = []
    monkeypatch.setattr(context_mod, "refresh_symbol",
                        lambda *a, **kw: calls.append((a, kw)) or {})
    exp_mod.tick(now=now, allow_network=False, symbols=["EURUSD"])
    assert calls == []
    exp_mod.tick(now=now, allow_network=True, symbols=["EURUSD"])
    assert len(calls) == 1


def test_lock_blocks_and_stale_lock_is_removed(exp_env):
    bars = _orb_bars()
    now = datetime(2026, 12, 1, 7, 35, tzinfo=timezone.utc)
    _write_cache(exp_env / "cache", "EURUSD", "15m", bars, now.timestamp())
    lock = exp_mod.lock_path()
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("999999", encoding="utf-8")
    res = exp_mod.tick(now=now, allow_network=False, symbols=["EURUSD"])
    assert res.get("skipped") == "locked"
    assert res["created"] == 0
    assert exp_mod.load_signals() == []

    old = now.timestamp() - 1000
    os.utime(lock, (old, old))
    res2 = exp_mod.tick(now=now, allow_network=False, symbols=["EURUSD"])
    assert res2["created"] == 1
    assert not lock.exists()


# ── изоляция от продакшн-контура ─────────────────────────────────────────────

def test_forward_tick_writes_experiments_separately_and_isolated(exp_env):
    bars = _orb_bars()
    now = datetime(2026, 12, 1, 7, 35, tzinfo=timezone.utc)
    _write_cache(exp_env / "cache", "EURUSD", "15m", bars, now.timestamp())
    res = forward.tick(now=now, allow_network=False, symbols=["EURUSD"])
    assert res["errors"] == []
    assert res["created"] == 1
    assert res["experiments"]["created"] == 1
    assert res["experiments"]["scanned"] == 1
    assert res["alerts"]["sent"] == 0
    assert res["alerts"]["dry_run"] == 0

    exp_sigs = exp_mod.load_signals()
    assert len(exp_sigs) == 1
    exp_id = exp_sigs[0]["id"]
    assert exp_id.startswith("sig_") and "exp_orb_wide_maker" in exp_id

    prod = journal.load_signals()
    assert len(prod) == 1
    base = prod[0]
    assert base["rule_id"] == "orb_m15" and base["source"] == "forward"
    assert base["entry"]["price"] == pytest.approx(101.4)
    assert base["invalidation"]["price"] == pytest.approx(99.5)
    assert base["targets"][0]["price"] == pytest.approx(101.4 + 2.0 * 1.9)
    assert exp_sigs[0]["entry"]["price"] == pytest.approx(101.4)
    assert exp_sigs[0]["invalidation"]["price"] == pytest.approx(95.7)
    assert exp_sigs[0]["targets"][0]["price"] == pytest.approx(112.8)
    assert all(str(s.get("source") or "") != "experiment" for s in prod)
    assert all(not str(s.get("rule_id") or "").startswith("exp_") for s in prod)
    assert all(str(s.get("id") or "") != exp_id for s in prod)
    jpath = journal.journal_path()
    if jpath.is_file():
        text = jpath.read_text(encoding="utf-8")
        assert "exp_orb_wide_maker" not in text
        assert "\"source\": \"experiment\"" not in text

    state = forward.load_state()
    assert not (state.get("alerts") or {})

    if TestClient is not None:
        from liquidity_desk import desk_app
        client = TestClient(desk_app.app, base_url="http://127.0.0.1:8000",
                            client=("127.0.0.1", 50000))
        r = client.get("/api/desk/signals?limit=50")
        assert r.status_code == 200
        body = r.json()
        items = body.get("items") if isinstance(body, dict) else body
        assert all(str(s.get("source") or "") != "experiment" for s in items)
        assert all(not str(s.get("rule_id") or "").startswith("exp_") for s in items)
        assert [(s.get("rule_id"), s.get("source")) for s in items] == [
            ("orb_m15", "forward")]
        fwd = client.get("/api/desk/forward?period=all").json()
        assert fwd["summary"]["n"] == 0
        assert fwd["sample"]["n_signals"] == 1
        assert fwd["sample"]["rules"] == ["orb_m15"]
        lab = client.get("/api/desk/lab/experiments")
        assert lab.status_code == 200
        payload = lab.json()
        assert payload["experiment"] is True
        assert payload["affects_production"] is False
        v = next(x for x in payload["variants"]
                 if x["experiment_id"] == "exp_orb_wide_maker")
        assert v["open"] == 1
        assert v["n"] == 0
        assert "эксперимент, выборка мала" in v["caveat"]
        lab_late = client.get("/api/desk/lab/experiments?include_late=true").json()
        assert lab_late["include_late"] is True


# ── отчётность ───────────────────────────────────────────────────────────────

def test_report_empty_and_cli(exp_env, capsys):
    rep = exp_mod.report(now=datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc))
    assert rep["schema_version"] == exp_mod.SCHEMA_VERSION
    assert rep["experiment"] is True
    assert rep["affects_production"] is False
    assert rep["cost_model"]["id"] == exp_mod.COST_MODEL
    assert len(rep["variants"]) == 2
    for v in rep["variants"]:
        assert v["n"] == 0 and v["open"] == 0 and v["closed"] == 0
        assert v["hit"] == 0
        assert v["hit_rate"] is None
        assert v["avg_r_net"] is None
        assert v["total_r"] is None
        assert v["small_sample"] is True
        assert "эксперимент, выборка мала" in v["caveat"]
        assert v["base_rule"]["n"] == 0
        assert v["base_rule"]["paired"]["n"] == 0
        assert v["late"] == 0
    json.dumps(rep, ensure_ascii=False)

    rc = exp_mod.main(["--report"])
    assert rc == 0
    printed = json.loads(capsys.readouterr().out)
    assert len(printed["variants"]) == 2
    assert printed["experiment"] is True


def test_report_counts_base_comparison_and_small_sample(exp_env):
    now = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    path = exp_mod.experiments_path()
    jpath = journal.journal_path()
    base_t = 1796108400
    # 3 закрытых живых (2 tp, 1 sl) + 1 открытый + 1 закрытый late
    recs = [
        _closed_experiment_record("exp_orb_wide_maker", 1, r=1.0, reason="tp",
                                  bar_time=base_t),
        _closed_experiment_record("exp_orb_wide_maker", 2, r=-1.0, reason="sl",
                                  bar_time=base_t + 900),
        _closed_experiment_record("exp_orb_wide_maker", 3, r=0.5, reason="tp",
                                  bar_time=base_t + 1800),
        _closed_experiment_record("exp_orb_wide_maker", 4, r=2.0, reason="tp",
                                  bar_time=base_t + 2700, late=True),
    ]
    for rec in recs:
        exp_mod.record_signal(rec, now=now)
    open_rec = _closed_experiment_record("exp_orb_wide_maker", 5, r=0.0,
                                         bar_time=base_t + 3600)
    open_rec["status"] = "triggered"
    open_rec["outcome"] = None
    exp_mod.record_signal(open_rec, now=now)

    _write_base_forward(jpath, sid="base_1", bar_time=base_t,
                        known_at=iso_utc(base_t + 905), r=0.25, reason="tp")
    _write_base_forward(jpath, sid="base_2", bar_time=base_t + 900,
                        known_at=iso_utc(base_t + 1805), r=-1.0, reason="sl")

    rep = exp_mod.report(now=now)
    v = next(x for x in rep["variants"] if x["experiment_id"] == "exp_orb_wide_maker")
    assert v["n"] == 3
    assert v["closed"] == 3
    assert v["open"] == 1
    assert v["hit"] == 2
    assert v["hit_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert v["avg_r_net"] == pytest.approx((1.0 - 1.0 + 0.5) / 3, abs=1e-4)
    assert v["total_r"] == pytest.approx(0.5, abs=1e-4)
    assert v["late"] == 1
    assert v["small_sample"] is True
    assert "эксперимент, выборка мала" in v["caveat"]
    base = v["base_rule"]
    assert base["n"] == 2
    assert base["hit"] == 1
    assert base["avg_r_net"] == pytest.approx((0.25 - 1.0) / 2, abs=1e-4)
    assert base["total_r"] == pytest.approx(-0.75, abs=1e-4)
    paired = base["paired"]
    assert paired["n"] == 2
    assert paired["avg_delta_r"] == pytest.approx(((1.0 - 0.25) + (-1.0 - (-1.0))) / 2,
                                                  abs=1e-4)
    assert paired["experiment_avg_r"] == pytest.approx((1.0 - 1.0) / 2, abs=1e-4)
    assert paired["base_avg_r"] == pytest.approx((0.25 - 1.0) / 2, abs=1e-4)

    rep_late = exp_mod.report(now=now, include_late=True)
    v_late = next(x for x in rep_late["variants"]
                  if x["experiment_id"] == "exp_orb_wide_maker")
    assert v_late["n"] == 4
    assert v_late["late"] == 1
    assert v_late["late_excluded"] is False
    assert v_late["total_r"] == pytest.approx(2.5, abs=1e-4)

    other = next(x for x in rep["variants"]
                 if x["experiment_id"] == "exp_eqh_wide_maker")
    assert other["n"] == 0
    assert other["base_rule"]["rule_id"] == "equal_highs_lows_sweep"


def test_report_small_sample_flag_turns_off_at_30(exp_env):
    now = datetime(2027, 1, 3, 12, 0, tzinfo=timezone.utc)
    for i in range(30):
        rec = _closed_experiment_record("exp_eqh_wide_maker", i, r=0.1,
                                        reason="tp", bar_time=1796108400 + i * 900)
        exp_mod.record_signal(rec, now=now)
    rep = exp_mod.report(now=now)
    v = next(x for x in rep["variants"] if x["experiment_id"] == "exp_eqh_wide_maker")
    assert v["n"] == 30
    assert v["small_sample"] is False
    assert "выборка мала" not in v["caveat"]
    assert v["total_r"] == pytest.approx(3.0, abs=1e-4)
    assert v["hit_rate"] == pytest.approx(1.0)


def test_late_flag_in_builder_and_report(exp_env):
    start = _ts(2026, 12, 1, 7, 0)
    late_now = _dt(start + 900 + 1000)
    sig = exp_mod._build_signal(exp_mod.VARIANTS[0], "EURUSD", 1, 100.0, 98.0,
                                2.0, 32, start, late_now, "run_late")
    assert sig["late"] is True
    assert sig["late_sec"] == pytest.approx(1000.0)
    exp_mod.record_signal(sig, now=late_now)
    rep = exp_mod.report(now=late_now)
    v = next(x for x in rep["variants"] if x["experiment_id"] == "exp_orb_wide_maker")
    assert v["open"] == 0 and v["late"] == 1
    rep_late = exp_mod.report(now=late_now, include_late=True)
    v_late = next(x for x in rep_late["variants"]
                  if x["experiment_id"] == "exp_orb_wide_maker")
    assert v_late["open"] == 1 and v_late["late"] == 1


def test_scan_skips_stale_bar_and_cost_risk_filters(exp_env):
    bars = _orb_bars()
    stale_now = datetime(2026, 12, 1, 7, 50, tzinfo=timezone.utc)
    _write_cache(exp_env / "cache", "EURUSD", "15m", bars[:62],
                 stale_now.timestamp())
    res = exp_mod.tick(now=stale_now, allow_network=False, symbols=["EURUSD"])
    assert res["created"] == 0
    assert res["skipped_reasons"].get("late_skip") == 2
    assert exp_mod.load_signals() == []

    def make_bars(high, low, signal_close, next_open):
        start = _ts(2026, 11, 30, 16, 0)
        rows = [{"time": start + i * 900, "open": 50000.0, "high": high,
                 "low": low, "close": 50000.0, "volume": 100.0}
                for i in range(60)]
        rows.append({"time": start + 60 * 900, "open": 50000.0,
                     "high": high, "low": low, "close": 50000.0,
                     "volume": 100.0})
        rows.append({"time": start + 61 * 900, "open": 50000.0,
                     "high": signal_close + 5.0, "low": 49995.0,
                     "close": signal_close, "volume": 100.0})
        rows.append({"time": start + 62 * 900, "open": next_open,
                     "high": next_open + 10.0, "low": next_open - 5.0,
                     "close": next_open + 5.0, "volume": 100.0})
        return rows

    now = datetime(2026, 12, 1, 7, 35, tzinfo=timezone.utc)
    cost_bars = make_bars(50010.0, 49990.0, 50015.0, 50020.0)
    _write_cache(exp_env / "cache", "BTCUSD", "15m", cost_bars, now.timestamp())
    res_cost = exp_mod.tick(now=now, allow_network=False, symbols=["BTCUSD"])
    assert res_cost["created"] == 0
    assert res_cost["skipped_reasons"].get("cost_r_above_0.5R") == 1

    risk_bars = make_bars(50000.0, 49999.5, 50000.5, 50000.6)
    _write_cache(exp_env / "cache", "BTCUSD", "15m", risk_bars, now.timestamp())
    res_risk = exp_mod.tick(now=now, allow_network=False, symbols=["BTCUSD"])
    assert res_risk["created"] == 0
    assert res_risk["skipped_reasons"].get("risk_distance_below_0.05pct") == 1
    assert exp_mod.load_signals() == []
