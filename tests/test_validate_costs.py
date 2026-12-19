"""Unit tests for costs.json validation (F1 gate)."""

import json
import sys
from pathlib import Path

HERE = Path(__file__).parent.parent
sys.path.insert(0, str(HERE))

import liquidity_desk.data.validate_costs as validator  # noqa: E402


def _write(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _measured_config() -> dict:
    return {
        "_meta": {"source": "mt5-demo-2026-12-19", "measured": True, "date": "2026-12-19"},
        "defaults": {"spread_pct": 0.0001, "commission_pct": 0.00005,
                     "swap_pct_per_day": 0.00002},
        "symbols": {"EURUSD": {"spread_pct": 0.00007, "commission_pct": 0.00005,
                               "swap_pct_per_day": 0.00002}},
    }


def test_measured_config_is_valid(tmp_path):
    path = _write(tmp_path / "costs.json", _measured_config())
    assert validator.validate_costs(path) == (True, [])
    assert validator.main([str(path)]) == 0


def test_assumption_config_is_rejected_by_api_and_cli():
    path = HERE / "config" / "costs.json"
    ok, errors = validator.validate_costs(path)
    assert ok is False
    assert any("measured" in error for error in errors)
    assert any("assumption" in error for error in errors)
    assert validator.main([str(path)]) == 1


def test_incomplete_fields_and_missing_file(tmp_path):
    bad = _measured_config()
    del bad["symbols"]["EURUSD"]["swap_pct_per_day"]
    bad["symbols"]["EURUSD"]["commission_pct"] = "0.00005"
    ok, errors = validator.validate_costs(_write(tmp_path / "bad.json", bad))
    assert ok is False
    assert any("swap_pct_per_day missing" in e for e in errors)
    assert any("commission_pct must be a number" in e for e in errors)
    assert validator.validate_costs(tmp_path / "absent.json") == (
        False, [f"missing file: {tmp_path / 'absent.json'}"])
