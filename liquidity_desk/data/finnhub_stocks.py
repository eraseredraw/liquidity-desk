"""finnhub_stocks.py — живой срез акций через Finnhub (цена + сентимент).

Finnhub free-tier на этом ключе НЕ отдаёт свечи (forex/stock/crypto candle → 403),
но отдаёт quote, recommendation, earnings, metric, peers, insider и news.
Поэтому акции здесь — информационный слой (цена + консенсус аналитиков + сюрприз
прибыли), а не источник сигналов策略: свечи по-прежнему идут из Yahoo.

Пять инструментов выбраны 2026-12-16 по доле BUY в консенсусе аналитиков
(strongBuy+buy)/total: MSFT 96.9, AMZN 94.3, AVGO 93.0, V 89.8, META 88.2.
Решение пересматривается, если ключ/тир поменяется — список в STOCKS.

Кэш 300 с в памяти: дашборд дёргает эндпоинт часто, лимит ключа — 60 req/min.
Битый/недоступный фид не роняет снимок: символ получает error вместо данных.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import requests

from liquidity_desk.data.providers import load_config

HERE = Path(__file__).resolve().parents[2]
BASE = "https://finnhub.io/api/v1"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
           "Accept": "application/json"}
TIMEOUT = 12
CACHE_TTL = 300

STOCKS = ("MSFT", "AMZN", "AVGO", "V", "META")

_CACHE: dict | None = None
_CACHE_AT = 0.0


def _get(path: str, params: dict) -> dict | list:
    cfg = load_config()
    key = cfg.get("finnhub_key", "")
    if not key:
        raise RuntimeError("finnhub: no API key")
    # Ключ в заголовке, не в query: URL не попадает в логи и тексты ошибок.
    headers = {**HEADERS, "X-Finnhub-Token": key}
    r = requests.get(f"{BASE}/{path}", headers=headers,
                     params=params, timeout=TIMEOUT)
    if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
        raise RuntimeError(f"finnhub {path}: HTTP {r.status_code}")
    return r.json()


def snapshot(force: bool = False) -> dict:
    """{generated, source, symbols: {TICKER: {price, day_pct, buy_pct, ...}}}."""
    global _CACHE, _CACHE_AT
    now = time.time()
    if not force and _CACHE is not None and now - _CACHE_AT < CACHE_TTL:
        return _CACHE
    out = {"generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "source": "finnhub free (quote+recommendation, candles unavailable)",
           "symbols": {}}
    for ticker in STOCKS:
        row = {"ticker": ticker}
        try:
            q = _get("quote", {"symbol": ticker})
            row["price"] = float(q["c"])
            row["day_pct"] = round(float(q.get("dp") or 0), 2)
            row["prev_close"] = float(q.get("pc") or 0)
        except Exception as exc:  # noqa: BLE001 — фид не роняет дашборд
            row["price_error"] = str(exc)[:120]
        try:
            rec = _get("stock/recommendation", {"symbol": ticker})
            if rec:
                r = rec[0]
                parts = {k: int(r.get(k) or 0) for k in
                         ("strongBuy", "buy", "hold", "sell", "strongSell")}
                total = sum(parts.values())
                row["analysts"] = total
                row["buy_pct"] = round((parts["strongBuy"] + parts["buy"]) / total * 100, 1) if total else None
                row["recommendation"] = parts
        except Exception as exc:  # noqa: BLE001 — фид не роняет дашборд
            row["rec_error"] = str(exc)[:120]
        try:
            earn = _get("stock/earnings", {"symbol": ticker})
            if earn:
                e = earn[0]
                row["earnings"] = {"period": e.get("period"),
                                   "surprise_pct": round(float(e.get("surprisePercent") or 0), 1)}
        except Exception:  # noqa: BLE001, S110 — необязательный слой
            pass  # earnings — необязательный слой
        out["symbols"][ticker] = row
    _CACHE, _CACHE_AT = out, now
    return out


def ranked() -> list[dict]:
    """Сортировка по buy_pct — «самые прибыльные» в смысле консенсуса,
    не реализованной доходности (её finnhub free не даёт)."""
    rows = [r for r in snapshot().get("symbols", {}).values()
            if r.get("buy_pct") is not None]
    return sorted(rows, key=lambda r: r["buy_pct"], reverse=True)


def main() -> int:
    p = argparse.ArgumentParser(description="Finnhub stock snapshot (price + analyst consensus)")
    p.add_argument("--rank", action="store_true", help="sort by analyst BUY share")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    if args.rank:
        rows = ranked()
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            print(f"{'TICKER':8} {'PRICE':>10} {'DAY%':>7} {'BUY%':>7} {'N':>4}")
            for r in rows:
                print(f"{r['ticker']:8} {r.get('price', 0):10.2f} "
                      f"{r.get('day_pct', 0):7.2f} {r['buy_pct']:7.1f} {r.get('analysts', 0):4}")
    else:
        print(json.dumps(snapshot(force=True), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
