"""Unit tests for MT5 CSV import (F1)."""

import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent.parent
sys.path.insert(0, str(HERE))

import liquidity_desk.data.import_mt5 as importer  # noqa: E402


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_parse_mt5_tsv_with_header_and_spread(tmp_path):
    csv_text = (
        "<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>\n"
        "2024.01.02\t00:00\t1.10000\t1.10100\t1.09900\t1.10050\t12\t0\t10\n"
        "2024.01.02\t00:01\t1.10050\t1.10200\t1.10000\t1.10150\t9\t0\t20\n"
    )
    bars = importer.parse_mt5_csv(_write(tmp_path / "m1.csv", csv_text))
    assert len(bars) == 2
    assert bars[0] == importer.Bar(datetime(2024, 1, 2, 0, 0), 1.10, 1.101, 1.099,
                                   1.1005, 12, 0, 10.0)
    assert bars[1].time == datetime(2024, 1, 2, 0, 1)
    assert bars[1].spread == 20.0


def test_parse_mt5_csv_with_combined_datetime_and_no_spread(tmp_path):
    csv_text = (
        "2024-01-02 00:00,1.10,1.11,1.09,1.105\n"
        "2024-01-02 00:01,1.105,1.112,1.101,1.108\n"
    )
    bars = importer.parse_mt5_csv(_write(tmp_path / "plain.csv", csv_text))
    assert [bar.time for bar in bars] == [datetime(2024, 1, 2, 0, 0),
                                          datetime(2024, 1, 2, 0, 1)]
    assert all(bar.spread is None and bar.tick_volume == 0 for bar in bars)


def test_parse_mt5_csv_rejects_short_rows(tmp_path):
    path = _write(tmp_path / "bad.csv", "2024.01.02\t00:00\t1.10\t1.11\t1.09\n")
    try:
        importer.parse_mt5_csv(path)
    except ValueError as exc:
        assert "line 1" in str(exc) and "6 columns" in str(exc)
    else:
        raise AssertionError("short row must be rejected")


def test_compute_spread_stats_nearest_rank_p95_and_empty():
    bars = [importer.Bar(datetime(2024, 1, 1), 1, 1, 1, 1, spread=s)
            for s in (10, 40, 20, 50, 30)]
    stats = importer.compute_spread_stats(bars)
    assert stats == {"avg": 30.0, "median": 30.0, "p95": 50.0, "max": 50.0, "count": 5}
    assert importer.compute_spread_stats([importer.Bar(datetime(2024, 1, 1), 1, 1, 1, 1)]) == {
        "avg": None, "median": None, "p95": None, "max": None, "count": 0}
