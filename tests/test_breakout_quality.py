"""Deterministic tests for offline breakout-quality diagnostics and API."""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.breakout_quality as bq  # noqa: E402
from liquidity_desk import webui  # noqa: E402


def _ts(day: str, hour: int) -> float:
    return datetime.fromisoformat(f"{day}T{hour:02d}:00:00+00:00").timestamp()


def _bar(day: str, hour: int, o: float, h: float, lo: float, c: float) -> dict:
    return {"time": _ts(day, hour), "open": o, "high": h, "low": lo, "close": c}


def _base_bars(n: int = 55) -> list[dict]:
    out = []
    for i in range(n):
        day_num, hour = divmod(i, 24)
        day = datetime.fromtimestamp(
            datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp() + day_num * 86400,
            tz=timezone.utc).date().isoformat()
        out.append(_bar(day, hour, 100.0, 101.0, 99.0, 100.0))
    return out


def _append(bars: list[dict], o: float, h: float, lo: float, c: float) -> dict:
    last = bars[-1]["time"] + 3600
    b = {"time": last, "open": o, "high": h, "low": lo, "close": c}
    bars.append(b)
    return b


def test_confirmed_breakout_with_retest():
    bars = _base_bars()
    _append(bars, 101.0, 105.0, 100.0, 104.0)
    _append(bars, 104.0, 106.0, 103.0, 105.0)
    _append(bars, 105.0, 106.0, 102.0, 105.0)  # retest of 102
    _append(bars, 105.0, 107.0, 104.0, 106.0)
    res = bq.analyze_breakout_quality(bars, level=102.0, direction="up",
                                      now=bars[-1]["time"] + 3600)
    assert res["status"] == "VALID"
    assert res["classification"] == "breakout_with_retest"
    assert res["hold_bars"] == 3
    assert res["retest_bars"] == 1
    assert res["held_after_retest"] is True
    assert res["return_bars"] is None
    assert res["max_favorable_excursion_atr"] > 0
    assert res["unavailable_fields"]["book_depth"].startswith("Venue-specific")
    assert res["production_change_allowed"] is False


def test_false_breakout_and_sweep_candidate():
    bars = _base_bars()
    _append(bars, 100.0, 103.0, 100.0, 102.1)
    _append(bars, 102.0, 102.5, 100.5, 101.0)
    res = bq.analyze_breakout_quality(bars, level=102.0, direction="up",
                                      now=bars[-1]["time"] + 3600)
    assert res["classification"] == "false_breakout"
    assert res["return_bars"] == 1

    sweep = _base_bars()
    _append(sweep, 100.0, 106.0, 99.0, 100.0)
    res2 = bq.analyze_breakout_quality(sweep, level=102.0, direction="up",
                                       now=sweep[-1]["time"] + 3600)
    assert res2["classification"] == "sweep_candidate"
    assert res2["sweep_wick_atr"] >= bq.DEFAULT_SWEEP_WICK_ATR

    flat = _base_bars()
    res3 = bq.analyze_breakout_quality(flat, level=102.0, direction="up",
                                       now=flat[-1]["time"] + 3600)
    assert res3["classification"] == "no_breakout"


def test_no_lookahead_and_error_paths():
    bars = _base_bars()
    now = bars[-1]["time"] + 3600
    _append(bars, 101.0, 105.0, 100.0, 104.0)
    res = bq.analyze_breakout_quality(bars, level=102.0, direction="up", now=now)
    assert res["classification"] == "no_breakout"
    assert res["quality"]["excluded_open_bars"] == 1

    with pytest.raises(ValueError):
        bq.analyze_breakout_quality(bars, level=102.0, direction="sideways")
    with pytest.raises(ValueError):
        bq.analyze_breakout_quality(bars, level=-1.0, direction="up")
    for bad_level in (float("inf"), float("nan"), True):
        with pytest.raises(ValueError):
            bq.analyze_breakout_quality(bars, level=bad_level, direction="up")
    empty = bq.analyze_breakout_quality([], level=102.0, direction="up")
    assert empty["status"] == "UNAVAILABLE"
    assert empty["classification"] == "insufficient_data"


def test_api_integration_with_daily_range(monkeypatch):
    import liquidity_desk.core.heat as heat

    rows = []
    for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
        rows.extend(_bar(day, hour, 100.0, 101.0, 99.0, 100.0) for hour in range(24))
    rows.extend(_bar("2026-12-04", hour, 100.0, 102.0, 99.0, 101.0)
                for hour in range(10))
    monkeypatch.setattr(heat, "available_symbols", lambda: [{"symbol": "EURUSD"}])
    monkeypatch.setattr(heat, "_load_rows", lambda symbol: rows if symbol == "EURUSD" else [])

    meta = webui.daily_range_data(now=_ts("2026-12-04", 10))
    assert meta["status"] == "ok"
    with pytest.raises(webui.HTTPException):
        webui.breakout_quality_data(symbol="EURUSD", level_type="bogus")
    hint = webui.breakout_quality_data(now=_ts("2026-12-04", 10))
    assert "pass symbol" in hint["note"]

    body = webui.breakout_quality_data(symbol="EURUSD", level_type="pdh",
                                       now=_ts("2026-12-04", 10))
    assert body["status"] == "ok"
    assert body["read_only"] is True
    assert body["production_change_allowed"] is False
    assert body["breakout"]["level_type"] == "pdh"
    assert body["breakout"]["level_source"].startswith("PDH ")
    assert body["daily_range"] is not None
    ev = body["scenario_evaluation"]
    assert ev["book_depth"] == "unavailable_no_l2_dataset"
    assert ev["ofi"] == "unavailable_no_l2_dataset"
    assert ev["trade_flow_delta"] == "unavailable_no_executed_trades"
    assert ev["execution_cost"] == "unavailable_measured_costs_missing"
    assert ev["verdict"] == "insufficient_confirmations_for_trade_decision"
