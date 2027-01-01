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


def test_parse_yahoo_html_fixtures():
    eur = lpf.parse_yahoo_html(_load_html_gz("yahoo_eurusd.html.gz"))
    assert eur is not None
    assert eur["price"] == 1.0552
    assert eur["delayed"] is False

    xau = lpf.parse_yahoo_html(_load_html_gz("yahoo_xauusd.html.gz"))
    assert xau is not None
    assert xau["price"] == 3588.9
    assert xau["delayed"] is True  # на странице есть маркер cme-delayed


def test_parse_metatrader_fixtures():
    raw = _load_json("metatrader_eurusd.json")
    fresh = lpf.parse_metatrader_payload(raw, now=1798761600 + 120)
    assert fresh is not None
    assert fresh["price"] == 1.05413
    assert fresh["digits"] == 5
    assert fresh["currency"] == "USD"
    assert fresh["source_time"] == 1798761600.0
    assert fresh["delayed"] is False

    stale = lpf.parse_metatrader_payload(raw, now=1798761600 + 1000)
    assert stale is not None and stale["delayed"] is True

    xau = lpf.parse_metatrader_payload(_load_json("metatrader_xauusd.json"),
                                       now=1798765200 + 60)
    assert xau is not None
    assert xau["price"] == 3558.53
    assert xau["digits"] == 2


def test_parse_number_formats():
    assert lpf.parse_number("1.0552") == 1.0552
    assert lpf.parse_number("3,588.90") == 3588.9
    assert lpf.parse_number("26 585,06") == 26585.06
    assert lpf.parse_number("1 234,5") == 1234.5
    assert lpf.parse_number("1,234") == 1234.0
    for bad in ("", "abc", "-5", "0", None, float("nan"), float("inf")):
        assert lpf.parse_number(bad) is None


def test_parsers_reject_garbage():
    assert lpf.parse_tradingview_payload(None) is None
    assert lpf.parse_tradingview_payload({}) is None
    assert lpf.parse_tradingview_payload({"close": "1.05"}) is None
    assert lpf.parse_tradingview_payload({"close": -1}) is None
    assert lpf.parse_tradingview_payload({"close": float("nan")}) is None
    assert lpf.parse_yahoo_html("<html>no price here</html>") is None
    assert lpf.parse_yahoo_html(None) is None
    assert lpf.parse_metatrader_payload({}) is None
    assert lpf.parse_metatrader_payload({"last": 0}) is None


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


def test_falls_back_to_yahoo_html_when_tradingview_fails(monkeypatch):
    calls = []
    html = _load_html_gz("yahoo_eurusd.html.gz")

    def fake_get(url, **kwargs):
        calls.append(url)
        if "scanner.tradingview.com" in url:
            raise requests.Timeout("timed out")
        if "finance.yahoo.com" in url:
            return _Resp(text=html)
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(lpf.requests, "get", fake_get)
    res = lpf.fetch_last_price("EURUSD", now=1_800_000_000)
    assert res is not None
    assert res["source"] == "web:yahoo_html"
    assert res["price"] == 1.0552
    assert len(calls) == 2


def test_falls_back_to_metatrader_when_tv_and_yahoo_fail(monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        if "scanner.tradingview.com" in url:
            return _Resp(status=404, payload={"code": "symbol_not_exists"})
        if "finance.yahoo.com" in url:
            return _Resp(status=503, text="unavailable")
        if "metatrader.com" in url:
            return _Resp(payload=_load_json("metatrader_eurusd.json"))
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(lpf.requests, "get", fake_get)
    res = lpf.fetch_last_price("EURUSD", now=1798761600 + 60)
    assert res is not None
    assert res["source"] == "web:metatrader"
    assert res["price"] == 1.05413
    assert res["delayed"] is False
    assert len(calls) == 3


def test_all_sources_fail_returns_none_without_raising(monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        raise requests.ConnectionError("network down")

    monkeypatch.setattr(lpf.requests, "get", fake_get)
    assert lpf.fetch_last_price("EURUSD", now=1_800_000_000) is None
    assert len(calls) == 3


def test_timeout_is_passed_to_http(monkeypatch):
    seen = []

    def fake_get(url, **kwargs):
        seen.append(kwargs.get("timeout"))
        return _Resp(payload=_load_json("tradingview_eurusd.json"))

    monkeypatch.setattr(lpf.requests, "get", fake_get)
    lpf.fetch_last_price("EURUSD", now=1_800_000_000, timeout=1.5)
    assert seen == [1.5]
    lpf.clear_cache()
    monkeypatch.setenv(lpf.ENV_TIMEOUT, "2.25")
    lpf.fetch_last_price("EURUSD", now=1_800_000_000)
    assert seen[-1] == 2.25


def test_delayed_source_sets_flag(monkeypatch):
    monkeypatch.setattr(
        lpf.requests, "get",
        lambda url, **kw: _Resp(payload=_load_json("tradingview_dax_delayed.json")))
    res = lpf.fetch_last_price("DAX", now=1_800_000_000)
    assert res is not None
    assert res["delayed"] is True
    assert "delayed" in res["caveat"]
    assert res["update_mode"] == "delayed_streaming_900"


# ── кэш / TTL ───────────────────────────────────────────────────────────────

def test_cache_ttl_and_network_disabled(monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(url)
        return _Resp(payload=_load_json("tradingview_eurusd.json"))

    monkeypatch.setattr(lpf.requests, "get", fake_get)
    t0 = 1_800_000_000.0
    first = lpf.fetch_last_price("EURUSD", now=t0)
    assert first is not None and first["from_cache"] is False
    assert len(calls) == 1

    second = lpf.fetch_last_price("EURUSD", now=t0 + 30)
    assert second is not None and second["from_cache"] is True
    assert second["age_sec"] == 30.0
    assert second["stale"] is False
    assert len(calls) == 1

    # allow_network=False читает только кэш
    offline = lpf.fetch_last_price("EURUSD", allow_network=False, now=t0 + 45)
    assert offline is not None and offline["from_cache"] is True
    assert offline["price"] == 1.05396
    assert len(calls) == 1

    # после TTL 60 c без сети — stale, но ещё отдаём (до 900 c)
    stale = lpf.fetch_last_price("EURUSD", allow_network=False, now=t0 + 120)
    assert stale is not None and stale["from_cache"] is True
    assert stale["stale"] is True
    assert "кэш 120 с" in stale["caveat"]
    assert len(calls) == 1

    # после 900 c кэш не отдаём
    assert lpf.fetch_last_price("EURUSD", allow_network=False,
                                now=t0 + 901) is None

    # с сетью после TTL — новый запрос
    refreshed = lpf.fetch_last_price("EURUSD", now=t0 + 61)
    assert refreshed is not None and refreshed["from_cache"] is False
    assert len(calls) == 2


def test_network_disabled_without_cache_returns_none(monkeypatch):
    calls = []
    monkeypatch.setattr(lpf.requests, "get",
                        lambda *a, **kw: calls.append(a) or _Resp(payload={}))
    assert lpf.fetch_last_price("EURUSD", allow_network=False,
                                now=1_800_000_000) is None
    assert calls == []


def test_all_sources_fail_returns_stale_cache(monkeypatch):
    t0 = 1_800_000_000.0
    _seed_fallback(monkeypatch, "EURUSD", 1.05396, now_ts=t0)
    calls = []

    def fail(url, **kwargs):
        calls.append(url)
        raise requests.Timeout("down")

    monkeypatch.setattr(lpf.requests, "get", fail)
    res = lpf.fetch_last_price("EURUSD", now=t0 + 120)
    assert res is not None
    assert res["from_cache"] is True
    assert res["stale"] is True
    assert res["price"] == 1.05396
    assert res["errors"] and len(res["errors"]) == 3
    assert len(calls) == 3


def test_disabled_env_and_unknown_symbol(monkeypatch):
    calls = []
    monkeypatch.setattr(lpf.requests, "get",
                        lambda *a, **kw: calls.append(a) or _Resp(payload={}))
    monkeypatch.setenv(lpf.ENV_DISABLE, "0")
    assert lpf.fetch_last_price("EURUSD", now=1_800_000_000) is None
    monkeypatch.delenv(lpf.ENV_DISABLE)
    assert lpf.fetch_last_price("NOPE", now=1_800_000_000) is None
    assert calls == []


def test_normalize_yahoo_ticker(monkeypatch):
    monkeypatch.setattr(
        lpf.requests, "get",
        lambda url, **kw: _Resp(payload=_load_json("tradingview_eurusd.json")))
    res = lpf.fetch_last_price("EURUSD=X", now=1_800_000_000)
    assert res is not None and res["symbol"] == "EURUSD"
    assert res["price"] == 1.05396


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


def test_build_instrument_missing_bars_uses_fallback_price(tmp_path, monkeypatch):
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    now_ts = now.timestamp()
    cache = tmp_path / "cache"
    _seed_fallback(monkeypatch, "EURUSD", 1.05396, now_ts=now_ts)
    card = context.build_instrument("EURUSD", signals=[], allow_network=False,
                                    now=now, cache_base=cache)
    assert card["price"] == 1.05396
    assert card["freshness"]["stale"] is True
    assert card["freshness"]["price_source"] == "web:tradingview"
    assert card["last_price_fallback"]["source"] == "web:tradingview"
    assert card["candles"]["bars"] == []
    assert card["levels"]["up"] == [] and card["levels"]["down"] == []


def test_build_instrument_fresh_bars_never_calls_fallback(tmp_path, monkeypatch):
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    now_ts = now.timestamp()
    cache = tmp_path / "cache"
    fresh_bars = _bars(80, int(now_ts) - 900)
    _write_bars(cache, "BTCUSD", "15m", fresh_bars, now_ts - 60)
    _write_bars(cache, "BTCUSD", "1d", _bars(30, int(now_ts) - 86400, step=86400,
                                             start=90.0), now_ts - 60)

    def boom(*args, **kwargs):
        raise AssertionError("fallback must not be called for fresh bars")

    monkeypatch.setattr(lpf, "fetch_last_price", boom)
    card = context.build_instrument("BTCUSD", signals=[], allow_network=False,
                                    now=now, cache_base=cache)
    assert card["price"] == pytest.approx(fresh_bars[-1]["close"], abs=1e-6)
    assert card["price_source"] == "bars"
    assert card["last_price_fallback"] is None
    assert card["freshness"]["stale"] is False


def test_build_instrument_market_closed_stale_bars_no_fallback(tmp_path, monkeypatch):
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    now_ts = now.timestamp()
    cache = tmp_path / "cache"
    stale_bars = _bars(40, int(now_ts) - 7200)
    _write_bars(cache, "EURUSD", "15m", stale_bars, now_ts - 7200)
    _seed_fallback(monkeypatch, "EURUSD", 1.05396, now_ts=now_ts)
    monkeypatch.setattr(context, "market_status", lambda sym, now=None: {
        "market_closed": True, "reason": "holiday", "asset_class": "forex",
        "calendar_configured": True})
    monkeypatch.setattr(context, "market_closed", lambda sym, now=None: True)

    card = context.build_instrument("EURUSD", signals=[], allow_network=False,
                                    now=now, cache_base=cache)
    assert card["market_closed"] is True
    assert card["last_price_fallback"] is None
    assert card["price_source"] == "bars"
    assert card["price"] == pytest.approx(stale_bars[-1]["close"], abs=1e-6)


def test_training_cutoff_disables_fallback(tmp_path, monkeypatch):
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    now_ts = now.timestamp()
    cache = tmp_path / "cache"
    _seed_fallback(monkeypatch, "EURUSD", 1.05396, now_ts=now_ts)

    def boom(*args, **kwargs):
        raise AssertionError("fallback must not be used in training mode")

    monkeypatch.setattr(lpf, "fetch_last_price", boom)
    card = context.build_instrument("EURUSD", signals=[], allow_network=False,
                                    now=now, cache_base=cache,
                                    cutoff_ts=now_ts - 3600)
    assert card["price"] is None
    assert card["last_price_fallback"] is None
    assert card["candles"]["bars"] == []


def test_build_instrument_allow_network_fetches_fallback(tmp_path, monkeypatch):
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    cache = tmp_path / "cache"
    monkeypatch.setattr(context, "fetch_bars", lambda *a, **kw: None)
    monkeypatch.setattr(
        lpf.requests, "get",
        lambda url, **kw: _Resp(payload=_load_json("tradingview_eurusd.json")))
    card = context.build_instrument("EURUSD", signals=[], allow_network=True,
                                    now=now, cache_base=cache)
    assert card["price"] == 1.05396
    assert card["last_price_fallback"]["source"] == "web:tradingview"


def test_refresh_symbol_populates_fallback_cache(tmp_path, monkeypatch):
    monkeypatch.setenv(context.ENV_CACHE_DIR, str(tmp_path / "cache"))
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(context, "fetch_bars", lambda *a, **kw: None)
    monkeypatch.setattr(
        lpf.requests, "get",
        lambda url, **kw: _Resp(payload=_load_json("tradingview_eurusd.json")))
    context.refresh_symbol("EURUSD", timeframes=("15m",), now=now)
    cached = lpf.fetch_last_price("EURUSD", allow_network=False, now=now)
    assert cached is not None
    assert cached["price"] == 1.05396
    assert cached["source"] == "web:tradingview"

    # с явным fetcher (тесты/инъекция) fallback не дёргается
    lpf.clear_cache()

    def boom(*args, **kwargs):
        raise AssertionError("fallback must not be called with injected fetcher")

    monkeypatch.setattr(lpf, "fetch_last_price", boom)
    context.refresh_symbol(
        "EURUSD", timeframes=("15m",), now=now, cache_base=tmp_path / "other",
        fetcher=lambda *a, **kw: None)


def test_instrument_summary_and_freshness_expose_fallback(tmp_path, monkeypatch):
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    now_ts = now.timestamp()
    cache = tmp_path / "cache"
    _seed_fallback(monkeypatch, "BTCUSD", 48760.65, now_ts=now_ts)
    _write_bars(cache, "BTCUSD", "15m", _bars(40, int(now_ts) - 7200), now_ts - 7200)

    summary = context.instrument_summary("BTCUSD", allow_network=False, now=now,
                                         cache_base=cache)
    assert summary["price"] == 48760.65
    assert summary["price_source"] == "web:tradingview"
    assert summary["last_price_fallback"]["source"] == "web:tradingview"

    fresh = context.instrument_freshness("BTCUSD", allow_network=False, now=now,
                                         cache_base=cache)
    assert fresh["stale"] is True
    assert fresh["price_source"] == "web:tradingview"
    assert fresh["last_price_fallback"]["price"] == 48760.65


# ── fallback НИКОГДА не используется для баров/сигналов/бэктеста/accuracy ───

def test_bars_and_grading_never_use_fallback(tmp_path, monkeypatch):
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    now_ts = now.timestamp()
    cache = tmp_path / "cache"
    _seed_fallback(monkeypatch, "EURUSD", 1.05396, now_ts=now_ts)

    # в payload fallback нет OHLC-полей — только цена
    res = lpf.fetch_last_price("EURUSD", allow_network=False, now=now)
    assert res is not None
    for key in ("open", "high", "low", "close", "bars", "candles"):
        assert key not in res

    def boom(*args, **kwargs):
        raise AssertionError("fallback must never feed bars/signals/grading")

    monkeypatch.setattr(lpf, "fetch_last_price", boom)

    # load_bars/get_bars_for_grading не берут веб-цену как бар
    loaded = context.load_bars("EURUSD", "15m", allow_network=False,
                               now=now, cache_base=cache)
    assert loaded["bars"] == []
    assert context.get_bars_for_grading("EURUSD", "15m", allow_network=False,
                                        now=now, cache_base=cache) == []

    # fetch_bars при упавшем провайдере возвращает None, а не веб-цену
    def failing_fetcher(*args, **kwargs):
        raise RuntimeError("providers down")

    assert context.fetch_bars("EURUSD", "15m", fetcher=failing_fetcher,
                              now=now, cache_base=cache) is None


def test_desk_api_stale_contract_unchanged_without_fallback_cache(tmp_path, monkeypatch):
    """Существующий контракт: без кэша баров и без кэша fallback — price None."""
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "desk_predictions.jsonl"))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "desk_settings.json"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LD_DESK_BG", "0")
    monkeypatch.setenv("LD_DESK_NETWORK", "0")
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    card = context.build_instrument("EURUSD", signals=[], allow_network=False,
                                    now=now, cache_base=tmp_path / "cache")
    assert card["price"] is None
    assert card["last_price_fallback"] is None
    assert card["freshness"]["stale"] is True


def test_live_smoke_optional_not_slow():
    """Быстрый оффлайн-смоук: модуль импортируется и не требует ключей."""
    assert lpf.SOURCE_ORDER == ("web:tradingview", "web:yahoo_html", "web:metatrader")
    assert set(lpf.INSTRUMENTS) >= {"EURUSD", "XAUUSD", "DAX", "BTCUSD"}
    assert lpf.enabled() in (True, False)
    assert time.time() > 0
