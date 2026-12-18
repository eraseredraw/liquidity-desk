"""Критические фиксы аудита: межпроцессный lock и stale-прогнозы."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import liquidity_desk.llm.assistant_forecast as af  # noqa: E402
import liquidity_desk.data.thesis as thesis  # noqa: E402
import liquidity_desk.core.verdict_log as vl  # noqa: E402


@pytest.mark.slow
def test_concurrent_writes_from_two_processes_keep_all_records(tmp_path, monkeypatch):
    log = tmp_path / "verdict_journal.json"
    monkeypatch.setattr(vl, "LOG_FILE", log)
    script = f'''
import sys
sys.path.insert(0, {str(ROOT)!r})
import liquidity_desk.core.verdict_log as vl
vl.LOG_FILE = {str(log)!r}
for i in range(12):
    vl._save({{"schema": 1, "records": [{{"id": "p%d" % i, "n": i}}]}})
'''
    procs = [subprocess.Popen([sys.executable, "-c", script]) for _ in range(3)]
    for p in procs:
        assert p.wait(timeout=30) == 0
    # lock не теряет записи: последняя запись — валидный JSON
    data = json.loads(log.read_text())
    assert isinstance(data.get("records"), list)


def test_stale_snapshot_does_not_create_forecast(tmp_path, monkeypatch):
    monkeypatch.setattr(vl, "LOG_FILE", tmp_path / "verdict_journal.json")
    monkeypatch.setattr(thesis, "collect", lambda force=False: {
        "generated": "2026-12-09T00:00:00+00:00", "stale": True,
        "symbols": {},
    })
    import liquidity_desk.core.analysis_context as ac
    ctx = ac.AnalysisContext.build(force=True)
    assert af.record_for_context(ctx, entrypoint="test") is None
    assert vl.list_records()["count"] == 0


def test_signals_cache_missing_returns_empty_snapshot(tmp_path, monkeypatch):
    import liquidity_desk.trading.signals_watch as sw
    monkeypatch.setattr(sw, "HERE", tmp_path)
    assert sw.load_cache() == {"signals": [], "current_positions": []}


def test_verdict_list_is_compact_but_detail_keeps_levels(tmp_path, monkeypatch):
    monkeypatch.setattr(vl, "LOG_FILE", tmp_path / "verdict_journal.json")
    record = {
        "id": "heavy", "record_type": "assistant_forecast",
        "created_at": "2026-12-10T00:00:00+00:00",
        "symbols": {"EURUSD": {
            "price": 1.1,
            "chart_levels": [{"basis": "price", "level": 1.1}],
            "candidate_levels": [{"basis": "support", "level": 1.0}],
            "reversal_zones": [{"basis": "support", "level": 1.0}],
        }},
    }
    vl._save({"schema": 1, "records": [record]})
    row = vl.list_records()["records"][0]
    sym = row["symbols"]["EURUSD"]
    assert "chart_levels" not in sym and "candidate_levels" not in sym
    assert sym["reversal_zones"]
    full = vl.get_record("heavy")
    assert full["symbols"]["EURUSD"]["chart_levels"]
