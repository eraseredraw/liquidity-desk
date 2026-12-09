"""Крипто-контекст из Binance public API — без ключа, только чтение.

Пять ликвидных пар (топ по объёму 24ч). Никаких сигналов: funding/OI/basis —
контекст для снимка, нельзя превращать в buy/sell без зарегистрированного
правила и холдаут-валидации.
"""

from __future__ import annotations

import time

import requests

SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT")
BASE_SPOT = "https://api.binance.com/api/v3"
BASE_FUT = "https://fapi.binance.com/fapi/v1"
TIMEOUT = 10


def _get(url, params=None):
    r = requests.get(url, params=params, timeout=TIMEOUT,
                     headers={"User-Agent": "liquidity-desk/1.0"})
    r.raise_for_status()
    return r.json()


def fetch_all() -> dict:
    out = {}
    try:
        tickers = {x["symbol"]: x for x in _get(f"{BASE_SPOT}/ticker/24hr")}
    except Exception as exc:
        tickers = {}
        out["_error"] = f"binance spot: {type(exc).__name__}: {str(exc)[:80]}"
    for sym in SYMBOLS:
        row = {"symbol": sym}
        t = tickers.get(sym)
        if t:
            row["price"] = float(t["lastPrice"])
            row["quote_volume_24h"] = float(t["quoteVolume"])
            row["trades_24h"] = int(t["count"])
        try:
            f = _get(f"{BASE_FUT}/premiumIndex", {"symbol": sym})
            row["funding_rate"] = float(f["lastFundingRate"])
            row["mark_price"] = float(f["markPrice"])
            row["index_price"] = float(f["indexPrice"])
            row["basis_pct"] = (row["mark_price"] / row["index_price"] - 1) * 100
        except Exception:
            pass
        try:
            oi = _get(f"{BASE_FUT}/futures/data/openInterestHist",
                      {"symbol": sym, "period": "1h", "limit": 1})
            if oi:
                row["open_interest_value"] = float(oi[0]["sumOpenInterestValue"])
        except Exception:
            pass
        row["tradable"] = False  # до валидного бэктеста — skip, не сигнал
        out[sym] = row
    out["_fetched_at"] = time.time()
    return out
