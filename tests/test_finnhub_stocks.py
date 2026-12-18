"""Tests for finnhub_stocks (live stock snapshot via Finnhub free tier).

Candle endpoints are 403 on the free key, so stocks are an informational
layer (price + analyst consensus), never a candle/signal source. Tests mock
HTTP and the shared cache — no network, no real key needed.
"""

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent.parent
sys.path.insert(0, str(HERE))

import liquidity_desk.data.finnhub_stocks as fs


@pytest.fixture(autouse=True)
def _reset_cache(monkeypatch):
    monkeypatch.setattr(fs, "_CACHE", None)
    monkeypatch.setattr(fs, "_CACHE_AT", 0.0)


def test_stocks_are_top_five_by_consensus():
    assert fs.STOCKS == ("MSFT", "AMZN", "AVGO", "V", "META")


def test_snapshot_parses_quote_and_recommendation(monkeypatch):
    calls = []

    def fake_get(path, params):
        calls.append((path, params["symbol"]))
        if path == "quote":
            return {"c": 422.29, "dp": 0.24, "pc": 421.28, "t": 1}
        if path == "stock/recommendation":
            return [{"strongBuy": 22, "buy": 21, "hold": 13,
                     "sell": 3, "strongSell": 5, "period": "2026-12-01"}]
        if path == "stock/earnings":
            return [{"period": "2026-09-30", "surprisePercent": 7.37}]
        raise AssertionError(path)

    monkeypatch.setattr(fs, "_get", fake_get)
    snap = fs.snapshot()
    msft = snap["symbols"]["MSFT"]
    assert msft["price"] == 422.29
    assert msft["day_pct"] == 0.24
    assert msft["analysts"] == 64
    assert msft["buy_pct"] == 67.2  # (22+21)/64
    assert msft["earnings"]["surprise_pct"] == 7.4
    assert len(calls) == len(fs.STOCKS) * 3


def test_failed_feed_degrades_without_crash(monkeypatch):
    def fake_get(path, params):
        if params["symbol"] == "MSFT":
            raise RuntimeError("finnhub: HTTP 403")
        return {"c": 250.0, "dp": -0.5, "pc": 251.0, "t": 1} if path == "quote" else []

    monkeypatch.setattr(fs, "_get", fake_get)
    snap = fs.snapshot()
    assert "price_error" in snap["symbols"]["MSFT"]
    assert snap["symbols"]["AMZN"]["price"] == 250.0


def test_cache_reused_without_force(monkeypatch):
    hits = []

    def fake_get(path, params):
        hits.append(path)
        return {"c": 1.0} if path == "quote" else []

    monkeypatch.setattr(fs, "_get", fake_get)
    fs.snapshot()
    first = len(hits)
    fs.snapshot()
    assert len(hits) == first
    fs.snapshot(force=True)
    assert len(hits) > first


def test_ranked_sorts_by_buy_share(monkeypatch):
    def fake_get(path, params):
        if path != "stock/recommendation":
            return {"c": 1.0}
        shares = {"MSFT": 60, "AMZN": 90, "AVGO": 80, "V": 70, "META": 95}
        b = shares[params["symbol"]] // 2
        return [{"strongBuy": b, "buy": b, "hold": 100 - shares[params["symbol"]],
                 "sell": 0, "strongSell": 0}]

    monkeypatch.setattr(fs, "_get", fake_get)
    rows = fs.ranked()
    assert [r["ticker"] for r in rows] == ["META", "AMZN", "AVGO", "V", "MSFT"]
