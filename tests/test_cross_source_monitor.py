"""Read-only cross-source discrepancy reporting over cached provider snapshots.

Deterministic, offline: no network calls, no candle mutation, no effect on
signals, data-quality gates, risk limits or order execution.
"""

import sys
import time
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.cross_source_monitor as csm  # noqa: E402
import liquidity_desk.data.providers as providers  # noqa: E402
import liquidity_desk.trading.paper_engine as pe  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402

H = 3600
BASE = 1_700_000_000


def _bars(start=BASE, count=6, price=100.0):
    return [{"time": int(start + i * H), "open": price, "high": price + 0.5,
             "low": price - 0.5, "close": price + 0.1}
            for i in range(count)]


def _payload(provider, bars, *, symbol="EURUSD", interval="1h", range_="2mo",
             fidelity="exact", **extra):
    out = {
        "symbol": symbol, "interval": interval, "range": range_,
        "provider": provider, "normalized_symbol": symbol,
        "instrument_fidelity": fidelity, "interval_seconds": H,
        "fetched_at": time.time(), "candles": list(bars),
    }
    out.update(extra)
    return out


def _frame(provider, bars, *, fidelity="exact"):
    index = pd.to_datetime([b["time"] for b in bars], unit="s", utc=True)
    frame = pd.DataFrame(bars).set_index(index)
    frame.attrs = {
        "provider": provider,
        "source_symbol": "EUR/USD",
        "normalized_symbol": "EURUSD",
        "instrument_fidelity": fidelity,
        "interval_seconds": H,
        "asset_class": "forex",
        "timeframe": "1h",
        "fetched_at": time.time(),
    }
    return frame


# ── pure monitor ────────────────────────────────────────────────────────────

def test_distinct_sources_dedups_provider_and_ignores_invalid():
    a = _payload("yahoo", _bars())
    b = _payload("yahoo", _bars(price=105.0))
    k = _payload("kraken", _bars())
    out = csm.distinct_sources([None, {}, {"provider": "none"}, a, b, k])
    assert sorted(out) == ["kraken", "yahoo"]
    assert out["yahoo"] is a  # first snapshot wins, no overwrite


def test_compare_groups_flags_price_and_fidelity_disagreement_without_mutation():
    left = _payload("yahoo", _bars(), fidelity="exact")
    right_bars = _bars()
    right_bars[2]["close"] = round(right_bars[2]["close"] * 1.02, 4)
    right_bars[2]["high"] = right_bars[2]["close"] + 1.0
    right = _payload("kraken", right_bars, fidelity="proxy")
    left_before = [dict(b) for b in left["candles"]]
    right_before = [dict(b) for b in right["candles"]]

    rep = csm.compare_groups({"EURUSD 1h 2mo": [left, right]}, now=1_700_100_000)
    assert rep["status"] == "disagreement"
    assert rep["groups_checked"] == 1 and rep["groups_skipped"] == 0
    assert rep["total_disagreements"] >= 1
    assert rep["total_metadata_mismatches"] == 1
    assert rep["groups"][0]["sources"] == ["kraken", "yahoo"]
    assert rep["groups"][0]["overlap_bars"] == 6
    assert rep["read_only"] is True
    assert rep["production_change_allowed"] is False
    assert rep["affects_signal_logic"] is False
    assert rep["affects_order_logic"] is False
    assert rep["checked_at"] == 1_700_100_000
    assert left["candles"] == left_before and right["candles"] == right_before


def test_compare_groups_within_tolerance_and_single_provider_are_honest():
    left = _payload("yahoo", _bars())
    right = _payload("kraken", _bars())
    right["candles"][2]["close"] = round(right["candles"][2]["close"] * 1.001, 4)
    right["candles"][2]["high"] = right["candles"][2]["close"] + 0.5

    ok = csm.compare_groups({"EURUSD 1h 2mo": [left, right]})
    assert ok["status"] == "ok"
    assert ok["total_disagreements"] == 0 and ok["total_metadata_mismatches"] == 0

    single = csm.compare_groups({"EURUSD 1h 2mo": [left]})
    assert single["status"] == "insufficient_sources"
    assert single["groups_checked"] == 0 and single["groups_skipped"] == 1
    assert single["skipped"][0]["sources"] == ["yahoo"]


def test_compare_groups_reports_malformed_sources_without_crashing():
    bad = _payload("kraken", [{"time": BASE, "open": 1, "high": 0.5,
                               "low": 0.4, "close": 1}])
    rep = csm.compare_groups({"EURUSD 1h 2mo": [_payload("yahoo", _bars()), bad]})
    assert rep["status"] == "malformed_sources"
    assert rep["groups"][0]["malformed_sources"] == ["kraken"]


# ── webui live-path wiring (cache only, no network) ─────────────────────────

def test_candle_fetch_preserves_previous_provider_alt_for_cross_source(monkeypatch, tmp_path):
    monkeypatch.setattr(webui, "CANDLE_DIR", tmp_path)
    monkeypatch.setattr(webui, "_chart_cache", {})
    monkeypatch.setattr(webui, "YAHOO_SYMBOLS", {"EURUSD": "EURUSD=X"})

    frames = {"kraken": _frame("kraken", _bars()),
              "yahoo": _frame("yahoo", _bars(price=101.0))}
    state = {"yahoo_down": True}

    def fake_fetch(*_a, **kw):
        if kw.get("prefer") == "yahoo":
            if state["yahoo_down"]:
                raise RuntimeError("yahoo down")
            return frames["yahoo"]
        return frames["kraken"]

    monkeypatch.setattr(providers, "fetch", fake_fetch)

    # First fetch: Yahoo down → Kraken primary. Second: Yahoo recovers →
    # Kraken snapshot preserved as alt.
    first = webui._candle_fetch("EURUSD", "1h", "2mo")
    assert first["provider"] == "kraken"
    state["yahoo_down"] = False
    primary = webui._candle_fetch("EURUSD", "1h", "2mo")
    assert primary["provider"] == "yahoo"

    alt_path = webui._candle_alt_path("EURUSD", "1h", "2mo")
    assert alt_path.is_file()
    groups = webui._cross_source_groups()
    assert len(groups) == 1
    assert set(csm.distinct_sources(next(iter(groups.values())))) == {"kraken", "yahoo"}

    rep = webui._cross_source_report(symbol="EURUSD", interval="1h")
    assert rep["groups_checked"] == 1
    assert rep["total_disagreements"] >= 4  # ~1% price difference > 0.5%
    assert rep["read_only"] is True
    api_rep = webui.cross_source_data(symbol="EURUSD", interval="1h")
    assert {k: v for k, v in api_rep.items() if k != "checked_at"} == {
        k: v for k, v in rep.items() if k != "checked_at"}

    # Third fetch from the same Yahoo provider must not clobber the Kraken alt.
    third = webui._candle_fetch("EURUSD", "1h", "2mo")
    webui._chart_cache[("EURUSD", "1h", "2mo")] = (time.time(), third)
    assert len(webui._cross_source_groups()) == 1  # no disk/memory double count
    assert set(csm.distinct_sources(
        next(iter(webui._cross_source_groups().values())))) == {"kraken", "yahoo"}


def test_paper_tick_includes_readonly_cross_source_without_changing_gate(monkeypatch, tmp_path):
    monkeypatch.setattr(pe, "STATE", tmp_path / "paper_state.json")
    monkeypatch.delenv(pe.PAPER_AUTO_ENV, raising=False)
    monkeypatch.setattr(webui, "PAPER_SAMPLES_PATH", tmp_path / "paper_samples.jsonl")
    monkeypatch.setattr(webui, "_last_paper_tick",
                        {"at": 0.0, "error": None, "ticked": 0, "sample_error": None})
    monkeypatch.setattr(webui, "YAHOO_SYMBOLS", {"EURUSD": "EURUSD=X"})
    monkeypatch.setattr(webui, "_paper_prices", lambda: {"EURUSD": {"price": 100.0}})
    monkeypatch.setattr(pe, "mark_to_bars", lambda *a, **kw: {
        "ok": True, "touched": 0, "filled": 0, "expired": 0,
        "equity": 100000.0, "open": 0, "equity_updated": True})
    monkeypatch.setattr(webui, "_candles_peek", lambda *_a, **kw: None)
    monkeypatch.setattr(webui, "_cross_source_report",
                        lambda: csm.compare_groups({"EURUSD 1h 2mo": []}))

    result = webui.paper_tick()
    assert result["ok"] is True
    assert result["auto_lifecycle"]["enabled"] is False
    assert result["cross_source"]["status"] == "insufficient_sources"
    assert result["cross_source"]["affects_order_logic"] is False
    assert result["cross_source"]["affects_signal_logic"] is False
