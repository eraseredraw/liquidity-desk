"""Живые цены для Оксида: последний закрытый H1-бар, не архивный снимок."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.webui as webui  # noqa: E402


def test_quotes_endpoint_returns_live_bar_price():
    data = webui.market_quotes()
    quotes = data["quotes"]
    assert set(quotes) == set(webui.YAHOO_SYMBOLS)
    for sym, row in quotes.items():
        if "error" in row:
            continue
        assert isinstance(row["price"], (int, float)) and row["price"] > 0
        assert isinstance(row["bar_time"], int)
    assert "live" in data["note"] or "H1" in data["note"]
