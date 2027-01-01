"""Запасная последняя цена из веб-источников: парсеры на реальных фикстурах,
таймауты/ошибки, кэш/TTL, приоритет источников, last-resort интеграция и
гарантия, что бары/сигналы/грейдинг не используют fallback."""
from __future__ import annotations

import gzip
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests

from liquidity_desk.data import last_price_fallback as lpf
from liquidity_desk.desk import context

FIX = Path(__file__).parent / "fixtures" / "last_price"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    lpf.clear_cache()
    monkeypatch.delenv(lpf.ENV_DISABLE, raising=False)
    monkeypatch.delenv(lpf.ENV_TIMEOUT, raising=False)
    yield
    lpf.clear_cache()


class _Resp:
    def __init__(self, *, status: int = 200, payload=None, text: str = ""):
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def _load_json(name: str):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def _load_html_gz(name: str) -> str:
    with gzip.open(FIX / name, "rt", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _seed_fallback(monkeypatch, symbol: str, price: float, *, now_ts: float,
                   delayed: bool = False, source: str = "web:tradingview"):
    """Положить цену в кэш fallback через настоящий путь fetch_last_price."""
    if source == "web:tradingview":
        payload = {"close": price, "change": 0.0,
                   "update_mode": "delayed_streaming_900" if delayed else "streaming",
                   "currency": "USD", "update_time": now_ts}
        resp = _Resp(payload=payload)
    elif source == "web:metatrader":
        resp = _Resp(payload={"last": price, "last_date": now_ts,
                              "digits": 5, "cur_profit": "USD"})
    else:
        raise ValueError(source)

    def fake_get(url, **kwargs):
        if source == "web:tradingview":
            assert "scanner.tradingview.com" in url
        else:
            assert "metatrader.com" in url
        return resp

    monkeypatch.setattr(lpf.requests, "get", fake_get)
    res = lpf.fetch_last_price(symbol, allow_network=True, now=now_ts)
    assert res is not None and res["price"] == price
    return res


# ── парсеры на реальных сохранённых ответах ─────────────────────────────────

def test_parse_tradingview_fixtures():
    eur = lpf.parse_tradingview_payload(_load_json("tradingview_eurusd.json"))
    assert eur is not None
    assert eur["price"] == 1.05396
    assert eur["delayed"] is False
    assert eur["update_mode"] == "streaming"
    assert eur["currency"] == "USD"
    assert eur["source_time"] == pytest.approx(1798754412.414337)

    dax = lpf.parse_tradingview_payload(_load_json("tradingview_dax_delayed.json"))
    assert dax is not None
    assert dax["price"] == 26585.06
    assert dax["delayed"] is True
    assert dax["update_mode"] == "delayed_streaming_900"

    bad = lpf.parse_tradingview_payload(_load_json("tradingview_not_exists.json"))
    assert bad is None










# ── приоритет источников / таймауты / ошибки ────────────────────────────────

def test_tradingview_is_first_priority(monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if "scanner.tradingview.com" in url:
            return _Resp(payload=_load_json("tradingview_eurusd.json"))
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(lpf.requests, "get", fake_get)
    res = lpf.fetch_last_price("EURUSD", now=1_800_000_000)
    assert res is not None
    assert res["source"] == "web:tradingview"
    assert res["price"] == 1.05396
    assert res["from_cache"] is False
    assert res["stale"] is False
    assert res["fetched_at_utc"] == "2027-01-15T08:00:00Z"
    assert "веб-источника" in res["caveat"]
    assert "возможна задержка" in res["caveat"]
    assert "не для баров" in res["caveat"]
    assert len(calls) == 1












# ── кэш / TTL ───────────────────────────────────────────────────────────────











# ── интеграция в context.py: только LAST-RESORT для отображения ─────────────

def _write_bars(cache_dir: Path, symbol: str, tf: str, bars: list,
                fetched_at: float, provider: str = "yahoo"):
    cache_dir.mkdir(parents=True, exist_ok=True)
    payload = {"symbol": symbol, "tf": tf, "provider": provider,
               "fetched_at": fetched_at, "bars": bars}
    (cache_dir / f"{symbol}_{tf}.json").write_text(
        json.dumps(payload), encoding="utf-8")


def _bars(n: int, end_ts: int, step: int = 900, start: float = 100.0):
    out = []
    price = start
    for i in range(n):
        t = end_ts - (n - 1 - i) * step
        o = price
        c = price + 0.05 * ((i % 10) - 4.5)
        out.append({"time": t, "open": o, "high": max(o, c) + 0.2,
                    "low": min(o, c) - 0.2, "close": c, "volume": 100.0 + i})
        price = c
    return out


def test_build_instrument_uses_fallback_only_when_bars_stale(tmp_path, monkeypatch):
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    now_ts = now.timestamp()
    cache = tmp_path / "cache"
    # BTCUSD — крипто, рынок не закрыт; бары старые (2 часа)
    stale_bars = _bars(40, int(now_ts) - 7200)
    _write_bars(cache, "BTCUSD", "15m", stale_bars, now_ts - 7200)
    _seed_fallback(monkeypatch, "BTCUSD", 48760.65, now_ts=now_ts)

    card = context.build_instrument("BTCUSD", signals=[], allow_network=False,
                                    now=now, cache_base=cache)
    assert card["price"] == 48760.65
    assert card["price_source"] == "web:tradingview"
    assert card["freshness"]["stale"] is True
    assert card["freshness"]["price_source"] == "web:tradingview"
    fb = card["last_price_fallback"]
    assert fb is not None
    assert fb["source"] == "web:tradingview"
    assert fb["fetched_at_utc"] == "2027-01-01T12:00:00Z"
    assert fb["caveat"] and "веб-источника" in fb["caveat"]
    assert any(fb["caveat"] in note for note in card["context_notes"])
    # Бары не подменяются веб-ценой: свечи только из кэша, без синтетики
    assert len(card["candles"]["bars"]) == 40
    assert card["candles"]["bars"][-1]["close"] == pytest.approx(stale_bars[-1]["close"])
















# ── fallback НИКОГДА не используется для баров/сигналов/бэктеста/accuracy ───
