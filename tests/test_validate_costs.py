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


def _mixed_config() -> dict:
    measured_row = {"spread_pct": 0.00003, "commission_pct": 0.002,
                    "swap_pct_per_day": 0.0, "slippage_pct": 0.0,
                    "measured": True, "source": "kraken-spread+binance_spot",
                    "fetched_at": "2027-01-01T10:00:00Z"}
    assumption_row = {"spread_pct": 0.00007, "commission_pct": 0.00005,
                      "swap_pct_per_day": 0.00002, "slippage_pct": 0.0,
                      "measured": False, "source": "assumption",
                      "fetched_at": "2027-01-01T10:00:00Z"}
    return {
        "_meta": {
            "source": "public-venues-kraken-binance", "measured": True,
            "date": "2027-01-01",
            "coverage": {"measured_symbols": ["BTCUSD"],
                         "assumption_symbols": ["EURUSD"]},
        },
        "defaults": {"spread_pct": 0.0001, "commission_pct": 0.00005,
                     "swap_pct_per_day": 0.00002},
        "symbols": {"BTCUSD": measured_row, "EURUSD": assumption_row},
    }


def test_mixed_measured_and_assumption_rows_are_valid(tmp_path):
    path = _write(tmp_path / "mixed.json", _mixed_config())
    assert validator.validate_costs(path) == (True, [])


def test_mixed_flag_consistency_is_enforced(tmp_path):
    bad = _mixed_config()
    bad["symbols"]["BTCUSD"]["source"] = "assumption"
    ok, errors = validator.validate_costs(_write(tmp_path / "a.json", bad))
    assert ok is False
    assert any("measured=true" in e for e in errors)

    bad = _mixed_config()
    bad["symbols"]["EURUSD"]["source"] = "kraken-spread"
    ok, errors = validator.validate_costs(_write(tmp_path / "b.json", bad))
    assert ok is False
    assert any("measured=false" in e for e in errors)

    bad = _mixed_config()
    del bad["symbols"]["BTCUSD"]["fetched_at"]
    ok, errors = validator.validate_costs(_write(tmp_path / "c.json", bad))
    assert ok is False
    assert any("fetched_at" in e for e in errors)

    bad = _mixed_config()
    bad["symbols"]["EURUSD"]["measured"] = "no"
    ok, errors = validator.validate_costs(_write(tmp_path / "d.json", bad))
    assert ok is False
    assert any("measured must be a boolean" in e for e in errors)

    bad = _mixed_config()
    bad["_meta"]["coverage"]["measured_symbols"] = ["EURUSD"]
    ok, errors = validator.validate_costs(_write(tmp_path / "e.json", bad))
    assert ok is False
    assert any("coverage.measured_symbols" in e for e in errors)

    bad = _mixed_config()
    bad["symbols"]["BTCUSD"].update({"measured": False, "source": "assumption"})
    bad["symbols"]["EURUSD"].update({"measured": False, "source": "assumption"})
    ok, errors = validator.validate_costs(_write(tmp_path / "f.json", bad))
    assert ok is False
    assert any("at least one symbol must be measured=true" in e for e in errors)


def test_meta_date_is_required(tmp_path):
    bad = _measured_config()
    del bad["_meta"]["date"]
    ok, errors = validator.validate_costs(_write(tmp_path / "nodate.json", bad))
    assert ok is False
    assert any("_meta.date" in e for e in errors)
