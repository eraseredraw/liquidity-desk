"""Крипто-контекст: только данные, без выдуманных сигналов."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.crypto_context as cc  # noqa: E402


def test_symbols_are_top_liquid(monkeypatch):
    assert cc.SYMBOLS == ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT")


def test_context_never_marks_tradable(monkeypatch):
    def fake_get(url, params=None, **kw):
        if "ticker/24hr" in url:
            return [{"symbol": s, "lastPrice": "100", "quoteVolume": "1e9", "count": 1000}
                    for s in cc.SYMBOLS]
        if "premiumIndex" in url:
            return {"lastFundingRate": "0.0001", "markPrice": "100", "indexPrice": "99.9"}
        return [{"sumOpenInterestValue": "1000000"}]
    monkeypatch.setattr(cc, "_get", fake_get)
    data = cc.fetch_all()
    for sym in cc.SYMBOLS:
        row = data[sym]
        assert row["tradable"] is False
        assert row["price"] == 100 and row["quote_volume_24h"] == 1e9
        assert row["funding_rate"] == 0.0001
        assert abs(row["basis_pct"] - 0.1001) < 0.01
