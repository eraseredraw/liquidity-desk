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


def test_archive_rejects_bad_rows_and_paths(tmp_path):
    bad = [{"time": 1, "open": 0, "high": 1, "low": 1, "close": 1},
           {"time": 2, "open": 1, "high": 0.5, "low": 1.0, "close": 1},
           {"time": "x", "open": 1, "high": 1, "low": 1, "close": 1},
           {"time": 3, "open": 1, "high": 1.1, "low": 0.9, "close": 1.0}]
    res = ba.archive_rows("GBPJPY", "1h", bad, root=tmp_path)
    assert res["added"] == 1 and res["total"] == 1
    with pytest.raises(ValueError):
        ba.archive_path("../evil", "1h", root=tmp_path)
    with pytest.raises(ValueError):
        ba.archive_path("EURUSD", "2h", root=tmp_path)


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


def test_archive_from_caches_drops_forming_bars_and_unfetched_snapshots(tmp_path):
    cache = tmp_path / "var" / "cache" / "candles"
    cache.mkdir(parents=True)
    t0 = 1_700_000_000
    # fetched_at falls inside the last 15m bar -> that bar is still forming
    (cache / "EURUSD_15m_60d.json").write_text(json.dumps({
        "fetched_at": t0 + 2 * 900 + 300,
        "candles": _rows(t0, 3),
    }), encoding="utf-8")
    # snapshot without fetched_at cannot prove finality -> rejected
    (cache / "GBPUSD_15m_60d.json").write_text(
        json.dumps({"candles": _rows(t0, 3)}), encoding="utf-8")
    root = tmp_path / "history"
    ba.archive_from_caches(root=root, cache_dir=tmp_path / "var" / "cache")
    eur = ba.load_archive("EURUSD", "15m", root=root)
    assert [r["time"] for r in eur["rows"]] == [t0, t0 + 900]
    assert not (root / "GBPUSD_15m.json").exists()
