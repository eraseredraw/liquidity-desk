"""Manual directional verdict snapshots are separate from trade executions."""

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.verdict_log as vl  # noqa: E402


def test_file_lock_is_available_on_current_platform(tmp_path, monkeypatch):
    monkeypatch.setattr(vl, "LOG_FILE", tmp_path / "verdict_journal.json")
    with vl._locked():
        vl._save({"schema": 1, "records": [{"ok": True}]})
    assert vl._load()["records"] == [{"ok": True}]


@pytest.fixture(autouse=True)
def _log(tmp_path, monkeypatch):
    monkeypatch.setattr(vl, "LOG_FILE", tmp_path / "verdict_journal.json")
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", None)


def sample_thesis():
    return {
        "generated": "2026-12-01T12:00:00+00:00",
        "source": "test feed",
        "symbols": {
            "EURUSD": {
                "ok": True,
                "levels": {"price": 1.08, "engine_signal": "neutral",
                           "entry": None, "sl": None, "tp": None,
                           "zone_above": 1.10, "zone_below": 1.07, "atr_h1": .01},
                "direction": {"direction": "short", "conviction": 3,
                              "trends": {"trend_d1": "bearish", "trend_h4": "bearish"},
                              "reasons": ["D1/H4 bearish"], "risks": []},
                "timing": {"veto": False, "kill_zone": True},
                "validation": {"holdout_ok": False},
            },
            "BTCUSD": {
                "ok": True,
                "levels": {"price": 60000, "engine_signal": "neutral"},
                "direction": {"direction": "none", "conviction": 0, "trends": {},
                              "reasons": [], "risks": ["timeframes disagree"]},
                "timing": {"veto": False}, "validation": {},
            },
        },
    }


def test_capture_bias_separately_from_wait_action_and_is_append_only():
    first = vl.capture(sample_thesis(), "EURUSD short bias; wait for trigger")
    second = vl.capture(sample_thesis(), "second manual snapshot")
    x = first["symbols"]["EURUSD"]
    assert x["bias"] == "short"
    assert x["action"] == "wait"  # holdout failed; bearish direction is not entry
    assert x["price"] == 1.08 and x["tier"] == "C"
    assert x["horizons"] == {"1": {"status": "pending"},
                              "3": {"status": "pending"},
                              "5": {"status": "pending"}}
    assert first["id"] != second["id"]
    assert vl.list_records()["count"] == 2


def test_buy_action_requires_fresh_a_holdout_and_no_veto():
    d = sample_thesis()
    x = d["symbols"]["EURUSD"]
    x["direction"]["direction"] = "long"
    x["levels"].update({"engine_signal": "buy", "entry": 1.08,
                        "sl": 1.07, "tp": 1.10, "zone_below": 1.08})
    x["validation"]["holdout_ok"] = True
    x["direction"]["conviction"] = 3
    r = vl.capture(d)
    assert r["symbols"]["EURUSD"]["action"] == "buy"
    x["timing"]["veto"] = True
    assert vl.capture(d)["symbols"]["EURUSD"]["action"] == "wait"


def test_grade_uses_future_daily_closes_and_signed_bias_return(monkeypatch):
    d = sample_thesis()
    d["generated"] = "2026-12-01T10:00:00+00:00"
    vl.capture(d)
    bars = pd.DataFrame(
        {"close": [1.07, 1.06, 1.05, 1.04, 1.03]},
        index=pd.date_range("2026-12-02", periods=5, tz="UTC", freq="D"),
    )
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda ticker, interval, range_: bars)
    result = vl.grade(today=datetime(2026, 12, 9, tzinfo=timezone.utc))
    got = result["log"]["records"][0]["symbols"]["EURUSD"]["horizons"]
    assert result["graded"] == 3
    assert got["1"]["return_pct"] < 0 and got["1"]["bias_return_pct"] > 0
    assert got["1"]["direction_correct"] is True
    assert got["3"]["sessions"] == 3 and got["5"]["status"] == "graded"


def test_grade_does_not_count_snapshot_day_or_grade_early(monkeypatch):
    vl.capture(sample_thesis())
    bars = pd.DataFrame(
        {"close": [1.09]},
        index=pd.date_range("2026-12-01", periods=1, tz="UTC", freq="D"),
    )
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda ticker, interval, range_: bars)
    result = vl.grade()
    item = result["log"]["records"][0]["symbols"]["EURUSD"]
    assert item["horizons"]["1"]["status"] == "pending"
    assert item["horizons"]["3"]["status"] == "pending"


def test_rotation_prunes_old_archives_and_writes_cleanup_manifest(tmp_path, monkeypatch):
    log = tmp_path / "verdict_journal.json"
    log.write_text('{"records": []}', encoding="utf-8")
    monkeypatch.setattr(vl, "LOG_FILE", log)
    monkeypatch.setenv("LD_JOURNAL_KEEP_ARCHIVES", "2")
    monkeypatch.setenv("LD_JOURNAL_ARCHIVE_MAX_AGE_DAYS", "30")
    now = time.time()
    for i in range(5):
        p = tmp_path / f"verdict_journal.2026010{i + 1}.json"
        p.write_text('{"records": []}', encoding="utf-8")
        os.utime(p, (now - i * 3600, now - i * 3600))
    # чужой журнал с другим stem не трогаем
    other = tmp_path / "replay_journal.20260101.json"
    other.write_text("{}", encoding="utf-8")

    vl._prune_archives(log)

    remaining = sorted(p.name for p in tmp_path.glob("verdict_journal.2026*.json"))
    assert remaining == ["verdict_journal.20260101.json", "verdict_journal.20260102.json"]
    assert other.exists()
    manifest = tmp_path / "backups" / "journal_cleanup.jsonl"
    rows = [json.loads(line) for line in manifest.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 3
    assert {r["path"] for r in rows} == {
        "verdict_journal.20260103.json",
        "verdict_journal.20260104.json",
        "verdict_journal.20260105.json",
    }
    assert all(r["event"] == "archive_deleted" and r["reason"] == "keep_limit"
               and r["size_bytes"] > 0 and r["journal"] == "verdict_journal.json"
               and r["mtime"] for r in rows)


def test_rotation_deletes_old_archives_by_age(tmp_path, monkeypatch):
    log = tmp_path / "verdict_journal.json"
    log.write_text('{"records": []}', encoding="utf-8")
    monkeypatch.setattr(vl, "LOG_FILE", log)
    monkeypatch.setenv("LD_JOURNAL_KEEP_ARCHIVES", "10")
    monkeypatch.setenv("LD_JOURNAL_ARCHIVE_MAX_AGE_DAYS", "7")
    old = tmp_path / "verdict_journal.20250101.json"
    old.write_text("{}", encoding="utf-8")
    fresh = tmp_path / "verdict_journal.20261216.json"
    fresh.write_text("{}", encoding="utf-8")
    now = time.time()
    os.utime(old, (now - 40 * 86400, now - 40 * 86400))
    os.utime(fresh, (now - 3600, now - 3600))

    vl._prune_archives(log)

    assert not old.exists() and fresh.exists()
    rows = [json.loads(line) for line in
            (tmp_path / "backups" / "journal_cleanup.jsonl").read_text(
                encoding="utf-8").splitlines()]
    assert len(rows) == 1 and rows[0]["reason"] == "max_age"
    assert rows[0]["path"] == "verdict_journal.20250101.json"


def test_grade_assistant_saves_journal_once_per_batch(monkeypatch):
    """Пакетная оценка пишет журнал один раз, а не после каждого символа."""
    rec = {
        "id": "batch1", "record_type": "assistant_forecast",
        "timestamp_order_valid": True,
        "forecast_at": "2026-12-01T00:00:00+00:00", "forecast_horizon_hours": 36,
        "symbols": {
            sym: {
                "price": 1.10, "action": "wait", "bias": "none",
                "hourly_outcome": {"status": "pending"},
                "reversal_zones": [{"level": 1.08, "direction_after_touch": "up",
                                    "outcome": {"status": "pending"}}],
            } for sym in ("EURUSD", "GBPUSD")
        },
    }
    vl._save({"schema": 1, "schema_version": 1, "records": [rec]})
    bars = pd.DataFrame(
        {"high": [1.10] * 48, "low": [1.08] * 48, "close": [1.09] * 48},
        index=pd.date_range("2026-12-01", periods=48, tz="UTC", freq="1h"),
    )
    monkeypatch.setattr(vl, "_FETCH_OVERRIDE", lambda ticker, interval, range_: bars)
    calls = []
    orig = vl._save
    monkeypatch.setattr(vl, "_save", lambda data: (calls.append(1), orig(data))[1])
    vl.grade_assistant(now=datetime(2026, 12, 4, tzinfo=timezone.utc), force=True)
    assert len(calls) == 1


def test_h1_range_covers_oldest_snapshot():
    """Реплей 40+ дней должен запрашивать 2mo, а не 1mo: иначе 0 баров."""
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    assert vl._h1_range_for(now, datetime(2026, 12, 14, tzinfo=timezone.utc)) == "1mo"
    assert vl._h1_range_for(now, datetime(2026, 11, 1, tzinfo=timezone.utc)) == "2mo"
    assert vl._h1_range_for(now, datetime(2026, 9, 1, tzinfo=timezone.utc)) == "6mo"
