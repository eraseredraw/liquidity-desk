"""Single source of truth for the instrument universe (core/symbols.py)."""

import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from liquidity_desk.core import symbols  # noqa: E402
from liquidity_desk.data import econ_calendar  # noqa: E402
from liquidity_desk.trading import strategy  # noqa: E402


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_ten_symbols_with_unique_yahoo_tickers():
    assert len(symbols.SYMBOLS) == 10
    tickers = list(symbols.YAHOO_SYMBOLS.values())
    assert len(set(tickers)) == len(tickers)


def test_reexports_are_views_over_single_table():
    assert strategy.YAHOO_SYMBOLS == symbols.YAHOO_SYMBOLS
    assert strategy.SYMBOL_PARAMS == symbols.SYMBOL_PARAMS
    assert econ_calendar.SYMBOL_CURRENCIES == symbols.SYMBOL_CURRENCIES


def test_provider_keys_not_in_query_string():
    providers = read("liquidity_desk/data/providers.py")
    assert "apikey={key}" not in providers
    assert "token={key}" not in providers
    # ключи передаются заголовками
    assert 'Authorization": f"apikey {key}"' in providers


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
