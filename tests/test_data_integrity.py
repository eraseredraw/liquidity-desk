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
    # EST week (Nov 2023): NY 17:00 EST = 22:00 UTC. Fri 2023-11-17 20:00 UTC;
    # closed Fri 22:00 … Sun 22:00 (exclusive on the reopen side): Sun 22:00 is
    # the first expected slot again.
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


# ── FX session calendar: DST correctness (NY-anchored, zoneinfo) ─────────────

def test_fx_edt_summer_friday_close_and_sunday_open():
    # EDT (UTC-4): NY 17:00 = 21:00 UTC. Fri 2023-06-16: last expected slot is
    # Fri 20:00 UTC; Fri 21:00 is closure (must NOT be flagged as missing);
    # Sun 2023-06-18 21:00 UTC is the first expected slot of the new week.
    fri = datetime(2023, 6, 16, 19, tzinfo=timezone.utc).timestamp()
    bars = [
        {"time": int(fri), "open": 100, "high": 101, "low": 99, "close": 100.1},
        {"time": int(fri + H), "open": 100.1, "high": 101, "low": 99,
         "close": 100.2},  # Fri 20:00 UTC — last summer bar
        # Market reopens Sun 21:00 UTC (17:00 EDT); absent here, next present
        # bar is Sun 22:00 UTC.
        {"time": int(fri + 51 * H), "open": 100.2, "high": 101, "low": 99,
         "close": 100.3},
    ]
    rep = check(bars, fetched_at=fri + 52 * H, asset_class="forex")
    assert rep["gap_count"] == 1
    assert rep["gaps"][0]["time"] == int(fri + 50 * H)  # Sun 21:00 UTC


def test_fx_edt_summer_full_weekend_no_false_gap():
    # Summer weekend with contiguous session bars around the closure:
    # Fri 20:00 UTC (last EDT bar) directly followed by Sun 21:00 UTC (reopen)
    # must produce zero gaps — the old fixed-22:00-UTC calendar flagged the
    # Fri 21:00 UTC slot as a false missing candle.
    fri = datetime(2023, 6, 16, 20, tzinfo=timezone.utc).timestamp()
    bars = [
        {"time": int(fri), "open": 100, "high": 101, "low": 99, "close": 100.1},
        {"time": int(fri + 49 * H), "open": 100.1, "high": 101, "low": 99,
         "close": 100.2},  # Sun 21:00 UTC
        {"time": int(fri + 50 * H), "open": 100.2, "high": 101, "low": 99,
         "close": 100.3},
    ]
    rep = check(bars, fetched_at=fri + 51 * H, asset_class="forex")
    assert rep["gap_count"] == 0 and rep["gaps"] == []


def test_fx_us_dst_spring_transition_week():
    # US DST starts 2nd Sunday of March (2023-03-12): Fri 2023-03-10 is still
    # EST (close Fri 22:00 UTC), Fri 2023-03-17 is already EDT (close 21:00 UTC).
    # Fri 18:00 UTC is open in both regimes; bars end at the last realistic
    # hourly slot before each regime's NY-close.
    for fri_utc, n_bars in ((datetime(2023, 3, 10, 21,
                                        tzinfo=timezone.utc).timestamp(), 4),  # 18…21 UTC (EST)
                            (datetime(2023, 3, 17, 21,
                                      tzinfo=timezone.utc).timestamp(), 3)):  # 18…20 UTC (EDT)
        bars = hourly_bars(int(fri_utc - 3 * H), n_bars)
        rep = check(bars, fetched_at=fri_utc + H, asset_class="forex")
        # Closure begins at NY 17:00; slots at/after the close must not be gaps.
        assert rep["gap_count"] == 0, (fri_utc, rep["gaps"])


def test_fx_us_dst_fall_transition_week():
    # US DST ends 1st Sunday of November (2023-11-05): Fri 2023-11-03 is EDT
    # (close Fri 21:00 UTC), Fri 2023-11-10 is EST (close Fri 22:00 UTC).
    for fri_utc, n_bars in ((datetime(2023, 11, 3, 21,
                                      tzinfo=timezone.utc).timestamp(), 3),  # EDT
                            (datetime(2023, 11, 10, 21,
                                      tzinfo=timezone.utc).timestamp(), 4)):  # EST
        bars = hourly_bars(int(fri_utc - 3 * H), n_bars)
        rep = check(bars, fetched_at=fri_utc + H, asset_class="forex")
        assert rep["gap_count"] == 0, (fri_utc, rep["gaps"])


def test_fx_us_and_eu_dst_differ_ny_anchor_wins():
    # Weeks when US and EU DST differ: FX closes at NY 17:00 regardless of
    # European time.
    #   2023-03-24: US on EDT, EU still CET → close Fri 21:00 UTC.
    #   2023-10-27: EU already CET, US still EDT → close Fri 21:00 UTC.
    for fri_utc in (datetime(2023, 3, 24, 21, tzinfo=timezone.utc).timestamp(),
                    datetime(2023, 10, 27, 21, tzinfo=timezone.utc).timestamp()):
        bars = hourly_bars(int(fri_utc - 3 * H), 3)  # Fri 18:00…20:00 UTC (EDT)
        rep = check(bars, fetched_at=fri_utc + H, asset_class="forex")
        assert rep["gap_count"] == 0, (fri_utc, rep["gaps"])
        # And the slot after NY close is genuinely not expected:
        assert providers._slot_closed(fri_utc, "forex") is True


def test_fx_sunday_open_boundary_tracks_dst():
    # First expected Sunday slot: Sun 17:00 ET = 22:00 UTC (EST) / 21:00 UTC
    # (EDT). One hour before each boundary the market must be closed.
    est_sun = datetime(2023, 11, 19, 21, tzinfo=timezone.utc)
    edt_sun = datetime(2023, 6, 18, 20, tzinfo=timezone.utc)
    assert providers._slot_closed(est_sun.timestamp(), "forex") is True
    assert providers._slot_closed(edt_sun.timestamp(), "forex") is True
    assert providers._slot_closed(
        est_sun.timestamp() + H, "forex") is False  # Sun 22:00 UTC open
    assert providers._slot_closed(
        edt_sun.timestamp() + H, "forex") is False  # Sun 21:00 UTC open


def test_fx_friday_close_boundary_tracks_dst():
    # Last expected Friday slot: Fri 16:59 ET (21:00/22:00 UTC minus the bar);
    # Fri 17:00 ET itself is closure.
    assert providers._slot_closed(
        datetime(2023, 11, 17, 22, tzinfo=timezone.utc).timestamp(),
        "forex") is True  # Fri 17:00 EST
    assert providers._slot_closed(
        datetime(2023, 6, 16, 21, tzinfo=timezone.utc).timestamp(),
        "forex") is True  # Fri 17:00 EDT
    assert providers._slot_closed(
        datetime(2023, 6, 16, 20, tzinfo=timezone.utc).timestamp(),
        "forex") is False  # Fri 16:00 EDT — last expected hourly slot


def test_metal_weekend_reopen_tracks_dst():
    # CME metals reopen Sun 18:00 ET: 23:00 UTC in EST, 22:00 UTC in EDT.
    assert providers._slot_closed(
        datetime(2023, 11, 19, 22, tzinfo=timezone.utc).timestamp(),
        "metal") is True  # Sun 17:00 EST — still closed
    assert providers._slot_closed(
        datetime(2023, 11, 19, 23, tzinfo=timezone.utc).timestamp(),
        "metal") is False  # Sun 18:00 EST — reopened
    assert providers._slot_closed(
        datetime(2023, 6, 18, 21, tzinfo=timezone.utc).timestamp(),
        "metal") is True  # Sun 17:00 EDT — still closed
    assert providers._slot_closed(
        datetime(2023, 6, 18, 22, tzinfo=timezone.utc).timestamp(),
        "metal") is False  # Sun 18:00 EDT — reopened


def test_metal_daily_maintenance_hour_tracks_dst_and_is_metals_only():
    # CME metals daily maintenance: Mon–Thu 17:00–18:00 ET (Fri/Sun are
    # covered by the weekly close/reopen rules).
    # EST: Mon 2023-11-13 17:00 ET = 22:00 UTC.
    assert providers._slot_closed(
        datetime(2023, 11, 13, 22, tzinfo=timezone.utc).timestamp(),
        "metal") is True
    assert providers._slot_closed(
        datetime(2023, 11, 13, 21, tzinfo=timezone.utc).timestamp(),
        "metal") is False  # Mon 16:00 EST — open
    assert providers._slot_closed(
        datetime(2023, 11, 13, 23, tzinfo=timezone.utc).timestamp(),
        "metal") is False  # Mon 18:00 EST — reopened
    assert providers._slot_closed(
        datetime(2023, 11, 16, 22, tzinfo=timezone.utc).timestamp(),
        "metal") is True  # Thu 17:00 EST
    # EDT: Mon 2023-06-12 17:00 ET = 21:00 UTC.
    assert providers._slot_closed(
        datetime(2023, 6, 12, 21, tzinfo=timezone.utc).timestamp(),
        "metal") is True
    assert providers._slot_closed(
        datetime(2023, 6, 12, 20, tzinfo=timezone.utc).timestamp(),
        "metal") is False  # Mon 16:00 EDT — open
    assert providers._slot_closed(
        datetime(2023, 6, 12, 22, tzinfo=timezone.utc).timestamp(),
        "metal") is False  # Mon 18:00 EDT — reopened
    # Same weekday 17:00 ET slot for forex is a real trading hour, not closed.
    assert providers._slot_closed(
        datetime(2023, 11, 13, 22, tzinfo=timezone.utc).timestamp(),
        "forex") is False
    assert providers._slot_closed(
        datetime(2023, 6, 12, 21, tzinfo=timezone.utc).timestamp(),
        "forex") is False


def test_metal_integrity_skips_daily_maintenance_but_flags_real_gaps():
    # Mon 2023-11-13 15:00 UTC (10:00 EST) → Tue 04:00 UTC (23:00 EST).
    start = int(datetime(2023, 11, 13, 15, tzinfo=timezone.utc).timestamp())
    end = start + 13 * H
    maintenance = int(datetime(2023, 11, 13, 22, tzinfo=timezone.utc).timestamp())
    expected_missing = int(datetime(2023, 11, 13, 20, tzinfo=timezone.utc).timestamp())
    all_slots = list(range(start, end + H, H))
    bars = [
        {"time": t, "open": 100, "high": 101, "low": 99, "close": 100.1}
        for t in all_slots if t != maintenance
    ]
    # Missing 17:00 ET maintenance slot is not a gap.
    rep = check(bars, fetched_at=end + H, asset_class="metal")
    assert rep["gap_count"] == 0 and rep["gaps"] == []

    # A genuinely missing slot outside maintenance is still detected exactly.
    bars_with_gap = [b for b in bars if b["time"] != expected_missing]
    rep_gap = check(bars_with_gap, fetched_at=end + H, asset_class="metal")
    assert rep_gap["gap_count"] == 1
    assert rep_gap["gaps"][0]["time"] == expected_missing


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


def test_fetched_at_numeric_string_normalized_and_invalid_does_not_crash():
    bars = hourly_bars(BASE, 10)
    ok = check(bars, fetched_at=str(BASE + 10 * H))
    assert ok["stale"] is False and ok["future_count"] == 0
    bad = check(bars, fetched_at="not-a-timestamp")
    assert bad["future_skipped_reason"] == "invalid_fetch_time"
    assert bad["stale"] is True and bad["stale_reason"] == "invalid_fetch_time"
    assert check(bars, fetched_at=True)["stale_reason"] == "invalid_fetch_time"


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
               "normalized_symbol": "GBPJPY", "asset_class": "forex",
               "timeframe": "1h", "interval_seconds": H,
               "last_bar_final": True, "bar_open_semantics": True,
               "validation_status": "PASS",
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
    assert out["provenance"]["normalized_symbol"] == "GBPJPY"
    assert out["provenance"]["asset_class"] == "forex"
    assert out["provenance"]["timeframe"] == "1h"
    assert out["provenance"]["interval_seconds"] == H
    assert out["provenance"]["last_bar_final"] is True
    assert out["provenance"]["bar_open_semantics"] is True
    assert out["provenance"]["validation_status"] == "PASS"
    assert out["integrity"]["policy"] == "flag"


def test_candle_fetch_persists_full_provenance_envelope(monkeypatch, tmp_path):
    webui._chart_cache.clear()
    monkeypatch.setattr(webui, "CANDLE_DIR", tmp_path / "candles")
    bars = hourly_bars(BASE, 4)
    df = pd.DataFrame(bars).set_index(
        pd.to_datetime([bar["time"] for bar in bars], unit="s", utc=True))
    df.attrs.update({
        "provider": "kraken", "source_symbol": "ZGBPZJPY",
        "instrument_fidelity": "exact", "normalized_symbol": "GBPJPY",
        "asset_class": "forex", "timeframe": "1h", "interval_seconds": H,
        "fetched_at": BASE + 5 * H,
    })
    monkeypatch.setattr(webui.providers, "fetch", lambda *a, **k: df)
    payload = webui._candle_fetch("GBPJPY", "1h", "2mo")
    assert payload["normalized_symbol"] == "GBPJPY"
    assert payload["asset_class"] == "forex"
    assert payload["timeframe"] == "1h"
    assert payload["interval_seconds"] == H
    assert payload["bar_open_semantics"] is True
    assert payload["validation_status"] == "PASS"
    assert payload["last_bar_final"] is True
    assert payload["candles"][0]["time"] == BASE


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


def _paper_test_now():
    """Deterministic Wednesday H1 timestamp (FX open, no weekend calendar skip)."""
    return int(datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc).timestamp())


def test_paper_quality_rejects_gapped_data(monkeypatch):
    now = _paper_test_now()
    live = now // 3600 * 3600
    # Live bar + a completed bar with a missing hour in between.
    bars = [{"time": live - 2 * 3600, "open": 206, "high": 206.4,
             "low": 205.8, "close": 206.1},
            {"time": live, "open": 206.1, "high": 206.5,
             "low": 205.9, "close": 206.2}]
    q = webui._paper_data_quality("GBPJPY", _paper_cache(bars, fetched_at=now),
                                  now=now)
    assert q["ok"] is False
    assert "целостность данных" in q["reason"] and "missing candles" in q["reason"]


def test_paper_quality_passes_contiguous_fresh_data(monkeypatch):
    now = _paper_test_now()
    live = now // 3600 * 3600
    bars = [{"time": live - 2 * 3600, "open": 205.9, "high": 206.3,
             "low": 205.7, "close": 206.0},
            {"time": live - 3600, "open": 206, "high": 206.4,
             "low": 205.8, "close": 206.1}]  # chronological, contiguous
    q = webui._paper_data_quality("GBPJPY", _paper_cache(bars, fetched_at=now),
                                  now=now)
    assert q["ok"] is True, q
    assert q["integrity"]["stale"] is False
    assert q["integrity"]["gap_count"] == 0


# ── hardening: future timestamps, timezone mismatch, invalid OHLC ───────────

def test_future_timestamps_flagged_and_reject_fails_closed():
    bars = hourly_bars(BASE, 5)
    fetched_at = BASE + 3 * H + 100  # bar at BASE+4H is after the fetch instant
    snapshot = [dict(bar) for bar in bars]
    rep = check(bars, fetched_at=fetched_at)
    assert rep["future_count"] == 1
    assert rep["future_bars"] == [BASE + 4 * H]
    assert rep["ok"] is True  # policy flag reports without rejecting
    assert bars == snapshot  # never modified / dropped

    rejected = check(bars, fetched_at=fetched_at, policy="reject")
    assert rejected["ok"] is False
    assert "future timestamps" in rejected["reject_reason"]

    # An unclosed (live) bar whose open is <= fetched_at is not a future bar.
    live = check(hourly_bars(BASE, 4), fetched_at=BASE + 3 * H + 1800)
    assert live["future_count"] == 0 and live["future_bars"] == []

    # Without fetch time, future detection is skipped honestly.
    unknown = check(bars, fetched_at=None)
    assert unknown["future_skipped_reason"] == "unknown_fetch_time"


def test_timezone_mismatch_naive_rejected_and_aware_offsets_normalized():
    index = pd.to_datetime([BASE, BASE + H], unit="s", utc=True)
    utc_df = pd.DataFrame({
        "open": [100.0, 100.1], "high": [101.0, 101.1],
        "low": [99.0, 99.1], "close": [100.1, 100.2],
        "volume": [10.0, 10.0],
    }, index=index)
    msk_df = utc_df.copy()
    msk_df.index = msk_df.index.tz_convert("Europe/Moscow")

    # A timezone-naive index is rejected instead of silently assumed UTC.
    naive = utc_df.copy()
    naive.index = naive.index.tz_localize(None)
    with pytest.raises(providers.InvalidCandlesError, match="timezone-naive"):
        providers._validate_candles(naive, "fixture")

    # Aware non-UTC timestamps keep true UTC instants and identical reports.
    validated = providers._validate_candles(msk_df, "fixture")
    assert [int(ts.timestamp()) for ts in validated.index] == [BASE, BASE + H]
    attrs = {"fetched_at": BASE + 3 * H, "interval_seconds": H,
             "asset_class": "forex", "provider": "yahoo",
             "source_symbol": "GBPJPY=X", "normalized_symbol": "GBPJPY",
             "instrument_fidelity": "exact", "timeframe": "1h"}
    utc_df.attrs = dict(attrs)
    msk_df.attrs = dict(attrs)
    assert providers.integrity_report(utc_df) == providers.integrity_report(msk_df)
    env_utc = providers.provenance_envelope(utc_df)
    env_msk = providers.provenance_envelope(msk_df)
    assert env_msk == env_utc
    assert env_msk["last_bar_final"] is True

    # Mixed provider offset strings are normalized to the same UTC instants.
    rows = providers._df_from_rows([
        {"ts": "2023-11-14T22:00:00+03:00", "open": 1, "high": 1, "low": 1,
         "close": 1, "volume": 0},
        {"ts": "2023-11-14T20:00:00Z", "open": 1, "high": 1, "low": 1,
         "close": 1, "volume": 0},
    ])
    assert str(rows.index.tz) == "UTC"
    assert [ts.strftime("%H:%M") for ts in rows.index] == ["19:00", "20:00"]


def test_unclosed_candle_not_final_and_paper_quality_rejects_it():
    now = int(time.time())
    live = now // 3600 * 3600
    df = pd.DataFrame({
        "open": [205.9, 206.0], "high": [206.3, 206.4],
        "low": [205.7, 205.8], "close": [206.0, 206.1],
    }, index=pd.to_datetime([live - H, live], unit="s", utc=True))
    df.attrs.update({
        "provider": "yahoo", "source_symbol": "GBPJPY=X",
        "normalized_symbol": "GBPJPY", "asset_class": "forex",
        "instrument_fidelity": "exact", "timeframe": "1h",
        "interval_seconds": H, "fetched_at": now,
    })
    assert providers.provenance_envelope(df)["last_bar_final"] is False

    unclosed_only = [{"time": live, "open": 206.0, "high": 206.4,
                      "low": 205.8, "close": 206.1}]
    q = webui._paper_data_quality(
        "GBPJPY", _paper_cache(unclosed_only, fetched_at=now), now=now)
    assert q["ok"] is False
    assert "завершённой" in q["reason"]


def test_invalid_ohlc_rejected_by_provider_and_paper_quality():
    index = pd.to_datetime([BASE, BASE + H], unit="s", utc=True)
    bad_df = pd.DataFrame({
        "open": [100.0, 100.1], "high": [101.0, 100.0],
        "low": [99.0, 100.05], "close": [100.1, 100.2],
    }, index=index)
    with pytest.raises(providers.InvalidCandlesError, match="geometry"):
        providers._validate_candles(bad_df, "fixture")

    now = int(time.time())
    closed = now // 3600 * 3600 - H
    bars = [{"time": closed, "open": 206.0, "high": 206.4,
             "low": 207.0, "close": 206.2}]  # low above high
    q = webui._paper_data_quality(
        "GBPJPY", _paper_cache(bars, fetched_at=now), now=now)
    assert q["ok"] is False
    assert "геометрия" in q["reason"]


# ── provider failure and cross-source disagreement ──────────────────────────

def test_provider_failure_cascade_attaches_integrity_and_never_silent_empty(monkeypatch):
    providers._failures.clear()
    try:
        bars = hourly_bars(BASE, 8)
        del bars[3]  # deliberate single missing candle in fallback provider
        frame = pd.DataFrame(bars).set_index(
            pd.to_datetime([bar["time"] for bar in bars], unit="s", utc=True))
        frame.attrs = {}

        def broken(*_a, **_k):
            raise RuntimeError("provider down")

        def yahoo_good(*_a, **_k):
            return frame

        monkeypatch.setattr(providers, "_real_key", lambda name: True)
        monkeypatch.setattr(providers, "twelvedata", broken)
        monkeypatch.setattr(providers, "finnhub", broken)
        monkeypatch.setattr(providers, "kraken", broken)
        import liquidity_desk.trading.strategy as strategy_mod
        monkeypatch.setattr(strategy_mod, "fetch_candles_yahoo", yahoo_good)

        df = providers.fetch("EURUSD=X", "1h", "2mo")
        assert df.attrs["provider"] == "yahoo"
        assert df.attrs["integrity"]["gap_count"] == 1
        assert len(df) == 7

        # Every source failing raises; never a silent empty DataFrame.
        monkeypatch.setattr(strategy_mod, "fetch_candles_yahoo", broken)
        with pytest.raises(RuntimeError, match="все источники"):
            providers.fetch("EURUSD=X", "1h", "2mo")
    finally:
        providers._failures.clear()


def test_cross_source_disagreement_flags_price_and_fidelity_mismatch():
    left = hourly_bars(BASE, 6)
    right = [dict(bar) for bar in left]
    right[3]["close"] = round(right[3]["close"] * 1.02, 4)  # +2% > 0.5%
    right[3]["high"] = right[3]["close"] + 1.0
    payload_left = {"candles": left, "normalized_symbol": "GBPJPY",
                    "instrument_fidelity": "exact", "interval_seconds": H}
    payload_right = {"candles": right, "normalized_symbol": "GBPJPY",
                     "instrument_fidelity": "proxy", "interval_seconds": H}

    rep = providers.cross_source_check(
        {"yahoo": payload_left, "kraken": payload_right}, policy="flag")
    assert rep["status"] == "disagreement"
    assert rep["overlap_bars"] == 6
    assert rep["disagreement_count"] >= 1
    close_flags = [d for d in rep["disagreements"]
                   if d["field"] == "close" and d["time"] == right[3]["time"]]
    assert close_flags and close_flags[0]["sources"] == ["kraken", "yahoo"]
    assert close_flags[0]["diff_pct"] > 0.5
    assert rep["metadata_mismatch_count"] == 1
    assert rep["metadata_mismatches"][0]["key"] == "instrument_fidelity"
    assert rep["metadata_mismatches"][0]["values"] == ["proxy", "exact"]
    assert rep["ok"] is True  # flag reports without rejecting

    rejected = providers.cross_source_check(
        {"yahoo": payload_left, "kraken": payload_right}, policy="reject")
    assert rejected["ok"] is False
    assert "cross-source disagreement" in rejected["reject_reason"]


def test_cross_source_within_tolerance_and_fail_closed_edges():
    left = hourly_bars(BASE, 6)
    right = [dict(bar) for bar in left]
    right[2]["close"] = round(right[2]["close"] * 1.001, 4)  # 0.1% < 0.5%
    right[2]["high"] = right[2]["close"] + 1.0
    ok = providers.cross_source_check({"a": left, "b": right}, policy="reject")
    assert ok["status"] == "ok" and ok["ok"] is True
    assert ok["overlap_bars"] == 6 and ok["disagreement_count"] == 0
    assert ok["missing_by_source"] == {"a": 0, "b": 0}

    single = providers.cross_source_check({"a": left}, policy="reject")
    assert single["status"] == "insufficient_sources"
    assert single["ok"] is False and "at least 2" in single["reject_reason"]

    no_overlap = providers.cross_source_check(
        {"a": left, "b": hourly_bars(BASE + 6 * H, 4)}, policy="reject")
    assert no_overlap["status"] == "no_overlap"
    assert no_overlap["overlap_bars"] == 0 and no_overlap["ok"] is False

    malformed = providers.cross_source_check(
        {"a": left, "b": [{"time": BASE, "open": 1, "high": 0.5,
                           "low": 0.4, "close": 1}]},
        policy="reject")
    assert malformed["status"] == "malformed_sources"
    assert malformed["ok"] is False
    assert malformed["malformed_sources"] == ["b"]


def test_cross_source_accepts_dataframe_sources_and_flags_symbol_mismatch():
    bars = hourly_bars(BASE, 5)
    frame = pd.DataFrame(bars).set_index(
        pd.to_datetime([bar["time"] for bar in bars], unit="s", utc=True))
    frame.attrs = {"normalized_symbol": "GBPJPY",
                   "instrument_fidelity": "exact", "interval_seconds": H}
    other = frame.copy()
    other.attrs = {"normalized_symbol": "EURUSD",
                   "instrument_fidelity": "exact", "interval_seconds": H}
    rep = providers.cross_source_check(
        {"a": frame, "b": other}, policy="reject")
    assert rep["disagreement_count"] == 0
    assert rep["metadata_mismatch_count"] == 1
    assert rep["metadata_mismatches"][0]["key"] == "normalized_symbol"
    assert rep["metadata_mismatches"][0]["values"] == ["GBPJPY", "EURUSD"]
    assert rep["status"] == "disagreement" and rep["ok"] is False


# ── provider-specific Yahoo FX session cadence ──────────────────────────────

def test_yahoo_fx_calendar_matches_empirical_feed_without_weakening_gaps():
    """Yahoo FX H1 has no Sun 22:00/23:00 UTC bars in EST winter.

    The NY venue calendar stays authoritative for other providers; only
    Yahoo forex uses its empirical fixed-UTC cadence. Real missing slots
    inside the expected cadence are still detected exactly.
    """
    sun = datetime(2023, 11, 19, 21, tzinfo=timezone.utc).timestamp()
    bars = [
        {"time": int(sun), "open": 100.0, "high": 101.0, "low": 99.0,
         "close": 100.1},  # Sun 21:00 UTC (last Yahoo bar of the weekend)
        {"time": int(sun + 3 * H), "open": 100.1, "high": 101.0,
         "low": 99.0, "close": 100.2},  # Mon 00:00 UTC (reopen)
    ]
    default = check(bars, fetched_at=sun + 4 * H, asset_class="forex")
    yahoo = check(bars, fetched_at=sun + 4 * H, asset_class="forex",
                  provider="yahoo")
    assert default["calendar"] is None and default["gap_count"] == 2
    assert yahoo["calendar"] == "yahoo_fx" and yahoo["gap_count"] == 0

    # A real mid-week missing bar is still flagged under yahoo_fx.
    midweek = hourly_bars(BASE, 8)
    victim = midweek.pop(4)
    rep = check(midweek, fetched_at=BASE + 8 * H, asset_class="forex",
                provider="yahoo", policy="reject")
    assert rep["gap_count"] == 1
    assert rep["gaps"][0]["time"] == victim["time"]
    assert rep["ok"] is False and "missing candles" in rep["reject_reason"]


def test_integrity_report_inherits_provider_calendar_from_attrs():
    bars = hourly_bars(BASE, 6)
    frame = pd.DataFrame(bars).set_index(
        pd.to_datetime([bar["time"] for bar in bars], unit="s", utc=True))
    frame.attrs = {"provider": "yahoo", "asset_class": "forex",
                   "fetched_at": BASE + 6 * H, "interval_seconds": H}
    rep = providers.integrity_report(frame)
    assert rep["calendar"] == "yahoo_fx"
    assert rep["gap_count"] == 0


def test_expected_last_bar_start_uses_real_index_session_close():
    from datetime import datetime, timezone
    winter = int(datetime(2026, 1, 15, tzinfo=timezone.utc).timestamp())  # Thu
    summer = int(datetime(2026, 7, 15, tzinfo=timezone.utc).timestamp())  # Wed
    sat = int(datetime(2026, 1, 17, tzinfo=timezone.utc).timestamp())
    fri = int(datetime(2026, 1, 16, tzinfo=timezone.utc).timestamp())
    w = providers.expected_last_bar_start(winter, "index")
    s = providers.expected_last_bar_start(summer, "index")
    assert datetime.fromtimestamp(w, timezone.utc).hour == 16
    assert datetime.fromtimestamp(s, timezone.utc).hour == 15
    assert providers.expected_last_bar_start(sat, "index") is None
    fx_summer = providers.expected_last_bar_start(
        int(datetime(2026, 7, 17, tzinfo=timezone.utc).timestamp()),
        "forex", "yahoo_fx")
    fx_winter = providers.expected_last_bar_start(fri, "forex", "yahoo_fx")
    assert datetime.fromtimestamp(fx_summer, timezone.utc).hour == 21
    assert datetime.fromtimestamp(fx_winter, timezone.utc).hour == 22
    mon = int(datetime(2026, 1, 12, tzinfo=timezone.utc).timestamp())
    assert datetime.fromtimestamp(
        providers.expected_last_bar_start(mon, "forex", "yahoo_fx"),
        timezone.utc).hour == 23
