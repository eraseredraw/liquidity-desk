"""hypothesis_data: гигиена/H4 из H1, кэш и офлайн, cost_r обёртка, фандинг, отчёт."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pandas as pd
import pytest

from liquidity_desk.core import costs as costs_mod
from liquidity_desk.core.symbols import SYMBOLS
from liquidity_desk.desk import hypothesis_data as hd


def _ts(year, month, day, hour=0, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp())


def _h1_rows(start, n, base=100.0):
    rows = []
    for i in range(n):
        price = base + i
        rows.append({
            "time": start + i * 3600,
            "open": price,
            "high": price + 2.0,
            "low": price - 1.0,
            "close": price + 0.5,
            "volume": 10.0 + i,
        })
    return rows


@pytest.fixture
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setenv(hd.CACHE_DIR_ENV, str(tmp_path / "hyp_cache"))
    monkeypatch.setattr(hd, "DEFAULT_ARCHIVE_DIR", tmp_path / "history")
    monkeypatch.setattr(hd, "DEFAULT_CONTEXT_CACHE_DIR", tmp_path / "desk_cache")
    return tmp_path / "hyp_cache"


@pytest.fixture
def assumption_costs(monkeypatch, tmp_path):
    monkeypatch.delenv(costs_mod.MEASURED_COSTS_ENV, raising=False)
    monkeypatch.setattr(costs_mod, "MEASURED_COSTS_PATH", tmp_path / "absent.json")
    costs_mod._measured_cache = None
    yield
    costs_mod._measured_cache = None


class _FakeResp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


# ── агрегация H4 из H1 ──────────────────────────────────────────────────────
def test_aggregate_h4_ohlcv_from_h1():
    start = _ts(2026, 1, 5, 0)
    h1 = _h1_rows(start, 8)
    h4, stats = hd.aggregate_h4(h1, crypto=False, now_ts=start + 8 * 3600)
    assert len(h4) == 2
    first = h4[0]
    assert first["time"] == start
    assert first["open"] == h1[0]["open"]
    assert first["high"] == max(r["high"] for r in h1[:4])
    assert first["low"] == min(r["low"] for r in h1[:4])
    assert first["close"] == h1[3]["close"]
    assert first["volume"] == pytest.approx(sum(r["volume"] for r in h1[:4]))
    second = h4[1]
    assert second["time"] == start + 14400
    assert second["open"] == h1[4]["open"]
    assert second["close"] == h1[7]["close"]
    assert stats["rows_h4"] == 2
    assert stats["partial_buckets"] == 0
    assert stats["removed_forming"] == 0


def test_aggregate_h4_partial_buckets_crypto_vs_fx_and_forming():
    start = _ts(2026, 1, 5, 0)
    partial = _h1_rows(start, 2)
    now = start + 14400
    fx, st_fx = hd.aggregate_h4(partial, crypto=False, now_ts=now)
    assert len(fx) == 1
    assert st_fx["partial_buckets"] == 1
    assert st_fx["dropped_partial_crypto"] == 0
    assert fx[0]["high"] == max(r["high"] for r in partial)
    assert fx[0]["low"] == min(r["low"] for r in partial)
    assert fx[0]["volume"] == pytest.approx(sum(r["volume"] for r in partial))

    crypto, st_cr = hd.aggregate_h4(partial, crypto=True, now_ts=now)
    assert crypto == []
    assert st_cr["dropped_partial_crypto"] == 1

    full = _h1_rows(start, 4)
    forming, st_f = hd.aggregate_h4(full, crypto=False, now_ts=start + 7200)
    assert forming == []
    assert st_f["removed_forming"] == 1


def test_load_bars_h4_offline_aggregates_from_h1_cache(isolated_cache):
    sym = "EURUSD"
    start = _ts(2026, 1, 5, 0)
    rows = _h1_rows(start, 9)
    rows[4]["high"] = rows[4]["open"]  # zero range → dropped
    rows[5] = dict(rows[5])
    rows.append(dict(rows[0]))  # duplicate timestamp
    payload = {
        "schema": hd.CACHE_SCHEMA, "symbol": sym, "tf": "1h",
        "source": "test", "fetched_at": start + 9 * 3600, "rows": rows,
    }
    isolated_cache.mkdir(parents=True, exist_ok=True)
    (isolated_cache / "EURUSD_1h.json").write_text(json.dumps(payload), encoding="utf-8")
    now = start + 8 * 3600  # bar 8 (start+8h) closes at start+9h → forming, dropped
    bars = hd.load_bars(sym, "4h", allow_network=False, now=now)
    assert all(b["time"] % 14400 == 0 for b in bars)
    assert [b["time"] for b in bars] == [start, start + 14400]
    # В первом бакете 4 закрытых H1-бара (0..3); во втором — 3 (5,6,7), т.к. 4-й нулевой.
    assert bars[0]["open"] == rows[0]["open"]
    assert bars[0]["close"] == rows[3]["close"]
    assert bars[1]["high"] == max(rows[i]["high"] for i in (5, 6, 7))
    assert bars[1]["close"] == rows[7]["close"]


def test_load_bars_h4_online_fetches_h1_and_caches_h4(isolated_cache, monkeypatch):
    from liquidity_desk.data import providers
    start = _ts(2026, 1, 5, 0)

    def fake_fetch(yahoo, tf, rng):
        assert tf == "1h"
        rows = _h1_rows(start, 8)
        idx = pd.to_datetime([r["time"] for r in rows], unit="s", utc=True)
        df = pd.DataFrame(rows, index=idx)[["open", "high", "low", "close", "volume"]]
        df.attrs.update({"provider": "test-provider", "actual_range": rng})
        return df

    monkeypatch.setattr(providers, "fetch", fake_fetch)
    monkeypatch.setattr(providers, "yahoo",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("1d must not be used")))
    now = start + 8 * 3600
    bars = hd.load_bars("EURUSD", "4h", allow_network=True, refresh=True, now=now)
    assert len(bars) == 2
    assert (isolated_cache / "EURUSD_4h.json").is_file()
    meta = hd.load_bars_meta("EURUSD", "4h", allow_network=False, now=now)
    assert meta["origin"] == "cache"
    assert meta["source"].startswith("agg:1h(test-provider")


# ── гигиена, сортировка, дубли, пропуски, формирующийся бар ─────────────────
def test_sanitize_hygiene_sort_dedup_zero_range_invalid_forming_and_gaps():
    now = _ts(2026, 1, 10, 12)
    rows = [
        {"time": _ts(2026, 1, 5, 4), "open": 101, "high": 102, "low": 100, "close": 101.5, "volume": 3},
        {"time": _ts(2026, 1, 5, 0), "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1},
        {"time": _ts(2026, 1, 5, 0), "open": 100, "high": 102, "low": 99, "close": 101.0, "volume": 2},
        {"time": _ts(2026, 1, 5, 1), "open": 101, "high": 101, "low": 101, "close": 101, "volume": 1},
        {"time": _ts(2026, 1, 5, 2), "open": 101, "high": 100, "low": 102, "close": 101, "volume": 1},
        {"time": _ts(2026, 1, 5, 3, 30), "open": 101, "high": 102, "low": 100, "close": 101, "volume": 1},
        {"time": _ts(2026, 1, 10, 12), "open": 101, "high": 102, "low": 100, "close": 101.5, "volume": 1},
        {"time": _ts(2026, 1, 5, 5), "open": -1, "high": 102, "low": 100, "close": 101, "volume": 1},
    ]
    clean, stats = hd.sanitize_bars(rows, "1h", now_ts=now, crypto=True)
    times = [b["time"] for b in clean]
    assert times == sorted(times)
    assert times == [_ts(2026, 1, 5, 0), _ts(2026, 1, 5, 4)]
    assert clean[0]["close"] == 101.0 and clean[0]["volume"] == 2.0  # дубль: остаётся последний
    assert stats["rows_raw"] == 8
    assert stats["rows_clean"] == 2
    assert stats["removed_duplicates"] == 1
    assert stats["removed_zero_range"] == 1
    assert stats["removed_unaligned"] == 1
    assert stats["removed_forming"] == 1
    assert stats["removed_invalid"] == 2
    assert stats["missing_bars"] == 3  # разрыв 00:00 → 04:00 = 3 пропущенных часа
    assert stats["max_gap_hours"] == 4.0


def test_sanitize_d1_normalizes_utc_day_and_drops_weekend_for_fx():
    rows = [
        {"time": _ts(2026, 1, 2, 8), "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1},
        {"time": _ts(2026, 1, 3, 8), "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1},
        {"time": _ts(2026, 1, 4, 8), "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1},
        {"time": _ts(2026, 1, 5, 8), "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1},
    ]
    now = _ts(2026, 1, 10)
    fx, st_fx = hd.sanitize_bars(rows, "1d", now_ts=now, crypto=False)
    assert [b["time"] for b in fx] == [_ts(2026, 1, 2), _ts(2026, 1, 5)]
    assert st_fx["removed_weekend"] == 2
    cr, st_cr = hd.sanitize_bars(rows, "1d", now_ts=now, crypto=True)
    assert [b["time"] for b in cr] == [
        _ts(2026, 1, 2), _ts(2026, 1, 3), _ts(2026, 1, 4), _ts(2026, 1, 5),
    ]
    assert st_cr["removed_weekend"] == 0


def test_sanitize_accepts_iso_and_ms_timestamps():
    rows = [
        {"time": "2026-01-05T00:00:00Z", "open": 100, "high": 101, "low": 99,
         "close": 100.5, "volume": 1},
        {"time": _ts(2026, 1, 5, 1) * 1000, "open": 100, "high": 101, "low": 99,
         "close": 100.5, "volume": 1},
    ]
    clean, _ = hd.sanitize_bars(rows, "1h", now_ts=_ts(2026, 1, 5, 3), crypto=True)
    assert [b["time"] for b in clean] == [_ts(2026, 1, 5, 0), _ts(2026, 1, 5, 1)]


def test_load_bars_cache_filters_closed_at_now(isolated_cache):
    start = _ts(2026, 1, 5, 0)
    rows = _h1_rows(start, 6)
    payload = {
        "schema": hd.CACHE_SCHEMA, "symbol": "EURUSD", "tf": "1h",
        "source": "test", "fetched_at": start + 6 * 3600, "rows": rows,
    }
    isolated_cache.mkdir(parents=True, exist_ok=True)
    (isolated_cache / "EURUSD_1h.json").write_text(json.dumps(payload), encoding="utf-8")
    bars = hd.load_bars("EURUSD", "1h", allow_network=False, now=start + 3 * 3600)
    assert [b["time"] for b in bars] == [start, start + 3600, start + 7200]
    assert all(set(b) == {"time", "open", "high", "low", "close", "volume"} for b in bars)


# ── кэш, сеть и офлайн ──────────────────────────────────────────────────────
def test_load_bars_network_writes_cache_and_offline_reads_it(isolated_cache, monkeypatch):
    from liquidity_desk.data import providers
    start = _ts(2026, 1, 5, 0)

    def fake_df(times, base=100.0):
        idx = pd.to_datetime(times, unit="s", utc=True)
        return pd.DataFrame({
            "open": [base + i for i in range(len(times))],
            "high": [base + i + 1 for i in range(len(times))],
            "low": [base + i - 1 for i in range(len(times))],
            "close": [base + i + 0.5 for i in range(len(times))],
            "volume": [10.0] * len(times),
        }, index=idx)

    calls = []

    def fake_fetch(yahoo, tf, rng):
        calls.append((yahoo, tf, rng))
        df = fake_df([start + i * 3600 for i in range(3)])
        df.attrs.update({"provider": "test-provider", "actual_range": rng})
        return df

    monkeypatch.setattr(providers, "fetch", fake_fetch)
    monkeypatch.setattr(providers, "yahoo",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("1d must not be used")))
    now = start + 3 * 3600
    bars = hd.load_bars("EURUSD", "1h", allow_network=True, refresh=True, now=now)
    assert len(bars) == 3
    assert calls == [("EURUSD=X", "1h", "2y")]
    cache_file = isolated_cache / "EURUSD_1h.json"
    assert cache_file.is_file()
    blob = json.loads(cache_file.read_text(encoding="utf-8"))
    assert blob["source"].startswith("test-provider:1h/2y")
    assert len(blob["rows"]) == 3

    def boom(*a, **k):
        raise AssertionError("network must not be called in offline mode")

    monkeypatch.setattr(providers, "fetch", boom)
    monkeypatch.setattr(providers, "yahoo", boom)
    offline = hd.load_bars("EURUSD", "1h", allow_network=False, now=now)
    assert offline == bars
    meta = hd.load_bars_meta("EURUSD", "1h", allow_network=False, now=now)
    assert meta["origin"] == "cache" and meta["cached"] is True

    def fake_fetch_newer(yahoo, tf, rng):
        df = fake_df([start + i * 3600 for i in range(3, 5)])
        df.attrs.update({"provider": "test-provider2", "actual_range": rng})
        return df

    monkeypatch.setattr(providers, "fetch", fake_fetch_newer)
    refreshed = hd.load_bars("EURUSD", "1h", allow_network=True, refresh=True,
                             now=start + 5 * 3600)
    assert [b["time"] for b in refreshed] == [start + i * 3600 for i in range(5)]
    assert len(json.loads(cache_file.read_text(encoding="utf-8"))["rows"]) == 5


def test_load_bars_d1_refresh_merges_normalized_days_without_duplicates(isolated_cache, monkeypatch):
    from liquidity_desk.data import providers
    day = _ts(2026, 1, 5)
    old_rows = [{"time": day, "open": 100.0, "high": 101.0, "low": 99.0,
                 "close": 100.5, "volume": 1.0}]
    isolated_cache.mkdir(parents=True, exist_ok=True)
    (isolated_cache / "XAUUSD_1d.json").write_text(json.dumps({
        "schema": hd.CACHE_SCHEMA, "symbol": "XAUUSD", "tf": "1d",
        "source": "old", "fetched_at": day, "rows": old_rows,
        "hygiene": {"rows_raw": 1},
    }), encoding="utf-8")

    def fake_yahoo(yahoo, interval, rng):
        times = [_ts(2026, 1, 5, 5), _ts(2026, 1, 6, 5)]
        idx = pd.to_datetime(times, unit="s", utc=True)
        return pd.DataFrame({
            "open": [100.0, 101.0], "high": [102.0, 103.0],
            "low": [99.0, 100.0], "close": [101.0, 102.0],
            "volume": [2.0, 3.0],
        }, index=idx)

    monkeypatch.setattr(providers, "yahoo", fake_yahoo)
    bars = hd.load_bars("XAUUSD", "1d", allow_network=True, refresh=True,
                        now=_ts(2026, 1, 10))
    assert [b["time"] for b in bars] == [_ts(2026, 1, 5), _ts(2026, 1, 6)]
    assert bars[0]["close"] == 101.0
    blob = json.loads((isolated_cache / "XAUUSD_1d.json").read_text(encoding="utf-8"))
    assert blob["hygiene"]["removed_duplicates"] == 0
    assert blob["hygiene"]["rows_raw"] == 2


def test_load_bars_d1_uses_yahoo_long_range(isolated_cache, monkeypatch):
    from liquidity_desk.data import providers
    seen = []

    def fake_yahoo(yahoo, interval, rng):
        seen.append((yahoo, interval, rng))
        times = [_ts(2026, 1, 5), _ts(2026, 1, 6)]
        idx = pd.to_datetime(times, unit="s", utc=True)
        return pd.DataFrame({
            "open": [100.0, 101.0], "high": [102.0, 103.0],
            "low": [99.0, 100.0], "close": [101.0, 102.0],
            "volume": [1.0, 1.0],
        }, index=idx)

    monkeypatch.setattr(providers, "yahoo", fake_yahoo)
    monkeypatch.setattr(providers, "fetch",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("fallback must not run")))
    bars = hd.load_bars("DAX", "1d", allow_network=True, refresh=True,
                        now=_ts(2026, 1, 10))
    assert seen == [("^GDAXI", "1d", "50y")]
    assert len(bars) == 2
    meta = hd.load_bars_meta("DAX", "1d", allow_network=False, now=_ts(2026, 1, 10))
    assert meta["source"] == "yahoo:1d/50y"


def test_load_bars_offline_uses_archive_and_context_cache(isolated_cache, monkeypatch):
    from liquidity_desk.data import providers
    start = _ts(2026, 1, 5, 0)
    monkeypatch.setattr(providers, "fetch",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network")))
    monkeypatch.setattr(providers, "yahoo",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network")))
    arch_dir = hd.DEFAULT_ARCHIVE_DIR
    arch_dir.mkdir(parents=True, exist_ok=True)
    arch_rows = [
        {"time": start + i * 3600, "open": 100 + i, "high": 101 + i,
         "low": 99 + i, "close": 100.5 + i}
        for i in range(3)
    ]
    (arch_dir / "EURUSD_1h.json").write_text(
        json.dumps({"symbol": "EURUSD", "timeframe": "1h", "rows": arch_rows}),
        encoding="utf-8")
    ctx_dir = hd.DEFAULT_CONTEXT_CACHE_DIR
    ctx_dir.mkdir(parents=True, exist_ok=True)
    ctx_bars = _h1_rows(start, 4)
    (ctx_dir / "EURUSD_1h.json").write_text(
        json.dumps({"symbol": "EURUSD", "tf": "1h", "provider": "ctx",
                    "fetched_at": start + 4 * 3600, "bars": ctx_bars}),
        encoding="utf-8")
    now = start + 4 * 3600
    bars = hd.load_bars("EURUSD", "1h", allow_network=False, now=now)
    assert len(bars) == 4
    assert [b["volume"] for b in bars] == [10.0, 11.0, 12.0, 13.0]
    meta = hd.load_bars_meta("EURUSD", "1h", allow_network=False, now=now)
    assert meta["origin"] == "archive"
    assert "archive:var/history" in meta["source"]
    assert "context_cache:ctx" in meta["source"]


def test_load_bars_offline_missing_returns_empty(isolated_cache, monkeypatch):
    from liquidity_desk.data import providers
    monkeypatch.setattr(providers, "fetch",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network")))
    monkeypatch.setattr(providers, "yahoo",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no network")))
    assert hd.load_bars("EURUSD", "15m", allow_network=False, now=_ts(2026, 1, 5)) == []


def test_load_bars_rejects_unknown_symbol_and_tf(isolated_cache):
    with pytest.raises(ValueError):
        hd.load_bars("NOPE", "1h", allow_network=False)
    with pytest.raises(ValueError):
        hd.load_bars("EURUSD", "2h", allow_network=False)


# ── издержки ────────────────────────────────────────────────────────────────
def test_hypothesis_cost_r_market_matches_core(assumption_costs):
    res = hd.hypothesis_cost_r("EURUSD", 1.08, 1.075, days=0)
    core = costs_mod.cost_r("EURUSD", 1.08, 1.075, days=0)
    for key in ("cost_r", "cost_price", "total_pct", "spread_pct",
                "commission_pct", "swap_pct", "slippage_pct"):
        assert res[key] == pytest.approx(core[key])
    assert res["measured"] is False
    assert res["source"] == "assumption"
    assert res["execution"] == "market"
    assert res["cost_model"] == "core_costs_v1"
    assert res["cost_r"] == pytest.approx(1.08 * 0.00012 / 0.005)


def test_hypothesis_cost_r_measured_flag(monkeypatch, tmp_path):
    row = {"spread_pct": 0.00003, "commission_pct": 0.002,
           "swap_pct_per_day": 0.0, "slippage_pct": 0.0}
    path = tmp_path / "measured.json"
    path.write_text(json.dumps({
        "_meta": {"measured": True, "source": "test-measured", "date": "2027-01-01"},
        "defaults": dict(row),
        "symbols": {"BTCUSD": dict(row)},
    }), encoding="utf-8")
    monkeypatch.setenv(costs_mod.MEASURED_COSTS_ENV, str(path))
    costs_mod._measured_cache = None
    try:
        res = hd.hypothesis_cost_r("BTCUSD", 50000.0, 49000.0, days=2)
        core = costs_mod.cost_r("BTCUSD", 50000.0, 49000.0, days=2)
        assert res["measured"] is True
        assert "test-measured" in res["source"]
        assert res["cost_r"] == pytest.approx(core["cost_r"])
        assert res["cost_r"] == pytest.approx(50000.0 * (0.00003 + 0.002) / 1000.0)
        maker = hd.hypothesis_cost_r("BTCUSD", 50000.0, 49000.0, days=2,
                                     execution="maker_both")
        assert maker["measured"] is True
        assert maker["source"].startswith("maker_both_v1:")
        assert maker["cost_r"] < res["cost_r"]
        eur = hd.hypothesis_cost_r("EURUSD", 1.08, 1.075)
        assert eur["measured"] is False
    finally:
        costs_mod._measured_cache = None
        monkeypatch.delenv(costs_mod.MEASURED_COSTS_ENV, raising=False)


def test_hypothesis_cost_r_maker_both_v1(assumption_costs):
    res = hd.hypothesis_cost_r("EURUSD", 1.08, 1.075, days=2, execution="maker_both")
    c = costs_mod.symbol_costs("EURUSD")
    expected_pct = (0.5 * c["spread_pct"] + 0.5 * c["commission_pct"]
                    + c["swap_pct_per_day"] * 2 + float(c.get("slippage_pct") or 0.0))
    assert res["total_pct"] == pytest.approx(expected_pct)
    assert res["cost_r"] == pytest.approx(1.08 * expected_pct / 0.005)
    assert res["cost_price"] == pytest.approx(1.08 * expected_pct)
    assert res["execution"] == "maker_both"
    assert res["cost_model"] == "maker_both_v1"
    assert res["measured"] is False
    assert res["source"] == "maker_both_v1:assumption"
    assert res["base_source"] == "assumption"


def test_hypothesis_cost_r_invalid_inputs():
    with pytest.raises(ValueError):
        hd.hypothesis_cost_r("EURUSD", 1.08, 1.08)
    with pytest.raises(ValueError):
        hd.hypothesis_cost_r("EURUSD", 0, 1.0)
    with pytest.raises(ValueError):
        hd.hypothesis_cost_r("EURUSD", 1.08, 1.075, execution="bogus")


# ── фандинг ─────────────────────────────────────────────────────────────────
def test_funding_history_mocked_http_parse_and_cache(isolated_cache, monkeypatch):
    now = _ts(2027, 1, 1, 12)
    calls = []
    payload = [
        {"symbol": "BTCUSDT", "fundingTime": (now - 3600) * 1000 + 1,
         "fundingRate": "0.0001"},
        {"symbol": "BTCUSDT", "fundingTime": (now - 9 * 3600) * 1000,
         "fundingRate": "-0.00025"},
    ]

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append((url, dict(params or {})))
        return _FakeResp(200, payload)

    monkeypatch.setattr(hd.requests, "get", fake_get)
    rows = hd.funding_history("BTCUSD", days=30, now=now)
    assert rows == [
        {"time": now - 9 * 3600, "rate": -0.00025},
        {"time": now - 3600, "rate": 0.0001},
    ]
    assert calls and calls[0][0] == hd.FUNDING_URL
    assert calls[0][1]["symbol"] == "BTCUSDT"
    assert calls[0][1]["startTime"] == (now - 30 * 86400) * 1000
    assert calls[0][1]["endTime"] == now * 1000
    cache_file = isolated_cache / "funding_BTCUSDT.json"
    assert cache_file.is_file()
    blob = json.loads(cache_file.read_text(encoding="utf-8"))
    assert blob["source"] == "binance_fapi:fundingRate"
    assert blob["pair"] == "BTCUSDT"

    calls.clear()
    rows2 = hd.funding_history("BTCUSD", days=30, now=now)
    assert rows2 == rows and calls == []
    rows3 = hd.funding_history("BTCUSD", days=30, allow_network=False, now=now)
    assert rows3 == rows


def test_funding_history_eth_mapping_and_non_crypto(isolated_cache, monkeypatch):
    now = _ts(2027, 1, 1, 12)
    calls = []

    def fake_get(url, params=None, timeout=None, headers=None):
        calls.append(dict(params or {}))
        return _FakeResp(200, [
            {"fundingTime": (now - 3600) * 1000, "fundingRate": "0.0002"},
        ])

    monkeypatch.setattr(hd.requests, "get", fake_get)
    rows = hd.funding_history("ETHUSD", days=7, now=now)
    assert rows == [{"time": now - 3600, "rate": 0.0002}]
    assert calls[0]["symbol"] == "ETHUSDT"
    calls.clear()
    for sym in ("EURUSD", "XAUUSD", "DAX", "GBPJPY", "UNKNOWN"):
        assert hd.funding_history(sym, days=7, now=now) == []
    assert calls == []


def test_funding_history_empty_response_and_http_error(isolated_cache, monkeypatch):
    now = _ts(2027, 1, 1, 12)
    monkeypatch.setattr(hd, "FUNDING_HTTP_ATTEMPTS", 1)
    monkeypatch.setattr(hd.requests, "get", lambda *a, **k: _FakeResp(200, []))
    assert hd.funding_history("BTCUSD", days=30, now=now) == []
    assert not (isolated_cache / "funding_BTCUSDT.json").exists()

    def boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(hd.requests, "get", boom)
    assert hd.funding_history("BTCUSD", days=30, now=now) == []
    monkeypatch.setattr(hd.requests, "get", lambda *a, **k: _FakeResp(500, {}))
    assert hd.funding_history("BTCUSD", days=30, now=now) == []


def test_funding_history_returns_cache_on_refresh_error(isolated_cache, monkeypatch):
    now = _ts(2027, 1, 1, 12)
    payload = [{"fundingTime": (now - 3600) * 1000, "fundingRate": "0.0001"}]
    monkeypatch.setattr(hd.requests, "get", lambda *a, **k: _FakeResp(200, payload))
    first = hd.funding_history("BTCUSD", days=7, now=now)
    assert len(first) == 1
    monkeypatch.setattr(hd, "FUNDING_HTTP_ATTEMPTS", 1)

    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(hd.requests, "get", boom)
    refreshed = hd.funding_history("BTCUSD", days=7, refresh=True, now=now)
    assert refreshed == first


# ── отчёт о покрытии ────────────────────────────────────────────────────────
def test_data_report_coverage(isolated_cache):
    start = _ts(2026, 1, 5, 0)
    rows = _h1_rows(start, 5)
    payload = {
        "schema": hd.CACHE_SCHEMA, "symbol": "EURUSD", "tf": "1h",
        "source": "test-src", "fetched_at": start + 5 * 3600, "rows": rows,
        "hygiene": {"removed_zero_range": 2, "missing_bars": 1, "max_gap_hours": 1.0},
    }
    isolated_cache.mkdir(parents=True, exist_ok=True)
    (isolated_cache / "EURUSD_1h.json").write_text(json.dumps(payload), encoding="utf-8")
    rep = hd.data_report()
    assert rep["cache_dir"] == str(isolated_cache)
    assert set(rep["timeframes"]) == {"15m", "1h", "4h", "1d"}
    assert set(rep["symbols"]) == set(SYMBOLS)
    eur = rep["symbols"]["EURUSD"]["1h"]
    assert eur["n"] == 5
    assert eur["start"] == "2026-01-05T00:00:00Z"
    assert eur["end"] == "2026-01-05T04:00:00Z"
    assert eur["source"] == "test-src"
    assert eur["cache"] is True
    assert eur["origin"] == "cache"
    assert eur["days"] == pytest.approx(4.0 / 24.0, abs=1e-3)
    assert eur["removed"]["removed_zero_range"] == 2
    assert eur["missing_bars"] == 1
    assert eur["max_gap_hours"] == 1.0
    assert eur["hygiene"]["removed_zero_range"] == 2
    assert rep["symbols"]["EURUSD"]["4h"]["n"] == 0
    assert rep["symbols"]["BTCUSD"]["1d"]["origin"] == "missing"
    assert rep["summary"]["1h"]["symbols_with_data"] == 1
    assert rep["summary"]["1h"]["total_bars"] == 5
    assert rep["summary"]["4h"]["symbols_with_data"] == 0
    assert rep["summary"]["4h"]["total_bars"] == 0
