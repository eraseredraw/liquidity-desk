"""Deterministic tests for offline daily-range / session context."""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.daily_range as dr  # noqa: E402
from liquidity_desk import webui  # noqa: E402


def _ts(day: str, hour: int) -> float:
    return datetime.fromisoformat(f"{day}T{hour:02d}:00:00+00:00").timestamp()


def _bar(day: str, hour: int, price: float, *, high: float | None = None,
         low: float | None = None) -> dict:
    h = price if high is None else high
    lo = price if low is None else low
    return {"time": _ts(day, hour), "open": price, "high": h, "low": lo, "close": price}


def _history(days: list[tuple[str, float, float]]) -> list[dict]:
    """One H1 bar per UTC hour for given (day, low, high) pairs."""
    out = []
    for day, lo, hi in days:
        for hour in range(24):
            out.append({
                "time": _ts(day, hour), "open": (lo + hi) / 2,
                "high": hi, "low": lo, "close": (lo + hi) / 2,
            })
    return out


def test_daily_range_adr_pdh_sessions_and_no_lookahead():
    days = [("2026-12-01", 100.0, 110.0), ("2026-12-02", 102.0, 112.0),
            ("2026-12-03", 101.0, 111.0)]
    bars = _history(days) + [_bar("2026-12-04", h, 105.0, high=114.0, low=104.0)
                             for h in range(11)] + [_bar("2026-12-04", 11, 999.0)]
    now = _ts("2026-12-04", 10) + 3600  # bar 10 closes; bar 11 future print excluded
    res = dr.analyze_daily_range(bars, symbol="TEST", now=now, adr_period=3)
    assert res["status"] == "VALID"
    assert res["read_only"] is True
    assert res["production_change_allowed"] is False
    assert res["no_lookahead"] is True
    assert res["quality"]["excluded_open_bars"] == 1
    assert res["quality"]["accepted_bars"] == 24 * 3 + 11
    assert res["previous_day"]["date"] == "2026-12-03"
    assert res["previous_day"]["high"] == pytest.approx(111.0)
    assert res["previous_day"]["low"] == pytest.approx(101.0)
    assert res["adr"]["mean_range"] == pytest.approx(10.0)
    assert res["current_day"]["date"] == "2026-12-04"
    assert res["current_day"]["complete"] is False
    assert res["current_day"]["range"] == pytest.approx(10.0)
    assert res["current_day"]["range_used_pct_of_adr"] == pytest.approx(100.0)
    assert res["current_day"]["above_pdh"] is False
    assert res["current_day"]["high_above_pdh"] is True
    assert res["current_day"]["below_pdl"] is False
    # Asia 00-07 closed, London 07-12 closed, New York 12-17 not started
    assert res["sessions"]["windows"]["asia"]["complete"] is True
    assert res["sessions"]["windows"]["asia"]["high"] == pytest.approx(114.0)
    assert res["sessions"]["windows"]["new_york"]["bars"] == 0
    assert res["sessions"]["windows"]["new_york"]["complete"] is False
    assert res["volatility_regime"]["label"] in (None, "compressed", "normal", "expanded")


def test_quality_flags_stale_flat_invalid_and_empty():
    empty = dr.analyze_daily_range([], now=_ts("2026-12-04", 10))
    assert empty["status"] == "UNAVAILABLE"
    assert empty["previous_day"] is None
    assert empty["adr"] is None

    bars = _history([("2026-12-01", 100.0, 110.0), ("2026-12-02", 100.0, 110.0)])
    bars.append({"time": _ts("2026-12-01", 2), "open": 1, "high": 2, "low": 3, "close": 1})
    bars.append(dict(bars[0]))  # duplicate timestamp of a valid bar
    bars.append({"time": _ts("2026-12-03", 0), "open": 105.0, "high": 105.0,
                 "low": 105.0, "close": 105.0})
    bars.append({"time": _ts("2026-12-03", 1) + 123, "open": 105.0, "high": 106.0,
                 "low": 104.0, "close": 105.0})
    res = dr.analyze_daily_range(bars, now=_ts("2026-12-10", 12), stale_after_h=48.0)
    assert res["status"] == "STALE"
    assert res["data_age_hours"] > 48
    assert "stale_h1_cache" in res["quality"]["reasons"]
    assert res["quality"]["rejected_bars"] == 1
    assert res["quality"]["duplicate_timestamps"] == 1
    assert res["quality"]["flat_bars"] == 1
    assert res["quality"]["unaligned_hours"] == 1


def test_volatility_regime_and_previous_week():
    days = []
    for i in range(30):
        day = datetime.fromtimestamp(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp()
                                     + i * 86400, tz=timezone.utc).date().isoformat()
        days.append((day, 100.0, 102.0 + (i % 3)))
    days.append(("2026-12-01", 100.0, 120.0))  # expanded vs calm history
    res = dr.analyze_daily_range(_history(days), now=_ts("2026-12-02", 0),
                                 adr_period=14, regime_lookback=25)
    assert res["status"] == "VALID"
    assert res["volatility_regime"]["status"] == "ok"
    assert res["volatility_regime"]["label"] == "expanded"
    assert res["previous_week"] is not None
    assert res["previous_week"]["week_start"] == "2026-11-23"
    assert res["previous_day"]["high"] == pytest.approx(120.0)


def test_now_optional_defaults_to_last_closed_bar():
    days = [("2026-12-01", 100.0, 110.0), ("2026-12-02", 102.0, 112.0),
            ("2026-12-03", 101.0, 111.0)]
    bars = _history(days)
    res = dr.analyze_daily_range(bars, symbol="TEST", adr_period=3)
    assert res["status"] == "VALID"
    assert res["as_of"] == bars[-1]["time"] + 3600
    assert res["data_age_hours"] is None
    assert res["previous_day"]["date"] == "2026-12-03"
    assert res["adr"]["mean_range"] == pytest.approx(10.0)


def test_api_read_only_and_symbol_validation(monkeypatch):
    import liquidity_desk.core.heat as heat
    monkeypatch.setattr(heat, "available_symbols", lambda: [{"symbol": "EURUSD"}])
    monkeypatch.setattr(heat, "_load_rows", lambda symbol: [])
    body = webui.daily_range_data(now=_ts("2026-12-04", 10))
    assert body["status"] == "ok"
    assert body["read_only"] is True
    assert body["production_change_allowed"] is False
    assert body["symbols"]
    assert "pass symbol" in body["note"]
    with pytest.raises(webui.HTTPException):
        webui.daily_range_data(symbol="../etc/passwd")
    missing = webui.daily_range_data(symbol="ZZZZZZ", now=_ts("2026-12-04", 10))
    assert missing["daily_range"]["status"] == "UNAVAILABLE"
