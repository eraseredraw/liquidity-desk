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


def test_http_get_json_honors_429_retry_after(monkeypatch):
    sleeps = []
    calls = []

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append(url)
        return _Resp({}, status=429, headers={"Retry-After": "1.5"})

    monkeypatch.setattr(providers.requests, "get", fake_get)
    monkeypatch.setattr(providers.time, "sleep", lambda s: sleeps.append(s))

    with pytest.raises(providers.RateLimitError) as excinfo:
        providers._http_get_json("https://example.test/x", label="test",
                                 attempts=2)
    assert excinfo.value.retry_after == 1.5
    assert sleeps == [1.5]
    assert len(calls) == 2


def test_http_get_json_long_retry_after_is_not_shortened(monkeypatch):
    sleeps = []
    calls = []

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append(url)
        return _Resp({}, status=429, headers={"Retry-After": "120"})

    monkeypatch.setattr(providers.requests, "get", fake_get)
    monkeypatch.setattr(providers.time, "sleep", lambda s: sleeps.append(s))

    with pytest.raises(providers.RateLimitError) as excinfo:
        providers._http_get_json("https://example.test/x", label="test",
                                 attempts=3)
    assert excinfo.value.retry_after == 120
    assert len(calls) == 1  # no premature retry before the cooldown
    assert sleeps == []


def test_retry_after_parses_http_date(monkeypatch):
    future = datetime.now(timezone.utc) + timedelta(seconds=30)
    resp = _Resp({}, status=429,
                 headers={"Retry-After": future.strftime("%a, %d %b %Y %H:%M:%S GMT")})
    value = providers._retry_after_seconds(resp)
    assert value is not None and 25 <= value <= 35


# ── Yahoo host rotation / cookies / 429 cooldown ────────────────────────────

def test_yahoo_rotates_hosts_and_passes_cookies(monkeypatch):
    hosts = []
    cookie_values = []

    def fake_get(url, headers=None, cookies=None, timeout=None):
        hosts.append(url.split("/")[2])
        cookie_values.append(dict(cookies or {}))
        if "query1" in url:
            return _Resp({}, status=429, headers={},
                         cookies=_Cookies({"A1": "cookie-1"}))
        return _Resp(_yahoo_payload([100.0, 101.0]), status=200)

    monkeypatch.setattr(providers.requests, "get", fake_get)
    monkeypatch.setattr(providers.time, "sleep", lambda _s: None)
    monkeypatch.setattr(providers.random, "uniform", lambda lo, hi: hi)

    df = providers.yahoo("GC=F", "1h", "5d")
    assert hosts == ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]
    assert cookie_values[1] == {"A1": "cookie-1"}
    assert len(df) == 2
    assert "A1" in providers._yahoo_cookies


def test_yahoo_429_retry_after_sets_cooldown_and_fails_fast(monkeypatch):
    hosts = []
    sleeps = []

    def fake_get(url, headers=None, cookies=None, timeout=None):
        hosts.append(url.split("/")[2])
        return _Resp({}, status=429, headers={"Retry-After": "120"})

    monkeypatch.setattr(providers.requests, "get", fake_get)
    monkeypatch.setattr(providers.time, "sleep", lambda s: sleeps.append(s))

    with pytest.raises(providers.RateLimitError) as excinfo:
        providers.yahoo("GC=F", "1h", "5d")
    assert excinfo.value.retry_after == 120
    assert len(hosts) == 2
    assert sleeps == []  # 120s > cap: fail fast to fallback providers
    assert all(until > providers.time.time() + 100
               for until in providers._yahoo_host_until.values())

    with pytest.raises(providers.RateLimitError, match="паузе"):
        providers.yahoo("EURUSD=X", "1h", "5d")
    assert len(hosts) == 2  # no network calls while both hosts are cooling


def test_yahoo_single_host_waits_retry_after(monkeypatch):
    sleeps = []
    calls = []
    clock = {"now": 1000.0}

    def fake_time():
        return clock["now"]

    def fake_sleep(seconds):
        sleeps.append(seconds)
        clock["now"] += seconds

    def fake_get(url, headers=None, cookies=None, timeout=None):
        calls.append(url)
        return _Resp({}, status=429, headers={"Retry-After": "1"})

    monkeypatch.setattr(providers, "YAHOO_HOSTS", ("query1.finance.yahoo.com",))
    monkeypatch.setattr(providers.requests, "get", fake_get)
    monkeypatch.setattr(providers.time, "time", fake_time)
    monkeypatch.setattr(providers.time, "sleep", fake_sleep)

    with pytest.raises(providers.RateLimitError):
        providers.yahoo("GC=F", "1h", "5d")
    assert len(calls) == providers.YAHOO_ATTEMPTS
    assert sleeps == [1.0, 1.0]


def test_yahoo_network_error_backoff_with_jitter(monkeypatch):
    sleeps = []
    calls = []

    def fake_get(url, headers=None, cookies=None, timeout=None):
        calls.append(url)
        raise ConnectionError("connection reset")

    monkeypatch.setattr(providers.requests, "get", fake_get)
    monkeypatch.setattr(providers.time, "sleep", lambda s: sleeps.append(round(s, 4)))
    monkeypatch.setattr(providers.random, "uniform", lambda lo, hi: hi)

    with pytest.raises(providers.ProviderUnavailableError):
        providers.yahoo("GC=F", "1h", "5d")
    assert len(calls) == providers.YAHOO_ATTEMPTS
    assert sleeps == [0.5, 1.0]


def test_yahoo_parse_sanitizes_zero_bars():
    payload = _yahoo_payload([100.0, 0.0, 102.0])
    payload["chart"]["result"][0]["indicators"]["quote"][0]["close"][1] = 3588.9
    df = providers._yahoo_parse(payload, "GC=F", "1h", "5d")
    assert len(df) == 2
    assert float(df["low"].min()) > 0


# ── Kraken short history (explicit truncation) ──────────────────────────────

def test_kraken_short_range_ladder():
    assert providers._kraken_short_range("15m", "60d") == "5d"
    assert providers._kraken_short_range("1h", "2mo") == "1mo"
    assert providers._kraken_short_range("5m", "1mo") is None
    assert providers._kraken_short_range("4h", "2mo") == "60d"


def test_kraken_allow_short_fetches_truncated_range(monkeypatch):
    now = int(providers.time.time()) // 900 * 900
    rows = [[now - (480 - 1 - i) * 900, "1.10", "1.11", "1.09", "1.105",
             "0", "0"] for i in range(480)]
    payload = {"error": [], "result": {"ZEURZUSD": rows, "last": now}}
    seen = []

    def fake_get(url, params=None, timeout=None, headers=None):
        seen.append(params)
        return _Resp(payload)

    monkeypatch.setattr(providers.requests, "get", fake_get)

    with pytest.raises(providers.InsufficientHistoryError):
        providers.kraken("EURUSD=X", "15m", "60d")
    assert seen == []  # strict rejection happens before network

    df = providers.kraken("EURUSD=X", "15m", "60d", allow_short=True)
    assert len(df) == 480
    assert seen and seen[0]["interval"] == 15


# ── Binance klines mapping / pagination ─────────────────────────────────────

def _binance_rows(start_ms, count, step_ms=900_000, base=100.0):
    return [[start_ms + i * step_ms, str(base + i), str(base + i + 1),
             str(base + i - 1), str(base + i + 0.5), "12.5"] for i in range(count)]


def test_binance_mapping_and_fidelity():
    assert providers.source_attribution("BTC-USD", "binance") == ("BTCUSDT", "proxy")
    assert providers.source_attribution("ETH-USD", "binance") == ("ETHUSDT", "proxy")
    assert providers.source_attribution("XRP-USD", "binance") == ("XRPUSDT", "proxy")
    assert providers.source_attribution("GC=F", "binance") == (None, "none")
    assert providers.binance_fidelity("BTC-USD") == "proxy"
    assert providers.binance_fidelity("EURUSD=X") == "none"


def test_binance_rejects_unmapped_symbol_before_network(monkeypatch):
    def no_network(*_a, **_k):
        raise AssertionError("network must not be called")

    monkeypatch.setattr(providers.requests, "get", no_network)
    with pytest.raises(providers.NoSourceError):
        providers.binance("GC=F", "1h", "1mo")
    with pytest.raises(providers.NoSourceError):
        providers.binance("EURUSD=X", "1h", "1mo")


def test_binance_paginates_and_preserves_ohlcv(monkeypatch):
    now_ms = int(providers.time.time() * 1000)
    start_ms = now_ms - 62 * 86400 * 1000
    step = 900_000
    pages = []
    cursor = start_ms
    for count in (1000, 1000, 1000, 1000, 1000, 952):
        pages.append(_binance_rows(cursor, count, step_ms=step))
        cursor += count * step
    calls = []

    def fake_get_json(url, *, params=None, **kwargs):
        calls.append(params)
        return pages[len(calls) - 1]

    monkeypatch.setattr(providers, "_http_get_json", fake_get_json)
    df = providers.binance("BTC-USD", "15m", "2mo")
    assert len(calls) == 6
    assert calls[0]["symbol"] == "BTCUSDT"
    assert calls[0]["interval"] == "15m"
    assert calls[1]["startTime"] == pages[0][-1][0] + 1
    assert calls[-1]["startTime"] == pages[-2][-1][0] + 1
    assert len(df) == 5952
    assert df.index.tz is not None
    assert df.index.is_monotonic_increasing and df.index.is_unique
    assert {"open", "high", "low", "close", "volume"} <= set(df.columns)
    assert float(df["volume"].iloc[0]) == 12.5


def test_binance_coverage_too_short_raises(monkeypatch):
    monkeypatch.setattr(providers, "_http_get_json",
                        lambda *a, **k: _binance_rows(int(providers.time.time() * 1000), 10))
    with pytest.raises(providers.InsufficientHistoryError):
        providers.binance("BTC-USD", "15m", "2mo")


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


def test_chain_falls_back_to_binance_when_kraken_unavailable(monkeypatch):
    calls = []

    def yahoo_fail(*_a):
        calls.append("yahoo")
        raise providers.RateLimitError("yahoo 429", retry_after=5)

    def kraken_down(*_a, **_k):
        calls.append("kraken")
        raise providers.ProviderUnavailableError("kraken: HTTP 503")

    def binance_good(symbol, interval, range_):
        calls.append("binance")
        return good_df(4)

    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo_fail)
    monkeypatch.setattr(providers, "kraken", kraken_down)
    monkeypatch.setattr(providers, "binance", binance_good)

    df = providers.fetch("BTC-USD", "15m", "60d")
    assert calls == ["yahoo", "kraken", "binance"]
    assert df.attrs["provider"] == "binance"
    assert df.attrs["source_symbol"] == "BTCUSDT"
    assert df.attrs["instrument_fidelity"] == "proxy"
    assert df.attrs["history_truncated"] is False
    assert df.attrs["source"] == "network"


def test_chain_xau_uses_proxy_kraken_short_when_binance_has_no_gold(monkeypatch):
    calls = []

    def yahoo_fail(*_a):
        calls.append("yahoo")
        raise providers.RateLimitError("yahoo 429")

    def kraken_switch(symbol, interval, range_, *, allow_short=False):
        calls.append(("kraken", allow_short))
        if allow_short:
            return good_df(4)
        raise providers.InsufficientHistoryError("kraken cap 720")

    def binance_good(symbol, interval, range_):
        calls.append("binance")
        raise providers.NoSourceError("binance: инструмента GC=F нет")

    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo_fail)
    monkeypatch.setattr(providers, "kraken", kraken_switch)
    monkeypatch.setattr(providers, "binance", binance_good)

    df = providers.fetch("GC=F", "15m", "60d")
    assert calls == ["yahoo", ("kraken", False), "binance", ("kraken", True)]
    assert df.attrs["provider"] == "kraken"
    assert df.attrs["source_symbol"] == "XAUTUSD"
    assert df.attrs["instrument_fidelity"] == "proxy"
    assert df.attrs["history_truncated"] is True


def test_all_availability_failures_return_stale_cache(monkeypatch):
    df = good_df(4)
    df.attrs.update({
        "provider": "kraken", "source_symbol": "ZEURZUSD",
        "instrument_fidelity": "exact", "normalized_symbol": "EURUSD",
        "asset_class": "forex", "timeframe": "1h", "interval_seconds": 3600,
        "fetched_at": providers.time.time() - 120, "history_truncated": False,
        "requested_range": "2mo", "actual_range": "2mo",
    })
    providers._write_candle_cache(df, "EURUSD=X", "1h", "2mo")

    def yahoo_429(*_a):
        raise providers.RateLimitError("yahoo 429", retry_after=60)

    def kraken_429(*_a, **_k):
        raise providers.RateLimitError("kraken 429")

    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo_429)
    monkeypatch.setattr(providers, "kraken", kraken_429)
    monkeypatch.setattr(providers, "binance",
                        lambda *a, **k: (_ for _ in ()).throw(
                            providers.NoSourceError("binance: no mapping")))

    out = providers.fetch("EURUSD=X", "1h", "2mo")
    assert out.attrs["stale"] is True
    assert out.attrs["source"] == "cache-stale"
    assert out.attrs["provider"] == "kraken"
    assert out.attrs["source_symbol"] == "ZEURZUSD"
    assert out.attrs["instrument_fidelity"] == "exact"
    assert "yahoo" in out.attrs["stale_reason"]
    assert out.attrs["cache_age_sec"] >= 100
    assert out.attrs["cache_ttl_sec"] == providers.CACHE_TTL_SECONDS["1h"]
    assert len(out) == 4


def test_stale_cache_is_not_served_without_cache(monkeypatch):
    monkeypatch.setattr(strategy, "fetch_candles_yahoo",
                        lambda *a, **k: (_ for _ in ()).throw(
                            providers.RateLimitError("yahoo 429")))
    monkeypatch.setattr(providers, "kraken",
                        lambda *a, **k: (_ for _ in ()).throw(
                            providers.NoSourceError("kraken: no pair")))
    monkeypatch.setattr(providers, "binance",
                        lambda *a, **k: (_ for _ in ()).throw(
                            providers.NoSourceError("binance: no pair")))
    with pytest.raises(RuntimeError, match="все источники"):
        providers.fetch("GBPJPY=X", "15m", "60d")


def test_stale_cache_drops_forming_bar_at_original_observation(monkeypatch):
    now = providers.time.time()
    base = (int(now) // 3600) * 3600  # start of current UTC hour
    idx = pd.to_datetime([base - 7200, base - 3600, base], unit="s", utc=True)
    df = pd.DataFrame({
        "open": [100.0, 101.0, 102.0], "high": [100.5, 101.5, 102.5],
        "low": [99.5, 100.5, 101.5], "close": [100.2, 101.2, 102.2],
        "volume": [10.0, 10.0, 10.0],
    }, index=idx)
    observed_at = min(now, base + 1800)  # current hour bar is still forming
    df.attrs.update({
        "provider": "yahoo", "source_symbol": "EURUSD=X",
        "instrument_fidelity": "exact", "normalized_symbol": "EURUSD",
        "asset_class": "forex", "timeframe": "1h", "interval_seconds": 3600,
        "fetched_at": observed_at, "requested_range": "2mo",
        "actual_range": "2mo",
    })
    providers._write_candle_cache(df, "EURUSD=X", "1h", "2mo")

    monkeypatch.setattr(strategy, "fetch_candles_yahoo",
                        lambda *a, **k: (_ for _ in ()).throw(
                            providers.RateLimitError("yahoo 429")))
    monkeypatch.setattr(providers, "kraken",
                        lambda *a, **k: (_ for _ in ()).throw(
                            providers.NoSourceError("kraken: no pair")))
    monkeypatch.setattr(providers, "binance",
                        lambda *a, **k: (_ for _ in ()).throw(
                            providers.NoSourceError("binance: no pair")))

    out = providers.fetch("EURUSD=X", "1h", "2mo")
    assert out.attrs["stale"] is True
    assert out.attrs["fetched_at"] == pytest.approx(observed_at)
    assert len(out) == 2
    assert out.index[-1].timestamp() == idx[1].timestamp()  # forming bar dropped
    env = providers.provenance_envelope(out)
    assert env["last_bar_final"] is True


def test_prefer_probe_never_serves_stale_cache(monkeypatch):
    df = good_df(4)
    df.attrs.update({
        "provider": "kraken", "source_symbol": "ZEURZUSD",
        "instrument_fidelity": "exact", "normalized_symbol": "EURUSD",
        "asset_class": "forex", "timeframe": "1h", "interval_seconds": 3600,
        "fetched_at": providers.time.time() - 60, "requested_range": "2mo",
        "actual_range": "2mo",
    })
    providers._write_candle_cache(df, "EURUSD=X", "1h", "2mo")

    def yahoo_429(*_a):
        raise providers.RateLimitError("yahoo 429", retry_after=60)

    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo_429)
    monkeypatch.setattr(providers, "kraken", lambda *a, **k: good_df(4))

    with pytest.raises(RuntimeError, match="все источники"):
        providers.fetch("EURUSD=X", "1h", "2mo", prefer="yahoo")

    out = providers.fetch("EURUSD=X", "1h", "2mo")
    assert out.attrs["provider"] == "kraken"
    assert out.attrs["source"] == "network"
    assert out.attrs["stale"] is False


def test_invalid_candles_fail_closed_even_with_cache(monkeypatch):
    df = good_df(4)
    df.attrs.update({
        "provider": "kraken", "source_symbol": "ZEURZUSD",
        "instrument_fidelity": "exact", "normalized_symbol": "EURUSD",
        "asset_class": "forex", "timeframe": "1h", "interval_seconds": 3600,
        "fetched_at": providers.time.time(), "requested_range": "2mo",
        "actual_range": "2mo",
    })
    providers._write_candle_cache(df, "EURUSD=X", "1h", "2mo")
    bad = good_df(3).assign(close=[0.0, 1.0, 2.0])

    def bad_provider(*_a, **_k):
        return bad

    monkeypatch.setattr(strategy, "fetch_candles_yahoo", bad_provider)
    monkeypatch.setattr(providers, "kraken", bad_provider)
    monkeypatch.setattr(providers, "binance", bad_provider)
    with pytest.raises(RuntimeError, match="invalid candles"):
        providers.fetch("EURUSD=X", "1h", "2mo")


def test_successful_fetch_writes_cache_and_provenance(monkeypatch):
    monkeypatch.setattr(strategy, "fetch_candles_yahoo",
                        lambda *a, **k: good_df(4))
    out = providers.fetch("EURUSD=X", "1h", "2mo")
    assert out.attrs["source"] == "network"
    assert out.attrs["stale"] is False
    path = providers._candle_cache_path("EURUSD=X", "1h", "2mo")
    assert path.is_file()
    cached = providers._read_candle_cache("EURUSD=X", "1h", "2mo")
    assert cached is not None and len(cached) == 4
    assert cached.attrs["provider"] == "yahoo"
    assert cached.attrs["ttl_seconds"] == providers.CACHE_TTL_SECONDS["1h"]


def test_disable_yahoo_env_skips_yahoo_and_uses_kraken(monkeypatch):
    monkeypatch.setenv("LD_PROVIDER_DISABLE_YAHOO", "1")

    def yahoo_forbidden(*_a):
        raise AssertionError("yahoo must not be called when disabled")

    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo_forbidden)
    monkeypatch.setattr(providers, "kraken",
                        lambda *a, **k: good_df(3))
    out = providers.fetch("EURUSD=X", "1h", "2mo")
    assert out.attrs["provider"] == "kraken"
    assert "yahoo" not in providers._failures


def test_yahoo_rate_limit_trips_circuit_breaker_with_retry_after(monkeypatch):
    calls = []

    def yahoo_429(*_a):
        calls.append("yahoo")
        raise providers.RateLimitError("yahoo 429", retry_after=400)

    def kraken_good(*_a, **_k):
        calls.append("kraken")
        return good_df(3)

    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo_429)
    monkeypatch.setattr(providers, "kraken", kraken_good)

    providers.fetch("EURUSD=X", "1h", "2mo")
    until = providers._failures["yahoo"][1]
    assert until >= providers.time.time() + 399
    providers.fetch("EURUSD=X", "1h", "2mo")
    assert calls == ["yahoo", "kraken", "kraken"]


def test_no_source_error_does_not_trip_provider_breaker(monkeypatch):
    calls = []

    def kraken_no_pair(symbol, interval, range_):
        calls.append(("kraken", symbol))
        if symbol == "GBPJPY=X":
            raise providers.NoSourceError("kraken: инструмента нет")
        return good_df(3)

    monkeypatch.setattr(strategy, "fetch_candles_yahoo",
                        lambda *a, **k: (_ for _ in ()).throw(
                            providers.InvalidCandlesError("yahoo: invalid")))
    monkeypatch.setattr(providers, "kraken", kraken_no_pair)
    monkeypatch.setattr(providers, "binance",
                        lambda *a, **k: (_ for _ in ()).throw(
                            providers.NoSourceError("binance: нет пары")))

    with pytest.raises(RuntimeError):
        providers.fetch("GBPJPY=X", "1h", "2mo")
    assert "kraken" not in providers._failures

    out = providers.fetch("EURUSD=X", "1h", "2mo")
    assert out.attrs["provider"] == "kraken"
    assert ("kraken", "EURUSD=X") in calls
