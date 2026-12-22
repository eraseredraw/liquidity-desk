"""Regression tests for the ATR volatility veto in advice.risk_guard.

Bug: `atr_risk_factor` returns a risk multiplier factor = clamp(base / atr),
capped to [0.5, 2.0]. The veto compared `factor >= atr_pause_limit` (2.5),
which could never be true, so a real volatility spike never blocked entry.
The veto must compare atr / base (the actual spike ratio).
"""
from __future__ import annotations

import json
from pathlib import Path

import liquidity_desk.trading.advice as advice


def _setup(monkeypatch, tmp_path, base: float = 10.0, limit: float = 2.5):
    monkeypatch.setattr(advice, "HERE", tmp_path)
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "atr_baseline.json").write_text(
        json.dumps({"GBPJPY": base}), encoding="utf-8"
    )
    (cfg_dir / "risk_guard.json").write_text(
        json.dumps({
            "max_week_dd_r": -5.0,
            "corr_block": 0.7,
            "max_risk_pct": 2.0,
            "min_risk_pct": 0.5,
            "entry_score_min": 60,
            "max_concurrent": 2,
            "atr_pause_limit": limit,
        }),
        encoding="utf-8",
    )
    return cfg_dir / "atr_baseline.json"


def test_atr_risk_factor_multiplier_and_no_update(monkeypatch, tmp_path):
    baseline_file = _setup(monkeypatch, tmp_path, base=10.0)
    factor, base = advice.atr_risk_factor("GBPJPY", 30.0, update=False)
    assert base == 10.0
    assert factor == 0.5  # clamped risk multiplier for a 3x spike
    assert json.loads(baseline_file.read_text(encoding="utf-8")) == {"GBPJPY": 10.0}


def test_atr_risk_factor_ewma_update(monkeypatch, tmp_path):
    baseline_file = _setup(monkeypatch, tmp_path, base=10.0)
    factor, base = advice.atr_risk_factor("GBPJPY", 20.0)
    assert base == 10.0
    assert factor == 0.5
    stored = json.loads(baseline_file.read_text(encoding="utf-8"))
    assert stored["GBPJPY"] == 11.0


def test_volatility_spike_triggers_veto(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, base=10.0, limit=2.5)
    a = {"symbol": "GBPJPY", "atr_h1": 30.0}
    veto = advice.risk_guard(a, [], {})
    assert veto is not None
    assert "ВЕТО" in veto and "x3.00" in veto


def test_normal_volatility_not_vetoed(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, base=10.0, limit=2.5)
    assert advice.risk_guard({"symbol": "GBPJPY", "atr_h1": 10.0}, [], {}) is None
    # 2x is below the 2.5x limit
    assert advice.risk_guard({"symbol": "GBPJPY", "atr_h1": 20.0}, [], {}) is None
    # low volatility is the opposite of a spike and must never trigger a pause
    assert advice.risk_guard({"symbol": "GBPJPY", "atr_h1": 1.0}, [], {}) is None


def test_veto_uses_precomputed_atr_eval_without_touching_baseline(monkeypatch, tmp_path):
    baseline_file = _setup(monkeypatch, tmp_path, base=10.0)
    a = {"symbol": "GBPJPY", "atr_h1": 30.0}
    atr_eval = {"factor": 0.5, "base": 10.0, "atr_now": 30.0}
    veto = advice.risk_guard(a, [], {}, atr_eval=atr_eval)
    assert veto is not None and "x3.00" in veto
    stored = json.loads(baseline_file.read_text(encoding="utf-8"))
    assert stored == {"GBPJPY": 10.0}
