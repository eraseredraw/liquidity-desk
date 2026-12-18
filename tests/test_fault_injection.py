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
import liquidity_desk.core.verdict_log as vl  # noqa: E402


def test_provider_chain_falls_back_on_failure(monkeypatch):
    calls = []

    def broken(*a, **k):
        calls.append("broken")
        raise RuntimeError("provider down")

    def good(symbol, interval, range_):
        calls.append("good")
        return pd.DataFrame({
            "open": [1.0, 1.1], "high": [1.2, 1.3], "low": [0.9, 1.0],
            "close": [1.05, 1.15], "volume": [10, 10],
        }, index=pd.date_range("2026-12-01", periods=2, tz="UTC"))

    monkeypatch.setattr(providers, "twelvedata", broken)
    monkeypatch.setattr(providers, "finnhub", broken)
    monkeypatch.setattr(providers, "kraken", good)
    df = providers.fetch("EURUSD=X", "1h", "2mo")
    assert len(df) == 2
    assert calls[0] == "broken" and "good" in calls


def test_all_providers_fail_raises_not_silent_empty(monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(providers, "twelvedata", broken)
    monkeypatch.setattr(providers, "finnhub", broken)
    monkeypatch.setattr(providers, "kraken", broken)
    monkeypatch.setattr("strategy.fetch_candles_yahoo", broken, raising=False)
    import liquidity_desk.trading.strategy as strategy
    monkeypatch.setattr(strategy, "fetch_candles_yahoo", broken)
    try:
        providers.fetch("EURUSD=X", "1h", "2mo")
        assert False, "must raise"
    except RuntimeError:
        pass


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
