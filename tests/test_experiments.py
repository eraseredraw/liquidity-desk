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




# ── грейдер ──────────────────────────────────────────────────────────────────



# ── сканирование, дедуп, грейдинг ────────────────────────────────────────────











# ── изоляция от продакшн-контура ─────────────────────────────────────────────



# ── отчётность ───────────────────────────────────────────────────────────────
