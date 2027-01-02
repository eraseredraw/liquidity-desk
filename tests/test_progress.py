"""Наблюдаемость CLI: progress/ETA, heartbeat, flush, hard timeout, http timeout."""
from __future__ import annotations

import ast
import io
import pathlib
import signal
import time

import pytest

from liquidity_desk.core import progress as pm


class _FlushStream(io.StringIO):
    def __init__(self):
        super().__init__()
        self.flushes = 0

    def flush(self):
        self.flushes += 1
        return super().flush()


def test_log_line_flushes_stream_and_file(tmp_path):
    stream = _FlushStream()
    path = tmp_path / "run.log"
    line = pm.log_line("[PROGRESS] x", stream=stream, log_path=path)
    assert stream.flushes >= 1
    assert stream.getvalue().strip().endswith("[PROGRESS] x")
    assert path.read_text(encoding="utf-8").strip() == line
    assert line.endswith("[PROGRESS] x")


def test_progress_elapsed_eta_and_flush():
    stream = _FlushStream()
    clock = {"now": 100.0}
    p = pm.Progress("unit", total=4, stream=stream, heartbeat_sec=0,
                    clock=lambda: clock["now"])
    p.start()
    clock["now"] = 102.0
    p.update("step one", done=1, total=4)
    out = stream.getvalue()
    assert "[PROGRESS] unit step=step one done=1/4 elapsed=2.0s eta=6.0s" in out
    assert stream.flushes >= 2
    p.update("step two", done=4, total=4)
    assert "done=4/4 elapsed=2.0s eta=0.0s" in stream.getvalue()
    p.stop()


def test_progress_advance_and_unknown_total():
    stream = _FlushStream()
    p = pm.Progress("unknown", stream=stream, heartbeat_sec=0)
    with p:
        p.advance("one")
    out = stream.getvalue()
    assert "step=one done=1/? elapsed=" in out
    assert "eta=—" in out
    assert "done" in out


def test_heartbeat_thread_logs_and_stops():
    stream = _FlushStream()
    with pm.Progress("hb", total=10, stream=stream, heartbeat_sec=0.02) as p:
        p.update("waiting", done=0, total=10)
        time.sleep(0.09)
    out = stream.getvalue()
    assert "[HEARTBEAT] alive, step=waiting, elapsed=" in out
    before = stream.getvalue()
    time.sleep(0.06)
    assert stream.getvalue() == before


def test_hard_timeout_raises_and_restores_timer():
    start = time.monotonic()
    with pytest.raises(pm.CycleTimeout):
        with pm.hard_timeout(0.05, label="unit"):
            time.sleep(1.0)
    assert time.monotonic() - start < 0.8
    assert signal.getitimer(signal.ITIMER_REAL)[0] == 0.0
    with pm.hard_timeout(0.05, label="fast"):
        pass
    assert signal.getitimer(signal.ITIMER_REAL)[0] == 0.0


def test_hard_timeout_noop_for_zero_or_none():
    with pm.hard_timeout(None):
        pass
    with pm.hard_timeout(0):
        pass


def test_timeout_env_overrides(monkeypatch):
    monkeypatch.setenv("LD_HTTP_TIMEOUT_SEC", "3.5")
    assert pm.http_timeout(15.0) == 3.5
    monkeypatch.setenv("LD_RUN_TIMEOUT_SEC", "12")
    assert pm.resolve_timeout(None, 1800) == 12
    assert pm.resolve_timeout(7, 1800) == 7
    monkeypatch.setenv("LD_BACKFILL_TIMEOUT_SEC", "99")
    assert pm.resolve_timeout(None, 1800,
                              env_names=("LD_BACKFILL_TIMEOUT_SEC",)) == 99
    monkeypatch.setenv("LD_PROGRESS_HEARTBEAT_SEC", "5")
    assert pm.heartbeat_interval() == 5
    monkeypatch.setenv("LD_HTTP_TIMEOUT_SEC", "bad")
    assert pm.http_timeout(15.0) == 15.0
    monkeypatch.setenv("LD_RUN_TIMEOUT_SEC", "-1")
    assert pm.resolve_timeout(None, 1800) == 1800


def test_every_requests_call_has_explicit_timeout():
    root = pathlib.Path(__file__).resolve().parents[1] / "liquidity_desk"
    verbs = {"get", "post", "put", "patch", "delete", "head", "request"}
    missing = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) \
                    and func.value.id == "requests" and func.attr in verbs:
                if "timeout" not in {kw.arg for kw in node.keywords}:
                    missing.append(f"{path.name}:{node.lineno}")
    assert missing == []
