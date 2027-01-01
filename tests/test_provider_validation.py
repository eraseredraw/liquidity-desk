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




def test_valid_candles_are_accepted_unchanged():
    candles = good_candles()
    assert providers._validate_candles(candles, "fixture") is candles






class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _kraken_rows(last, count, step_s):
    return [[last - (count - 1 - i) * step_s, "1.10", "1.11", "1.09",
             "1.105", "0", "0"] for i in range(count)]
