"""Observe mode: all symbols produce measured signals, only validated ones trade.

With ``observe_all: true`` the whole configured universe is analysed and its
signals are archived (setup/WR measurement), while ``is_enabled`` stays False
for symbols that failed holdout and ``gate_mode`` reports "observe".
"""

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.core.signals_log as sl
import liquidity_desk.trading.strategy as strategy
import liquidity_desk.core.trading_gates as trading_gates


def _write_cfg(tmp_path, monkeypatch, data: dict):
    cfg_path = tmp_path / "sentinel_config.json"
    cfg_path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(trading_gates, "CONFIG_PATH", cfg_path)
    monkeypatch.setattr(trading_gates, "_CACHE", None)
    monkeypatch.setattr(trading_gates, "_CACHE_MTIME", None)
    monkeypatch.setattr(trading_gates, "_EXTRA", {})
    return cfg_path


def _fetcher(symbol, interval, range_):
    if (interval, range_) == ("1d", "6mo"):
        return pd.DataFrame(
            {"open": [100 + i for i in range(260)],
             "high": [101 + i for i in range(260)],
             "low": [99 + i for i in range(260)],
             "close": [100 + i for i in range(260)],
             "volume": [1] * 260},
            index=pd.date_range("2025-11-01", periods=260, freq="D", tz="UTC"))
    if (interval, range_) == ("1h", "2mo"):
        return pd.DataFrame(
            {"open": [100.0] * 1500, "high": [101.0] * 1500,
             "low": [99.0] * 1500, "close": [100.5] * 1500,
             "volume": [1] * 1500},
            index=pd.date_range("2025-12-01", periods=1500, freq="h", tz="UTC"))
    n = 200
    return pd.DataFrame(
        {"open": [100.0] * n, "high": [101.0] * n,
         "low": [99.0] * n, "close": [100.5] * n,
         "volume": [1] * n},
        index=pd.date_range("2025-12-01", periods=n, freq=interval, tz="UTC"))


def test_observe_all_keeps_gate_but_marks_observe(tmp_path, monkeypatch):
    _write_cfg(tmp_path, monkeypatch, {
        "observe_all": True,
        "symbol_gates": {"EURUSD": {"enabled": False, "reason": "overfit"},
                         "GBPJPY": {"enabled": True, "reason": "ok"}},
    })
    assert trading_gates.is_enabled("EURUSD") is False
    assert trading_gates.is_observable("EURUSD") is True
    assert trading_gates.gate_mode("EURUSD") == "observe"
    assert trading_gates.gate_mode("GBPJPY") == "trade"
    assert trading_gates.gate_reason("EURUSD") == "overfit"


def test_without_observe_all_disabled_is_off(tmp_path, monkeypatch):
    _write_cfg(tmp_path, monkeypatch, {
        "symbol_gates": {"EURUSD": {"enabled": False, "reason": "overfit"}},
    })
    assert trading_gates.is_observable("EURUSD") is False
    assert trading_gates.gate_mode("EURUSD") == "off"


def test_strategy_analyses_observed_symbol_with_tradable_flag(tmp_path, monkeypatch):
    _write_cfg(tmp_path, monkeypatch, {
        "observe_all": True,
        "symbol_gates": {"EURUSD": {"enabled": False, "reason": "overfit"}},
    })
    res = strategy.analyze_symbol("EURUSD", "EURUSD=X", fetcher=_fetcher)
    assert res["signal"] != "disabled"
    assert res["tradable"] is False
    assert res["gate_mode"] == "observe"


def test_signals_log_keeps_observed_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(sl, "LOG_FILE", tmp_path / "signals_log.json")
    thesis = {"symbols": {"EURUSD": {
        "ok": True, "symbol": "EURUSD", "tradable": False,
        "direction": {"direction": "long", "conviction": 3, "trends": {}},
        "levels": {"price": 1.07, "entry": 1.06, "sl": 1.05, "tp": 1.09,
                   "engine_signal": "buy", "atr_h1": 0.005},
        "timing": {"kill_zone": True, "veto": False},
        "validation": {"holdout_ok": False},
    }}, "generated": "2026-12-17T00:00:00+00:00"}
    sl.record(thesis)
    rows = sl.load()
    assert len(rows) == 1 and rows[0]["tradable"] is False
