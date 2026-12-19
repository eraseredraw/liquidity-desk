"""Fault injection: отказ провайдера, битые свечи, параллельные записи."""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import pandas as pd

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.providers as providers  # noqa: E402
import liquidity_desk.trading.strategy as strategy  # noqa: E402
import liquidity_desk.core.verdict_log as vl  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_provider_failures():
    providers._failures.clear()
    yield
    providers._failures.clear()


def _good_df():
    return pd.DataFrame({
        "open": [1.0, 1.1], "high": [1.2, 1.3], "low": [0.9, 1.0],
        "close": [1.05, 1.15], "volume": [10, 10],
    }, index=pd.date_range("2026-12-01", periods=2, tz="UTC"))


def test_provider_chain_falls_back_to_kraken_when_yahoo_fails(monkeypatch):
    calls = []

    def yahoo_broken(*a, **k):
        calls.append("yahoo")
        raise RuntimeError("provider down")

    def kraken_good(symbol, interval, range_):
        calls.append("kraken")
        return _good_df()

    monkeypatch.setattr(providers, "load_config",
                        lambda: {"twelvedata_key": "YOUR_KEY", "finnhub_key": ""})
    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo_broken)
    monkeypatch.setattr(providers, "kraken", kraken_good)
    df = providers.fetch("EURUSD=X", "1h", "2mo")
    assert len(df) == 2
    assert calls[0] == "yahoo" and "kraken" in calls


def test_provider_chain_skips_placeholder_keys_and_prefers_yahoo(monkeypatch):
    calls = []

    def yahoo_good(symbol, interval, range_):
        calls.append("yahoo")
        return _good_df()

    def forbidden(*a, **k):
        calls.append("forbidden")
        raise AssertionError("провайдер без ключа или Kraken не должен дёргаться")

    monkeypatch.setattr(providers, "load_config",
                        lambda: {"twelvedata_key": "YOUR_TWELVEDATA_KEY",
                                 "finnhub_key": "YOUR_FINNHUB_KEY"})
    monkeypatch.setattr(providers, "twelvedata", forbidden)
    monkeypatch.setattr(providers, "finnhub", forbidden)
    monkeypatch.setattr(providers, "kraken", forbidden)
    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo_good)
    assert len(providers.fetch("EURUSD=X", "1h", "2mo")) == 2
    assert calls == ["yahoo"]


def test_failed_provider_skipped_during_ttl(monkeypatch):
    calls = []

    def td_broken(*a, **k):
        calls.append("td")
        raise RuntimeError("HTTP 429")

    def yahoo_good(symbol, interval, range_):
        calls.append("yahoo")
        return _good_df()

    monkeypatch.setattr(providers, "load_config",
                        lambda: {"twelvedata_key": "real-key",
                                 "finnhub_key": ""})
    monkeypatch.setattr(providers, "twelvedata", td_broken)
    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo_good)
    assert len(providers.fetch("EURUSD=X", "1h", "2mo", prefer="twelvedata")) == 2
    assert len(providers.fetch("EURUSD=X", "1h", "2mo", prefer="twelvedata")) == 2
    assert calls == ["td", "yahoo", "yahoo"]


def test_all_providers_fail_raises_not_silent_empty(monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(providers, "load_config",
                        lambda: {"twelvedata_key": "real-td", "finnhub_key": "real-fh"})
    monkeypatch.setattr(providers, "twelvedata", broken)
    monkeypatch.setattr(providers, "finnhub", broken)
    monkeypatch.setattr(providers, "kraken", broken)
    monkeypatch.setattr(strategy, "fetch_candles_yahoo", broken)
    with pytest.raises(RuntimeError):
        providers.fetch("EURUSD=X", "1h", "2mo")


def test_non_finite_prices_are_json_safe(tmp_path, monkeypatch):
    log = tmp_path / "verdict_journal.json"
    monkeypatch.setattr(vl, "LOG_FILE", log)
    vl._save({"schema": 1, "records": [{"x": float("nan"), "y": float("inf")}]})
    data = json.loads(log.read_text(encoding="utf-8"))
    assert data["records"][0]["x"] is None
    assert data["records"][0]["y"] is None


@pytest.mark.slow
def test_parallel_writers_do_not_corrupt(tmp_path, monkeypatch):
    log = tmp_path / "verdict_journal.json"
    monkeypatch.setattr(vl, "LOG_FILE", log)
    script = f'''
import pathlib, sys
sys.path.insert(0, {str(ROOT)!r})
import liquidity_desk.core.verdict_log as vl
vl.LOG_FILE = pathlib.Path({str(log)!r})
for i in range(8):
    vl._save({{"schema": 1, "records": [{{"worker": i}}]}})
'''
    procs = [subprocess.Popen([sys.executable, "-c", script]) for _ in range(4)]
    assert all(p.wait(timeout=40) == 0 for p in procs)
    assert isinstance(json.loads(log.read_text()).get("records"), list)


@pytest.mark.slow
def test_parallel_append_under_lock_loses_no_records(tmp_path, monkeypatch):
    """Регресс: read-modify-write без файлового лока терял записи соседа.

    Раньше _save() брал EX-лок только на получение Path, а сама запись шла уже
    без него, поэтому 4 процесса, дописывающие по 8 записей, давали меньше 32.
    """
    log = tmp_path / "verdict_journal.json"
    monkeypatch.setattr(vl, "LOG_FILE", log)
    script = f'''
import pathlib, sys
sys.path.insert(0, {str(ROOT)!r})
import liquidity_desk.core.verdict_log as vl
vl.LOG_FILE = pathlib.Path({str(log)!r})
for i in range(8):
    with vl._locked():
        data = vl._load()
        data.setdefault("records", []).append({{"worker": i}})
        vl._save(data)
'''
    procs = [subprocess.Popen([sys.executable, "-c", script]) for _ in range(4)]
    assert all(p.wait(timeout=60) == 0 for p in procs)
    records = json.loads(log.read_text(encoding="utf-8"))["records"]
    assert len(records) == 32, f"потеряно {32 - len(records)} записей из 32"
