#!/usr/bin/env bash
# ops/watchdog_loop.sh — fallback-петля для устройств без systemd:
# каждые LD_WATCHDOG_INTERVAL_SEC секунд (по умолчанию 120) вызывает ops/watchdog.sh.
# Запускается через setsid nohup (ops/install.sh install), лог в var/logs/watchdog.log.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=ops/lib.sh
source "$SCRIPT_DIR/lib.sh"
resolve_paths

INTERVAL="${LD_WATCHDOG_INTERVAL_SEC:-120}"
LOG="${LD_WATCHDOG_LOG:-$LOG_DIR/watchdog.log}"
PID_FILE="${LD_WATCHDOG_LOOP_PID:-$VAR_DIR/watchdog_loop.pid}"

mkdir -p "$LOG_DIR" "$(dirname "$LOG")" "$(dirname "$PID_FILE")"

exec >>"$LOG" 2>&1
printf '%s [watchdog-loop] старт pid=%s интервал=%ss\n' \
  "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$$" "$INTERVAL"
printf '%s\n' "$$" > "$PID_FILE"

cleanup() {
  if [[ -f "$PID_FILE" ]] && [[ "$(tr -dc '0-9' < "$PID_FILE" 2>/dev/null || true)" == "$$" ]]; then
    rm -f "$PID_FILE"
  fi
  printf '%s [watchdog-loop] остановлен pid=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$$"
  exit 0
}
trap cleanup TERM INT

while true; do
  "$ROOT/ops/watchdog.sh" || printf '%s [watchdog-loop] watchdog завершился с ошибкой\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  sleep "$INTERVAL" &
  wait $! || true
done
