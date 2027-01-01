"""Heat liquidity: эмпирическая плотность касаний по сохранённым H1-барам.

Без сети, без стакана, без выдуманного объёма. Источник — уже существующие
файлы var/cache/lock/*_1h_2y.json.
"""

import json
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.heat as heat  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402


BARS = [
    {"time": 1000 + i * 3600, "open": 100.0, "high": 100.5,
     "low": 99.5, "close": 100.0}
    for i in range(10)
]
# Три бара с верхним фитилем в интервале +2%: high 102, close 100.
BARS[0] = {"time": 1000, "open": 100.0, "high": 102.0, "low": 99.8, "close": 100.0}
BARS[1] = {"time": 1000 + 3600, "open": 100.0, "high": 102.0, "low": 99.8, "close": 100.0}
BARS[2] = {"time": 1000 + 7200, "open": 100.0, "high": 102.0, "low": 99.8, "close": 100.0}


@pytest.fixture
def history(tmp_path, monkeypatch):
    monkeypatch.setattr(heat, "HISTORY_DIR", tmp_path)
    heat._CACHE.clear()
    (tmp_path / "TESTSYM_1h_2y.json").write_text(
        json.dumps({"symbol": "TESTSYM", "rows": BARS}), encoding="utf-8")
    return tmp_path


def test_deterministic_touch_and_rejection_density(history):
    h = heat.compute_heat("TESTSYM", window="2y", range_pct=4.0, step_pct=0.5, price=100.0)
    assert h["status"] == "ok"
    assert h["bars"] == 10
    assert h["price"] == 100.0
    assert h["disclaimer"] == heat.DISCLAIMER
    assert "не стакан" in h["disclaimer"].lower() and "не реальный объём" in h["disclaimer"].lower()
    by_pct = {b["pct"]: b for b in h["bins"]}
    # Все 10 баров задели 0% и ±0.5%; 3 бара задели +2% верхним фитилём.
    assert by_pct[0.0]["touches"] == 10
    assert by_pct[2.0]["touches"] == 3
    assert by_pct[2.0]["reject_up"] == 3
    assert by_pct[2.0]["reject_down"] == 0
    assert by_pct[0.0]["heat"] == 1.0
    assert by_pct[2.0]["heat"] == pytest.approx(0.3)
    assert any(z["pct_low"] <= 0.0 <= z["pct_high"] for z in h["hot_zones"])


def test_window_and_validation(history):
    assert heat.compute_heat("TESTSYM", window="3mo", price=100.0)["bars"] == 10
    assert heat.compute_heat("TESTSYM", window="1mo", price=100.0)["bars"] == 10
    assert heat.compute_heat("MISSING")["status"] == "no_data"
    for kw in ({"window": "5y"}, {"step_pct": 0}, {"range_pct": 100}):
        with pytest.raises(ValueError):
            heat.compute_heat("TESTSYM", **kw)
    with pytest.raises(ValueError):
        heat.history_path("../secrets")


def test_available_symbols(history):
    syms = heat.available_symbols()
    assert [s["symbol"] for s in syms] == ["TESTSYM"]
    assert syms[0]["bars"] == 10
    assert syms[0]["price"] == 100.0


def test_heat_api(history, monkeypatch):
    monkeypatch.setattr(webui, "_candles_peek", lambda *a, **kw: {
        "candles": [{"time": 1000 + 10 * 3600, "close": 100.0}]
    })
    idx = webui.heat_data()
    assert idx["symbols"][0]["symbol"] == "TESTSYM"
    assert "heat" not in idx

    body = webui.heat_data(symbol="TESTSYM", window="3mo")
    assert body["heat"]["bars"] == 10
    assert body["heat"]["hist_stale_hours"] == 1.0
    assert body["heat"]["disclaimer"] == heat.DISCLAIMER
    assert body["magnets"]["status"] == "ok"
    assert body["magnets"]["rates"]["prev_h1_close_touch_1_pct"] == 100.0
    assert body["magnets"]["rates"]["prev_h1_hl_touch_1_pct"] == 100.0
    assert body["magnets"]["levels"]["prev_h1_close"] == 100.0

    with pytest.raises(HTTPException):
        webui.heat_data(symbol="../etc")
    with pytest.raises(HTTPException):
        webui.heat_data(symbol="TESTSYM", window="bad")
    assert webui.heat_page().status_code == 200


def test_magnet_stats_levels_and_validation(history):
    m = heat.compute_magnet_stats("TESTSYM", window="2y")
    assert m["status"] == "ok"
    assert m["rates"]["prev_h1_close_touch_1_pct"] == 100.0
    assert m["rates"]["prev_h1_hl_touch_3_pct"] == 100.0
    assert m["levels"]["prev_h1_high"] == 100.5
    assert m["levels"]["prev_h1_low"] == 99.5
    assert "не вероятность прибыли" in m["disclaimer"]
    assert heat.compute_magnet_stats("MISSING")["status"] == "no_data"
    with pytest.raises(ValueError):
        heat.compute_magnet_stats("TESTSYM", window="5y")
    candles = [
        {"time": 1000 + 9 * 3600, "open": 100.0, "high": 103.0, "low": 98.0, "close": 101.0},
        {"time": 1000 + 10 * 3600, "open": 101.0, "high": 104.0, "low": 100.0, "close": 102.0},
    ]
    m2 = heat.compute_magnet_stats("TESTSYM", current_candles=candles)
    assert m2["levels"]["prev_h1_close"] == 102.0
    assert m2["levels"]["prev_h1_high"] == 104.0
    assert m2["levels"]["prev_day_high"] is None


def test_real_cached_history_has_bars():
    """Фактические сохранённые файлы: не пустые, детерминированный пересчёт."""
    syms = heat.available_symbols()
    if not syms:
        pytest.skip("локальный кэш истории H1 не поставляется в репо")
    assert len(syms) >= 5
    h = heat.compute_heat(syms[0]["symbol"])
    assert h["status"] == "ok"
    assert h["bars"] > 1000
    assert h["bins"] and h["peak_touches"] > 0
    assert heat.compute_heat(syms[0]["symbol"]) == h
