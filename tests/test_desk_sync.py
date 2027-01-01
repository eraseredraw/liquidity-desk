"""desk sync: идемпотентный бэкфилл реальных источников + грейдинг."""
from __future__ import annotations

import json

from liquidity_desk.desk import journal, sync


def _write(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_sync_maps_real_ids_and_fields_idempotently(tmp_path):
    d1 = _write(tmp_path / "d1_signals.json", {"signals": [{
        "id": "BTCUSD_1798761600_long", "symbol": "BTCUSD", "direction": "long",
        "entry": 100.0, "sl": 90.0, "tp": 140.0, "rr": 4.0,
        "bar_time": 1798761600, "forecast_at": "2027-01-01T00:00:02+00:00",
        "conviction": 4, "status": "pending", "strategy": "d1_breakout",
    }]})
    mtf = _write(tmp_path / "mtf_signals.json", {"signals": [{
        "id": "EURUSD_1798761600_long_15m", "symbol": "EURUSD", "direction": "long",
        "entry": 1.1, "sl": 1.09, "tp": 1.12, "rr": 2.0, "model": "orb_m15",
        "timeframe": "15m", "bar_time": 1798761600,
        "forecast_at": "2027-01-01T00:15:02+00:00", "status": "hit",
        "outcome_r": 2.0,
    }]})
    slog = _write(tmp_path / "signals_log.json", {"signals": [{
        "id": "GBPUSD_2027-01-01_long", "symbol": "GBPUSD", "side": "long",
        "tier": "A", "setup": "base", "entry": 1.25, "sl": 1.24, "tp": 1.27,
        "rr": 2.0, "ts": "2027-01-01T03:00:00+00:00", "status": "open",
        "conviction": 3, "geometry_source": "engine",
    }, {
        "id": "XAUUSD_2027-01-01_long", "symbol": "XAUUSD", "side": "long",
        "tier": "C", "entry": None, "sl": None, "tp": None,
        "ts": "2027-01-01T03:00:00+00:00", "status": "not_measurable",
    }]})
    paper = _write(tmp_path / "paper_state.json", {
        "accounts": {"d1_breakout": {"orders": [{
            "id": "ord_closed", "symbol": "BTCUSD", "side": "buy",
            "entry": 100.0, "stop": 90.0, "tp": 140.0, "rr": 4.0, "lots": 0.01,
            "status": "closed", "opened_at": "2027-01-01T00:00:00+00:00",
            "closed_at": "2027-01-03T00:00:00+00:00", "exit": 140.0,
            "close_reason": "tp", "gross_r": 4.0, "closed_r": 3.95,
            "cost_r": 0.05, "costs_measured": False, "costs_source": "assumption",
            "mfe_r": 4.1, "mae_r": -0.3, "strategy": "d1_breakout",
            "strategy_version": "d1_breakout_v1", "max_hold_bars": 20,
            "max_hold_timeframe": "1d", "max_hold_from": 1798761600,
            "hypothesis": "Donchian breakout", "signal": {"bar_time": 1798761600},
        }]}}
    })
    jpath = tmp_path / "desk_predictions.jsonl"
    paths = {"d1": d1, "mtf": mtf, "signals_log": slog, "paper": paper}
    res = sync.sync_all(journal_path=jpath, paths=paths)
    assert res["sources"]["d1"]["created"] == 1
    assert res["sources"]["mtf"]["created"] == 1
    assert res["sources"]["signals_log"]["created"] == 1  # C без геометрии пропущен
    assert res["sources"]["paper"]["created"] == 1
    assert res["journal_signals"] == 4

    loaded = {s["id"]: s for s in journal.load_signals(jpath)}
    d1_sig = loaded["d1_BTCUSD_1798761600_long"]
    assert d1_sig["rule_id"] == "d1_breakout"
    assert d1_sig["known_at_utc"] == "2027-01-02T00:00:05Z"
    assert d1_sig["expires_at_utc"] == "2027-01-22T00:00:00Z"
    assert d1_sig["entry"]["price"] == 100.0
    assert d1_sig["invalidation"]["price"] == 90.0
    assert d1_sig["targets"][0]["price"] == 140.0
    assert d1_sig["status"] == "triggered"

    mtf_sig = loaded["mtf_EURUSD_1798761600_long_15m"]
    assert mtf_sig["rule_id"] == "orb_m15" and mtf_sig["tf"] == "15m"
    assert mtf_sig["known_at_utc"] == "2027-01-01T00:15:05Z"
    assert mtf_sig["outcome"] is None  # legacy gross R не переносится как факт

    slog_sig = loaded["siglog_GBPUSD_2027-01-01_long"]
    assert slog_sig["rule_id"] == "signals_log_a"
    assert slog_sig["tf"] == "1d"

    paper_sig = loaded["paper_d1_breakout_ord_closed"]
    assert paper_sig["status"] == "closed_tp"
    assert paper_sig["outcome"]["r"] == 3.95
    assert paper_sig["outcome"]["reason"] == "tp"
    assert paper_sig["outcome"]["gross_r"] == 4.0
    assert paper_sig["outcome"]["exit_price"] == 140.0
    assert paper_sig["source"] == "paper"

    again = sync.sync_all(journal_path=jpath, paths=paths)
    assert again["created"] == 0
    assert again["journal_signals"] == 4
    assert journal.count_lines(jpath) == 4


def test_sync_handles_missing_and_broken_sources(tmp_path):
    broken = tmp_path / "d1_signals.json"
    broken.write_text("{not json", encoding="utf-8")
    jpath = tmp_path / "desk_predictions.jsonl"
    res = sync.sync_all(journal_path=jpath, paths={
        "d1": broken, "mtf": tmp_path / "missing.json",
        "signals_log": tmp_path / "missing2.json", "paper": tmp_path / "missing3.json",
    })
    assert res["journal_signals"] == 0
    assert res["created"] == 0


def test_grade_open_closes_signal_from_bars(tmp_path):
    jpath = tmp_path / "desk_predictions.jsonl"
    sig = {
        "id": "sig_grade_me", "symbol": "BTCUSD", "tf": "15m", "direction": "long",
        "rule_id": "orb_m15", "status": "triggered", "window_bars": 3,
        "bar_time": 1798761600, "known_at_utc": "2027-01-01T00:15:05Z",
        "entry": {"price": 100.0, "zone": None},
        "invalidation": {"price": 90.0, "reason": "stop"},
        "targets": [{"price": 120.0, "label": "TP1", "r": 2.0}],
    }
    journal.record_signal(sig, path=jpath)
    base = 1798761600
    bars = [
        {"time": base + 900, "open": 100, "high": 105, "low": 99, "close": 104},
        {"time": base + 1800, "open": 104, "high": 122, "low": 103, "close": 118},
    ]
    res = sync.grade_open(journal_path=jpath, bars_by_key={("BTCUSD", "15m"): bars})
    assert res["graded"] == 1 and res["written"] == 1
    loaded = journal.get_signal("sig_grade_me", path=jpath)
    assert loaded["status"] == "closed_tp"
    assert loaded["outcome"]["r"] > 0
