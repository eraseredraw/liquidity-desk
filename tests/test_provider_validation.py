"""Market-data schema and candle-quality checks at the provider boundary."""

from pathlib import Path
import sys

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.providers as providers  # noqa: E402
import liquidity_desk.trading.strategy as strategy  # noqa: E402


@pytest.fixture(autouse=True)
def clear_provider_failures():
    providers._failures.clear()
    yield
    providers._failures.clear()


def good_candles():
    return pd.DataFrame({
        "open": [1.0, 1.1], "high": [1.2, 1.3], "low": [0.9, 1.0],
        "close": [1.05, 1.15], "volume": [10, 10],
    }, index=pd.date_range("2026-12-01", periods=2, tz="UTC"))


@pytest.mark.parametrize("bad_df", [
    good_candles().assign(high=[1.0, 1.0]),  # close is above high
    good_candles().assign(low=[float("nan"), 1.0]),
    good_candles().assign(open=[float("inf"), 1.1]),
])
def test_invalid_provider_candles_fall_back_to_next_source(monkeypatch, bad_df):
    calls = []

    def yahoo_bad(*_args):
        calls.append("yahoo")
        return bad_df

    def kraken_good(*_args):
        calls.append("kraken")
        return good_candles()

    monkeypatch.setattr(providers, "load_config",
                        lambda: {"twelvedata_key": "YOUR_KEY", "finnhub_key": ""})
    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo_bad)
    monkeypatch.setattr(providers, "kraken", kraken_good)

    result = providers.fetch("EURUSD=X", "1h", "2mo")

    assert calls == ["yahoo", "kraken"]
    assert result.equals(good_candles())
    assert result.attrs["provider"] == "kraken"
    assert result.attrs["source_symbol"] == "ZEURZUSD"
    assert result.attrs["instrument_fidelity"] == "exact"


@pytest.mark.parametrize("mutate", [
    lambda df: df.drop(columns=["low"]),
    lambda df: df.set_axis(pd.DatetimeIndex(
        ["2026-12-01", "2026-12-01"], tz="UTC")),
    lambda df: df.set_axis(pd.DatetimeIndex(["2026-12-01", "NaT"], tz="UTC")),
    lambda df: df.set_axis(pd.date_range("2026-12-01", periods=2)),
    lambda df: df.iloc[::-1],
    lambda df: df.set_axis(pd.RangeIndex(2)),
    lambda df: df.assign(low=[1.25, 1.0]),
    lambda df: df.assign(close=[0.0, 1.15]),
    lambda df: df.assign(volume=[-1, 10]),
    lambda df: df.assign(volume=[float("nan"), 10]),
])
def test_provider_chain_rejects_invalid_schema_and_timestamps(monkeypatch, mutate):
    bad_df = mutate(good_candles())

    def bad(*_args):
        return bad_df

    monkeypatch.setattr(providers, "load_config",
                        lambda: {"twelvedata_key": "real-td", "finnhub_key": ""})
    monkeypatch.setattr(providers, "twelvedata", bad)
    monkeypatch.setattr(strategy, "fetch_candles_yahoo", bad)
    monkeypatch.setattr(providers, "kraken", bad)

    with pytest.raises(RuntimeError, match="invalid candles"):
        providers.fetch("EURUSD=X", "1h", "2mo")


def test_valid_candles_are_accepted_unchanged():
    candles = good_candles()
    assert providers._validate_candles(candles, "fixture") is candles


@pytest.mark.parametrize(("symbol", "provider", "expected"), [
    ("EURUSD=X", "yahoo", ("EURUSD=X", "exact")),
    ("EURUSD=X", "twelvedata", ("EUR/USD", "exact")),
    ("GC=F", "twelvedata", ("XAU/USD", "proxy")),
    ("GC=F", "yahoo", ("GC=F", "proxy")),
    ("^GDAXI", "finnhub", ("OANDA:GER30", "proxy")),
    ("^GDAXI", "yahoo", ("^GDAXI", "exact")),
    ("GBPJPY=X", "kraken", (None, "none")),
    ("not-a-symbol", "unknown-provider", (None, "unknown")),
])
def test_source_attribution_preserves_provider_symbol_and_fidelity(
        symbol, provider, expected):
    assert providers.source_attribution(symbol, provider) == expected


def test_bad_candles_for_one_symbol_do_not_trip_provider_circuit_breaker(monkeypatch):
    calls = []

    def yahoo(symbol, *_args):
        calls.append(symbol)
        if symbol == "EURUSD=X":
            return good_candles().assign(high=[1.0, 1.0])
        return good_candles()

    monkeypatch.setattr(providers, "load_config",
                        lambda: {"twelvedata_key": "YOUR_KEY", "finnhub_key": ""})
    monkeypatch.setattr(strategy, "fetch_candles_yahoo", yahoo)

    with pytest.raises(RuntimeError, match="invalid candles"):
        providers.fetch("EURUSD=X", "1h", "2mo", prefer="yahoo")
    result = providers.fetch("GBPUSD=X", "1h", "2mo", prefer="yahoo")

    assert calls == ["EURUSD=X", "GBPUSD=X"]
    assert result.equals(good_candles())
