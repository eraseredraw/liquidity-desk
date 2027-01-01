#!/usr/bin/env bash
# ops/run_desk.sh — запуск desk_app из checkout с логом в var/desk_app.log и pid-файлом.
# Идемпотентно: если наш процесс уже жив, второй не стартует.
# LD_DESK_FOREGROUND=1 — работать в текущем процессе (для systemd, без daemonize).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=ops/lib.sh
source "$SCRIPT_DIR/lib.sh"
resolve_paths
export_var_env

LOG="${LD_DESK_LOG:-$VAR_DIR/desk_app.log}"
mkdir -p "$VAR_DIR" "$LOG_DIR" "$(dirname "$LOG")" "$(dirname "$PID_FILE")"

cd "$ROOT"

log_line() {
  printf '%s [run_desk] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >> "$LOG"
}

existing="$(find_our_pid || true)"
if [[ -n "$existing" ]]; then
  log_line "desk_app уже запущен pid=$existing порт=$PORT; повторный запуск пропущен"
  exit 0
fi

if [[ ! -x "$PYTHON" ]]; then
  log_line "ошибка: python не найден: $PYTHON"
  printf 'ops/run_desk.sh: python не найден: %s\n' "$PYTHON" >&2
  exit 1
fi

if [[ "${LD_DESK_FOREGROUND:-0}" == "1" ]]; then
  printf '%s\n' "$$" > "$PID_FILE"
  log_line "запуск в foreground pid=$$ порт=$PORT host=$HOST"
  exec "$PYTHON" -m liquidity_desk.desk_app --host "$HOST" --port "$PORT"
fi

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  log_line "запуск уже выполняется другим процессом (lock занят); пропуск"
  exit 0
fi

existing="$(find_our_pid || true)"
if [[ -n "$existing" ]]; then
  log_line "desk_app уже запущен pid=$existing порт=$PORT; повторный запуск пропущен"
  exit 0
fi

setsid nohup "$PYTHON" -m liquidity_desk.desk_app --host "$HOST" --port "$PORT" \
  >>"$LOG" 2>&1 < /dev/null &
child=$!
tmp="$PID_FILE.tmp.$$"
printf '%s\n' "$child" > "$tmp"
mv -f "$tmp" "$PID_FILE"
log_line "запущен desk_app pid=$child порт=$PORT host=$HOST лог=$LOG"
exit 0
