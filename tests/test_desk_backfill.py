"""desk backfill: исторические сигналы из реальных правил, идемпотентность, ramp stats."""
from __future__ import annotations

from datetime import datetime, timezone

from liquidity_desk.desk import backfill, journal, ramp, rulebook


def _ts(year, month, day, hour=0, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp())


def _m15_bars():
    """Синтетика: 30+ M15 баров вокруг 07:00 UTC с пробоем opening range."""
    start = _ts(2027, 1, 2, 2, 0)
    bars = []
    for i in range(20):
        t = start + i * 900
        bars.append({"time": t, "open": 100.0 + i * 0.02, "high": 100.2 + i * 0.02,
                     "low": 99.8 + i * 0.02, "close": 100.0 + i * 0.02, "volume": 100.0})
    # 07:00 range bar and breakout bar
    t0700 = _ts(2027, 1, 2, 7, 0)
    bars = [b for b in bars if b["time"] < t0700]
    bars += [
        {"time": t0700, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
         "volume": 120.0},
        {"time": t0700 + 900, "open": 100.0, "high": 102.0, "low": 99.5,
         "close": 101.5, "volume": 180.0},
        {"time": t0700 + 1800, "open": 101.5, "high": 105.0, "low": 101.0,
         "close": 104.0, "volume": 150.0},
        {"time": t0700 + 2700, "open": 104.0, "high": 107.0, "low": 103.5,
         "close": 106.0, "volume": 140.0},
    ]
    for i in range(1, 15):
        t = t0700 + 2700 + i * 900
        bars.append({"time": t, "open": 106.0, "high": 106.5, "low": 105.5,
                     "close": 106.0, "volume": 90.0})
    return bars


def _d1_bars():
    start = _ts(2026, 10, 1)
    bars = []
    for i in range(70):
        t = start + i * 86400
        close = 100.0 + i * 0.5
        bars.append({"time": t, "open": close - 0.1, "high": close + 0.2,
                     "low": close - 0.2, "close": close, "volume": 1000.0 + i})
    return bars


def test_generate_m15_signals_uses_existing_detector():
    bars = _m15_bars()
    signals, skipped = backfill.generate_m15_signals("XAUUSD", bars, ("orb_m15",))
    assert skipped == 0
    orb = [s for s in signals if s["rule_id"] == "orb_m15"]
    assert orb, "ORB M15 должен сгенерировать сигнал на пробое 07:00 UTC"
    sig = orb[0]
    assert sig["symbol"] == "XAUUSD" and sig["tf"] == "15m"
    assert sig["direction"] == "long"
    assert sig["source"] == "backtest"
    assert sig["known_at_utc"] == "2027-01-02T07:30:05Z"
    assert sig["entry"]["price"] == 101.5  # next open
    assert sig["invalidation"]["price"] == 99.0  # opposite side of range
    assert sig["targets"][0]["price"] == 106.5  # 2R
    assert sig["targets"][0]["r"] == 2.0
    assert sig["window_bars"] == 32
    facts = {f["label"]: f["value"] for f in sig["rationale"]["facts"]}
    assert "Уровень" in facts or "Range high" in facts
    assert "ATR(14)" in facts
    assert "Объём vs среднее" in facts


def test_generate_d1_signals_uses_donchian_breakout():
    bars = _d1_bars()
    signals, skipped = backfill.generate_d1_signals("BTCUSD", bars)
    assert signals, "D1 Donchian-20 должен сгенерировать исторические сигналы"
    sig = signals[0]
    assert sig["rule_id"] == "d1_breakout" and sig["tf"] == "1d"
    assert sig["window_bars"] == 20
    assert sig["known_at_utc"].endswith("Z")
    entry = sig["entry"]["price"]
    stop = sig["invalidation"]["price"]
    assert stop < entry  # long breakout above prior high
    target = sig["targets"][0]["price"]
    risk = entry - stop
    assert abs((target - entry) / risk - 4.0) < 1e-6
    assert {f["label"] for f in sig["rationale"]["facts"]} >= {"Стратегия", "ATR(14)"}


def test_backfill_signals_idempotent_and_graded_net(tmp_path):
    jpath = tmp_path / "desk_predictions.jsonl"
    bars_by_key = {("XAUUSD", "15m"): _m15_bars(), ("XAUUSD", "1d"): _d1_bars()}
    res = backfill.backfill_signals(
        symbols=["XAUUSD"], rules=("orb_m15", "d1_breakout"),
        bars_by_key=bars_by_key, journal_path=jpath, allow_network=False)
    assert res["created"] > 0 and res["closed"] > 0
    groups = {f"{g['rule_id']}:{g['symbol']}:{g['tf']}": g for g in res["groups"]}
    assert groups["orb_m15:XAUUSD:15m"]["closed"] >= 1
    assert groups["d1_breakout:XAUUSD:1d"]["closed"] >= 1
    assert res["skipped"].get("ETHUSD") is None or "ETHUSD" not in res["skipped"]

    sigs = journal.load_signals(jpath)
    assert sigs and all(s["source"] == "backtest" for s in sigs)
    orb = next(s for s in sigs if s["rule_id"] == "orb_m15")
    assert orb["status"] in ("closed_tp", "closed_sl", "closed_timeout")
    out = orb["outcome"]
    assert out["r"] is not None and out["gross_r"] is not None
    assert out["cost_r"] > 0 and out["costs_measured"] is False
    assert out["r"] == round(out["gross_r"] - out["cost_r"], 4)
    assert out["reason"] in ("tp", "sl", "timeout")
    assert orb["rationale"]["facts"]
    assert orb["stats"] is None or isinstance(orb["stats"], dict)

    lines_before = journal.count_lines(jpath)
    again = backfill.backfill_signals(
        symbols=["XAUUSD"], rules=("orb_m15", "d1_breakout"),
        bars_by_key=bars_by_key, journal_path=jpath, allow_network=False)
    assert again["created"] == 0
    assert journal.count_lines(jpath) == lines_before


def test_backfill_skips_unknown_symbol_and_missing_bars(tmp_path):
    jpath = tmp_path / "desk_predictions.jsonl"
    res = backfill.backfill_signals(
        symbols=["ETHUSD", "XAUUSD"], rules=("orb_m15",),
        bars_by_key={}, journal_path=jpath, allow_network=False)
    assert res["created"] == 0
    assert res["skipped"].get("ETHUSD")
    assert any(k.startswith("XAUUSD:15m") for k in res["skipped"])



def _raid_bars():
    day0 = _ts(2027, 1, 2, 0, 0)
    bars = []
    for k in range(28):
        hi = 101.0 if k % 2 == 0 else 100.6
        lo = 99.0 if k % 2 == 1 else 99.4
        bars.append({"time": day0 + k * 900, "open": 100.0, "high": hi,
                     "low": lo, "close": 100.0, "volume": 100.0})
    bars.append({"time": day0 + 7 * 3600, "open": 100.2, "high": 101.8,
                 "low": 100.1, "close": 100.6, "volume": 150.0})
    bars.append({"time": day0 + 7 * 3600 + 900, "open": 100.6, "high": 100.7,
                 "low": 98.5, "close": 98.8, "volume": 120.0})
    bars.append({"time": day0 + 7 * 3600 + 1800, "open": 98.8, "high": 99.0,
                 "low": 96.0, "close": 96.5, "volume": 120.0})
    for k in range(3, 10):
        bars.append({"time": day0 + 7 * 3600 + k * 900, "open": 96.5,
                     "high": 96.8, "low": 96.2, "close": 96.5, "volume": 100.0})
    return bars


def test_new_m15_rules_backfill_and_rulebook_metadata():
    for rule in ("session_extreme_raid", "equal_highs_lows_sweep", "vwap_reclaim"):
        assert rule in backfill.M15_RULES and rule in backfill.ALL_RULES
        assert rule in backfill.SETUP_NAMES and rule in backfill.MECHANISMS
        assert rule in backfill.RULE_SUMMARIES
    bars = _raid_bars()
    signals, skipped = backfill.generate_m15_signals(
        "BTCUSD", bars, ("session_extreme_raid",))
    assert skipped == 0 and signals
    sig = next(s for s in signals if s["rule_id"] == "session_extreme_raid")
    assert sig["window_bars"] == 20 and sig["tf"] == "15m"
    assert sig["direction"] == "short"
    assert sig["entry"]["price"] == 100.6
    assert sig["invalidation"]["price"] > 101.8
    assert sig["targets"][0]["r"] == 1.5
    facts = {f["label"]: f["value"] for f in sig["rationale"]["facts"]}
    assert {"Азия high", "Азия low", "Экстремум рейда"} <= set(facts)
    assert sig["rationale"]["mechanism"] and sig["rationale"]["rule_summary"]

    zero_vol = [dict(b, volume=0.0) for b in bars]
    vwap_sigs, vwap_skipped = backfill.generate_m15_signals(
        "EURUSD", zero_vol, ("vwap_reclaim",))
    assert vwap_sigs == [] and vwap_skipped == 0

    book = rulebook.get_rulebook([])
    by_id = {r["id"]: r for r in book["rules"]}
    for rid, window in (("session_extreme_raid", 20),
                        ("equal_highs_lows_sweep", 24),
                        ("vwap_reclaim", 24)):
        assert rid in by_id
        rule = by_id[rid]
        assert rule["window_bars"] == window and rule["tf"] == "15m"
        assert rule["status"] == "probation"
        assert rule["stats"]["n"] == 0 and rule["stats"]["verdict"] == "insufficient"


def test_backfill_new_rule_grades_and_updates_rulebook(tmp_path):
    jpath = tmp_path / "desk_predictions.jsonl"
    res = backfill.backfill_signals(
        symbols=["BTCUSD"], rules=("session_extreme_raid",),
        bars_by_key={("BTCUSD", "15m"): _raid_bars()},
        journal_path=jpath, allow_network=False)
    assert res["closed"] >= 1
    sigs = journal.load_signals(jpath)
    raid = [s for s in sigs if s["rule_id"] == "session_extreme_raid"]
    assert raid and all(s["status"] in ("closed_tp", "closed_sl", "closed_timeout")
                        for s in raid)
    book = rulebook.get_rulebook(sigs)
    rule = next(r for r in book["rules"] if r["id"] == "session_extreme_raid")
    assert rule["stats"]["n"] == len(raid)
    assert rule["stats"]["verdict"] in ("active", "probation", "no_edge", "insufficient")
    assert rule["status"] in ("active", "probation", "retired")


def test_ramp_stats_and_rulebook_positive_risk_pyramid(tmp_path):
    jpath = tmp_path / "desk_predictions.jsonl"
    bars_by_key = {("XAUUSD", "15m"): _m15_bars(), ("XAUUSD", "1d"): _d1_bars()}
    backfill.backfill_signals(
        symbols=["XAUUSD"], rules=("orb_m15", "d1_breakout"),
        bars_by_key=bars_by_key, journal_path=jpath, allow_network=False)
    sigs = journal.load_signals(jpath)
    stats = ramp.ramp_stats_from_signals(sigs, bars_by_key, allow_network=False)
    assert stats["n"] > 0 and stats["closed"] > 0
    for key in ("ramp_rate", "positive_risk_share", "avg_r", "max_dd_r",
                "worst_tail_r", "verdict", "caveat", "mode", "measured"):
        assert key in stats
    assert stats["mode"] == "research_replay"
    assert stats["measured"] is False
    assert stats["verdict"] in ("active", "probation", "no_edge", "insufficient")
    assert stats["caveat"]

    payload = ramp.build_ramp_payload(signals=sigs, bars_by_key=bars_by_key,
                                      include_stats=True)
    assert payload["stats"]["n"] == stats["n"]

    book = rulebook.get_rulebook(sigs, ramp_stats=stats)
    rule = next(r for r in book["rules"] if r["id"] == "positive_risk_pyramid")
    assert rule["status"] in ("active", "probation", "retired")
    assert rule["stats"]["n"] == stats["closed"]
    assert rule["stats"]["caveat"]
