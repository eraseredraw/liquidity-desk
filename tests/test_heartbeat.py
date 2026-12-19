"""Heartbeat фоновых демонов: свежесть, протухание, битый файл."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.heartbeat as hb  # noqa: E402


@pytest.fixture(autouse=True)
def _hb(tmp_path, monkeypatch):
    monkeypatch.setattr(hb, "HEARTBEAT_DIR", tmp_path / "heartbeats")


def test_beat_and_status_fresh_stale_missing():
    missing = hb.status("sentinel", now=1000)
    assert missing["alive"] is False and missing["stale"] is True
    assert missing["age_s"] is None

    hb.beat("sentinel", interval_s=300, now=1000, meta={"last_error": None})
    fresh = hb.status("sentinel", now=1200)
    assert fresh["alive"] is True and fresh["stale"] is False
    assert fresh["age_s"] == 200.0
    assert fresh["interval_s"] == 300.0 and fresh["max_age_s"] == 930.0
    assert fresh["last_heartbeat_at"] == "1970-01-01T00:16:40+00:00"

    stale = hb.status("sentinel", now=1000 + 960)
    assert stale["alive"] is False and stale["stale"] is True
    assert stale["age_s"] == 960.0


def test_status_handles_error_meta_and_corrupt_file():
    hb.beat("alerts", interval_s=30, now=100, meta={"last_error": "boom"})
    st = hb.status("alerts", now=110)
    assert st["alive"] is True and st["last_error"] == "boom"
    assert st["max_age_s"] == 120.0

    (hb.HEARTBEAT_DIR / "alerts.json").write_text("{broken", encoding="utf-8")
    bad = hb.status("alerts", now=110)
    assert bad["alive"] is False and "error" in bad

    (hb.HEARTBEAT_DIR / "alerts.json").write_text("[]", encoding="utf-8")
    bad_shape = hb.status("alerts", now=110)
    assert bad_shape["alive"] is False and "error" in bad_shape
