"""ops/scheduler.py — слот-логика fallback-планировщика (watchdog + backup + backfill).

Вызывается петлёй ops/scheduler_loop.sh каждые LD_SCHEDULER_INTERVAL_SEC
(по умолчанию LD_WATCHDOG_INTERVAL_SEC=120):

- watchdog.sh — каждый тик;
- backup_journal.sh — раз в сутки после LD_BACKUP_AT_UTC (03:15), если сегодня
  ещё не было успешного бэкапа;
- backfill_weekly.sh — по воскресеньям после LD_BACKFILL_AT_UTC (04:30), если
  на этой ISO-неделе ещё не было успешного бэкфилла; плюс догон: если с прошлого
  успешного бэкфилла прошло >= 7 дней (пропущенное воскресенье), запуск в
  ближайший тик. Если бэкфилл ещё ни разу не делался, ждём воскресный слот.

Состояние: var/ops_schedule.json (атомарная запись через tmp + os.replace).
После ошибки действия повтор не чаще LD_SCHEDULER_RETRY_SEC (1800 с).
Повторные тики в том же слоте не дублируют запуск.

CLI:
    python ops/scheduler.py tick [--now YYYY-MM-DDTHH:MM:SSZ] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any

OPS_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = OPS_DIR.parent
DEFAULT_BACKUP_AT = "03:15"
DEFAULT_BACKFILL_AT = "04:30"
DEFAULT_RETRY_SEC = 1800.0
STATE_NAME = "ops_schedule.json"

DEFAULT_STATE: dict[str, Any] = {
    "last_backup_date": None,
    "last_backup_utc": None,
    "last_backup_attempt_utc": None,
    "last_backfill_week": None,
    "last_backfill_utc": None,
    "last_backfill_attempt_utc": None,
    "last_tick_utc": None,
}


def resolve_root() -> Path:
    env = os.environ.get("LD_REPO_ROOT", "").strip()
    return Path(env) if env else DEFAULT_ROOT


def resolve_var_dir(root: Path) -> Path:
    env = os.environ.get("LD_VAR_DIR", "").strip()
    return Path(env) if env else root / "var"


def state_path(root: Path | None = None) -> Path:
    env = os.environ.get("LD_SCHEDULER_STATE", "").strip()
    if env:
        return Path(env)
    root = root or resolve_root()
    return resolve_var_dir(root) / STATE_NAME


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_hhmm(value: str | None, default: str) -> dt_time:
    raw = str(value or "").strip() or default
    try:
        hh, mm = raw.split(":", 1)
        h, m = int(hh), int(mm)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return dt_time(h, m)
    except (ValueError, AttributeError):
        pass
    hh, mm = default.split(":", 1)
    return dt_time(int(hh), int(mm))


def parse_now(raw: str | None = None) -> datetime:
    text = (raw or os.environ.get("LD_SCHEDULER_NOW", "")).strip()
    if not text:
        return datetime.now(timezone.utc).replace(microsecond=0)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0)


def parse_utc(text: Any) -> datetime | None:
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso_week_key(dt: datetime) -> str:
    iso = dt.astimezone(timezone.utc).isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def load_state(path: Path) -> dict[str, Any]:
    state = dict(DEFAULT_STATE)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    if isinstance(raw, dict):
        for key in DEFAULT_STATE:
            if key in raw:
                state[key] = raw[key]
    return state


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}-{time.time_ns()}")
    try:
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _retry_sec(env: dict[str, Any] | None = None) -> float:
    env = env if env is not None else os.environ
    try:
        val = float(env.get("LD_SCHEDULER_RETRY_SEC", str(DEFAULT_RETRY_SEC))
                    or DEFAULT_RETRY_SEC)
    except (TypeError, ValueError):
        return DEFAULT_RETRY_SEC
    return max(0.0, val)


def recently_attempted(attempt_utc: Any, now: datetime, retry_sec: float) -> bool:
    if retry_sec <= 0:
        return False
    dt = parse_utc(attempt_utc)
    if dt is None:
        return False
    return (now - dt).total_seconds() < retry_sec


def backup_due(state: dict[str, Any], now: datetime,
               backup_at: str = DEFAULT_BACKUP_AT,
               retry_sec: float = DEFAULT_RETRY_SEC) -> bool:
    now = now.astimezone(timezone.utc)
    today = now.date()
    slot_time = parse_hhmm(backup_at, DEFAULT_BACKUP_AT)
    slot = datetime.combine(today, slot_time, tzinfo=timezone.utc)
    if now < slot:
        return False
    if state.get("last_backup_date") == today.isoformat():
        return False
    if recently_attempted(state.get("last_backup_attempt_utc"), now, retry_sec):
        return False
    return True


def backfill_due(state: dict[str, Any], now: datetime,
                 backfill_at: str = DEFAULT_BACKFILL_AT,
                 retry_sec: float = DEFAULT_RETRY_SEC) -> bool:
    now = now.astimezone(timezone.utc)
    today = now.date()
    week_key = iso_week_key(now)
    if state.get("last_backfill_week") == week_key:
        return False
    if recently_attempted(state.get("last_backfill_attempt_utc"), now, retry_sec):
        return False
    slot_time = parse_hhmm(backfill_at, DEFAULT_BACKFILL_AT)
    monday = today - timedelta(days=today.weekday())
    sunday = monday + timedelta(days=6)
    slot = datetime.combine(sunday, slot_time, tzinfo=timezone.utc)
    if now >= slot:
        return True
    last_utc = parse_utc(state.get("last_backfill_utc"))
    if last_utc is not None and (now - last_utc).total_seconds() >= 7 * 86400:
        return True
    return False


def _log(log_path: Path, message: str) -> None:
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} [scheduler] {message}\n")
    except OSError:
        pass


def _timeout(env: dict[str, Any], name: str, default: float) -> float:
    try:
        val = float(env.get(name, str(default)) or default)
    except (TypeError, ValueError):
        return default
    return val if val > 0 else default


def _run_action(cmd: str, root: Path, timeout: float) -> tuple[bool, int | None, str]:
    try:
        proc = subprocess.run(
            [cmd], cwd=str(root), capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        return False, None, f"команда не найдена: {cmd}: {exc}"
    except subprocess.TimeoutExpired:
        return False, None, f"таймаут {timeout:g}s: {cmd}"
    except OSError as exc:
        return False, None, f"ошибка запуска {cmd}: {exc}"
    err = (proc.stderr or "").strip().replace("\n", " | ")[-400:]
    return proc.returncode == 0, proc.returncode, err


def run_tick(*, now: datetime | None = None, root: Path | None = None,
             state_file: Path | None = None, log_file: Path | None = None,
             dry_run: bool = False,
             env: dict[str, Any] | None = None) -> dict[str, Any]:
    env = env if env is not None else os.environ
    root = root or resolve_root()
    var_dir = resolve_var_dir(root)
    state_file = state_file or state_path(root)
    log_path = log_file or Path(
        env.get("LD_SCHEDULER_LOG", "").strip()
        or (var_dir / "logs" / "ops_scheduler.log"))
    now = (now or parse_now(None)).astimezone(timezone.utc)
    backup_at = str(env.get("LD_BACKUP_AT_UTC", DEFAULT_BACKUP_AT))
    backfill_at = str(env.get("LD_BACKFILL_AT_UTC", DEFAULT_BACKFILL_AT))
    retry_sec = _retry_sec(env)
    state = load_state(state_file)
    result: dict[str, Any] = {
        "now_utc": iso_utc(now),
        "watchdog": "skipped",
        "backup": "skipped",
        "backfill": "skipped",
        "actions": [],
    }

    watchdog_cmd = (env.get("LD_SCHEDULER_WATCHDOG_CMD", "").strip()
                    or str(root / "ops" / "watchdog.sh"))
    if dry_run:
        result["watchdog"] = "dry_run"
    else:
        ok, rc, err = _run_action(
            watchdog_cmd, root, _timeout(env, "LD_SCHEDULER_WATCHDOG_TIMEOUT", 120.0))
        result["watchdog"] = "ok" if ok else "error"
        if not ok:
            _log(log_path, f"watchdog ошибка rc={rc}: {err}")

    if backup_due(state, now, backup_at, retry_sec):
        result["actions"].append("backup")
        if dry_run:
            result["backup"] = "dry_run"
        else:
            backup_cmd = (env.get("LD_SCHEDULER_BACKUP_CMD", "").strip()
                          or str(root / "ops" / "backup_journal.sh"))
            _log(log_path, "запуск бэкапа журнала")
            ok, rc, err = _run_action(
                backup_cmd, root, _timeout(env, "LD_SCHEDULER_BACKUP_TIMEOUT", 600.0))
            state["last_backup_attempt_utc"] = iso_utc(now)
            if ok:
                state["last_backup_date"] = now.date().isoformat()
                state["last_backup_utc"] = iso_utc(now)
                result["backup"] = "ok"
                _log(log_path, "бэкап выполнен")
            else:
                result["backup"] = "error"
                _log(log_path, f"бэкап не удался rc={rc}: {err}")

    if backfill_due(state, now, backfill_at, retry_sec):
        result["actions"].append("backfill")
        if dry_run:
            result["backfill"] = "dry_run"
        else:
            backfill_cmd = (env.get("LD_SCHEDULER_BACKFILL_CMD", "").strip()
                            or str(root / "ops" / "backfill_weekly.sh"))
            _log(log_path, "запуск недельного бэкфилла")
            ok, rc, err = _run_action(
                backfill_cmd, root, _timeout(env, "LD_SCHEDULER_BACKFILL_TIMEOUT", 3600.0))
            state["last_backfill_attempt_utc"] = iso_utc(now)
            if ok:
                state["last_backfill_week"] = iso_week_key(now)
                state["last_backfill_utc"] = iso_utc(now)
                result["backfill"] = "ok"
                _log(log_path, "бэкфилл выполнен")
            else:
                result["backfill"] = "error"
                _log(log_path, f"бэкфилл не удался rc={rc}: {err}")

    state["last_tick_utc"] = iso_utc(now)
    if not dry_run:
        try:
            save_state(state_file, state)
        except OSError as exc:
            result["state_error"] = str(exc)
            _log(log_path, f"не удалось записать состояние {state_file}: {exc}")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Liquidity Desk fallback scheduler")
    parser.add_argument("action", choices=["tick"], nargs="?", default="tick")
    parser.add_argument("--now", default="", help="ISO UTC время (для тестов)")
    parser.add_argument("--dry-run", action="store_true",
                        help="только показать, что сработало бы, без запусков и записи состояния")
    args = parser.parse_args(argv)
    now = parse_now(args.now or os.environ.get("LD_SCHEDULER_NOW", "") or None)
    result = run_tick(now=now, dry_run=args.dry_run)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
