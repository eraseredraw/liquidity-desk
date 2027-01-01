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
