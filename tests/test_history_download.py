# -*- coding: utf-8 -*-
"""Unit tests for the free-history downloader (no network)."""

import json
import lzma
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from liquidity_desk.data import bar_archive as ba  # noqa: E402
from liquidity_desk.data import history_download as hd  # noqa: E402


def _duka_bytes(records):
    blob = b"".join(struct.pack(">5if", *r) for r in records)
    return lzma.compress(blob, format=lzma.FORMAT_ALONE)


def test_decode_duka_candles_scales_and_order():
    raw = _duka_bytes([(0, 112188, 112182, 112178, 112189, 68.93),
                       (3600, 112182, 112190, 112180, 112195, 12.5)])
    rows = hd.decode_duka_candles(raw, 1577836800, 5)
    assert [r["time"] for r in rows] == [1577836800, 1577840400]
    first = rows[0]
    assert (first["open"], first["high"], first["low"], first["close"]) == (
        1.12188, 1.12189, 1.12178, 1.12182)
    assert first["volume"] == pytest.approx(68.93, rel=1e-5)
    raw2 = _duka_bytes([(0, 1521955, 1521945, 1521745, 1521975, 0.5)])
    assert hd.decode_duka_candles(raw2, 0, 3)[0]["high"] == 1521.975


def test_resample_rows_left_labels_ohlcv():
    m1 = [{"time": 3600 + i * 60, "open": 10 + i, "high": 11 + i,
           "low": 9 + i, "close": 10.5 + i, "volume": 1.0} for i in range(4)]
    m1.append({"time": 4500, "open": 20, "high": 21, "low": 19,
               "close": 20.5, "volume": 2.0})
    out = hd.resample_rows(m1, 900)
    assert [r["time"] for r in out] == [3600, 4500]
    bar = out[0]
    assert (bar["open"], bar["high"], bar["low"], bar["close"]) == (
        10, 14, 9, 13.5)
    assert bar["volume"] == pytest.approx(4.0)


def test_resample_rows_without_volume_omits_it():
    m1 = [{"time": 3600 + i * 60, "open": 1.0, "high": 1.1, "low": 0.9,
           "close": 1.05} for i in range(3)]
    out = hd.resample_rows(m1, 900)
    assert len(out) == 1 and "volume" not in out[0]


def test_drop_no_trade_keeps_real_bars():
    rows = [
        {"time": 1, "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 0.0},
        {"time": 2, "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 5.0},
        {"time": 3, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05, "volume": 0.0},
        {"time": 4, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05},
    ]
    kept, dropped = hd.drop_no_trade(rows)
    assert dropped == 1 and [r["time"] for r in kept] == [2, 3, 4]


def test_sanitize_rows_dedupes_sorts_and_drops_forming():
    base = 1_700_000_000
    now = base + 10_000
    rows = [
        {"time": base + 3600, "open": 1, "high": 2, "low": 1, "close": 1.5, "volume": 1},
        {"time": base, "open": 1, "high": 2, "low": 1, "close": 1.5, "volume": 1},
        {"time": base + 3600, "open": 1, "high": 3, "low": 1, "close": 2.5, "volume": 2},
        {"time": base + 7200, "open": 1, "high": 2, "low": 1, "close": 1.5, "volume": 1},
        {"time": base + 10800, "open": 1, "high": 2, "low": 1, "close": 1.5, "volume": 1},
    ]
    res = hd.sanitize_rows(rows, 3600, now_ts=now)
    assert [r["time"] for r in res["rows"]] == [base, base + 3600]
    assert res["rows"][1]["close"] == 2.5
    assert res["duplicates"] == 1
    assert res["forming_dropped"] == 2


def test_parse_fxcm_m1_utc_and_spread():
    text = (
        "DateTime,BidOpen,BidHigh,BidLow,BidClose,AskOpen,AskHigh,AskLow,AskClose\r\n"
        "03/03/2024 22:03:00.000,1.08345,1.08375,1.08345,1.08375,"
        "1.0843,1.0843,1.08412,1.08414\r\n"
        "03/08/2024 21:59:00.000,1.09377,1.09377,1.0934,1.09343,"
        "1.09392,1.09431,1.09392,1.09431\r\n"
    )
    rows, spreads = hd.parse_fxcm_m1(text, with_spread=True)
    assert len(rows) == 2 and "volume" not in rows[0]
    assert rows[0]["time"] == 1709503380  # 2024-03-03 22:03:00 UTC
    assert (rows[0]["open"], rows[0]["high"], rows[0]["low"], rows[0]["close"]) == (
        1.08345, 1.08375, 1.08345, 1.08375)
    assert spreads[0][2] - spreads[0][1] == pytest.approx(0.00039, abs=1e-9)


def test_parse_binance_klines_csv_ms_to_seconds():
    text = ("1704067200000,42000.0,42500.0,41800.0,42300.0,123.45,1704070799999,"
            "5200000,100,60,2500000,0\n")
    rows = hd.parse_binance_klines_csv(text)
    assert rows[0]["time"] == 1704067200
    assert rows[0]["open"] == 42000.0 and rows[0]["close"] == 42300.0
    assert rows[0]["volume"] == 123.45


def test_parse_binance_klines_csv_microseconds_from_2025():
    # Binance spot archives switch from ms to us on 2025-01-01
    text = ("1735689600000000,93576.0,94509.42,93489.03,94401.14,755.99,"
            "1735693199999999,71068810.0,93525,421.08,39596700,0\n")
    rows = hd.parse_binance_klines_csv(text)
    assert rows[0]["time"] == 1735689600
    assert hd.epoch_seconds_from_number(1704067200000) == 1704067200
    assert hd.epoch_seconds_from_number(1735689600000000) == 1735689600
    assert hd.epoch_seconds_from_number(1704067200) == 1704067200
    assert hd.epoch_seconds_from_number(12345) is None


def test_last_complete_month():
    import datetime as dt
    now = dt.datetime(2027, 1, 2, 12, 0, tzinfo=dt.timezone.utc)
    assert hd.last_complete_month(now) == (2026, 12)
    now = dt.datetime(2027, 3, 1, 0, 0, tzinfo=dt.timezone.utc)
    assert hd.last_complete_month(now) == (2027, 2)


def test_iso_weeks_cover_range():
    import datetime as dt
    weeks = hd._iso_weeks(dt.date(2024, 3, 4), dt.date(2024, 3, 8))
    assert (2024, 10) in weeks


def test_write_archive_1d_and_volume_roundtrip(tmp_path):
    rows = [{"time": 1704067200 + i * 86400, "open": 1.0, "high": 1.1,
             "low": 0.9, "close": 1.05, "volume": 100.0 + i} for i in range(2)]
    res = hd.write_archive("EURUSD", "1d", rows, "test:src", out_dir=tmp_path)
    assert res["total"] == 2
    loaded = ba.load_archive("EURUSD", "1d", root=tmp_path)
    assert loaded["timeframe"] == "1d" and len(loaded["rows"]) == 2
    assert loaded["rows"][0]["volume"] == 100.0
    # rewrite replaces instead of merging stale rows
    res2 = hd.write_archive("EURUSD", "1d", rows[:1], "test:src", out_dir=tmp_path)
    assert res2["total"] == 1


def test_gapfill_fx_15m_fills_missing_weekday(tmp_path, monkeypatch):
    import datetime as dt
    mon = int(dt.datetime(2024, 3, 4, tzinfo=dt.timezone.utc).timestamp())
    rows = [
        {"time": mon, "open": 1.1, "high": 1.11, "low": 1.09, "close": 1.105},
        {"time": mon + 2 * 86400, "open": 1.1, "high": 1.11, "low": 1.09, "close": 1.105},
    ]
    hd.write_archive("EURUSD", "15m", rows, "fxcm:EURUSD:m1_bid_resampled_15m",
                     out_dir=tmp_path)

    def fake_day(instr, digits, day, cache_dir, delay):
        base = int(dt.datetime(day.year, day.month, day.day,
                               tzinfo=dt.timezone.utc).timestamp())
        return [{"time": base + i * 900, "open": 1.1, "high": 1.11, "low": 1.09,
                 "close": 1.105, "volume": 5.0} for i in range(4)]

    monkeypatch.setattr(hd, "_fetch_duka_15m_day", fake_day)
    now_ts = mon + 3 * 86400  # Thursday 00:00 -> end_date Wednesday
    res = hd.gapfill_fx_15m("EURUSD", out_dir=tmp_path, cache_dir=tmp_path / "cache",
                            workers=2, delay=0.0, now_ts=now_ts)
    assert res["gapfill_days"] == 1 and res["gapfill_rows"] == 4
    loaded = ba.load_archive("EURUSD", "15m", root=tmp_path)
    assert len(loaded["rows"]) == 6
    assert "dukascopy:EURUSD:min_1_gapfill" in loaded["source"]
    assert loaded["rows"][1]["volume"] == 5.0
    # second pass finds no missing weekdays and does not duplicate rows
    again = hd.gapfill_fx_15m("EURUSD", out_dir=tmp_path, cache_dir=tmp_path / "cache",
                              workers=2, delay=0.0, now_ts=now_ts)
    assert again["gapfill_days"] == 0 and again["gapfill_rows"] == 0


def test_coverage_for_file_reports_gaps(tmp_path):
    rows = [
        {"time": 0 + 1704067200, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05, "volume": 1.0},
        {"time": 900 + 1704067200, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05, "volume": 1.0},
        {"time": 3600 + 1704067200, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.05, "volume": 0.0},
    ]
    path = tmp_path / "EURUSD_15m.json"
    path.write_text(json.dumps({"symbol": "EURUSD", "timeframe": "15m",
                                "source": "fxcm:EURUSD:m1", "rows": rows}),
                    encoding="utf-8")
    cov = hd.coverage_for_file(path, "EURUSD", "15m")
    assert cov["rows"] == 3 and cov["sorted_unique"] is True
    assert cov["missing_vs_grid"] == 2  # 5 slots, 3 rows
    assert cov["gap_count"] == 1 and cov["max_gap_bars"] == 2
    assert cov["volume_rows"] == 3 and cov["volume_positive_share"] == pytest.approx(2 / 3, abs=1e-3)
    assert cov["source"].startswith("fxcm") and "FXCM" in cov["license"]
