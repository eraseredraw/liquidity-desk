"""Unit tests for the read-only F1 readiness gate."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.check_f1_ready import (  # noqa: E402
    Check,
    check_costs_measured,
    check_costs_valid,
    check_data_source_exists,
    check_mt5_exports,
    check_provider_keys,
    main,
    run_checks,
)

CSV_SHORT = (
    "<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>\n"
    "2026.01.01\t00:00:00\t1.10000\t1.10010\t1.09990\t1.10000\t100\t0\t15\n"
    "2026.01.02\t00:00:00\t1.10000\t1.10010\t1.09990\t1.10000\t100\t0\t15\n"
)

CSV_LONG = CSV_SHORT.replace("2026.01.02", "2026.07.01")

COSTS_MEASURED = {
    "_meta": {"source": "mt5-demo-2026-12-19", "measured": True},
    "defaults": {"spread_pct": 0.0001, "commission_pct": 0.00005, "swap_pct_per_day": 0.00002},
    "symbols": {
        "GBPJPY": {
            "spread_pct": 0.00015,
            "commission_pct": 0.00005,
            "swap_pct_per_day": 0.00002,
        }
    },
}


def test_data_source_existence_and_placeholder_keys(tmp_path: Path) -> None:
    path = tmp_path / "data_source.json"
    assert not check_data_source_exists(path).ok
    assert not check_provider_keys(path).ok

    path.write_text(
        json.dumps({"twelvedata_key": "YOUR_TWELVEDATA_API_KEY"}), encoding="utf-8"
    )
    assert check_data_source_exists(path).ok
    assert not check_provider_keys(path).ok

    path.write_text(
        json.dumps({"twelvedata_key": "a1b2c3d4e5f6a7b8c9d0", "finnhub_key": "real-fh-key"}),
        encoding="utf-8",
    )
    assert check_provider_keys(path).ok


def test_costs_measure_flag_and_schema_gate(tmp_path: Path) -> None:
    assumption = tmp_path / "assumption.json"
    assumption.write_text(
        json.dumps({"_meta": {"source": "assumption", "measured": False}}), encoding="utf-8"
    )
    assert not check_costs_measured(assumption).ok
    assert not check_costs_valid(assumption).ok

    measured = tmp_path / "costs.json"
    measured.write_text(json.dumps(COSTS_MEASURED), encoding="utf-8")
    assert check_costs_measured(measured).ok
    assert check_costs_valid(measured).ok


def test_mt5_export_gate_and_cli_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exports = tmp_path / "data" / "mt5"
    assert not check_mt5_exports(exports).ok

    exports.mkdir(parents=True)
    assert not check_mt5_exports(exports).ok

    short = exports / "SHORT_M1.csv"
    short.write_text(CSV_SHORT, encoding="utf-8")
    assert not check_mt5_exports(exports).ok

    short.write_text(CSV_LONG, encoding="utf-8")
    assert check_mt5_exports(exports).ok

    checks = [
        Check("a", True, "fine"),
        Check("b", False, "broken"),
    ]
    monkeypatch.setattr("scripts.check_f1_ready.run_checks", lambda root=None: checks)
    assert main([]) == 1
    assert "F1 still BLOCKED" in capsys.readouterr().err

    monkeypatch.setattr(
        "scripts.check_f1_ready.run_checks", lambda root=None: [Check("a", True, "fine")]
    )
    assert main([]) == 0
    assert "F1 READY" in capsys.readouterr().out

    assert len(run_checks(tmp_path)) == 6


def test_measured_env_gate_requires_valid_file_and_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts.check_f1_ready import check_measured_env

    monkeypatch.delenv("LD_MEASURED_COSTS", raising=False)
    assert not check_measured_env().ok

    path = tmp_path / "measured.json"
    path.write_text(json.dumps(COSTS_MEASURED), encoding="utf-8")
    monkeypatch.setenv("LD_MEASURED_COSTS", str(path))
    # Valid schema but no provenance envelope -> still blocked.
    assert not check_measured_env().ok

    data = json.loads(json.dumps(COSTS_MEASURED))
    data["_meta"]["provenance"] = {
        "spread": {}, "commission": {}, "swap": {}, "slippage": {},
        "symbols": {"GBPJPY": {}},
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    assert check_measured_env().ok
