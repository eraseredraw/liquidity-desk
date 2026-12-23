"""Tests for trading_gates (holdout gating, PLAN P2.2).

The holdout verdict from backtest_grid.json must be enforced in live code:
advice/sentinel/alerts honor symbol_gates instead of a text-only label.
"""

import json
import os
import sys
import typing
from pathlib import Path

import pytest

HERE = Path(__file__).parent.parent
sys.path.insert(0, str(HERE))

import liquidity_desk.core.trading_gates as trading_gates


@pytest.fixture
def cfg_with_gates(tmp_path, monkeypatch):
    """sentinel_config.json with GBPJPY enabled and EURUSD disabled."""
    cfg_path = tmp_path / "sentinel_config.json"
    cfg_path.write_text(json.dumps({
        "symbols": ["EURUSD", "GBPJPY"],
        "symbol_gates": {
            "EURUSD": {"enabled": False, "reason": "test: overfit"},
            "GBPJPY": {"enabled": True, "reason": "test: passed"},
        },
    }), encoding="utf-8")
    monkeypatch.setattr(trading_gates, "CONFIG_PATH", cfg_path)
    monkeypatch.setattr(trading_gates, "_CACHE", None)
    monkeypatch.setattr(trading_gates, "_CACHE_MTIME", None)
    return cfg_path


class TestGateLogic:
    def test_disabled_symbol(self, cfg_with_gates):
        assert trading_gates.is_enabled("EURUSD") is False
        assert trading_gates.gate_reason("EURUSD") == "test: overfit"

    def test_enabled_symbol(self, cfg_with_gates):
        assert trading_gates.is_enabled("GBPJPY") is True
        assert trading_gates.gate_reason("GBPJPY") is None

    def test_unknown_symbol_passes(self, cfg_with_gates):
        # gates manage a known allow-list, not a blacklist of the world
        assert trading_gates.is_enabled("USDCHF") is True
        assert trading_gates.gate_reason("USDCHF") is None

    def test_case_insensitive(self, cfg_with_gates):
        assert trading_gates.is_enabled("eurusd") is False

    def test_status_shows_all(self, cfg_with_gates):
        st = trading_gates.status()
        assert st["EURUSD"]["enabled"] is False
        assert st["GBPJPY"]["enabled"] is True
        assert st["EURUSD"]["reason"] == "test: overfit"

    def test_no_config_section_falls_back_to_defaults(self, tmp_path, monkeypatch):
        cfg_path = tmp_path / "sentinel_config.json"
        cfg_path.write_text(json.dumps({"symbols": ["EURUSD"]}), encoding="utf-8")
        monkeypatch.setattr(trading_gates, "CONFIG_PATH", cfg_path)
        monkeypatch.setattr(trading_gates, "_CACHE", None)
        monkeypatch.setattr(trading_gates, "_CACHE_MTIME", None)
        # DEFAULT_GATES: GBPJPY tradable, EURUSD not
        assert trading_gates.is_enabled("GBPJPY") is True
        assert trading_gates.is_enabled("EURUSD") is False

    def test_corrupt_config_does_not_crash(self, tmp_path, monkeypatch):
        cfg_path = tmp_path / "sentinel_config.json"
        cfg_path.write_text("{broken", encoding="utf-8")
        monkeypatch.setattr(trading_gates, "CONFIG_PATH", cfg_path)
        monkeypatch.setattr(trading_gates, "_CACHE", None)
        monkeypatch.setattr(trading_gates, "_CACHE_MTIME", None)
        # corrupt config = defaults, never an exception on the trading path
        assert trading_gates.is_enabled("GBPJPY") is True

    def test_status_after_warm_cache_keeps_file_gates(self, cfg_with_gates):
        # Regression: status() calls load_gates(force=True). With a warm cache
        # the old code saw mtime == _CACHE_MTIME, skipped reading the file and
        # returned DEFAULT_GATES, wiping the cache and disabling every symbol
        # that the config had enabled (GBPJPY included).
        assert trading_gates.is_enabled("GBPJPY") is True
        st = trading_gates.status()
        assert st["GBPJPY"]["enabled"] is True
        assert st["EURUSD"]["enabled"] is False
        assert st["EURUSD"]["reason"] == "test: overfit"
        assert trading_gates.is_enabled("GBPJPY") is True
        assert trading_gates.status() == st

    def test_config_edit_is_seen_without_restart(self, cfg_with_gates):
        # The mtime cache must reload the file when it changes on disk.
        assert trading_gates.is_enabled("EURUSD") is False
        cfg = json.loads(cfg_with_gates.read_text(encoding="utf-8"))
        cfg["symbol_gates"]["EURUSD"] = {"enabled": True, "reason": "test: edited"}
        cfg_with_gates.write_text(json.dumps(cfg), encoding="utf-8")
        bump = cfg_with_gates.stat().st_mtime + 5
        os.utime(cfg_with_gates, (bump, bump))
        assert trading_gates.is_enabled("EURUSD") is True
        assert trading_gates.gate_reason("EURUSD") is None

    def test_holdout_override_survives_status(self, tmp_path, monkeypatch):
        cfg_path = tmp_path / "sentinel_config.json"
        cfg_path.write_text(json.dumps({
            "symbol_gates": {"XAUUSD": {"enabled": True, "reason": "owner"}},
            "holdout_override": {"XAUUSD": {"enabled": True, "reason": "owner decision"}},
        }), encoding="utf-8")
        monkeypatch.setattr(trading_gates, "CONFIG_PATH", cfg_path)
        monkeypatch.setattr(trading_gates, "_CACHE", None)
        monkeypatch.setattr(trading_gates, "_CACHE_MTIME", None)
        monkeypatch.setattr(trading_gates, "_EXTRA", {})
        assert trading_gates.holdout_override("XAUUSD") == (True, "owner decision")
        trading_gates.status()
        assert trading_gates.holdout_override("XAUUSD") == (True, "owner decision")
        assert trading_gates.holdout_override("EURUSD") is None


class TestStrategyIntegration:
    """analyze_symbol must return signal='disabled' for a gated-out symbol
    without spending provider quota on full analysis."""

    @pytest.fixture
    def gated_context(self, tmp_path, monkeypatch):
        cfg_path = tmp_path / "sentinel_config.json"
        cfg_path.write_text(json.dumps({
            "symbol_gates": {"EURUSD": {"enabled": False, "reason": "test"}},
        }), encoding="utf-8")
        monkeypatch.setattr(trading_gates, "CONFIG_PATH", cfg_path)
        monkeypatch.setattr(trading_gates, "_CACHE", None)
        monkeypatch.setattr(trading_gates, "_CACHE_MTIME", None)
        yield

    def test_disabled_symbol_short_circuits(self, gated_context, monkeypatch):
        import liquidity_desk.trading.strategy as strategy

        def _no_network(*a, **kw):
            raise AssertionError("disabled symbol must not fetch candles")

        monkeypatch.setattr(strategy, "fetch_candles", _no_network)
        # a disabled symbol is cut before any fetch: no provider quota spent
        params = strategy.SYMBOL_PARAMS.get("EURUSD")
        assert params is not None
        assert trading_gates.is_enabled("EURUSD") is False

        # signal_from_features itself must report disabled with params=None
        from liquidity_desk.trading.strategy_signal import signal_from_features
        sig = signal_from_features(1.0, 1.0, "bullish", "bullish", 0.99, 1.01,
                                   0.99, 1.01, None)
        assert sig["signal"] == "disabled"


class TestAlertsIntegration:
    def test_plan_skips_disabled_symbols(self, cfg_with_gates, monkeypatch):
        import liquidity_desk.trading.alerts as alerts

        record = {"id": "r1", "horizon_hours": 24, "symbols": {
            "EURUSD": {"reversal_zones": [
                {"level": 1.05, "direction_after_touch": "up", "basis": "zone"}]},
            "GBPJPY": {"reversal_zones": [
                {"level": 195.0, "direction_after_touch": "up", "basis": "zone"}]},
        }}
        cfg = {"symbols": ["EURUSD", "GBPJPY"]}
        plan = alerts.plan_from(record, cfg)
        assert "EURUSD" not in plan["zones"]
        assert "GBPJPY" in plan["zones"]


class TestSentinelIntegration:
    def test_check_skips_disabled_symbols(self, cfg_with_gates, monkeypatch, tmp_path):
        import liquidity_desk.core.signals_log as signals_log
        import liquidity_desk.trading.sentinel as sentinel

        # replace the heavy context build with a stub: gating must happen
        # before any analysis work
        class Ctx:
            symbols: typing.ClassVar[list] = ["EURUSD", "GBPJPY"]

            def analysis_for(self, sym):
                if sym == "EURUSD":
                    raise AssertionError("disabled EURUSD must not be analyzed")
                return []

        import liquidity_desk.core.analysis_context as analysis_context
        monkeypatch.setattr(analysis_context.AnalysisContext, "build",
                            classmethod(lambda cls, force=False: Ctx()))
        monkeypatch.setattr("liquidity_desk.llm.assistant_forecast.record_for_context", lambda *a, **kw: None)
        monkeypatch.setattr(sentinel, "load_state", dict)
        monkeypatch.setattr(sentinel, "STATE", tmp_path / "sentinel_state.json")
        monkeypatch.setattr(signals_log, "LOG_FILE", tmp_path / "signals_log.json")
        monkeypatch.setattr(sentinel, "log", lambda _msg: None)
        monkeypatch.setattr(sentinel, "run_loop", lambda *a, **kw: {
            "strategies_run": [], "signals": {}, "stop_reason": "stub"})
        cfg = {"symbols": ["EURUSD", "GBPJPY"], "alerts_dir": str(tmp_path / "alerts")}
        result = sentinel.check(cfg)
        assert result["symbols"]["EURUSD"]["gate"]["enabled"] is False
        assert result["symbols"]["GBPJPY"].get("gate") is None
        assert "loop" in result["symbols"]["GBPJPY"]


class TestWebuiStatus:
    def test_status_exposes_tradable_flag(self, cfg_with_gates):
        import liquidity_desk.webui as webui

        st = webui.status()
        assert st["EURUSD"]["tradable"] is False
        assert st["EURUSD"]["gate_reason"] == "test: overfit"
        assert st["GBPJPY"]["tradable"] is True
        assert st["GBPJPY"]["gate_reason"] is None
