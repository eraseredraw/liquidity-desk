"""symbols.py — single source of truth for the 10-instrument universe.

Every place that needs the symbol set, calibrated strategy parameters, calendar
currencies or contract specs reads from here. `strategy.py` re-exports
`YAHOO_SYMBOLS` / `SYMBOL_PARAMS`, `econ_calendar.py` re-exports
`SYMBOL_CURRENCIES`, and `webui.py` serves the full table at `/api/symbols`.

`web/desk_v2.html` keeps its `SPECS` object for the browser (C2 UI contract);
`tests/test_symbols.py` locks those values to this table so the two copies
cannot silently drift.

Fields per symbol:
  yahoo       Yahoo ticker used by `providers.py` / `strategy.py`
  contract    units moved by 1.00 price per 1.00 lot (matches SPECS.contract)
  quote       quote currency for USD PnL conversion (matches SPECS.quote)
  sl_buf      stop buffer multiplier (strategy_signal, SPECS.sl_buf)
  tp_buf      target buffer multiplier (strategy_signal, SPECS.tp_buf)
  zone        zone calibration multiplier (grid_backtest)
  hold        max holding bars (grid_backtest)
  k           swing confirmation bars (strategy)
  filter      trend filter mode (grid_backtest)
  currencies  currencies for economic-calendar attribution
  crypto      optional 24/7 flag
"""

from __future__ import annotations

SYMBOLS = {
    "XAUUSD": {
        "yahoo": "GC=F", "contract": 100, "quote": "USD", "decimals": 2,
        "sl_buf": 0.993, "tp_buf": 1.008,
        "zone": 1.015, "hold": 5, "k": 2, "filter": "d1",
        "currencies": ["USD", "XAU"],
    },
    "GBPUSD": {
        "yahoo": "GBPUSD=X", "contract": 100000, "quote": "USD", "decimals": 5,
        "sl_buf": 0.998, "tp_buf": 1.008,
        "zone": 1.005, "hold": 20, "k": 1, "filter": "d1",
        "currencies": ["GBP", "USD"],
    },
    "EURUSD": {
        "yahoo": "EURUSD=X", "contract": 100000, "quote": "USD", "decimals": 5,
        "sl_buf": 0.998, "tp_buf": 1.008,
        "zone": 1.005, "hold": 20, "k": 1, "filter": "d1",
        "currencies": ["EUR", "USD"],
    },
    "GBPJPY": {
        "yahoo": "GBPJPY=X", "contract": 100000, "quote": "JPY", "decimals": 3,
        "sl_buf": 0.995, "tp_buf": 1.008,
        "zone": 1.005, "hold": 20, "k": 1, "filter": "w1",
        "currencies": ["GBP", "JPY"],
    },
    "DAX": {
        "yahoo": "^GDAXI", "contract": 1, "quote": "EUR", "decimals": 1,
        "sl_buf": 0.99, "tp_buf": 1.015,
        "zone": 1.01, "hold": 10, "k": 2, "filter": "d1",
        "currencies": ["EUR"],
    },
    "BTCUSD": {
        "yahoo": "BTC-USD", "contract": 1, "quote": "USD", "decimals": 0,
        "sl_buf": 0.995, "tp_buf": 1.005,
        "zone": 1.01, "hold": 5, "k": 2, "filter": "d1",
        "currencies": ["USD"],
        "crypto": True,
    },
    "USDJPY": {
        "yahoo": "USDJPY=X", "contract": 100000, "quote": "JPY", "decimals": 3,
        "sl_buf": 0.993, "tp_buf": 1.005,
        "zone": 1.005, "hold": 20, "k": 1, "filter": "w1",
        "currencies": ["USD", "JPY"],
    },
    "AUDUSD": {
        "yahoo": "AUDUSD=X", "contract": 100000, "quote": "USD", "decimals": 5,
        "sl_buf": 0.995, "tp_buf": 1.008,
        "zone": 1.005, "hold": 20, "k": 2, "filter": "w1",
        "currencies": ["AUD", "USD"],
    },
    "EURJPY": {
        "yahoo": "EURJPY=X", "contract": 100000, "quote": "JPY", "decimals": 3,
        "sl_buf": 0.998, "tp_buf": 1.005,
        "zone": 1.005, "hold": 20, "k": 1, "filter": "w1",
        "currencies": ["EUR", "JPY"],
    },
    "USDCHF": {
        "yahoo": "USDCHF=X", "contract": 100000, "quote": "CHF", "decimals": 5,
        "sl_buf": 0.998, "tp_buf": 1.008,
        "zone": 1.005, "hold": 10, "k": 2, "filter": "h4",
        "currencies": ["USD", "CHF"],
    },
}

YAHOO_SYMBOLS = {sym: meta["yahoo"] for sym, meta in SYMBOLS.items()}

SYMBOL_PARAMS = {
    sym: {k: meta[k] for k in ("zone", "sl_buf", "tp_buf", "hold", "k", "filter")}
    | ({"crypto": True} if meta.get("crypto") else {})
    for sym, meta in SYMBOLS.items()
}

SYMBOL_SPECS = {
    sym: {k: meta[k] for k in ("contract", "quote", "sl_buf", "tp_buf")}
    for sym, meta in SYMBOLS.items()
}

SYMBOL_CURRENCIES = {sym: list(meta["currencies"]) for sym, meta in SYMBOLS.items()}
