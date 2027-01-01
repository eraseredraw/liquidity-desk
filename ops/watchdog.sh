#!/usr/bin/env bash
# ops/watchdog.sh — проверка desk_app: процесс жив и /api/desk/health отвечает.
# Процесс мёртв или health не отвечает LD_WATCHDOG_FAILS проверок подряд (по умолчанию 3)
# → перезапуск. Lock-файл не даёт плодить параллельные watchdog. Чужие процессы не трогает.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=ops/lib.sh
source "$SCRIPT_DIR/lib.sh"
resolve_paths

FAILS="${LD_WATCHDOG_FAILS:-3}"
HEALTH_URL="${LD_WATCHDOG_HEALTH_URL:-http://127.0.0.1:$PORT/api/desk/health}"
CURL_TIMEOUT="${LD_WATCHDOG_CURL_TIMEOUT:-5}"
STATE_FILE="${LD_WATCHDOG_STATE:-$VAR_DIR/watchdog.state}"
LOCK_FILE="${LD_WATCHDOG_LOCK:-$VAR_DIR/watchdog.lock}"
LOG="${LD_WATCHDOG_LOG:-$LOG_DIR/watchdog.log}"
RUN_DESK="${LD_WATCHDOG_RUN_DESK:-$ROOT/ops/run_desk.sh}"
UNIT="${LD_WATCHDOG_UNIT:-liquidity-desk.service}"
USE_SYSTEMD="${LD_WATCHDOG_USE_SYSTEMD:-1}"

mkdir -p "$VAR_DIR" "$LOG_DIR" "$(dirname "$STATE_FILE")" "$(dirname "$LOCK_FILE")" "$(dirname "$LOG")"

log() {
  printf '%s [watchdog] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >> "$LOG"
}

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  log "lock занят другим watchdog; выход"
  exit 0
fi

write_state() {
  local val="$1" tmp="$STATE_FILE.tmp.$$"
  printf '%s\n' "$val" > "$tmp"
  mv -f "$tmp" "$STATE_FILE"
}

read_state() {
  local val=""
  if [[ -f "$STATE_FILE" ]]; then
    val="$(tr -dc '0-9' < "$STATE_FILE" 2>/dev/null || true)"
  fi
  printf '%s' "${val:-0}"
}

health_ok() {
  local body
  body="$(curl -m "$CURL_TIMEOUT" -fsS "$HEALTH_URL" 2>/dev/null || true)"
  body="${body// /}"
  [[ -n "$body" && "$body" == *'"ok":true'* ]]
}

restart_desk() {
  if [[ "$USE_SYSTEMD" != "0" ]] && [[ -d /run/systemd/system ]] \
    && command -v systemctl >/dev/null 2>&1 \
    && systemctl is-active --quiet "$UNIT" 2>/dev/null; then
    log "перезапуск через systemctl restart $UNIT"
    systemctl restart "$UNIT"
  else
    log "перезапуск через $RUN_DESK"
    "$RUN_DESK"
  fi
}

fail_count="$(read_state)"
pid="$(find_our_pid || true)"

if [[ -z "$pid" ]]; then
  reason="процесс не найден"
else
  if health_ok; then
    if [[ "$fail_count" != "0" ]]; then
      log "health восстановился pid=$pid (сброшено ошибок: $fail_count)"
    fi
    write_state 0
    exit 0
  fi
  fail_count=$((fail_count + 1))
  write_state "$fail_count"
  log "health не отвечает pid=$pid url=$HEALTH_URL (попытка $fail_count из $FAILS)"
  if (( fail_count < FAILS )); then
    exit 0
  fi
  reason="health не отвечает $fail_count проверок подряд"
fi

log "перезапуск: $reason"
if [[ -n "$pid" ]]; then
  stop_pid "$pid"
fi
write_state 0

if ! restart_desk; then
  log "ошибка перезапуска"
  exit 1
fi
sleep 1
new_pid="$(find_our_pid || true)"
if [[ -n "$new_pid" ]]; then
  log "перезапуск выполнен pid=$new_pid"
else
  log "после перезапуска процесс пока не найден"
fi
exit 0
