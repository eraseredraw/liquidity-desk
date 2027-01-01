"""Idle-CPU: фоновые refresh/sync/grade/forward — дешёвые no-op при неизменных данных."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from liquidity_desk.desk import context, forward, journal, sync


def _write(path: Path, payload) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _d1_source(path: Path, sid: str = "BTCUSD_1798761600_long") -> Path:
    return _write(path, {"signals": [{
        "id": sid, "symbol": "BTCUSD", "direction": "long",
        "entry": 100.0, "sl": 90.0, "tp": 140.0, "rr": 4.0,
        "bar_time": 1798761600, "forecast_at": "2027-01-01T00:00:02+00:00",
        "conviction": 4, "status": "pending", "strategy": "d1_breakout",
    }]})


def test_refresh_symbol_skips_network_when_cache_fresh(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    base = int(now.timestamp()) - 3600
    bars = [{"time": base + i * 900, "open": 100.0, "high": 101.0,
             "low": 99.0, "close": 100.0, "volume": 10.0} for i in range(10)]
    payload = {"symbol": "BTCUSD", "tf": "15m", "provider": "yahoo",
               "fetched_at": now.timestamp(), "bars": bars}
    (cache / "BTCUSD_15m.json").write_text(json.dumps(payload), encoding="utf-8")
    calls = []

    def fake_fetch(symbol, tf="15m", *, fetcher=None, now=None, cache_base=None):
        calls.append((symbol, tf))
        return {"bars": bars, "fetched_at": 1.0, "provider": "fake", "tf": tf}

    monkeypatch.setattr(context, "fetch_bars", fake_fetch)
    res = context.refresh_symbol("BTCUSD", timeframes=("15m",), now=now,
                                 cache_base=cache)
    assert res == {"15m": True}
    assert calls == []

    stale = dict(payload, fetched_at=1.0)
    (cache / "BTCUSD_15m.json").write_text(json.dumps(stale), encoding="utf-8")
    context.refresh_symbol("BTCUSD", timeframes=("15m",), now=now,
                           cache_base=cache)
    assert calls == [("BTCUSD", "15m")]

    calls.clear()
    context.refresh_symbol("BTCUSD", timeframes=("15m",), now=now,
                           cache_base=cache, force=True)
    assert calls == [("BTCUSD", "15m")]


def test_sync_all_noop_when_sources_unchanged(tmp_path, monkeypatch):
    d1 = _d1_source(tmp_path / "d1_signals.json")
    jpath = tmp_path / "desk_predictions.jsonl"
    paths = {"d1": d1, "mtf": tmp_path / "missing_mtf.json",
             "signals_log": tmp_path / "missing_log.json",
             "paper": tmp_path / "missing_paper.json"}
    first = sync.sync_all(journal_path=jpath, paths=paths)
    assert first["created"] == 1
    assert first["journal_signals"] == 1

    orig_collect = sync.collect_signals
    orig_record = journal.record_signal

    def boom_collect(*a, **kw):
        raise AssertionError("collect_signals called on unchanged sources")

    def boom_record(*a, **kw):
        raise AssertionError("record_signal called on unchanged sources")

    monkeypatch.setattr(sync, "collect_signals", boom_collect)
    monkeypatch.setattr(journal, "record_signal", boom_record)
    again = sync.sync_all(journal_path=jpath, paths=paths)
    assert again["skipped"] == "sources_unchanged"
    assert again["created"] == 0 and again["updated"] == 0
    assert again["journal_signals"] == 1
    assert again["journal_lines"] == 1
    assert again["sources"]["d1"]["created"] == 0

    monkeypatch.setattr(sync, "collect_signals", orig_collect)
    monkeypatch.setattr(journal, "record_signal", orig_record)
    time.sleep(0.002)
    _d1_source(d1, sid="BTCUSD_1798761601_long")
    changed = sync.sync_all(journal_path=jpath, paths=paths)
    assert changed["created"] == 1
    assert "skipped" not in changed

    jpath.unlink()
    restored = sync.sync_all(journal_path=jpath, paths=paths)
    assert "skipped" not in restored
    assert restored["created"] == 1


def test_grade_open_noop_when_journal_and_bars_unchanged(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(cache))
    jpath = tmp_path / "desk_predictions.jsonl"
    base = 1798761600
    sig = {
        "id": "sig_idle_grade", "symbol": "BTCUSD", "tf": "15m",
        "direction": "long", "rule_id": "orb_m15", "status": "triggered",
        "window_bars": 3, "bar_time": base,
        "known_at_utc": "2027-01-01T00:15:05Z",
        "entry": {"price": 100.0, "zone": None},
        "invalidation": {"price": 90.0, "reason": "stop"},
        "targets": [{"price": 120.0, "label": "TP1", "r": 2.0}],
    }
    journal.record_signal(sig, path=jpath)
    bars = [{"time": base + 900, "open": 100.0, "high": 101.0,
             "low": 99.0, "close": 100.0, "volume": 10.0}]
    cache_file = cache / "BTCUSD_15m.json"
    cache_file.write_text(json.dumps({
        "symbol": "BTCUSD", "tf": "15m", "provider": "yahoo",
        "fetched_at": time.time(), "bars": bars,
    }), encoding="utf-8")

    first = sync.grade_open(journal_path=jpath, allow_network=False)
    assert first["checked"] == 1 and first["graded"] == 0
    assert "skipped" not in first

    orig_grade = sync.grade_signals

    def boom_grade(*a, **kw):
        raise AssertionError("grade_signals called on unchanged bars")

    monkeypatch.setattr(sync, "grade_signals", boom_grade)
    again = sync.grade_open(journal_path=jpath, allow_network=False)
    assert again["skipped"] == "unchanged"
    assert again["checked"] == 1 and again["graded"] == 0

    monkeypatch.setattr(sync, "grade_signals", orig_grade)
    bars2 = bars + [{"time": base + 1800, "open": 100.0, "high": 122.0,
                     "low": 99.0, "close": 118.0, "volume": 10.0}]
    cache_file.write_text(json.dumps({
        "symbol": "BTCUSD", "tf": "15m", "provider": "yahoo",
        "fetched_at": time.time() + 1, "bars": bars2,
    }), encoding="utf-8")
    changed = sync.grade_open(journal_path=jpath, allow_network=False)
    assert changed["graded"] == 1 and changed["written"] == 1
    assert "skipped" not in changed

    # все сигналы закрыты → no_open без чтения баров
    final = sync.grade_open(journal_path=jpath, allow_network=False)
    assert final["skipped"] == "no_open" and final["checked"] == 0


def _write_bars(cache: Path, symbol: str, tf: str, bars: list, fetched_at: float):
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{symbol}_{tf}.json").write_text(json.dumps({
        "symbol": symbol, "tf": tf, "provider": "yahoo",
        "fetched_at": fetched_at, "bars": bars,
    }), encoding="utf-8")


@pytest.fixture
def idle_forward_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "desk_predictions.jsonl"))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "desk_settings.json"))
    monkeypatch.setenv("LD_DESK_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LD_DESK_BG", "0")
    monkeypatch.setenv("LD_DESK_FORWARD", "0")
    monkeypatch.setenv("LD_DESK_NETWORK", "0")
    monkeypatch.setenv("LD_DESK_REPLAY", str(tmp_path / "desk_replay.json"))
    monkeypatch.setenv("LD_DESK_REPLAY_JOURNAL", str(tmp_path / "replay_journal.jsonl"))
    monkeypatch.setenv("LD_DESK_FORWARD_STATE", str(tmp_path / "forward.json"))
    monkeypatch.setenv("LD_DESK_FORWARD_DAILY", str(tmp_path / "forward_daily.json"))
    monkeypatch.delenv("LD_DESK_FORWARD_INTERVAL_SEC", raising=False)
    monkeypatch.setenv("LD_DESK_FORWARD_SYMBOLS", "BTCUSD")
    monkeypatch.setenv("LD_PAPER_STATE", str(tmp_path / "paper_state.json"))
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "agent_events.jsonl"))
    monkeypatch.setenv("LD_D1_SIGNALS", str(tmp_path / "d1_signals.json"))
    monkeypatch.setenv("LD_MTF_SIGNALS", str(tmp_path / "mtf_signals.json"))
    monkeypatch.setenv("LD_SIGNALS_LOG", str(tmp_path / "signals_log.json"))
    now = datetime(2027, 1, 2, 6, 0, tzinfo=timezone.utc)
    cache = tmp_path / "cache"
    # 15m: последний закрытый бар 05:30 UTC (следующий закроется в 06:15:05)
    base15 = int(datetime(2027, 1, 2, 4, 0, tzinfo=timezone.utc).timestamp())
    bars15 = []
    for i in range(7):
        t = base15 + i * 900
        bars15.append({"time": t, "open": 100.0, "high": 101.0, "low": 99.0,
                       "close": 100.0, "volume": 10.0})
    _write_bars(cache, "BTCUSD", "15m", bars15, now.timestamp())
    start = int(datetime(2026, 10, 4, tzinfo=timezone.utc).timestamp())
    bars1d = []
    for i in range(90):
        t = start + i * 86400
        if i < 89:
            o, c, h, l = 100.0, 100.0, 101.0, 99.0
        else:
            o, c, h, l = 100.0, 130.0, 131.0, 99.0
        bars1d.append({"time": t, "open": o, "high": h, "low": l,
                       "close": c, "volume": 100.0 + i})
    _write_bars(cache, "BTCUSD", "1d", bars1d, now.timestamp())
    return {"now": now, "tmp": tmp_path, "cache": cache,
            "bars15": bars15, "bars1d": bars1d}


def test_forward_tick_noop_without_new_closed_bar(idle_forward_env, monkeypatch):
    env = idle_forward_env
    assert forward.DEFAULT_INTERVAL == 300.0
    assert forward.load_state()["interval_sec"] == 300.0
    first = forward.tick(now=env["now"], allow_network=True, symbols=["BTCUSD"])
    assert first["scanned"] == 1
    assert first["created"] >= 1
    assert "skipped" not in first

    calls = []
    orig_refresh = context.refresh_symbol

    def spy_refresh(*a, **kw):
        calls.append((a, kw))
        return orig_refresh(*a, **kw)

    def boom_scan(*a, **kw):
        raise AssertionError("_scan_symbol called without new closed bar")

    def boom_sync(*a, **kw):
        raise AssertionError("sync_all called without new closed bar")

    monkeypatch.setattr(context, "refresh_symbol", spy_refresh)
    monkeypatch.setattr(forward, "_scan_symbol", boom_scan)
    monkeypatch.setattr(sync, "sync_all", boom_sync)
    second = forward.tick(now=env["now"], allow_network=True, symbols=["BTCUSD"])
    assert second["skipped"] == "no_new_bar"
    assert second["scanned"] == 0 and second["created"] == 0
    assert second["graded"] == 0
    assert calls == []
    assert forward.load_state()["last_tick_utc"] == second["ran_at_utc"]

    # новый закрытый 15m бар → скан снова выполняется
    monkeypatch.setattr(forward, "_scan_symbol", lambda *a, **kw: [])
    monkeypatch.setattr(sync, "sync_all", lambda *a, **kw: {"created": 0})
    monkeypatch.setattr(sync, "grade_open", lambda *a, **kw: {"graded": 0})
    later = env["now"].replace(minute=16, second=0)
    bars = env["bars15"] + [{"time": env["bars15"][-1]["time"] + 900,
                             "open": 100.0, "high": 101.0, "low": 99.0,
                             "close": 100.0, "volume": 10.0}]
    _write_bars(env["cache"], "BTCUSD", "15m", bars, later.timestamp())
    third = forward.tick(now=later, allow_network=True, symbols=["BTCUSD"])
    assert "skipped" not in third
    assert third["scanned"] == 1
