"""Market Data Integrity Layer tests (P1-1 + P0-3 completion).

Deterministic, offline, no network. Covers: exact missing-slot detection,
multi-slot gaps, ATR-based jump flags, staleness, UTC boundaries,
FX weekend / index session calendars, crypto 24/7 cadence, provenance
passthrough in /api/chart, candle-output parity, paper reject policy,
flag-vs-reject semantics, and the 30m missing-base-timeframe guard.
"""

import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest
from fastapi import HTTPException

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.data.providers as providers  # noqa: E402
import liquidity_desk.webui as webui  # noqa: E402

H = 3600
# Tue 2023-11-14 22:00 UTC — arbitrary deterministic base.
BASE = 1_700_000_000


def hourly_bars(start_epoch, count, *, base_price=100.0, jitter=0.5):
    """Consecutive hourly bars with tight, jump-free ranges."""
    out = []
    for i in range(count):
        t = start_epoch + i * H
        o = base_price + (i % 3) * jitter
        c = o + 0.1
        out.append({"time": int(t), "open": round(o, 4), "high": round(c + 1, 4),
                    "low": round(min(o, c) - 1, 4), "close": round(c, 4)})
    return out


def check(candles, *, fetched_at, asset_class="crypto", policy="flag", **kw):
    return providers.integrity_check(
        candles, fetched_at=fetched_at, interval_seconds=H,
        asset_class=asset_class, policy=policy, **kw)


# ── missing slots ────────────────────────────────────────────────────────────

def test_missing_slot_detected_exactly_crypto_247():
    bars = hourly_bars(BASE, 10)
    victim = bars.pop(5)  # single missing slot
    rep = check(bars, fetched_at=BASE + 10 * H)
    assert rep["gap_count"] == 1
    assert rep["gaps"] == [{"time": victim["time"],
                            "after": bars[4]["time"],
                            "before": bars[5]["time"]}]


def test_three_consecutive_missing_slots_exact():
    bars = hourly_bars(BASE, 10)
    missing_times = [bars[i]["time"] for i in (4, 5, 6)]
    del bars[4:7]
    rep = check(bars, fetched_at=BASE + 10 * H)
    assert rep["gap_count"] == 3
    assert [g["time"] for g in rep["gaps"]] == missing_times


def test_gap_detection_skipped_for_unknown_calendar():
    bars = hourly_bars(BASE, 6)[::2]  # every other slot missing
    rep = check(bars, fetched_at=BASE + 6 * H, asset_class="unknown_thing")
    assert rep["gap_skipped_reason"] == "unknown_session_calendar"
    assert rep["gaps"] == [] and rep["gap_count"] == 0


# ── session calendars ────────────────────────────────────────────────────────

def test_fx_weekend_is_not_missing_and_boundary_slot_is():
    # Fri 2023-11-17 20:00 UTC; closed Fri 22:00 … Sun 22:00 (exclusive on the
    # reopen side): Sun 22:00 is the first expected slot again.
    fri = datetime(2023, 11, 17, 20, tzinfo=timezone.utc).timestamp()
    bars = [
        {"time": int(fri), "open": 100, "high": 101, "low": 99, "close": 100.1},
        {"time": int(fri + H), "open": 100.1, "high": 101, "low": 99,
         "close": 100.2},
        # Market reopens Sun 22:00; the Sun 22:00 slot is expected but absent;
        # the first present bar after closure is Sun 23:00 (fri + 51h).
        {"time": int(fri + 51 * H), "open": 100.2, "high": 101, "low": 99,
         "close": 100.3},
        {"time": int(fri + 52 * H), "open": 100.3, "high": 101, "low": 99,
         "close": 100.4},
    ]
    rep = check(bars, fetched_at=fri + 53 * H, asset_class="forex")
    assert rep["gap_count"] == 1
    assert rep["gaps"][0]["time"] == int(fri + 50 * H)  # Sun 22:00


def test_fx_weekend_full_closure_produces_no_gaps():
    fri = datetime(2023, 11, 17, 21, tzinfo=timezone.utc).timestamp()
    # Fri 21:00 → Sun 22:00 directly: no expected slot in between.
    bars = [
        {"time": int(fri), "open": 100, "high": 101, "low": 99, "close": 100.1},
        {"time": int(fri + 49 * H), "open": 100.1, "high": 101, "low": 99,
         "close": 100.2},
    ]
    rep = check(bars, fetched_at=fri + 50 * H, asset_class="forex")
    assert rep["gap_count"] == 0 and rep["gaps"] == []


def test_crypto_247_across_weekend_has_no_gaps():
    sat = datetime(2023, 11, 18, 12, tzinfo=timezone.utc).timestamp()
    bars = hourly_bars(int(sat), 40)  # spans the whole weekend, 24/7 cadence
    rep = check(bars, fetched_at=sat + 40 * H, asset_class="crypto")
    assert rep["gap_count"] == 0 and rep["gaps"] == []


def test_index_outside_trading_window_not_missing():
    # Fri 16:00 UTC (inside 06-18 window) → Fri 17:00 (inside) → Mon 06:00.
    fri = datetime(2023, 11, 17, 15, tzinfo=timezone.utc).timestamp()
    bars = [
        {"time": int(fri), "open": 100, "high": 101, "low": 99, "close": 100.1},
        {"time": int(fri + 64 * H), "open": 100.1, "high": 101, "low": 99,
         "close": 100.2},  # Mon 07:00 UTC
    ]
    rep = check(bars, fetched_at=fri + 65 * H, asset_class="index")
    # Expected-but-missing inside sessions: Fri 16:00, Fri 17:00, Mon 06:00.
    assert [g["time"] for g in rep["gaps"]] == [
        int(fri + H), int(fri + 2 * H), int(fri + 64 * H - H)]


# ── abnormal jumps (ATR baseline) ────────────────────────────────────────────

def test_jump_flag_detected_and_ohlc_untouched():
    bars = hourly_bars(BASE, 30)
    # Inject a close-to-close jump ~7x the tight ATR median baseline.
    bars[20]["close"] = bars[19]["close"] + 15.0
    bars[20]["high"] = bars[20]["close"] + 1
    bars[20]["low"] = bars[20]["open"] - 1
    # Parity snapshot taken AFTER injection: integrity must not modify OHLC.
    snapshot = [{k: v for k, v in b.items()} for b in bars]
    rep = check(bars, fetched_at=BASE + 30 * H)
    assert rep["jump_flags"], rep
    kinds = {f["kind"] for f in rep["jump_flags"]}
    assert "close_jump" in kinds
    # The injected jump and its reversion (return to normal close) both exceed
    # the threshold — legitimate close_jump pair at adjacent bars.
    assert {f["time"] for f in rep["jump_flags"]} <= {
        bars[20]["time"], bars[21]["time"]}
    assert any(f["time"] == bars[20]["time"] and f["kind"] == "close_jump"
               for f in rep["jump_flags"])
    # OHLC data must remain exactly as provided — flags only, no modification.
    assert bars == snapshot


def test_jump_skipped_when_insufficient_bars():
    bars = hourly_bars(BASE, 3)
    rep = check(bars, fetched_at=BASE + 3 * H)
    assert rep["jump_skipped_reason"] == "insufficient_bars_for_atr"
    assert rep["jump_flags"] == []


# ── staleness ────────────────────────────────────────────────────────────────

def test_stale_detected_and_threshold_boundary_respected():
    bars = hourly_bars(BASE, 10)
    last_closed = BASE + 9 * H  # last bar final: t + H <= fetched_at
    fresh_at = last_closed + H + 2 * H  # exactly 2x threshold after close
    assert check(bars, fetched_at=fresh_at)["stale"] is False
    assert check(bars, fetched_at=fresh_at + 1)["stale"] is True
    rep = check(bars, fetched_at=fresh_at + 1)
    assert "stale" in rep["stale_reason"]


def test_no_completed_bars_is_stale():
    bars = hourly_bars(BASE, 2)
    rep = check(bars, fetched_at=BASE + 0.5 * H)  # even first bar not final
    assert rep["stale"] is True
    assert rep["stale_reason"] == "no_completed_bars"


# ── UTC boundaries / determinism ─────────────────────────────────────────────

def test_utc_day_boundary_is_not_a_gap():
    # Bars across midnight UTC, hourly, continuous: no gaps expected.
    before = datetime(2023, 11, 14, 22, tzinfo=timezone.utc).timestamp()
    bars = hourly_bars(int(before), 6)  # crosses 00:00 UTC
    rep = check(bars, fetched_at=before + 6 * H, asset_class="crypto")
    assert rep["gap_count"] == 0


def test_deterministic_repeat_and_flag_vs_reject():
    bars = hourly_bars(BASE, 10)
    del bars[4]
    fetched_at = BASE + 10 * H
    r1 = check(bars, fetched_at=fetched_at, policy="flag")
    r2 = check(bars, fetched_at=fetched_at, policy="flag")
    assert r1 == r2  # deterministic
    assert r1["ok"] is True  # flag policy never rejects
    rej = check(bars, fetched_at=fetched_at, policy="reject")
    assert rej["ok"] is False
    assert "missing candles" in rej["reject_reason"]


def test_reject_policy_on_jump_and_stale():
    bars = hourly_bars(BASE, 30)
    bars[20]["close"] = bars[19]["close"] + 15.0
    rep = check(bars, fetched_at=BASE + 30 * H, policy="reject")
    assert rep["ok"] is False and "jumps" in rep["reject_reason"]
    stale = check(hourly_bars(BASE, 10),
                  fetched_at=BASE + 10 * H + 10 * H, policy="reject")
    assert stale["ok"] is False and stale["stale"] is True


# ── fetch() attachment + /api/chart passthrough ─────────────────────────────

def test_fetch_attaches_integrity_report(monkeypatch):
    bars = hourly_bars(BASE, 8)
    del bars[3]
    # Real pandas DataFrame: _validate_candles must accept it so the cascade
    # stops at twelvedata; other providers are neutralized (no network ever).
    frame = pd.DataFrame(bars).set_index(
        pd.to_datetime([b["time"] for b in bars], unit="s", utc=True))
    frame.attrs = {}
    monkeypatch.setattr(providers, "_real_key", lambda name: True)
    monkeypatch.setattr(providers, "twelvedata", lambda *a, **k: frame)
    monkeypatch.setattr(providers, "finnhub",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("off")))
    # fetch() imports Yahoo by its function name from strategy inside the call:
    import liquidity_desk.trading.strategy as strategy_mod
    monkeypatch.setattr(strategy_mod, "fetch_candles_yahoo",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("off")))
    monkeypatch.setattr(providers, "kraken", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("off")))
    df = providers.fetch("GBPJPY=X", "1h", "2mo")
    assert len(df) == 7  # cascade stopped at the stub, not at real network
    ig = df.attrs.get("integrity")
    assert isinstance(ig, dict)
    assert ig["gap_count"] == 1
    assert ig["policy"] == "flag"
    env = providers.provenance_envelope(df)
    assert env["provider"] == "twelvedata"  # provenance intact alongside


def test_chart_api_provenance_and_integrity_passthrough(monkeypatch, tmp_path):
    webui._chart_cache.clear()
    monkeypatch.setattr(webui, "CANDLE_DIR", tmp_path / "candles")
    bars = hourly_bars(BASE, 6)
    payload = {"symbol": "GBPJPY", "interval": "1h", "range": "2mo",
               "fetched_at": BASE + 6 * H,
               "provider": "kraken", "source_symbol": "ZGBPZJPY",
               "instrument_fidelity": "exact",
               "integrity": {"policy": "flag", "stale": False, "gap_count": 0,
                             "jump_flags": []},
               "candles": bars}
    monkeypatch.setattr(webui, "_candles_get",
                        lambda s, i, r: payload)
    out = webui.chart("GBPJPY", "1h", "2mo")
    # Candle list parity: identical objects, untouched.
    assert out["candles"] == bars
    assert out["provenance"]["provider"] == "kraken"
    assert out["provenance"]["fetched_at"] == BASE + 6 * H
    assert out["integrity"]["policy"] == "flag"


def test_missing_base_timeframe_30m_refuses_loudly(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("все источники GBPJPY 30m/2mo недоступны: yahoo: banned")
    monkeypatch.setattr(webui.providers, "fetch", boom)
    monkeypatch.setattr(webui, "CANDLE_DIR", tmp_path / "candles")  # no disk cache
    webui._chart_cache.clear()
    with pytest.raises(HTTPException) as exc:
        webui.chart("GBPJPY", "30m", "2mo")
    assert exc.value.status_code == 503
    assert "30m" in exc.value.detail and "refusing to substitute" in exc.value.detail
    # Other intervals keep the generic 502 (no data), not a fabricated fallback.
    with pytest.raises(HTTPException) as exc2:
        webui.chart("GBPJPY", "1h", "2mo")
    assert exc2.value.status_code == 502


# ── paper settlement reject policy ───────────────────────────────────────────

def _paper_cache(bars, fetched_at=None):
    return {"symbol": "GBPJPY", "interval": "1h",
            "fetched_at": fetched_at if fetched_at is not None else time.time(),
            "provider": "yahoo", "source_symbol": "GBPJPY=X",
            "instrument_fidelity": "exact", "candles": bars}


def test_paper_quality_rejects_gapped_data(monkeypatch):
    now = int(time.time())
    live = now // 3600 * 3600
    # Live bar + a completed bar with a missing hour in between.
    bars = [{"time": live - 2 * 3600, "open": 206, "high": 206.4,
             "low": 205.8, "close": 206.1},
            {"time": live, "open": 206.1, "high": 206.5,
             "low": 205.9, "close": 206.2}]
    q = webui._paper_data_quality("GBPJPY", _paper_cache(bars, fetched_at=now))
    assert q["ok"] is False
    assert "целостность данных" in q["reason"] and "missing candles" in q["reason"]


def test_paper_quality_passes_contiguous_fresh_data(monkeypatch):
    now = int(time.time())
    live = now // 3600 * 3600
    bars = [{"time": live - 2 * 3600, "open": 205.9, "high": 206.3,
             "low": 205.7, "close": 206.0},
            {"time": live - 3600, "open": 206, "high": 206.4,
             "low": 205.8, "close": 206.1}]  # chronological, contiguous
    q = webui._paper_data_quality("GBPJPY", _paper_cache(bars, fetched_at=now))
    assert q["ok"] is True, q
    assert q["integrity"]["stale"] is False
    assert q["integrity"]["gap_count"] == 0
