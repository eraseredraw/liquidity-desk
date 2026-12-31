"""Static portability and syntax checks for service scripts."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = [
    "scripts/_common.sh",
    "scripts/restart_webui.sh",
    "scripts/restart_sentinel.sh",
    "scripts/restart_alerts.sh",
    "scripts/restart_bot.sh",
    "scripts/watchdog_services.sh",
]


def test_service_scripts_are_portable_and_syntax_valid():
    for rel in SCRIPTS:
        path = ROOT / rel
        assert path.is_file(), rel
        text = path.read_text(encoding="utf-8")
        assert "/root/work/liquidity-desk" not in text, rel
        if rel != "scripts/_common.sh":
            assert "_common.sh" in text, rel
    bash = shutil.which("bash")
    assert bash, "bash is required for service scripts"
    for rel in SCRIPTS:
        proc = subprocess.run([bash, "-n", str(ROOT / rel)], capture_output=True, text=True)
        assert proc.returncode == 0, f"{rel}: {proc.stderr}"


def test_common_helper_resolves_repo_root_and_python(tmp_path):
    bash = shutil.which("bash")
    assert bash
    env = dict(os.environ, LD_PYTHON=sys.executable, LD_LOG_DIR=str(tmp_path / "logs"))
    proc = subprocess.run(
        [bash, "-c", 'source scripts/_common.sh; printf "%s\\n%s\\n%s\\n%s\\n" '
                     '"$ROOT" "$PYTHON" "$LOG_DIR" "$PORT"'],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.strip().splitlines()
    assert Path(lines[0]) == ROOT
    assert Path(lines[1]).exists()
    assert Path(lines[2]) == tmp_path / "logs"
    assert lines[3] == "8000"


def test_doctor_json_reports_honest_readiness_without_network():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/doctor.py"), "--json", "--port", "9"],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["manual_paper_ready"] is True
    assert data["live_trading_ready"] is False
    ids = {c["id"] for c in data["checks"]}
    assert {"python", "dependencies", "configs", "costs", "gates", "server"} <= ids
    assert data["f9"] == "NO-GO" and data["f9b"] == "NO-GO"
    assert data["costs_measured"] is False
    assert any("measured=false" in item for item in data["live_blockers"])
    assert any("broker/live" in item for item in data["live_blockers"])
