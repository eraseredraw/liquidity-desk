"""ops/: скрипты эксплуатации, systemd-юниты, бэкап, watchdog и fallback-петля."""
from __future__ import annotations

import fcntl
import gzip
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
OPS = ROOT / "ops"

MAIN_SCRIPTS = (
    "run_desk.sh",
    "watchdog.sh",
    "watchdog_loop.sh",
    "scheduler_loop.sh",
    "backup_journal.sh",
    "backfill_weekly.sh",
    "install.sh",
)
UNIT_FILES = (
    "liquidity-desk.service",
    "liquidity-desk-watchdog.service",
    "liquidity-desk-watchdog.timer",
    "liquidity-desk-backup.service",
    "liquidity-desk-backup.timer",
    "liquidity-desk-backfill.service",
    "liquidity-desk-backfill.timer",
)


def _clean_env(**overrides):
    env = {
        k: v for k, v in os.environ.items()
        if not (k.startswith("LD_") and k not in ("LD_LIBRARY_PATH", "LD_PRELOAD"))
    }
    env.update({k: str(v) for k, v in overrides.items()})
    return env


def _run(cmd, env, timeout=30):
    return subprocess.run(
        cmd, env=env, capture_output=True, text=True, timeout=timeout, check=False)


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return True
    rest = stat.rsplit(") ", 1)[-1]
    return not rest.startswith("Z ")


def _wait_for(predicate, timeout=5.0, interval=0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def _line_count(path: Path):
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def _stop_proc(proc):
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def _kill_pidfile(pid_file: Path):
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return
    if _pid_alive(pid):
        try:
            os.kill(pid, 15)
        except OSError:
            return
        deadline = time.time() + 3
        while time.time() < deadline and _pid_alive(pid):
            time.sleep(0.05)
        if _pid_alive(pid):
            try:
                os.kill(pid, 9)
            except OSError:
                pass


def _spawn_fake_desk(cwd: Path, port: int):
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)",
         "-m", "liquidity_desk.desk_app"],
        cwd=str(cwd), env=_clean_env(LD_DESK_PORT=str(port)),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class _HealthHandler(BaseHTTPRequestHandler):
    status = 200
    payload = b'{"ok":true}'

    def do_GET(self):
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()
        self.wfile.write(self.payload)

    def log_message(self, *args):
        return


@contextmanager
def _health_server(port: int, *, ok: bool = True):
    handler = type("Health", (_HealthHandler,), {
        "status": 200 if ok else 503,
        "payload": b'{"ok":true}' if ok else b'{"ok":false}',
    })
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _write_stub(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)
    return path


def _make_python_stub(path: Path) -> Path:
    return _write_stub(path, (
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "with open(os.environ['STUB_CALLS'], 'a', encoding='utf-8') as fh:\n"
        "    fh.write(' '.join(sys.argv[1:]) + '\\n')\n"
        "raise SystemExit(int(os.environ.get('STUB_RC', '0')))\n"
    ))


def _make_sleeping_python_stub(path: Path) -> Path:
    return _write_stub(path, (
        f"#!{sys.executable}\n"
        "import os, time\n"
        "with open(os.environ['RUN_DESK_CALLS'], 'a', encoding='utf-8') as fh:\n"
        "    fh.write(f'{os.getpid()}\\n')\n"
        "time.sleep(120)\n"
    ))


def _make_run_desk_stub(root: Path) -> Path:
    return _write_stub(root / "ops" / "run_desk.sh", (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "root=\"$(cd \"$(dirname \"${BASH_SOURCE[0]}\")/..\" && pwd)\"\n"
        "echo run >> \"$WATCHDOG_RUN_CALLS\"\n"
        "cd \"$root\"\n"
        "setsid nohup \"${LD_PYTHON:-python3}\" -c 'import time; time.sleep(120)' "
        "-m liquidity_desk.desk_app >/dev/null 2>&1 < /dev/null &\n"
        "echo $! > \"$root/var/desk_app.pid\"\n"
    ))


def _watchdog_env(root: Path, var: Path, port: int, calls: Path, **extra):
    base = dict(
        LD_REPO_ROOT=str(root),
        LD_VAR_DIR=str(var),
        LD_DESK_PORT=str(port),
        LD_WATCHDOG_RUN_DESK=str(root / "ops" / "run_desk.sh"),
        LD_WATCHDOG_USE_SYSTEMD="0",
        LD_WATCHDOG_FAILS="3",
        LD_WATCHDOG_HEALTH_URL=f"http://127.0.0.1:{port}/api/desk/health",
        WATCHDOG_RUN_CALLS=str(calls),
        LD_PYTHON=sys.executable,
    )
    base.update(extra)
    return _clean_env(**base)


def test_ops_scripts_exist_executable_and_strict():
    for name in MAIN_SCRIPTS:
        path = OPS / name
        assert path.is_file(), f"нет ops/{name}"
        assert os.access(path, os.X_OK), f"ops/{name} не исполняемый"
        text = path.read_text(encoding="utf-8")
        assert text.startswith("#!/usr/bin/env bash"), name
        assert "set -euo pipefail" in text, name
        assert "pkill" not in text, f"{name}: нельзя pkill"
        assert "killall" not in text, f"{name}: нельзя killall"
    lib = OPS / "lib.sh"
    assert lib.is_file()
    assert "is_our_desk_pid" in lib.read_text(encoding="utf-8")
    assert (OPS / "scheduler.py").is_file()


def test_ops_bash_syntax_ok():
    scripts = sorted(OPS.glob("*.sh"))
    assert len(scripts) >= len(MAIN_SCRIPTS)
    for script in scripts:
        res = subprocess.run(
            ["bash", "-n", str(script)], capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"bash -n {script.name}: {res.stderr}"




def test_backup_journal_creates_gzip_rotates_and_skips_secrets(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    (root / "config").mkdir()
    journal = var / "desk_predictions.jsonl"
    journal.write_text('{"id":"a"}\n{"id":"b"}\n', encoding="utf-8")
    fwd = var / "desk_forward.json"
    fwd.write_text('{"runs": 1}', encoding="utf-8")
    replay = var / "desk_replay.json"
    replay.write_text('{"sessions": []}', encoding="utf-8")
    costs = root / "config" / "costs.json"
    costs.write_text('{"fx": 1}', encoding="utf-8")
    costs_m = root / "config" / "costs_measured.json"
    costs_m.write_text('{"crypto": 2}', encoding="utf-8")
    (root / "config" / "data_source.json").write_text(
        '{"telegram":{"token":"SECRET"}}', encoding="utf-8")
    (root / "config" / "alerts_config.json").write_text(
        '{"token":"SECRET"}', encoding="utf-8")

    backups = var / "backups"
    backups.mkdir()
    old = backups / "2025-12-01"
    old.mkdir()
    (old / "old.gz").write_bytes(b"old")
    recent = backups / "2026-12-30"
    recent.mkdir()
    (recent / "recent.gz").write_bytes(b"recent")
    now = time.time()
    os.utime(old, (now - 30 * 86400, now - 30 * 86400))
    os.utime(recent, (now - 2 * 86400, now - 2 * 86400))

    env = _clean_env(
        LD_REPO_ROOT=root, LD_VAR_DIR=var,
        LD_BACKUP_DATE="2027-01-01", LD_BACKUP_KEEP_DAYS="14",
    )
    res = _run([str(OPS / "backup_journal.sh")], env)
    assert res.returncode == 0, res.stderr

    target = backups / "2027-01-01"
    assert target.is_dir()
    expected = {
        "desk_predictions.jsonl.gz": journal,
        "desk_forward.json.gz": fwd,
        "desk_replay.json.gz": replay,
        "costs.json.gz": costs,
        "costs_measured.json.gz": costs_m,
    }
    for name, src in expected.items():
        gz = target / name
        assert gz.is_file(), name
        assert gzip.decompress(gz.read_bytes()) == src.read_bytes()
    names = {p.name for p in target.iterdir()}
    assert not any("data_source" in n or "alerts_config" in n for n in names)
    for item in target.iterdir():
        assert b"SECRET" not in item.read_bytes(), item.name
    assert not old.exists()
    assert recent.exists()

    res2 = _run([str(OPS / "backup_journal.sh")], env)
    assert res2.returncode == 0, res2.stderr
    assert gzip.decompress((target / "desk_predictions.jsonl.gz").read_bytes()) == (
        journal.read_bytes())
































def _load_scheduler():
    spec = importlib.util.spec_from_file_location(
        "ld_ops_scheduler", OPS / "scheduler.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _dt(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def _make_action_stub(path: Path, name: str, rc_env: str | None = None) -> Path:
    lines = [
        "#!/usr/bin/env bash",
        f"echo {name} >> \"$SCHED_CALLS\"",
        f"exit \"${{{rc_env}:-0}}\"" if rc_env else "exit 0",
    ]
    return _write_stub(path, "\n".join(lines) + "\n")


def _make_scheduler_stubs(root: Path):
    _make_action_stub(root / "ops" / "watchdog.sh", "watchdog")
    _make_action_stub(root / "ops" / "backup_journal.sh", "backup",
                      rc_env="STUB_BACKUP_RC")
    _make_action_stub(root / "ops" / "backfill_weekly.sh", "backfill",
                      rc_env="STUB_BACKFILL_RC")


def _sched_env(root: Path, var: Path, calls: Path, **extra):
    base = dict(
        LD_REPO_ROOT=str(root),
        LD_VAR_DIR=str(var),
        LD_SCHEDULER_WATCHDOG_CMD=str(root / "ops" / "watchdog.sh"),
        LD_SCHEDULER_BACKUP_CMD=str(root / "ops" / "backup_journal.sh"),
        LD_SCHEDULER_BACKFILL_CMD=str(root / "ops" / "backfill_weekly.sh"),
        SCHED_CALLS=str(calls),
        LD_SCHEDULER_RETRY_SEC="1800",
        LD_BACKUP_AT_UTC="03:15",
        LD_BACKFILL_AT_UTC="04:30",
    )
    base.update(extra)
    return _clean_env(**base)


def test_scheduler_backup_slot_and_retry():
    mod = _load_scheduler()
    assert not mod.backup_due({}, _dt(2027, 1, 1, 3, 14), "03:15", 1800)
    assert mod.backup_due({}, _dt(2027, 1, 1, 3, 15), "03:15", 1800)
    assert not mod.backup_due(
        {"last_backup_date": "2027-01-01"}, _dt(2027, 1, 1, 12, 0), "03:15", 1800)
    assert not mod.backup_due(
        {"last_backup_date": "2027-01-01"}, _dt(2027, 1, 2, 3, 14), "03:15", 1800)
    assert mod.backup_due(
        {"last_backup_date": "2027-01-01"}, _dt(2027, 1, 2, 3, 15), "03:15", 1800)
    failed = {"last_backup_attempt_utc": "2027-01-02T03:15:00Z"}
    assert not mod.backup_due(failed, _dt(2027, 1, 2, 3, 20), "03:15", 1800)
    assert mod.backup_due(failed, _dt(2027, 1, 2, 3, 45), "03:15", 1800)
    assert mod.parse_hhmm("25:99", "03:15").strftime("%H:%M") == "03:15"
