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
import liquidity_desk.webui as webui  # noqa: E402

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


def test_validation_rejects_malformed_or_unverified_documents():
    ok, errors = mc.validate_calendar_file(_calendar_doc())
    assert ok is True and errors == []

    bad_cases = [
        ([], "root must be an object"),
        ({"_meta": {"source": "x", "verified": False},
          "asset_classes": {"forex": {"timezone": "UTC"}}}, "verified"),
        ({"_meta": {"verified": True},
          "asset_classes": {"forex": {"timezone": "UTC"}}}, "source"),
        ({"_meta": {"source": "x", "verified": True},
          "asset_classes": {"bonds": {"timezone": "UTC"}}}, "unknown asset class"),
        (_calendar_doc(timezone="Not/AZone"), "invalid timezone"),
        (_calendar_doc(full_closures=["2026-13-40"]), "invalid full_closures"),
        (_calendar_doc(full_closures=["2026-12-23", "2026-12-23"]),
         "duplicate"),
        (_calendar_doc(early_closes={"2026-12-23": "25:00"}),
         "invalid early_closes"),
        (_calendar_doc(full_closures=["2026-12-23"],
                       early_closes={"2026-12-23": "13:00"}),
         "date in full_closures and early_closes"),
    ]
    for doc, needle in bad_cases:
        ok, errors = mc.validate_calendar_file(doc)
        assert ok is False, doc
        assert any(needle in error for error in errors), (needle, errors)


def test_load_calendar_rejects_invalid_file_and_schema_loudly(tmp_path, monkeypatch):
    missing = tmp_path / "missing.json"
    monkeypatch.setenv(mc.ENV_CALENDAR, str(missing))
    with pytest.raises(ValueError, match="файл недоступен"):
        mc.load_calendar()

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv(mc.ENV_CALENDAR, str(broken))
    with pytest.raises(ValueError, match="невалидный JSON"):
        mc.load_calendar()

    bad_path = _write_calendar(tmp_path, {
        "_meta": {"source": "manual", "verified": False},
        "asset_classes": {"forex": {"timezone": "UTC"}},
    })
    monkeypatch.setenv(mc.ENV_CALENDAR, str(bad_path))
    with pytest.raises(ValueError, match="календарь отклонён"):
        mc.load_calendar()


def test_load_calendar_normalizes_and_describes_verified_file(tmp_path, monkeypatch):
    doc = _calendar_doc(
        full_closures=["2026-12-25"],
        early_closes={"2026-12-24": "13:00"},
        late_opens={"2026-12-27": "18:00"},
    )
    path = _write_calendar(tmp_path, doc)
    monkeypatch.setenv(mc.ENV_CALENDAR, str(path))
    cal = mc.load_calendar()
    desc = mc.describe_calendar(cal)
    assert desc["configured"] is True
    assert desc["source"] == "operator broker calendar export"
    assert desc["verified"] is True
    entry = desc["asset_classes"]["forex"]
    assert entry["timezone"] == "America/New_York"
    assert entry["full_closures"] == ["2026-12-25"]
    assert entry["early_closes"] == {"2026-12-24": "13:00"}
    assert entry["late_opens"] == {"2026-12-27": "18:00"}
    # Unconfigured description stays explicit.
    assert mc.describe_calendar({}) == {
        "configured": False, "source": None, "asset_classes": {}}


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

def test_integrity_check_skips_weekday_full_holiday_and_counts_it(
        tmp_path, monkeypatch):
    # 2026-12-23 is a normal FX Wednesday; declare it a full closure in NY.
    # Last bar Dec 23 04:00 UTC = Dec 22 23:00 EST; next bar Dec 24 05:00 UTC
    # = Dec 24 00:00 EST. All 24 slots between fall on NY date Dec 23.
    night_before = int(datetime(2026, 12, 23, 4, tzinfo=timezone.utc).timestamp())
    bars = [_bar(night_before), _bar(night_before + 25 * H)]
    baseline = _check(bars, fetched_at=night_before + 26 * H)
    assert baseline["gap_count"] == 24

    path = _write_calendar(tmp_path, _calendar_doc(
        full_closures=["2026-12-23"]))
    monkeypatch.setenv(mc.ENV_CALENDAR, str(path))
    rep = _check(bars, fetched_at=night_before + 26 * H, policy="reject")
    assert rep["gap_count"] == 0
    assert rep["calendar_configured"] is True
    assert rep["calendar_source"] == "operator broker calendar export"
    assert rep["calendar_closures_skipped"] == 24
    assert rep["calendar_skip_reasons"] == {"full_closure": 24}
    assert rep["ok"] is True

    # A genuine missing slot on a non-holiday is still flagged under reject.
    other_start = int(datetime(2026, 12, 22, 13, tzinfo=timezone.utc).timestamp())
    bad = [_bar(other_start), _bar(other_start + 2 * H)]
    rejected = _check(bad, fetched_at=other_start + 3 * H, policy="reject")
    assert rejected["gap_count"] == 1
    assert rejected["ok"] is False
    assert "missing candles" in rejected["reject_reason"]


def test_integrity_check_skips_early_close_slots(tmp_path, monkeypatch):
    path = _write_calendar(tmp_path, _calendar_doc(
        early_closes={"2026-12-23": "10:00"}))
    monkeypatch.setenv(mc.ENV_CALENDAR, str(path))
    # 14:00 UTC = 09:00 EST (open); 16:00 UTC = 11:00 EST after 10:00 close.
    # The missing 15:00 UTC slot (10:00 EST) is classified as early_close.
    start = int(datetime(2026, 12, 23, 14, tzinfo=timezone.utc).timestamp())
    bars = [_bar(start), _bar(start + 2 * H)]
    rep = _check(bars, fetched_at=start + 3 * H, policy="reject")
    assert rep["gap_count"] == 0
    assert rep["calendar_closures_skipped"] == 1
    assert rep["calendar_skip_reasons"] == {"early_close": 1}
    assert rep["ok"] is True


def test_invalid_calendar_reported_and_reject_fails_closed(tmp_path, monkeypatch):
    bad = _write_calendar(tmp_path, {
        "_meta": {"source": "manual", "verified": False},
        "asset_classes": {"forex": {"timezone": "UTC"}},
    })
    monkeypatch.setenv(mc.ENV_CALENDAR, str(bad))
    start = int(datetime(2026, 12, 23, 13, tzinfo=timezone.utc).timestamp())
    bars = [_bar(start), _bar(start + H)]
    flagged = _check(bars, fetched_at=start + 2 * H, policy="flag")
    assert flagged["ok"] is True  # flag never rejects
    assert flagged["calendar_error"]
    reject = _check(bars, fetched_at=start + 2 * H, policy="reject")
    assert reject["ok"] is False
    assert "market calendar invalid" in reject["reject_reason"]


def test_paper_quality_gate_uses_verified_calendar_for_holiday_gap(
        tmp_path, monkeypatch):
    path = _write_calendar(tmp_path, _calendar_doc(
        full_closures=["2026-12-23"]))
    monkeypatch.setenv(mc.ENV_CALENDAR, str(path))
    now = int(datetime(2026, 12, 23, 22, tzinfo=timezone.utc).timestamp())
    start = int(datetime(2026, 12, 23, 13, tzinfo=timezone.utc).timestamp())
    last = now - 2 * H  # 20:00 UTC, completed bar
    bars = [_bar(start, 206.0), _bar(last, 206.2)]
    cached = {
        "symbol": "GBPJPY", "interval": "1h", "fetched_at": now,
        "provider": "yahoo", "source_symbol": "GBPJPY=X",
        "instrument_fidelity": "exact", "candles": bars,
    }
    quality = webui._paper_data_quality("GBPJPY", cached, now=now)
    assert quality["ok"] is True
    assert quality["integrity"]["calendar_configured"] is True
    assert quality["integrity"]["calendar_closures_skipped"] > 0


# ── read-only diagnostics API ───────────────────────────────────────────────

def test_market_calendar_route_reports_unconfigured_and_invalid(tmp_path,
                                                                monkeypatch):
    out = webui.market_calendar_data()
    assert out["status"] == "ok" and out["configured"] is False
    assert out["calendar"]["configured"] is False
    assert out["read_only"] is True and out["production_change_allowed"] is False
    assert out["affects_gap_detection"] is False
    assert out["affects_order_logic"] is False

    path = _write_calendar(tmp_path, _calendar_doc(
        full_closures=["2026-12-25"]))
    monkeypatch.setenv(mc.ENV_CALENDAR, str(path))
    out = webui.market_calendar_data()
    assert out["configured"] is True and out["affects_gap_detection"] is True
    assert out["calendar"]["source"] == "operator broker calendar export"
    assert out["calendar"]["asset_classes"]["forex"]["full_closures"] == [
        "2026-12-25"]

    mc.reset_cache()
    bad = _write_calendar(tmp_path, {"_meta": {}, "asset_classes": {}})
    monkeypatch.setenv(mc.ENV_CALENDAR, str(bad))
    with pytest.raises(HTTPException) as exc:
        webui.market_calendar_data()
    assert exc.value.status_code == 422
    assert "календарь отклонён" in exc.value.detail


def test_shipped_forex_calendar_validates_and_covers_holiday_closures():
    path = ROOT / "config" / "market_calendar.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    ok, errors = mc.validate_calendar_file(data)
    assert ok, errors
    cal = mc.load_calendar(path, force=True)
    dec24_late = int(datetime(2026, 12, 24, 23, tzinfo=timezone.utc).timestamp())
    dec25 = int(datetime(2026, 12, 25, 12, tzinfo=timezone.utc).timestamp())
    dec31_late = int(datetime(2026, 12, 31, 22, tzinfo=timezone.utc).timestamp())
    jan1 = int(datetime(2027, 1, 1, 12, tzinfo=timezone.utc).timestamp())
    normal = int(datetime(2026, 12, 23, 12, tzinfo=timezone.utc).timestamp())
    assert mc.closure_state(dec24_late, "forex", cal)["reason"] == "early_close"
    assert mc.closure_state(dec25, "forex", cal)["reason"] == "full_closure"
    assert mc.closure_state(dec31_late, "forex", cal)["reason"] == "early_close"
    assert mc.closure_state(jan1, "forex", cal)["reason"] == "full_closure"
    assert mc.closure_state(normal, "forex", cal)["closed"] is False

