"""CLI-интеграция наблюдаемости: progress/heartbeat/таймауты для трёх скриптов."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from liquidity_desk.desk import backfill, forward, hypotheses as hyp


def test_backfill_main_progress_and_json(monkeypatch, capsys):
    monkeypatch.setenv("LD_PROGRESS_HEARTBEAT_SEC", "0")

    def fake_run_backfill(*, symbols=None, rules=None, allow_network=None,
                          progress=None, **kw):
        assert progress is not None
        progress.update("backfill BTCUSD:15m", done=1, total=2)
        progress.update("backfill BTCUSD:1d", done=2, total=2)
        return {"created": 0}

    monkeypatch.setattr(backfill, "run_backfill", fake_run_backfill)
    rc = backfill.main(["--offline"])
    assert rc == 0
    out = capsys.readouterr()
    assert json.loads(out.out) == {"created": 0}
    assert "[PROGRESS] backfill step=backfill BTCUSD:15m done=1/2" in out.err
    assert "eta=" in out.err


def test_backfill_main_hard_timeout(monkeypatch, capsys):
    monkeypatch.setenv("LD_PROGRESS_HEARTBEAT_SEC", "0")

    def slow(**kw):
        time.sleep(5)
        return {}

    monkeypatch.setattr(backfill, "run_backfill", slow)
    start = time.monotonic()
    rc = backfill.main(["--offline", "--timeout", "0.1"])
    assert rc == 124
    assert time.monotonic() - start < 2.0
    out = capsys.readouterr()
    assert json.loads(out.out)["error"] == "timeout"
    assert "[TIMEOUT]" in out.err


def test_hypotheses_run_progress_and_timeout(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LD_PROGRESS_HEARTBEAT_SEC", "0")

    def fake_run_registry(*args, progress=None, **kw):
        progress.update("run h1", done=1, total=1)
        return {"store": {"schema_version": "hypotheses_v1", "hypotheses": []},
                "counts": {"total": 0}}

    monkeypatch.setattr(hyp, "run_registry", fake_run_registry)
    rc = hyp.main(["run", "--registry", str(tmp_path), "--offline", "--json",
                   "--store", str(tmp_path / "s.json")])
    assert rc == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["schema_version"] == "hypotheses_v1"
    assert "[PROGRESS] hypotheses.run step=run h1 done=1/1" in out.err

    def slow(*args, **kw):
        time.sleep(5)
        return {}

    monkeypatch.setattr(hyp, "run_registry", slow)
    rc = hyp.main(["run", "--registry", str(tmp_path), "--offline", "--timeout", "0.1",
                   "--store", str(tmp_path / "s.json")])
    assert rc == 124
    out = capsys.readouterr()
    assert json.loads(out.out)["error"] == "timeout"
    assert "[TIMEOUT]" in out.err


def test_forward_main_tick_progress_heartbeat_and_timeout(monkeypatch, capsys):
    monkeypatch.setenv("LD_PROGRESS_HEARTBEAT_SEC", "0.02")

    def fake_tick(*, allow_network=True, progress=None):
        progress.update("scan BTCUSD", done=1, total=2)
        time.sleep(0.08)
        return {"scanned": 1, "created": 0}

    monkeypatch.setattr(forward, "tick", fake_tick)
    rc = forward.main(["--tick", "--offline", "--timeout", "2"])
    assert rc == 0
    out = capsys.readouterr()
    assert json.loads(out.out)["scanned"] == 1
    assert "[PROGRESS] forward.tick step=scan BTCUSD done=1/2" in out.err
    assert "[HEARTBEAT] alive, step=scan BTCUSD, elapsed=" in out.err

    monkeypatch.setenv("LD_PROGRESS_HEARTBEAT_SEC", "0")

    def slow(*, allow_network=True, progress=None):
        time.sleep(5)
        return {}

    monkeypatch.setattr(forward, "tick", slow)
    rc = forward.main(["--tick", "--offline", "--timeout", "0.1"])
    assert rc == 124
    out = capsys.readouterr()
    assert json.loads(out.out)["error"] == "timeout"
    assert "[TIMEOUT]" in out.err


def test_forward_tick_emits_progress_steps(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_DESK_JOURNAL", str(tmp_path / "desk_predictions.jsonl"))
    monkeypatch.setenv("LD_DESK_FORWARD_STATE", str(tmp_path / "forward.json"))
    monkeypatch.setenv("LD_DESK_FORWARD_DAILY", str(tmp_path / "forward_daily.json"))
    monkeypatch.setenv("LD_DESK_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("LD_DESK_REPLAY", str(tmp_path / "replay.json"))
    monkeypatch.setenv("LD_DESK_REPLAY_JOURNAL", str(tmp_path / "replay_journal.jsonl"))
    monkeypatch.setenv("LD_PAPER_STATE", str(tmp_path / "paper_state.json"))
    monkeypatch.setenv("LD_AGENT_EVENTS", str(tmp_path / "agent_events.jsonl"))
    monkeypatch.setenv("LD_D1_SIGNALS", str(tmp_path / "d1.json"))
    monkeypatch.setenv("LD_MTF_SIGNALS", str(tmp_path / "mtf.json"))
    monkeypatch.setenv("LD_SIGNALS_LOG", str(tmp_path / "signals_log.json"))
    monkeypatch.setenv("LD_DESK_HYP_FORWARD", str(tmp_path / "hyp_forward.json"))
    monkeypatch.setenv("LD_DESK_HYP_FORWARD_JOURNAL", str(tmp_path / "hyp_forward.jsonl"))
    (tmp_path / "settings.json").write_text(json.dumps({
        "watchlist": ["BTCUSD"], "timeframes": ["15m", "1d"], "locale": "ru",
    }), encoding="utf-8")
    monkeypatch.setattr(forward, "_closed_bar_snapshot",
                        lambda syms, now_dt: {"BTCUSD": {"15m": 1, "1d": 2}})
    monkeypatch.setattr(forward, "_scan_symbol",
                        lambda symbol, now_dt, run_id, **kw: [])
    monkeypatch.setattr(forward.sync_mod, "sync_all", lambda **kw: {"created": 0})
    monkeypatch.setattr(forward.sync_mod, "grade_open", lambda **kw: {"graded": 0})
    monkeypatch.setattr(forward.experiments_mod, "tick", lambda *a, **kw: {
        "scanned": 0, "created": 0, "graded": 0, "open": 0,
        "skipped_reasons": {}, "errors": []})
    monkeypatch.setattr(forward.notify_mod, "process_signals",
                        lambda *a, **kw: {"sent": 0, "dry_run": 0, "closed": 0,
                                          "failed": 0, "skipped": 0})
    from liquidity_desk.desk import hypotheses as hyp_mod
    monkeypatch.setattr(hyp_mod, "tick_forward", lambda *a, **kw: {
        "promoted": 0, "scanned": 0, "created": 0, "updated": 0, "graded": 0,
        "n_open": 0, "n_closed": 0, "stats": {}, "errors": []})

    class Rec:
        def __init__(self):
            self.calls = []

        def update(self, step, **kw):
            self.calls.append((step, kw))

    rec = Rec()
    res = forward.tick(now=datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc),
                       allow_network=False, symbols=["BTCUSD"], progress=rec)
    assert res["errors"] == []
    steps = [s for s, _ in rec.calls]
    assert "load_state" in steps and "scan BTCUSD" in steps and "alerts" in steps
    assert all(kw.get("total") for _, kw in rec.calls)
