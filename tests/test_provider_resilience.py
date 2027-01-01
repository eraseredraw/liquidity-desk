"""Offline tests for provider resilience: backoff/429/host rotation, fallback
chain (Kraken short history, Binance klines), cache/stale contract."""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.providers as providers  # noqa: E402
import liquidity_desk.trading.strategy as strategy  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path, monkeypatch):
    providers._failures.clear()
    providers.reset_yahoo_state()
    monkeypatch.setenv(providers.CACHE_DIR_ENV, str(tmp_path / "candles"))
    monkeypatch.setattr(providers, "KRACKEN_GAP", 0.0)
    monkeypatch.setattr(providers, "load_config",
                        lambda: {"twelvedata_key": "YOUR_KEY", "finnhub_key": ""})
    yield
    providers._failures.clear()
    providers.reset_yahoo_state()


def good_df(n=3, start="2026-12-01", step="1h"):
    idx = pd.date_range(start, periods=n, freq=step, tz="UTC")
    return pd.DataFrame({
        "open": [100.0 + i for i in range(n)],
        "high": [101.0 + i for i in range(n)],
        "low": [99.0 + i for i in range(n)],
        "close": [100.5 + i for i in range(n)],
        "volume": [10.0] * n,
    }, index=idx)


class _Resp:
    def __init__(self, payload, status=200, headers=None, cookies=None):
        self._payload = payload
        self.status_code = status
        self.headers = headers or {}
        self.cookies = cookies or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _Cookies(dict):
    def get_dict(self):
        return dict(self)


def _yahoo_payload(closes):
    start = 1764547200
    n = len(closes)
    return {"chart": {"result": [{
        "timestamp": [start + i * 3600 for i in range(n)],
        "indicators": {"quote": [{
            "open": closes, "high": [c + 1 for c in closes],
            "low": [c - 1 for c in closes], "close": closes,
            "volume": [1] * n,
        }]},
    }]}}


# ── backoff / jitter / Retry-After ──────────────────────────────────────────

def test_backoff_is_exponential_with_bounded_jitter(monkeypatch):
    bounds = []

    def fake_uniform(lo, hi):
        bounds.append((lo, hi))
        return hi

    monkeypatch.setattr(providers.random, "uniform", fake_uniform)
    delays = [providers._backoff_delay(a, base=0.5, cap=4.0) for a in range(5)]
    assert delays == [0.5, 1.0, 2.0, 4.0, 4.0]
    assert bounds[0] == (0.25, 0.5)
    assert bounds[1] == (0.5, 1.0)
    assert bounds[2] == (1.0, 2.0)
    assert bounds[3] == (2.0, 4.0)
    assert bounds[4] == (2.0, 4.0)


def test_http_get_json_retries_with_backoff_and_jitter(monkeypatch):
    sleeps = []
    calls = []

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append(url)
        if len(calls) < 3:
            return _Resp({}, status=503)
        return _Resp({"ok": True})

    monkeypatch.setattr(providers.requests, "get", fake_get)
    monkeypatch.setattr(providers.time, "sleep", lambda s: sleeps.append(round(s, 4)))
    monkeypatch.setattr(providers.random, "uniform", lambda lo, hi: hi)

    out = providers._http_get_json("https://example.test/x", label="test",
                                   backoff_base=0.4, backoff_max=4.0)
    assert out == {"ok": True}
    assert len(calls) == 3
    assert sleeps == [0.4, 0.8]








# ── Yahoo host rotation / cookies / 429 cooldown ────────────────────────────











# ── Kraken short history (explicit truncation) ──────────────────────────────





# ── Binance klines mapping / pagination ─────────────────────────────────────

def _binance_rows(start_ms, count, step_ms=900_000, base=100.0):
    return [[start_ms + i * step_ms, str(base + i), str(base + i + 1),
             str(base + i - 1), str(base + i + 0.5), "12.5"] for i in range(count)]










# ── provider chain fallback + cache/stale contract ──────────────────────────

def test_chain_prefers_exact_kraken_short_over_binance_proxy(monkeypatch):
    calls = []

    def yahoo_fail(*_a):
        calls.append("yahoo")
        raise providers.RateLimitError("yahoo 429", retry_after=1)

    def kraken_strict(symbol, interval, range_):
        calls.append("kraken-strict")
        raise providers.InsufficientHistoryError("kraken cap 720")

    def kraken_short(symbol, interval, range_, *, allow_short=False):
        calls.append(("kraken-short", allow_short))
        return good_df(5)

    def binance_never(*_a):
        calls.append("binance")
        raise AssertionError("binance must not be used when exact Kraken works")

    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo_fail)
    monkeypatch.setattr(providers, "kraken", kraken_strict)
    monkeypatch.setattr(providers, "binance", binance_never)

    def kraken_switch(symbol, interval, range_, *, allow_short=False):
        if allow_short:
            return kraken_short(symbol, interval, range_, allow_short=allow_short)
        return kraken_strict(symbol, interval, range_)

    monkeypatch.setattr(providers, "kraken", kraken_switch)

    df = providers.fetch("BTC-USD", "15m", "60d")
    assert calls[0] == "yahoo" and calls[1] == "kraken-strict"
    assert calls[2] == ("kraken-short", True)
    assert df.attrs["provider"] == "kraken"
    assert df.attrs["source_symbol"] == "XBTUSD"
    assert df.attrs["instrument_fidelity"] == "exact"
    assert df.attrs["history_truncated"] is True
    assert df.attrs["actual_range"] == "5d"
    assert df.attrs["requested_range"] == "60d"
    assert df.attrs["source"] == "network" and df.attrs["stale"] is False
