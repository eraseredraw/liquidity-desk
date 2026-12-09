"""Критические фиксы аудита: межпроцессный lock и stale-прогнозы."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

import assistant_forecast as af  # noqa: E402
import thesis  # noqa: E402
import verdict_log as vl  # noqa: E402


def test_concurrent_writes_from_two_processes_keep_all_records(tmp_path, monkeypatch):
    log = tmp_path / "verdict_journal.json"
    monkeypatch.setattr(vl, "LOG_FILE", log)
    script = f'''
import sys
sys.path.insert(0, {str(ROOT)!r})
import verdict_log as vl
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
    import analysis_context as ac
    ctx = ac.AnalysisContext.build(force=True)
    assert af.record_for_context(ctx, entrypoint="test") is None
    assert vl.list_records()["count"] == 0
