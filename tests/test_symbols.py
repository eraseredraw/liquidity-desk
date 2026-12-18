"""Single source of truth for the instrument universe (core/symbols.py).

Locks:
- strategy.YAHOO_SYMBOLS / SYMBOL_PARAMS and econ_calendar.SYMBOL_CURRENCIES
  are views over symbols.SYMBOLS (same keys, same values);
- SPECS in web/desk_v2.html matches SYMBOL_SPECS so the browser copy cannot
  silently drift (C2 UI contract stays untouched);
- /api/symbols serves the table;
- provider keys travel in headers, never in the query string.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from liquidity_desk.core import symbols  # noqa: E402
from liquidity_desk.data import econ_calendar  # noqa: E402
from liquidity_desk.trading import strategy  # noqa: E402


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def _specs_from_html() -> dict:
    html = read("web/desk_v2.html")
    block = re.search(r"const SPECS = \{(.*?)\n\};", html, re.S)
    assert block, "SPECS block not found in desk_v2.html"
    out = {}
    for m in re.finditer(
            r"(\w+):\s*\{\s*contract:\s*([\d.]+),\s*quote:\s*\"(\w+)\","
            r"\s*sl_buf:\s*([\d.]+),\s*tp_buf:\s*([\d.]+)\s*\}", block.group(1)):
        sym, contract, quote, sl, tp = m.groups()
        out[sym] = {"contract": int(float(contract)), "quote": quote,
                    "sl_buf": float(sl), "tp_buf": float(tp)}
    return out


def test_ten_symbols_with_unique_yahoo_tickers():
    assert len(symbols.SYMBOLS) == 10
    tickers = list(symbols.YAHOO_SYMBOLS.values())
    assert len(set(tickers)) == len(tickers)


def test_reexports_are_views_over_single_table():
    assert strategy.YAHOO_SYMBOLS == symbols.YAHOO_SYMBOLS
    assert strategy.SYMBOL_PARAMS == symbols.SYMBOL_PARAMS
    assert econ_calendar.SYMBOL_CURRENCIES == symbols.SYMBOL_CURRENCIES


def test_specs_html_matches_server_table():
    assert _specs_from_html() == symbols.SYMBOL_SPECS


def test_api_symbols_serves_table():
    data = symbols_api_payload()
    assert data["count"] == 10
    assert data["symbols"]["XAUUSD"]["yahoo"] == "GC=F"
    assert data["symbols"]["EURUSD"]["currencies"] == ["EUR", "USD"]


def symbols_api_payload() -> dict:
    import liquidity_desk.webui as webui
    return webui.symbols_api()


def test_provider_keys_not_in_query_string():
    providers = read("liquidity_desk/data/providers.py")
    stocks = read("liquidity_desk/data/finnhub_stocks.py")
    assert "apikey={key}" not in providers
    assert "token={key}" not in providers
    assert 'params={**params, "token": key}' not in stocks
    # ключи передаются заголовками
    assert 'Authorization": f"apikey {key}"' in providers
    assert '"X-Finnhub-Token": key' in providers
    assert '"X-Finnhub-Token": key' in stocks


def test_finnhub_get_sends_header_not_token_param(monkeypatch):
    from liquidity_desk.data import finnhub_stocks as fs

    captured = {}

    class Resp:
        status_code = 200
        headers = {"content-type": "application/json"}

        def json(self):
            return {"ok": True}

    def fake_get(url, headers=None, params=None, timeout=None):
        captured.update(url=url, headers=headers, params=params)
        return Resp()

    monkeypatch.setattr(fs, "load_config", lambda: {"finnhub_key": "k-test"})
    monkeypatch.setattr(fs.requests, "get", fake_get)
    assert fs._get("quote", {"symbol": "MSFT"}) == {"ok": True}
    assert captured["headers"]["X-Finnhub-Token"] == "k-test"
    assert "token" not in captured["params"]
    assert "token" not in captured["url"]


def test_twelvedata_sends_authorization_header(monkeypatch):
    import liquidity_desk.data.providers as providers

    captured = {}

    class Resp:
        def json(self):
            return {"status": "error", "message": "rate limit"}

    def fake_get(url, headers=None, timeout=None):
        captured.update(url=url, headers=headers)
        return Resp()

    monkeypatch.setattr(providers, "load_config",
                        lambda: {"twelvedata_key": "k-td"})
    monkeypatch.setattr(providers.requests, "get", fake_get)
    try:
        providers.twelvedata("EURUSD=X", "1h", "1mo")
    except RuntimeError:
        pass
    assert captured["headers"]["Authorization"] == "apikey k-td"
    assert "apikey" not in captured["url"]
