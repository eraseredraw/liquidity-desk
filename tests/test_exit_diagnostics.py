"""Deterministic exit-efficiency diagnostics over observed MFE/MAE."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.exit_diagnostics as ed  # noqa: E402
import liquidity_desk.core.metrics as metrics  # noqa: E402
import liquidity_desk.trading.shadow_mode as shadow  # noqa: E402
import pytest  # noqa: E402


def _row(**kw):
    return {"gross_r": 0.0, "net_r": 0.0, "mfe_r": None, "mae_r": None,
            "close_reason": "tp", "cost_r": 0.04, **kw}


def test_exit_efficiency_uses_only_observed_rows_and_reports_giveback():
    rows = [
        _row(gross_r=2.0, net_r=1.96, mfe_r=2.5, mae_r=0.4,
             close_reason="tp"),
        _row(gross_r=-1.0, net_r=-1.04, mfe_r=0.8, mae_r=1.0,
             close_reason="sl"),
        _row(gross_r=0.5, net_r=0.46, close_reason="manual"),
    ]
    out = ed.exit_efficiency(rows, min_sample=30)
    assert out["total_trades"] == 3
    assert out["observed_n"] == 2
    assert out["coverage_pct"] == 66.67
    assert out["mfe_mae_convention"] == metrics.MFE_MAE_CONVENTION
    assert out["avg_mfe_r"] == 1.65
    assert out["avg_mae_r"] == 0.7
    assert out["avg_giveback_r"] == 1.15  # (0.5 + 1.8) / 2
    assert out["avg_mfe_capture_pct"] == -22.5  # (80% + (-125%)) / 2
    assert out["mfe_capture_n"] == 2
    assert out["stopped_with_favorable_excursion"] == 1
    assert out["excursion_bounds_anomalies"] == 0
    assert out["by_close_reason"]["tp"]["avg_giveback_r"] == 0.5
    assert out["by_close_reason"]["sl"]["avg_giveback_r"] == 1.8
    assert out["verdict"] == "INSUFFICIENT_SAMPLE"
    assert out["diagnostic_only"] is True
    assert out["production_change_allowed"] is False
    assert out["no_automatic_parameter_change"] is True
    assert out["independently_validated"] is False


def test_no_observed_excursions_never_fabricates_values():
    rows = [_row(gross_r=1.0, net_r=0.96), _row(gross_r=-1.0, net_r=-1.04)]
    out = ed.exit_efficiency(rows)
    assert out["total_trades"] == 2
    assert out["observed_n"] == 0
    assert out["coverage_pct"] == 0.0
    assert out["avg_mfe_r"] is None
    assert out["avg_mae_r"] is None
    assert out["avg_giveback_r"] is None
    assert out["avg_mfe_capture_pct"] is None
    assert out["by_close_reason"] == {}
    assert out["verdict"] == "NO_OBSERVED_EXCURSIONS"
    assert ed.exit_efficiency([])["verdict"] == "NO_OBSERVED_EXCURSIONS"


def test_full_sample_stays_descriptive_and_flags_bounds_anomalies():
    rows = [_row(gross_r=1.0, net_r=0.96, mfe_r=1.2, mae_r=0.3)
            for _ in range(29)]
    rows.append(_row(gross_r=-3.0, net_r=-3.04, mfe_r=1.0, mae_r=0.5))
    out = ed.exit_efficiency(rows)
    assert out["observed_n"] == 30
    assert out["verdict"] == "DESCRIPTIVE_ONLY_NOT_INDEPENDENTLY_VALIDATED"
    assert out["excursion_bounds_anomalies"] == 1
    assert out["stopped_with_favorable_excursion"] == 0


def test_shared_convention_across_paper_and_shadow_in_combined_report():
    signal = {"signal_id": "s-1", "symbol": "EURUSD", "side": "buy",
              "strategy": "single_entry", "strategy_version": "v1",
              "params_fingerprint": "fp", "entry": 1.1000, "stop": 1.0950,
              "tp": 1.1100, "source_timestamp": 1700000000}
    outcome = shadow.evaluate_bars(
        signal,
        [
            {"time": 1, "high": 1.1010, "low": 1.0980, "close": 1.1005},
            {"time": 2, "high": 1.1040, "low": 1.0990, "close": 1.1030},
        ],
    )
    record = {"signal_id": "s-1", "snapshot": signal, "outcome": outcome}
    shadow_rows = metrics.from_shadow_observations([record])
    paper_order = {"status": "closed",
                   "symbol": "EURUSD",
                   "closed_r": 0.96,
                   "gross_r": 1.0,
                   "cost_r": 0.04,
                   "pnl_usd": 96.0,
                   "mfe_r": 1.2,
                   "mae_r": 0.4,
                   "close_reason": "tp"}
    paper_rows = metrics.from_paper_orders([paper_order])
    report = metrics.combined_report(shadow_observations=[record],
                                     paper_orders=[paper_order])
    assert report["mfe_mae_convention"] == "positive_magnitude_in_R"
    assert report["paper"]["mfe_mae_convention"] == "positive_magnitude_in_R"
    assert report["shadow"]["mfe_mae_convention"] == "positive_magnitude_in_R"
    assert shadow_rows[0]["mfe_r"] > 0 and shadow_rows[0]["mae_r"] >= 0
    assert paper_rows[0]["mfe_r"] > 0 and paper_rows[0]["mae_r"] >= 0
    assert report["exit_efficiency"]["observed_n"] == 1
    assert report["exit_efficiency"]["avg_giveback_r"] == 0.2
    assert report["independently_validated"] is False


def test_open_order_excursions_use_real_marked_bars_without_mutation():
    order = {
        "id": "o-1", "signal_id": "s-1", "status": "open",
        "symbol": "EURUSD", "strategy": "single_entry", "side": "buy",
        "entry": 1.1000, "stop": 1.0950, "tp": 1.1100,
        "marked_bars": [
            1700000000,  # pre-entry/entry epoch ints contribute no excursion
            1700003600,
            {"time": 1700007200, "high": 1.1030, "low": 1.0980},
            {"time": 1700010800, "high": 1.1060, "low": 1.0990},
        ],
    }
    before = dict(order)
    out = ed.open_order_excursions([order], min_sample=2)
    assert order == before  # read-only
    assert out["open_orders"] == 1
    assert out["observed_n"] == 1
    assert out["coverage_pct"] == 100.0
    assert out["orders"][0]["mfe_r"] == 1.2
    assert out["orders"][0]["mae_r"] == 0.4
    assert out["orders"][0]["observed_bars"] == 2
    assert out["orders"][0]["source"] == "closed_h1_ohlc_observed"
    assert out["orders"][0]["mfe_pct"] == pytest.approx(1.2 * 0.005 / 1.1 * 100, abs=1e-3)
    assert out["orders"][0]["mae_pct"] == pytest.approx(0.4 * 0.005 / 1.1 * 100, abs=1e-3)
    assert out["avg_mfe_r"] == 1.2 and out["max_mae_r"] == 0.4
    assert out["verdict"] == "INSUFFICIENT_SAMPLE"
    assert out["diagnostic_only"] is True
    assert out["no_order_modification"] is True
    assert out["production_change_allowed"] is False
    assert out["independently_validated"] is False


def test_open_order_excursions_no_fabrication_and_combined_report_wiring():
    assert ed.open_order_excursions([])["verdict"] == "NO_OPEN_ORDERS"
    assert ed.open_order_excursions([{"status": "pending"}])["verdict"] == "NO_OPEN_ORDERS"
    no_bars = {"id": "o-2", "status": "open", "side": "buy",
               "entry": 1.1000, "stop": 1.0950, "marked_bars": [1700000000]}
    out = ed.open_order_excursions([no_bars])
    assert out["verdict"] == "NO_OBSERVED_EXCURSIONS"
    assert out["orders"][0]["mfe_r"] is None
    assert out["orders"][0]["mae_r"] is None
    assert out["orders"][0]["mfe_pct"] is None
    assert out["avg_mfe_r"] is None
    report = metrics.combined_report(paper_orders=[no_bars])
    assert report["open_order_excursions"]["verdict"] == "NO_OBSERVED_EXCURSIONS"
    assert report["open_order_excursions"]["no_order_modification"] is True
