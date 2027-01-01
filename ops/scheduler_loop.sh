#!/usr/bin/env bash
# ops/scheduler_loop.sh — fallback-планировщик для устройств без systemd и cron:
# каждые LD_SCHEDULER_INTERVAL_SEC (по умолчанию LD_WATCHDOG_INTERVAL_SEC=120)
# вызывает ops/scheduler.py tick: watchdog каждый тик, бэкап раз в сутки после
# LD_BACKUP_AT_UTC (03:15), бэкфилл по воскресеньям после LD_BACKFILL_AT_UTC (04:30).
# Лог: var/logs/ops_scheduler.log, pid: var/scheduler_loop.pid.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=ops/lib.sh
source "$SCRIPT_DIR/lib.sh"
resolve_paths

INTERVAL="${LD_SCHEDULER_INTERVAL_SEC:-${LD_WATCHDOG_INTERVAL_SEC:-120}}"
LOG="${LD_SCHEDULER_LOG:-$LOG_DIR/ops_scheduler.log}"
PID_FILE="${LD_SCHEDULER_LOOP_PID:-$VAR_DIR/scheduler_loop.pid}"

mkdir -p "$VAR_DIR" "$LOG_DIR" "$(dirname "$LOG")" "$(dirname "$PID_FILE")"

exec >>"$LOG" 2>&1
printf '%s [scheduler-loop] старт pid=%s интервал=%ss\n' \
  "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$$" "$INTERVAL"
printf '%s\n' "$$" > "$PID_FILE"

cleanup() {
  if [[ -f "$PID_FILE" ]] && [[ "$(tr -dc '0-9' < "$PID_FILE" 2>/dev/null || true)" == "$$" ]]; then
    rm -f "$PID_FILE"
  fi
  printf '%s [scheduler-loop] остановлен pid=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$$"
  exit 0
}
trap cleanup TERM INT

while true; do
  "$PYTHON" "$SCRIPT_DIR/scheduler.py" tick \
    || printf '%s [scheduler-loop] tick завершился с ошибкой\n' \
      "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  sleep "$INTERVAL" &
  wait $! || true
done
