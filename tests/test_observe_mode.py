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


def _zone(level: float, side: str) -> dict:
    return {"basis": "zone_below" if side == "up" else "zone_above", "level": level,
            "direction_after_touch": side, "reaction_probability_pct": 70,
            "condition": "test zone"}


def _alert_record():
    return {
        "id": "rec-observe", "horizon_hours": 36,
        "snapshot_at": "2026-12-18T08:00:00+00:00",
        "symbols": {
            "EURUSD": {"price": 1.0760, "reversal_zones": [_zone(1.0750, "up")]},
            "GBPJPY": {"price": 195.10, "reversal_zones": [_zone(195.00, "up")]},
        },
    }


def test_alert_plan_skips_observed_symbol(tmp_path, monkeypatch):
    """Observe-символ не попадает в торговый план алертов."""
    import liquidity_desk.trading.alerts as alerts

    _write_cfg(tmp_path, monkeypatch, {
        "observe_all": True,
        "symbol_gates": {"EURUSD": {"enabled": False, "reason": "overfit"},
                         "GBPJPY": {"enabled": True, "reason": "ok"}},
    })
    cfg = dict(alerts.DEFAULT_CONFIG, symbols=["EURUSD", "GBPJPY"])
    plan = alerts.plan_from(_alert_record(), cfg)
    assert "EURUSD" not in plan["zones"]
    assert "GBPJPY" in plan["zones"]


def test_dispatch_blocks_observed_symbol_even_with_live_send(tmp_path, monkeypatch):
    """Stale-событие observe-символа не уходит в Telegram при live_send=true."""
    import liquidity_desk.trading.alerts as alerts
    import liquidity_desk.trading.telegram_alert as telegram_alert

    _write_cfg(tmp_path, monkeypatch, {
        "observe_all": True,
        "symbol_gates": {"EURUSD": {"enabled": False, "reason": "overfit"},
                         "GBPJPY": {"enabled": True, "reason": "ok"}},
    })
    monkeypatch.setattr(alerts, "LOG_PATH", tmp_path / "alerts_log.jsonl")
    sent = []
    monkeypatch.setattr(telegram_alert, "send", lambda text: sent.append(text) or True)
    monkeypatch.setattr(telegram_alert, "dry_run", lambda text: sent.append("dry:" + text))
    events = [{"kind": "pre", "sym": "EURUSD", "price": 1.0760,
               "minutes_left": 2, "zone": {"level": 1.0750, "side": "long",
                                           "condition": "test zone", "probability": 70}},
              {"kind": "pre", "sym": "GBPJPY", "price": 195.10,
               "bar": 1766000000, "minutes_left": 2,
               "zone": {"level": 195.00, "side": "long",
                        "condition": "test zone", "probability": 70}}]
    out = alerts.dispatch(events, {"live_send": True})
    assert out[0]["sent"] is False and out[0]["blocked"] == "observe"
    assert out[1]["sent"] is True
    assert len(sent) == 1 and "EURUSD" not in sent[0]


def test_sentinel_check_auto_records_observed_signals_log(tmp_path, monkeypatch):
    """Sentinel сам пишет observe-сигналы в signals_log, без ручной кнопки."""
    import liquidity_desk.core.analysis_context as ac
    import liquidity_desk.llm.assistant_forecast as assistant_forecast
    import liquidity_desk.trading.sentinel as sentinel

    _write_cfg(tmp_path, monkeypatch, {
        "observe_all": True,
        "symbol_gates": {"GBPJPY": {"enabled": True, "reason": "ok"}},
    })
    monkeypatch.setattr(sl, "LOG_FILE", tmp_path / "signals_log.json")
    monkeypatch.setattr(sentinel, "STATE", tmp_path / "sentinel_state.json")
    monkeypatch.setattr(sentinel, "log", lambda _msg: None)

    thesis = {
        "generated": "2026-12-19T00:00:00+00:00",
        "symbols": {"GBPJPY": {
            "ok": True, "symbol": "GBPJPY", "tradable": True,
            "direction": {"direction": "long", "conviction": 3,
                          "trends": {"trend_d1": "bullish"}, "reasons": [], "risks": []},
            "levels": {"price": 200.0, "entry": 199.0, "sl": 198.0, "tp": 202.0,
                       "engine_signal": "buy", "atr_h1": 0.5},
            "timing": {"kill_zone": True, "veto": False},
            "validation": {"holdout_ok": True},
        }},
    }

    class Ctx:
        symbols: dict = {}

        def __init__(self):
            self.thesis = thesis

        def analysis_for(self, sym):
            return []

    monkeypatch.setattr(ac.AnalysisContext, "build",
                        classmethod(lambda cls, force=False: Ctx()))
    monkeypatch.setattr(assistant_forecast, "record_for_context", lambda *a, **kw: None)
    monkeypatch.setattr(sentinel, "run_loop", lambda *a, **kw: {
        "strategies_run": [], "signals": {}, "stop_reason": "stub"})

    cfg = {"symbols": ["GBPJPY"], "alerts_dir": str(tmp_path / "alerts")}
    result = sentinel.check(cfg)
    assert result["signals_added"] == 1
    rows = sl.load()
    assert len(rows) == 1 and rows[0]["symbol"] == "GBPJPY"
    assert rows[0]["tradable"] is True

    again = sentinel.check(cfg)
    assert again["signals_added"] == 0
    assert len(sl.load()) == 1
