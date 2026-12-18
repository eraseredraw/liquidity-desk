# -*- coding: utf-8 -*-
"""Replay: обрезка истории без подсматривания и механический прогноз.

Протокол честности реплея — это код, а не намерение: если truncate пустит
бар, закрывшийся после момента снимка, вся выборка реплея будет ложью.
"""
import os

import pandas as pd
import pytest

os.environ.setdefault("LD_PATTERNS", "0")

from datetime import datetime, timedelta, timezone  # noqa: E402

import liquidity_desk.trading.replay as replay  # noqa: E402


def _h1_frame(hours: int = 50, start: datetime | None = None) -> pd.DataFrame:
    start = start or datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    idx = pd.date_range(start, periods=hours, freq="1h", tz="UTC")
    base = 1.10
    return pd.DataFrame({
        "open": [base] * hours, "high": [base + 0.01] * hours,
        "low": [base - 0.01] * hours, "close": [base] * hours,
        "volume": [100] * hours,
    }, index=idx)


def _d1_frame(days: int = 30) -> pd.DataFrame:
    start = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    idx = pd.date_range(start, periods=days, freq="D", tz="UTC")
    return pd.DataFrame({
        "open": [1.1] * days, "high": [1.12] * days,
        "low": [1.08] * days, "close": [1.1] * days, "volume": [1000] * days,
    }, index=idx)


AT = datetime(2026, 12, 10, 14, 30, tzinfo=timezone.utc)


def test_truncate_h1_no_bar_closing_after_cut():
    """H1: в снимке на T нет бара, который закрывается позже T."""
    frame = _h1_frame()
    fetcher = replay._truncate_fetcher(_d1_frame(), frame, AT)
    out = fetcher("EURUSD=X", "1h", "2mo")
    assert out.index.max() + timedelta(hours=1) <= AT
    # и это не пустой огрызок: закрытых баров должно быть много
    assert len(out) >= 48


def test_truncate_d1_no_partial_day():
    """D1: день снимка не должен попасть в срез — он ещё не закрылся."""
    frame = _d1_frame(days=40)  # покрывает 12 декабря
    fetcher = replay._truncate_fetcher(frame, _h1_frame(), AT)
    out = fetcher("EURUSD=X", "1d", "6mo")
    assert out.index.max() < AT.replace(hour=0, minute=0, second=0, microsecond=0)


def test_truncate_m15_and_m5_no_bar_closing_after_cut():
    """M15/M5: в снимок попадают только бары, закрывшиеся <= T (для MTF-уровней)."""
    at = datetime(2026, 12, 10, 14, 37, tzinfo=timezone.utc)
    idx15 = pd.date_range(at - timedelta(hours=24), at + timedelta(hours=2), freq="15min", tz="UTC")
    frame15 = pd.DataFrame({"open": 1.1, "high": 1.11, "low": 1.09, "close": 1.1},
                           index=idx15)
    idx5 = pd.date_range(at - timedelta(hours=6), at + timedelta(hours=1), freq="5min", tz="UTC")
    frame5 = frame15.reindex(idx5).ffill().bfill()
    fetcher = replay._truncate_fetcher(_d1_frame(), _h1_frame(), at, m15=frame15, m5=frame5)
    out15 = fetcher("EURUSD=X", "15m", "60d")
    out5 = fetcher("EURUSD=X", "5m", "1mo")
    assert out15.index.max() + timedelta(minutes=15) <= at
    assert out5.index.max() + timedelta(minutes=5) <= at
    assert len(out15) > 50 and len(out5) > 50
    # None-фрейм источника не падает, а честно возвращает None
    assert replay._truncate_fetcher(_d1_frame(), _h1_frame(), at)(
        "EURUSD=X", "15m", "60d") is None


def test_truncate_unknown_interval_raises():
    fetcher = replay._truncate_fetcher(_d1_frame(), _h1_frame(), AT)
    with pytest.raises(ValueError):
        fetcher("EURUSD=X", "30m", "1mo")


def test_mechanical_forecast_zones_quote_candidates_only():
    """Зоны механического прогноза ссылаются только на уровни снимка —
    тот же инвариант, что держит валидатор живого журнала."""
    packed = {"symbols": {
        "EURUSD": {"ok": True, "price": 1.10,
                   "engine_signal": {"signal": "buy"},
                   "candidate_reversal_levels": [
                       {"basis": "zone_below", "level": 1.09},
                       {"basis": "zone_above", "level": 1.12},
                       {"basis": "price", "level": 1.10}]},
        "BTCUSD": {"ok": False, "price": None, "engine_signal": None,
                   "candidate_reversal_levels": []},
    }}
    f = replay.mechanical_forecast(packed)
    eurusd = f["symbols"]["EURUSD"]
    assert eurusd["verdict"] == "long"
    assert sum(eurusd["scenario_probabilities"].values()) == 100
    cands = {(c["basis"], c["level"]) for c in packed["symbols"]["EURUSD"]["candidate_reversal_levels"]}
    for z in eurusd["reversal_zones"]:
        assert (z["basis"], z["level"]) in cands
        assert z["direction_after_touch"] in ("up", "down")
    btc = f["symbols"]["BTCUSD"]
    assert btc["verdict"] == "skip" and btc["scenario_probabilities"] is None
    assert btc["reversal_zones"] == []


def test_mechanical_forecast_mtf_m15_zones_capped_at_three():
    """M15-уровни становятся зонами: направление от цены, не больше 3 зон."""
    cands = [{"basis": "mtf.m15", "level": lv} for lv in (1.095, 1.105, 1.085, 1.115, 1.075)]
    cands += [{"basis": "zone_below", "level": 1.05},
              {"basis": "zone_above", "level": 1.15}]
    packed = {"symbols": {"EURUSD": {"ok": True, "price": 1.10,
                                     "engine_signal": {"signal": "neutral"},
                                     "candidate_reversal_levels": cands}}}
    x = replay.mechanical_forecast(packed)["symbols"]["EURUSD"]
    zones = x["reversal_zones"]
    assert len(zones) == 3
    # код приоритизирует H1-зоны (36ч), затем добирает ближайшую M15
    h1 = [z for z in zones if z.get("basis") in ("zone_below", "zone_above")]
    m15 = [z for z in zones if z.get("basis") == "mtf.m15"]
    assert len(h1) == 2 and len(m15) == 1
    assert {z["level"] for z in h1} == {1.05, 1.15}
    assert m15[0]["level"] in (1.095, 1.105)
    assert m15[0]["direction_after_touch"] == ("up" if m15[0]["level"] < 1.10 else "down")


def test_mechanical_forecast_neutral_is_wait_without_direction():
    packed = {"symbols": {"EURUSD": {"ok": True, "price": 1.10,
                                     "engine_signal": {"signal": "neutral"},
                                     "candidate_reversal_levels": [
                                         {"basis": "zone_below", "level": 1.09}]}}}
    x = replay.mechanical_forecast(packed)["symbols"]["EURUSD"]
    assert x["verdict"] == "wait"
    assert x["bias"] == "none"
    assert sum(x["scenario_probabilities"].values()) == 100


def test_report_counts_zone_statuses():
    """report() на изолированном журнале: статусы зон и Brier попадают в сводку."""
    import json
    import tempfile
    from pathlib import Path
    rec = {"record_type": "assistant_forecast", "symbols": {"EURUSD": {
        "action": "wait", "hourly_outcome": {"status": "graded", "direction_hit": 1},
        "reversal_zones": [
            {"outcome": {"status": "touched_reacted"}},
            {"outcome": {"status": "touched_failed"}},
            {"outcome": {"status": "not_touched"}},
        ],
        "scenario_outcome": {"status": "graded", "brier_score": 0.2}}}}
    old = os.environ.get("LD_VERDICT_LOG")
    with tempfile.TemporaryDirectory() as td:
        os.environ["LD_VERDICT_LOG"] = str(Path(td) / "j.json")
        try:
            import importlib
            import liquidity_desk.core.verdict_log as verdict_log
            importlib.reload(verdict_log)
            verdict_log._save({"records": [rec]})
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                out = replay.report(None)
            row = out["per_symbol"]["EURUSD"]
            assert row["n"] == 1
            assert row["direction_graded"] == 1 and row["direction_hit_rate"] == 1.0
            assert row["zones_graded"] == 2  # not_touched не участвует
            assert row["zone_reaction_rate"] == 0.5
            assert row["brier_mean"] == 0.2
        finally:
            if old is None:
                os.environ.pop("LD_VERDICT_LOG", None)
            else:
                os.environ["LD_VERDICT_LOG"] = old
