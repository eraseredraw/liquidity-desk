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


def test_systemd_units_present_and_configured():
    for name in UNIT_FILES:
        assert (OPS / name).is_file(), f"нет ops/{name}"

    desk = (OPS / "liquidity-desk.service").read_text(encoding="utf-8")
    assert "Restart=always" in desk
    assert "RestartSec=5" in desk
    assert "WorkingDirectory=" in desk
    assert any(
        line.startswith("ExecStart=") and line.endswith("ops/run_desk.sh")
        for line in desk.splitlines())
    assert "Environment=LD_DESK_FOREGROUND=1" in desk

    wd_svc = (OPS / "liquidity-desk-watchdog.service").read_text(encoding="utf-8")
    assert "ExecStart=" in wd_svc and "ops/watchdog.sh" in wd_svc
    wd_timer = (OPS / "liquidity-desk-watchdog.timer").read_text(encoding="utf-8")
    assert "OnUnitActiveSec=2min" in wd_timer
    assert "Unit=liquidity-desk-watchdog.service" in wd_timer

    bk_svc = (OPS / "liquidity-desk-backup.service").read_text(encoding="utf-8")
    assert "ops/backup_journal.sh" in bk_svc
    bk_timer = (OPS / "liquidity-desk-backup.timer").read_text(encoding="utf-8")
    assert "OnCalendar=" in bk_timer and "03:15:00" in bk_timer
    assert "Persistent=true" in bk_timer

    bf_svc = (OPS / "liquidity-desk-backfill.service").read_text(encoding="utf-8")
    assert "ops/backfill_weekly.sh" in bf_svc
    bf_timer = (OPS / "liquidity-desk-backfill.timer").read_text(encoding="utf-8")
    assert "OnCalendar=" in bf_timer and "Sun 04:30:00" in bf_timer
    assert "Persistent=true" in bf_timer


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


def test_backup_journal_missing_files_is_ok(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    (root / "config").mkdir()
    backups = var / "backups"
    old = backups / "2025-11-01"
    old.mkdir(parents=True)
    now = time.time()
    os.utime(old, (now - 40 * 86400, now - 40 * 86400))

    env = _clean_env(LD_REPO_ROOT=root, LD_VAR_DIR=var, LD_BACKUP_DATE="2027-01-02")
    res = _run([str(OPS / "backup_journal.sh")], env)
    assert res.returncode == 0, res.stderr
    assert not (backups / "2027-01-02").exists()
    assert not old.exists()
    log = (var / "logs" / "backup.log").read_text(encoding="utf-8")
    assert "нечего бэкапить" in log


def test_backfill_weekly_copies_journal_and_logs(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    journal = var / "desk_predictions.jsonl"
    journal.write_text('{"id":"a"}\n{"id":"b"}\n', encoding="utf-8")
    stub = _make_python_stub(tmp_path / "fake_python")
    calls = tmp_path / "calls.log"
    env = _clean_env(
        LD_REPO_ROOT=root, LD_VAR_DIR=var, LD_PYTHON=stub,
        STUB_CALLS=str(calls), STUB_RC="0",
    )
    res = _run([str(OPS / "backfill_weekly.sh"), "--offline"], env)
    assert res.returncode == 0, res.stderr
    assert calls.read_text(encoding="utf-8").strip() == (
        "-m liquidity_desk.desk.backfill --offline")
    pre_dir = var / "backups" / "pre_backfill"
    copies = sorted(pre_dir.glob("desk_predictions.*.jsonl.gz"))
    assert len(copies) == 1
    assert gzip.decompress(copies[0].read_bytes()) == journal.read_bytes()
    log = (var / "logs" / "backfill.log").read_text(encoding="utf-8")
    assert "копия журнала перед бэкфиллом" in log
    assert "старт бэкфилла" in log
    assert "бэкфилл завершён успешно" in log

    env_fail = dict(env, STUB_RC="3")
    res_fail = _run([str(OPS / "backfill_weekly.sh")], env_fail)
    assert res_fail.returncode == 3
    log = (var / "logs" / "backfill.log").read_text(encoding="utf-8")
    assert "бэкфилл завершился с кодом 3" in log


def test_backfill_weekly_without_journal_is_ok(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    stub = _make_python_stub(tmp_path / "fake_python")
    calls = tmp_path / "calls.log"
    env = _clean_env(
        LD_REPO_ROOT=root, LD_VAR_DIR=var, LD_PYTHON=stub,
        STUB_CALLS=str(calls), STUB_RC="0",
    )
    res = _run([str(OPS / "backfill_weekly.sh")], env)
    assert res.returncode == 0, res.stderr
    log = (var / "logs" / "backfill.log").read_text(encoding="utf-8")
    assert "журнал ещё не создан" in log


def test_run_desk_launches_once_and_is_idempotent(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    calls = tmp_path / "calls.log"
    stub = _make_sleeping_python_stub(tmp_path / "fake_python")
    port = _free_port()
    env = _clean_env(
        LD_REPO_ROOT=root, LD_VAR_DIR=var, LD_PYTHON=stub,
        RUN_DESK_CALLS=str(calls), LD_DESK_PORT=str(port),
    )
    try:
        res = _run([str(OPS / "run_desk.sh")], env)
        assert res.returncode == 0, res.stderr
        pid_file = var / "desk_app.pid"
        assert pid_file.is_file()
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        assert _pid_alive(pid)
        assert _wait_for(lambda: _line_count(calls) == 1)
        log = (var / "desk_app.log").read_text(encoding="utf-8")
        assert "запущен desk_app" in log

        res2 = _run([str(OPS / "run_desk.sh")], env)
        assert res2.returncode == 0, res2.stderr
        assert len(calls.read_text(encoding="utf-8").splitlines()) == 1
        log = (var / "desk_app.log").read_text(encoding="utf-8")
        assert "уже запущен" in log
    finally:
        _kill_pidfile(var / "desk_app.pid")


def test_run_desk_does_not_adopt_foreign_process(tmp_path):
    root = tmp_path / "repo"
    var = root / "var"
    var.mkdir(parents=True)
    other = tmp_path / "other"
    other.mkdir()
    port = _free_port()
    foreign = _spawn_fake_desk(other, port)
    calls = tmp_path / "calls.log"
    stub = _make_sleeping_python_stub(tmp_path / "fake_python")
    (var / "desk_app.pid").write_text(f"{foreign.pid}\n", encoding="utf-8")
    env = _clean_env(
        LD_REPO_ROOT=root, LD_VAR_DIR=var, LD_PYTHON=stub,
        RUN_DESK_CALLS=str(calls), LD_DESK_PORT=str(port),
    )
    try:
        res = _run([str(OPS / "run_desk.sh")], env)
        assert res.returncode == 0, res.stderr
        assert foreign.poll() is None, "чужой процесс не должен останавливаться"
        assert _wait_for(lambda: _line_count(calls) == 1)
        own_pid = int((var / "desk_app.pid").read_text(encoding="utf-8").strip())
        assert own_pid != foreign.pid
    finally:
        _stop_proc(foreign)
        _kill_pidfile(var / "desk_app.pid")


def test_run_desk_ignores_shell_mentioning_module(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    calls = tmp_path / "calls.log"
    stub = _make_sleeping_python_stub(tmp_path / "fake_python")
    port = _free_port()
    shell = subprocess.Popen(
        ["/bin/bash", "-lc", "sleep 120; echo -m liquidity_desk.desk_app"],
        cwd=str(root), env=_clean_env(LD_DESK_PORT=str(port)),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (var / "desk_app.pid").write_text(f"{shell.pid}\n", encoding="utf-8")
    env = _clean_env(
        LD_REPO_ROOT=root, LD_VAR_DIR=var, LD_PYTHON=stub,
        RUN_DESK_CALLS=str(calls), LD_DESK_PORT=str(port),
    )
    try:
        res = _run([str(OPS / "run_desk.sh")], env)
        assert res.returncode == 0, res.stderr
        assert shell.poll() is None, "shell не должен считаться процессом desk_app"
        assert _wait_for(lambda: _line_count(calls) == 1)
        own_pid = int((var / "desk_app.pid").read_text(encoding="utf-8").strip())
        assert own_pid != shell.pid
    finally:
        _stop_proc(shell)
        _kill_pidfile(var / "desk_app.pid")


def test_watchdog_healthy_does_not_restart(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    _make_run_desk_stub(root)
    port = _free_port()
    calls = tmp_path / "calls.log"
    proc = _spawn_fake_desk(root, port)
    (var / "desk_app.pid").write_text(f"{proc.pid}\n", encoding="utf-8")
    env = _watchdog_env(root, var, port, calls)
    try:
        with _health_server(port, ok=True):
            res = _run([str(OPS / "watchdog.sh")], env)
            assert res.returncode == 0, res.stderr
        assert not calls.exists(), "живой процесс перезапускать нельзя"
        assert proc.poll() is None
        assert int((var / "desk_app.pid").read_text(encoding="utf-8").strip()) == proc.pid
        log_path = var / "logs" / "watchdog.log"
        if log_path.exists():
            assert "перезапуск" not in log_path.read_text(encoding="utf-8")
    finally:
        _stop_proc(proc)


def test_watchdog_restarts_dead_process_once(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    _make_run_desk_stub(root)
    port = _free_port()
    calls = tmp_path / "calls.log"
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    (var / "desk_app.pid").write_text(f"{dead.pid}\n", encoding="utf-8")
    env = _watchdog_env(root, var, port, calls)
    try:
        with _health_server(port, ok=True):
            res = _run([str(OPS / "watchdog.sh")], env)
            assert res.returncode == 0, res.stderr
            lines = calls.read_text(encoding="utf-8").splitlines()
            assert len(lines) == 1
            new_pid = int((var / "desk_app.pid").read_text(encoding="utf-8").strip())
            assert new_pid != dead.pid
            deadline = time.time() + 3
            while time.time() < deadline and not _pid_alive(new_pid):
                time.sleep(0.05)
            assert _pid_alive(new_pid)

            res2 = _run([str(OPS / "watchdog.sh")], env)
            assert res2.returncode == 0, res2.stderr
            assert len(calls.read_text(encoding="utf-8").splitlines()) == 1
    finally:
        _kill_pidfile(var / "desk_app.pid")


def test_watchdog_health_fail_threshold(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    _make_run_desk_stub(root)
    port = _free_port()
    calls = tmp_path / "calls.log"
    proc = _spawn_fake_desk(root, port)
    (var / "desk_app.pid").write_text(f"{proc.pid}\n", encoding="utf-8")
    env = _watchdog_env(root, var, port, calls)
    try:
        with _health_server(port, ok=False):
            for _ in range(2):
                res = _run([str(OPS / "watchdog.sh")], env)
                assert res.returncode == 0, res.stderr
                assert not calls.exists()
                assert proc.poll() is None
            res = _run([str(OPS / "watchdog.sh")], env)
            assert res.returncode == 0, res.stderr
            assert len(calls.read_text(encoding="utf-8").splitlines()) == 1
            assert proc.poll() is not None, "зависший процесс должен быть остановлен"
            new_pid = int((var / "desk_app.pid").read_text(encoding="utf-8").strip())
            assert new_pid != proc.pid
            deadline = time.time() + 3
            while time.time() < deadline and not _pid_alive(new_pid):
                time.sleep(0.05)
            assert _pid_alive(new_pid)
            assert (var / "watchdog.state").read_text(encoding="utf-8").strip() == "0"
    finally:
        _stop_proc(proc)
        _kill_pidfile(var / "desk_app.pid")


def test_watchdog_never_kills_foreign_process(tmp_path):
    root = tmp_path / "repo"
    var = root / "var"
    var.mkdir(parents=True)
    _make_run_desk_stub(root)
    other = tmp_path / "other"
    other.mkdir()
    port = _free_port()
    foreign = _spawn_fake_desk(other, port)
    calls = tmp_path / "calls.log"
    (var / "desk_app.pid").write_text(f"{foreign.pid}\n", encoding="utf-8")
    env = _watchdog_env(root, var, port, calls)
    try:
        with _health_server(port, ok=True):
            res = _run([str(OPS / "watchdog.sh")], env)
            assert res.returncode == 0, res.stderr
        assert foreign.poll() is None, "чужой checkout/процесс не должен убиваться"
        assert len(calls.read_text(encoding="utf-8").splitlines()) == 1
        new_pid = int((var / "desk_app.pid").read_text(encoding="utf-8").strip())
        assert new_pid != foreign.pid
    finally:
        _stop_proc(foreign)
        _kill_pidfile(var / "desk_app.pid")


def test_watchdog_lock_prevents_parallel_run(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    _make_run_desk_stub(root)
    port = _free_port()
    calls = tmp_path / "calls.log"
    lock = var / "watchdog.lock"
    lock.touch()
    env = _watchdog_env(root, var, port, calls, LD_WATCHDOG_LOCK=str(lock))
    with open(lock, "r+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            res = _run([str(OPS / "watchdog.sh")], env)
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    assert res.returncode == 0, res.stderr
    assert not calls.exists()
    log = (var / "logs" / "watchdog.log").read_text(encoding="utf-8")
    assert "lock занят" in log


def test_watchdog_loop_runs_and_stops_cleanly(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    calls = tmp_path / "loop_calls.log"
    _write_stub(root / "ops" / "watchdog.sh", (
        "#!/usr/bin/env bash\n"
        "echo tick >> \"$LOOP_CALLS\"\n"
    ))
    env = _clean_env(
        LD_REPO_ROOT=root, LD_VAR_DIR=var,
        LD_WATCHDOG_INTERVAL_SEC="0.2", LOOP_CALLS=str(calls),
    )
    proc = subprocess.Popen(
        [str(OPS / "watchdog_loop.sh")], env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 5
        while time.time() < deadline:
            if calls.exists() and len(calls.read_text(encoding="utf-8").splitlines()) >= 2:
                break
            time.sleep(0.1)
        assert calls.exists()
        assert len(calls.read_text(encoding="utf-8").splitlines()) >= 2
        pid_file = var / "watchdog_loop.pid"
        assert pid_file.is_file()
        assert int(pid_file.read_text(encoding="utf-8").strip()) == proc.pid
        proc.terminate()
        proc.wait(timeout=5)
        assert not pid_file.exists()
        log = (var / "logs" / "watchdog.log").read_text(encoding="utf-8")
        assert "watchdog-loop" in log
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_install_print_status_and_help(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    port = _free_port()
    env = _clean_env(
        LD_REPO_ROOT=root, LD_VAR_DIR=var, LD_DESK_PORT=str(port),
        LD_FORCE_SYSTEMD="0",
    )
    res = _run([str(OPS / "install.sh")], env)
    assert res.returncode == 0, res.stderr
    out = res.stdout
    assert "systemd" in out
    assert "scheduler_loop.sh" in out
    assert "backup_journal.sh" in out
    assert "backfill_weekly.sh" in out
    assert "ops_schedule.json" in out
    assert "ops/README.md" in out

    res_status = _run([str(OPS / "install.sh"), "status"], env)
    assert res_status.returncode == 0, res_status.stderr
    assert "systemd:" in res_status.stdout
    assert "недоступен" in res_status.stdout
    assert "health:" in res_status.stdout
    assert "desk_app: не запущен" in res_status.stdout
    assert "планировщик: не запущен" in res_status.stdout
    assert "расписание:" in res_status.stdout

    res_help = _run([str(OPS / "install.sh"), "help"], env)
    assert res_help.returncode == 0
    assert "install" in res_help.stdout

    res_bad = _run([str(OPS / "install.sh"), "bogus"], env)
    assert res_bad.returncode == 2


def test_install_fallback_scheduler_start_idempotent_and_uninstall(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    calls = tmp_path / "calls.log"
    _make_scheduler_stubs(root)
    for name in ("scheduler_loop.sh", "scheduler.py", "lib.sh"):
        target = root / "ops" / name
        target.write_text((OPS / name).read_text(encoding="utf-8"), encoding="utf-8")
        target.chmod(0o755)
    now = datetime.now(timezone.utc)
    mod = _load_scheduler()
    (var / "ops_schedule.json").write_text(json.dumps({
        "last_backup_date": now.date().isoformat(),
        "last_backfill_week": mod.iso_week_key(now),
    }), encoding="utf-8")
    port = _free_port()
    env = _clean_env(
        LD_REPO_ROOT=root, LD_VAR_DIR=var, LD_DESK_PORT=str(port),
        LD_FORCE_SYSTEMD="0", LD_SCHEDULER_INTERVAL_SEC="1",
        LD_WATCHDOG_INTERVAL_SEC="1", LD_PYTHON=sys.executable,
        SCHED_CALLS=str(calls),
        LD_SCHEDULER_WATCHDOG_CMD=str(root / "ops" / "watchdog.sh"),
        LD_SCHEDULER_BACKUP_CMD=str(root / "ops" / "backup_journal.sh"),
        LD_SCHEDULER_BACKFILL_CMD=str(root / "ops" / "backfill_weekly.sh"),
    )
    pid_file = var / "scheduler_loop.pid"
    loop_pid = None
    try:
        res = _run([str(OPS / "install.sh"), "install"], env)
        assert res.returncode == 0, res.stderr
        assert _wait_for(lambda: pid_file.exists(), timeout=5), res.stdout + res.stderr
        loop_pid = int(pid_file.read_text(encoding="utf-8").strip())
        assert _pid_alive(loop_pid)
        assert _wait_for(
            lambda: calls.exists() and "watchdog" in calls.read_text(encoding="utf-8"),
            timeout=5)
        assert calls.read_text(encoding="utf-8").splitlines().count("backup") == 0
        assert calls.read_text(encoding="utf-8").splitlines().count("backfill") == 0

        res2 = _run([str(OPS / "install.sh"), "install"], env)
        assert res2.returncode == 0, res2.stderr
        assert "уже запущен" in res2.stdout

        res_status = _run([str(OPS / "install.sh"), "status"], env)
        assert res_status.returncode == 0, res_status.stderr
        assert "планировщик: работает" in res_status.stdout

        res_un = _run([str(OPS / "install.sh"), "uninstall"], env)
        assert res_un.returncode == 0, res_un.stderr
        assert _wait_for(lambda: not _pid_alive(loop_pid), timeout=3)
        assert not pid_file.exists()
    finally:
        if loop_pid and _pid_alive(loop_pid):
            try:
                os.kill(loop_pid, 9)
            except OSError:
                pass


def test_install_fallback_replaces_legacy_watchdog_loop(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    _make_scheduler_stubs(root)
    for name in ("scheduler_loop.sh", "scheduler.py", "lib.sh"):
        target = root / "ops" / name
        target.write_text((OPS / name).read_text(encoding="utf-8"), encoding="utf-8")
        target.chmod(0o755)
    now = datetime.now(timezone.utc)
    mod = _load_scheduler()
    (var / "ops_schedule.json").write_text(json.dumps({
        "last_backup_date": now.date().isoformat(),
        "last_backfill_week": mod.iso_week_key(now),
    }), encoding="utf-8")
    legacy = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)", "watchdog_loop.sh"],
        cwd=str(root), env=_clean_env(),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (var / "watchdog_loop.pid").write_text(f"{legacy.pid}\n", encoding="utf-8")
    calls = tmp_path / "calls.log"
    port = _free_port()
    env = _clean_env(
        LD_REPO_ROOT=root, LD_VAR_DIR=var, LD_DESK_PORT=str(port),
        LD_FORCE_SYSTEMD="0", LD_SCHEDULER_INTERVAL_SEC="1",
        LD_PYTHON=sys.executable, SCHED_CALLS=str(calls),
        LD_SCHEDULER_WATCHDOG_CMD=str(root / "ops" / "watchdog.sh"),
        LD_SCHEDULER_BACKUP_CMD=str(root / "ops" / "backup_journal.sh"),
        LD_SCHEDULER_BACKFILL_CMD=str(root / "ops" / "backfill_weekly.sh"),
    )
    try:
        res = _run([str(OPS / "install.sh"), "install"], env)
        assert res.returncode == 0, res.stderr
        assert "старая watchdog-петля" in res.stdout
        assert _wait_for(lambda: not _pid_alive(legacy.pid), timeout=3)
        assert not (var / "watchdog_loop.pid").exists()
        assert _wait_for(lambda: (var / "scheduler_loop.pid").exists(), timeout=5)
        sched_pid = int((var / "scheduler_loop.pid").read_text(encoding="utf-8").strip())
        assert _pid_alive(sched_pid)
    finally:
        _stop_proc(legacy)
        _kill_pidfile(var / "scheduler_loop.pid")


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


def test_scheduler_backfill_week_logic():
    mod = _load_scheduler()
    sunday = _dt(2027, 1, 3, 4, 30)
    assert sunday.weekday() == 6
    week = mod.iso_week_key(sunday)
    assert not mod.backfill_due({}, _dt(2027, 1, 3, 4, 29), "04:30", 1800)
    assert mod.backfill_due({}, sunday, "04:30", 1800)
    assert not mod.backfill_due(
        {"last_backfill_week": week}, _dt(2027, 1, 3, 12, 0), "04:30", 1800)
    after_sun = {
        "last_backfill_week": week,
        "last_backfill_utc": "2027-01-03T04:30:00Z",
    }
    assert not mod.backfill_due(after_sun, _dt(2027, 1, 4, 5, 0), "04:30", 1800)
    assert not mod.backfill_due(after_sun, _dt(2027, 1, 9, 23, 0), "04:30", 1800)
    assert mod.backfill_due(after_sun, _dt(2027, 1, 10, 4, 30), "04:30", 1800)
    missed = {
        "last_backfill_week": mod.iso_week_key(_dt(2026, 12, 27, 4, 30)),
        "last_backfill_utc": "2026-12-27T04:30:00Z",
    }
    assert mod.backfill_due(missed, _dt(2027, 1, 4, 5, 0), "04:30", 1800)
    assert not mod.backfill_due({}, _dt(2027, 1, 1, 12, 0), "04:30", 1800)
    failed = {"last_backfill_attempt_utc": "2027-01-03T04:30:00Z"}
    assert not mod.backfill_due(failed, _dt(2027, 1, 3, 4, 40), "04:30", 1800)
    assert mod.backfill_due(failed, _dt(2027, 1, 3, 5, 1), "04:30", 1800)


def test_scheduler_state_atomic_and_corrupt(tmp_path):
    mod = _load_scheduler()
    path = tmp_path / "sub" / "ops_schedule.json"
    state = mod.load_state(path)
    assert state["last_backup_date"] is None
    assert state["last_tick_utc"] is None
    state["last_backup_date"] = "2027-01-01"
    state["last_backup_utc"] = "2027-01-01T03:15:00Z"
    mod.save_state(path, state)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["last_backup_date"] == "2027-01-01"
    assert not list(path.parent.glob("*.tmp-*"))
    path.write_text("{broken", encoding="utf-8")
    assert mod.load_state(path)["last_backup_date"] is None


def test_scheduler_tick_slots_no_duplicates(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    _make_scheduler_stubs(root)
    calls = tmp_path / "calls.log"
    env = _sched_env(root, var, calls)
    now = "2027-01-03T04:30:00Z"
    r1 = _run([sys.executable, str(OPS / "scheduler.py"), "tick", "--now", now], env)
    assert r1.returncode == 0, r1.stderr
    out1 = json.loads(r1.stdout)
    assert out1["watchdog"] == "ok"
    assert out1["backup"] == "ok"
    assert out1["backfill"] == "ok"
    assert calls.read_text(encoding="utf-8").splitlines() == [
        "watchdog", "backup", "backfill"]
    state = json.loads((var / "ops_schedule.json").read_text(encoding="utf-8"))
    assert state["last_backup_date"] == "2027-01-03"
    assert state["last_backup_utc"] == now
    assert state["last_backfill_utc"] == now
    assert state["last_tick_utc"] == now
    mod = _load_scheduler()
    assert state["last_backfill_week"] == mod.iso_week_key(_dt(2027, 1, 3, 4, 30))

    r2 = _run([sys.executable, str(OPS / "scheduler.py"), "tick", "--now", now], env)
    assert r2.returncode == 0, r2.stderr
    out2 = json.loads(r2.stdout)
    assert out2["watchdog"] == "ok"
    assert out2["backup"] == "skipped"
    assert out2["backfill"] == "skipped"
    assert calls.read_text(encoding="utf-8").splitlines() == [
        "watchdog", "backup", "backfill", "watchdog"]

    r3 = _run([sys.executable, str(OPS / "scheduler.py"), "tick",
               "--now", "2027-01-04T03:14:00Z"], env)
    assert json.loads(r3.stdout)["backup"] == "skipped"
    r4 = _run([sys.executable, str(OPS / "scheduler.py"), "tick",
               "--now", "2027-01-04T03:15:00Z"], env)
    out4 = json.loads(r4.stdout)
    assert out4["backup"] == "ok"
    assert out4["backfill"] == "skipped"
    lines = calls.read_text(encoding="utf-8").splitlines()
    assert lines.count("watchdog") == 4
    assert lines.count("backup") == 2
    assert lines.count("backfill") == 1


def test_scheduler_tick_failure_logs_and_retries(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    _make_scheduler_stubs(root)
    calls = tmp_path / "calls.log"
    env = _sched_env(root, var, calls, STUB_BACKUP_RC="2")
    r1 = _run([sys.executable, str(OPS / "scheduler.py"), "tick",
               "--now", "2027-01-03T04:30:00Z"], env)
    assert r1.returncode == 0, r1.stderr
    out1 = json.loads(r1.stdout)
    assert out1["backup"] == "error"
    assert out1["backfill"] == "ok"
    state = json.loads((var / "ops_schedule.json").read_text(encoding="utf-8"))
    assert state["last_backup_date"] is None
    assert state["last_backup_attempt_utc"] == "2027-01-03T04:30:00Z"
    log = (var / "logs" / "ops_scheduler.log").read_text(encoding="utf-8")
    assert "бэкап не удался" in log

    r2 = _run([sys.executable, str(OPS / "scheduler.py"), "tick",
               "--now", "2027-01-03T04:40:00Z"], env)
    assert json.loads(r2.stdout)["backup"] == "skipped"
    assert calls.read_text(encoding="utf-8").splitlines().count("backup") == 1

    env_ok = dict(env, STUB_BACKUP_RC="0")
    r3 = _run([sys.executable, str(OPS / "scheduler.py"), "tick",
               "--now", "2027-01-03T05:01:00Z"], env_ok)
    assert json.loads(r3.stdout)["backup"] == "ok"
    state = json.loads((var / "ops_schedule.json").read_text(encoding="utf-8"))
    assert state["last_backup_date"] == "2027-01-03"
    assert calls.read_text(encoding="utf-8").splitlines().count("backup") == 2

    r4 = _run([sys.executable, str(OPS / "scheduler.py"), "tick",
               "--now", "2027-01-03T12:00:00Z"], env_ok)
    assert json.loads(r4.stdout)["backup"] == "skipped"


def test_scheduler_dry_run_does_not_execute_or_write_state(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    _make_scheduler_stubs(root)
    calls = tmp_path / "calls.log"
    env = _sched_env(root, var, calls)
    r = _run([sys.executable, str(OPS / "scheduler.py"), "tick",
              "--now", "2027-01-03T04:30:00Z", "--dry-run"], env)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["actions"] == ["backup", "backfill"]
    assert out["watchdog"] == "dry_run"
    assert out["backup"] == "dry_run"
    assert out["backfill"] == "dry_run"
    assert not calls.exists()
    assert not (var / "ops_schedule.json").exists()


def test_scheduler_loop_runs_watchdog_and_stops_cleanly(tmp_path):
    root = tmp_path
    var = root / "var"
    var.mkdir()
    _make_scheduler_stubs(root)
    calls = tmp_path / "calls.log"
    now = datetime.now(timezone.utc)
    mod = _load_scheduler()
    (var / "ops_schedule.json").write_text(json.dumps({
        "last_backup_date": now.date().isoformat(),
        "last_backfill_week": mod.iso_week_key(now),
    }), encoding="utf-8")
    env = _clean_env(
        LD_REPO_ROOT=root, LD_VAR_DIR=var, LD_DESK_PORT=str(_free_port()),
        LD_SCHEDULER_INTERVAL_SEC="0.2", LD_PYTHON=sys.executable,
        SCHED_CALLS=str(calls),
        LD_SCHEDULER_WATCHDOG_CMD=str(root / "ops" / "watchdog.sh"),
        LD_SCHEDULER_BACKUP_CMD=str(root / "ops" / "backup_journal.sh"),
        LD_SCHEDULER_BACKFILL_CMD=str(root / "ops" / "backfill_weekly.sh"),
        LD_SCHEDULER_RETRY_SEC="1800",
    )
    proc = subprocess.Popen(
        [str(OPS / "scheduler_loop.sh")], env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert _wait_for(
            lambda: calls.exists()
            and calls.read_text(encoding="utf-8").splitlines().count("watchdog") >= 2,
            timeout=6)
        lines = calls.read_text(encoding="utf-8").splitlines()
        assert lines.count("watchdog") >= 2
        assert lines.count("backup") == 0
        assert lines.count("backfill") == 0
        pid_file = var / "scheduler_loop.pid"
        assert pid_file.is_file()
        assert int(pid_file.read_text(encoding="utf-8").strip()) == proc.pid
        proc.terminate()
        proc.wait(timeout=5)
        assert not pid_file.exists()
        log = (var / "logs" / "ops_scheduler.log").read_text(encoding="utf-8")
        assert "scheduler-loop" in log
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_ops_docs_cover_scripts_and_units():
    readme = (OPS / "README.md").read_text(encoding="utf-8")
    for token in (
        "run_desk.sh", "watchdog.sh", "backup_journal.sh", "backfill_weekly.sh",
        "install.sh", "liquidity-desk.service", "watchdog.timer", "backup.timer",
        "backfill.timer", "LD_DESK_PORT", "systemd", "watchdog_loop.sh",
        "scheduler_loop.sh", "scheduler.py", "ops_schedule.json",
        "LD_BACKUP_AT_UTC", "LD_BACKFILL_AT_UTC", "ops_scheduler.log",
    ):
        assert token in readme, token
    assert "честност" not in readme.lower()
    root_readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "ops/README.md" in root_readme
    assert "ops/watchdog.sh" in root_readme
    assert "ops/backup_journal.sh" in root_readme
    assert "ops/scheduler_loop.sh" in root_readme
