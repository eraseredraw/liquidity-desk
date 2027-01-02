# -*- coding: utf-8 -*-
"""Tests for the append-only local closed-bar archive."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.bar_archive as ba  # noqa: E402


def _rows(start=1_700_000_000, n=3):
    return [{"time": start + i * 900, "open": 1.0 + i * 0.001,
             "high": 1.002 + i * 0.001, "low": 0.998 + i * 0.001,
             "close": 1.001 + i * 0.001} for i in range(n)]


def test_archive_rows_merges_dedupes_and_sorts(tmp_path):
    first = ba.archive_rows("EURUSD", "15m", _rows(1_700_000_000, 3), root=tmp_path)
    assert first["added"] == 3 and first["total"] == 3
    # overlap + newer bars + a duplicate timestamp
    incoming = _rows(1_700_000_900, 4) + [_rows(1_700_000_000, 1)[0]]
    second = ba.archive_rows("EURUSD", "15m", incoming, root=tmp_path)
    assert second["added"] == 2 and second["total"] == 5
    data = ba.load_archive("EURUSD", "15m", root=tmp_path)
    times = [r["time"] for r in data["rows"]]
    assert times == sorted(times) and len(times) == len(set(times)) == 5
    # idempotent
    third = ba.archive_rows("EURUSD", "15m", _rows(1_700_000_000, 3), root=tmp_path)
    assert third["added"] == 0 and third["total"] == 5




def test_archive_from_caches_reads_all_local_formats(tmp_path):
    cache = tmp_path / "var" / "cache"
    (cache / "candles").mkdir(parents=True)
    (cache / "lock").mkdir(parents=True)
    (cache / "f9").mkdir(parents=True)
    (cache / "candles" / "EURUSD_15m_60d.json").write_text(
        json.dumps({"fetched_at": 1_700_000_000 + 3600,
                    "candles": _rows(1_700_000_000, 2)}), encoding="utf-8")
    (cache / "lock" / "XAUUSD_1h_2y.json").write_text(
        json.dumps({"rows": _rows(1_700_000_000, 2)}), encoding="utf-8")
    (cache / "f9" / "DAX_5m_1mo.json").write_text(
        json.dumps({"rows": _rows(1_700_000_000, 2)}), encoding="utf-8")
    root = tmp_path / "history"
    res = ba.archive_from_caches(root=root, cache_dir=cache)
    assert res["total_rows"] == 6
    assert (root / "EURUSD_15m.json").is_file()
    assert (root / "XAUUSD_1h.json").is_file()
    assert (root / "DAX_5m.json").is_file()
    st = ba.status(root=root)
    assert {a["file"] for a in st["archives"]} == {
        "EURUSD_15m.json", "XAUUSD_1h.json", "DAX_5m.json"}


def test_archive_keeps_optional_volume_and_supports_1d(tmp_path):
    rows = [{"time": 1_700_000_000 + i * 86_400, "open": 1.0 + i, "high": 1.5 + i,
             "low": 0.5 + i, "close": 1.2 + i, "volume": 100.0 + i} for i in range(2)]
    res = ba.archive_rows("EURUSD", "1d", rows, root=tmp_path, source="test")
    assert res["total"] == 2
    data = ba.load_archive("EURUSD", "1d", root=tmp_path)
    assert [r["volume"] for r in data["rows"]] == [100.0, 101.0]
    # rows without volume stay without it
    no_vol = [{"time": 1_700_000_000, "open": 1.0, "high": 1.5, "low": 0.5,
               "close": 1.2}]
    res2 = ba.archive_rows("GBPUSD", "15m", no_vol, root=tmp_path, source="test")
    assert res2["total"] == 1
    assert "volume" not in ba.load_archive("GBPUSD", "15m", root=tmp_path)["rows"][0]
