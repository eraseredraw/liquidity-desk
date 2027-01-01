"""Optional verified market holiday / early-close calendar and integrity wiring.

Deterministic, offline: operator calendar is supplied via a tmp JSON file.
Default behavior (no LD_MARKET_CALENDAR) must remain unchanged; malformed or
unverified calendars fail closed and never silently relax gap detection.
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.market_calendar as mc  # noqa: E402
import liquidity_desk.data.providers as providers  # noqa: E402

H = 3600


@pytest.fixture(autouse=True)
def _clean_calendar(monkeypatch):
    mc.reset_cache()
    monkeypatch.delenv(mc.ENV_CALENDAR, raising=False)
    yield
    mc.reset_cache()


def _calendar_doc(asset_class="forex", **entry):
    payload = {
        "timezone": "America/New_York",
        "full_closures": [],
        "early_closes": {},
        "late_opens": {},
    }
    payload.update(entry)
    return {
        "_meta": {"source": "operator broker calendar export",
                  "verified": True, "exported_at": "2026-12-26T00:00:00Z"},
        "asset_classes": {asset_class: payload},
    }


def _write_calendar(tmp_path, data):
    path = tmp_path / "calendar.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _bar(epoch, price=100.0):
    return {"time": int(epoch), "open": price, "high": price + 0.5,
            "low": price - 0.5, "close": price + 0.1}


def _check(bars, *, fetched_at, asset_class="forex", policy="flag"):
    return providers.integrity_check(
        bars, fetched_at=fetched_at, interval_seconds=H,
        asset_class=asset_class, policy=policy, provider="yahoo")


# ── validation / loading ────────────────────────────────────────────────────

def test_unconfigured_calendar_is_empty_and_default_behavior_unchanged(monkeypatch):
    assert mc.load_calendar() == {}
    bars = [_bar(1_700_000_000), _bar(1_700_000_000 + 3 * H)]
    rep = _check(bars, fetched_at=1_700_000_000 + 4 * H)
    assert rep["gap_count"] == 2
    assert rep["calendar_configured"] is False
    assert rep["calendar_source"] is None
    assert rep["calendar_closures_skipped"] == 0
    assert rep["calendar_error"] is None








# ── closure_state semantics ─────────────────────────────────────────────────

def test_closure_state_full_closure_early_close_late_open_in_local_tz(tmp_path,
                                                                     monkeypatch):
    path = _write_calendar(tmp_path, _calendar_doc(
        full_closures=["2026-12-25"],
        early_closes={"2026-12-24": "13:00"},
        late_opens={"2026-12-27": "18:00"},
    ))
    monkeypatch.setenv(mc.ENV_CALENDAR, str(path))
    cal = mc.load_calendar()

    # 2026-12-25 15:00 UTC = 10:00 EST -> full closure.
    xmas = datetime(2026, 12, 25, 15, tzinfo=timezone.utc).timestamp()
    state = mc.closure_state(xmas, "forex", cal)
    assert state["closed"] is True and state["reason"] == "full_closure"
    # After the local NY date ends (Dec 26 00:00 EST = 05:00 UTC) closure stops.
    after_local_date = datetime(2026, 12, 26, 5, tzinfo=timezone.utc).timestamp()
    assert mc.closure_state(after_local_date, "forex", cal)["closed"] is False
    # 03:00 UTC Dec 25 is still Dec 24 22:00 EST -> after early close.
    before_local_date = datetime(2026, 12, 25, 3, tzinfo=timezone.utc).timestamp()
    state = mc.closure_state(before_local_date, "forex", cal)
    assert state["closed"] is True and state["reason"] == "early_close"

    # 2026-12-24 19:00 UTC = 14:00 EST -> after 13:00 early close.
    early_after = datetime(2026, 12, 24, 19, tzinfo=timezone.utc).timestamp()
    state = mc.closure_state(early_after, "forex", cal)
    assert state["closed"] is True and state["reason"] == "early_close"
    early_before = datetime(2026, 12, 24, 17, tzinfo=timezone.utc).timestamp()
    assert mc.closure_state(early_before, "forex", cal)["closed"] is False

    # 2026-12-27 22:00 UTC = 17:00 EST -> before 18:00 late open.
    late_before = datetime(2026, 12, 27, 22, tzinfo=timezone.utc).timestamp()
    state = mc.closure_state(late_before, "forex", cal)
    assert state["closed"] is True and state["reason"] == "late_open"
    late_at = datetime(2026, 12, 27, 23, tzinfo=timezone.utc).timestamp()
    assert mc.closure_state(late_at, "forex", cal)["closed"] is False

    # Asset class without an entry is never claimed as closed.
    assert mc.closure_state(xmas, "index", cal)["closed"] is False
    assert mc.closure_state(xmas, "crypto", {})["closed"] is False


# ── providers.integrity_check wiring ────────────────────────────────────────







# ── read-only diagnostics API ───────────────────────────────────────────────
