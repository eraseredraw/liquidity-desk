#!/usr/bin/env bash
# ops/install.sh — установка/печать инструкций по эксплуатации liquidity-desk.
# Режимы: status (по умолчанию — печать инструкций), install, uninstall, help.
# systemd определяется по /run/systemd/system и systemctl is-system-running;
# если его нет — включается fallback-планировщик scheduler_loop.sh через nohup
# (watchdog каждый тик + ежедневный бэкап + недельный бэкфилл).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=ops/lib.sh
source "$SCRIPT_DIR/lib.sh"
resolve_paths

ACTION="${1:-print}"
UNIT_DIR="${LD_SYSTEMD_UNIT_DIR:-/etc/systemd/system}"
UNITS=(
  liquidity-desk.service
  liquidity-desk-watchdog.service
  liquidity-desk-watchdog.timer
  liquidity-desk-backup.service
  liquidity-desk-backup.timer
  liquidity-desk-backfill.service
  liquidity-desk-backfill.timer
)
DEFAULT_ROOT="/root/capy/eraseredraw/liquidity-desk"

systemd_state() {
  if [[ "${LD_FORCE_SYSTEMD:-}" == "1" ]]; then
    printf 'forced'
    return 0
  fi
  if [[ "${LD_FORCE_SYSTEMD:-}" == "0" ]]; then
    printf 'disabled'
    return 1
  fi
  if [[ ! -d /run/systemd/system ]]; then
    printf 'no-/run/systemd/system'
    return 1
  fi
  if ! command -v systemctl >/dev/null 2>&1; then
    printf 'no-systemctl'
    return 1
  fi
  local st
  st="$(systemctl is-system-running 2>/dev/null || true)"
  printf '%s' "${st:-unknown}"
  case "$st" in
    running|degraded|starting|initializing|maintenance) return 0 ;;
    *) return 1 ;;
  esac
}

print_instructions() {
  local state=""
  state="$(systemd_state || true)"
  cat <<EOF
Liquidity Desk — эксплуатация
checkout: $ROOT
var:      $VAR_DIR
порт:     $PORT
python:   $PYTHON
systemd:  $(if systemd_state >/dev/null; then printf 'доступен (%s)' "$state"; else printf 'недоступен (%s)' "$state"; fi)

Проверка состояния:
  $ROOT/ops/install.sh status

--- Если systemd доступен ---
  sudo $ROOT/ops/install.sh install
  # вручную:
  sudo cp $ROOT/ops/liquidity-desk*.service $ROOT/ops/liquidity-desk*.timer $UNIT_DIR/
  sudo sed -i "s|$DEFAULT_ROOT|$ROOT|g" $UNIT_DIR/liquidity-desk*.service $UNIT_DIR/liquidity-desk*.timer
  sudo systemctl daemon-reload
  sudo systemctl enable --now liquidity-desk.service liquidity-desk-watchdog.timer liquidity-desk-backup.timer liquidity-desk-backfill.timer
  systemctl status liquidity-desk.service
  journalctl -u liquidity-desk.service -n 50 --no-pager
  # ВАЖНО: если desk_app на :$PORT уже запущен вручную — сначала остановите его,
  # иначе сервис не займёт порт (Restart=always будет перезапускаться).

--- Если systemd недоступен (fallback) ---
  $ROOT/ops/install.sh install
  # вручную (один планировщик на всё):
  setsid nohup $ROOT/ops/scheduler_loop.sh >> $LOG_DIR/ops_scheduler.log 2>&1 < /dev/null &
  # планировщик сам вызывает:
  #   watchdog.sh — каждый тик (LD_WATCHDOG_INTERVAL_SEC, 120 с);
  #   backup_journal.sh — раз в сутки после LD_BACKUP_AT_UTC (03:15 UTC);
  #   backfill_weekly.sh — по воскресеньям после LD_BACKFILL_AT_UTC (04:30 UTC),
  #     плюс догон, если с прошлого бэкфилла прошло >= 7 дней.
  # состояние слотов: $VAR_DIR/ops_schedule.json, лог: $LOG_DIR/ops_scheduler.log
  # watchdog_loop.sh остаётся для ручного запуска одного watchdog.

Отключение:
  $ROOT/ops/install.sh uninstall

Подробнее: $ROOT/ops/README.md
EOF
}

render_unit() {
  local src="$1" dest="$2"
  sed -e "s|$DEFAULT_ROOT|$ROOT|g" -e "s|LD_DESK_PORT=8000|LD_DESK_PORT=$PORT|g" "$src" > "$dest.tmp.$$"
  mv -f "$dest.tmp.$$" "$dest"
}

process_pid_alive() {
  local pid_file="$1" pattern="$2" pid="" cmdline
  [[ -f "$pid_file" ]] || return 1
  pid="$(tr -dc '0-9' < "$pid_file" 2>/dev/null || true)"
  [[ -n "$pid" ]] || return 1
  pid_alive "$pid" || return 1
  cmdline="$({ tr '\0' ' ' < "/proc/$pid/cmdline"; } 2>/dev/null || true)"
  [[ "$cmdline" == *"$pattern"* ]]
}

scheduler_loop_pid_alive() {
  process_pid_alive "$VAR_DIR/scheduler_loop.pid" "scheduler_loop.sh"
}

watchdog_loop_pid_alive() {
  process_pid_alive "$VAR_DIR/watchdog_loop.pid" "watchdog_loop.sh"
}

stop_loop_process() {
  local pid_file="$1" pattern="$2" label="$3" pid=""
  if ! process_pid_alive "$pid_file" "$pattern"; then
    printf '%s не запущена\n' "$label"
    return 0
  fi
  pid="$(tr -dc '0-9' < "$pid_file" 2>/dev/null || true)"
  kill -TERM "$pid" 2>/dev/null || true
  sleep 0.5
  if process_pid_alive "$pid_file" "$pattern"; then kill -KILL "$pid" 2>/dev/null || true; fi
  rm -f "$pid_file"
  printf '%s остановлена pid=%s\n' "$label" "$pid"
}

start_scheduler_loop() {
  mkdir -p "$VAR_DIR" "$LOG_DIR"
  if watchdog_loop_pid_alive; then
    stop_loop_process "$VAR_DIR/watchdog_loop.pid" "watchdog_loop.sh" \
      "старая watchdog-петля"
    printf 'заменена планировщиком (watchdog + бэкап + бэкфилл)\n'
  fi
  if scheduler_loop_pid_alive; then
    printf 'планировщик уже запущен pid=%s\n' \
      "$(tr -dc '0-9' < "$VAR_DIR/scheduler_loop.pid" 2>/dev/null || true)"
    return 0
  fi
  setsid nohup "$ROOT/ops/scheduler_loop.sh" >> "$LOG_DIR/ops_scheduler.log" 2>&1 < /dev/null &
  sleep 0.5
  if scheduler_loop_pid_alive; then
    printf 'планировщик запущен pid=%s (лог: %s/ops_scheduler.log)\n' \
      "$(tr -dc '0-9' < "$VAR_DIR/scheduler_loop.pid" 2>/dev/null || true)" "$LOG_DIR"
  else
    printf 'планировщик не подтвердился; проверьте %s/ops_scheduler.log\n' "$LOG_DIR"
  fi
}

install_systemd() {
  if [[ "$(id -u)" != "0" && ! -w "$UNIT_DIR" ]]; then
    printf 'нужны права root для записи в %s; выполните:\n  sudo %s/ops/install.sh install\n' \
      "$UNIT_DIR" "$ROOT"
    return 0
  fi
  mkdir -p "$UNIT_DIR"
  local f
  for f in "${UNITS[@]}"; do
    render_unit "$ROOT/ops/$f" "$UNIT_DIR/$f"
  done
  systemctl daemon-reload
  systemctl enable --now liquidity-desk.service \
    liquidity-desk-watchdog.timer liquidity-desk-backup.timer liquidity-desk-backfill.timer
  printf 'systemd: юниты установлены в %s и включены\n' "$UNIT_DIR"
  printf 'если desk_app на :%s уже запущен вручную — остановите его, сервис поднимет свой\n' "$PORT"
  systemctl --no-pager --lines=0 status liquidity-desk.service 2>/dev/null || true
}

install_fallback() {
  local state=""
  state="$(systemd_state || true)"
  printf 'systemd недоступен (%s); включаю fallback-планировщик\n' "$state"
  start_scheduler_loop
  printf 'проверка: %s/ops/install.sh status\n' "$ROOT"
}

do_install() {
  if systemd_state >/dev/null; then
    install_systemd
  else
    install_fallback
  fi
}

do_uninstall() {
  if systemd_state >/dev/null; then
    if [[ "$(id -u)" == "0" ]]; then
      systemctl disable --now liquidity-desk-watchdog.timer liquidity-desk-backup.timer \
        liquidity-desk-backfill.timer liquidity-desk.service 2>/dev/null || true
      local f
      for f in "${UNITS[@]}"; do rm -f "$UNIT_DIR/$f"; done
      systemctl daemon-reload 2>/dev/null || true
      printf 'systemd: юниты остановлены и удалены\n'
    else
      printf 'нужны права root: sudo %s/ops/install.sh uninstall\n' "$ROOT"
    fi
  fi
  stop_loop_process "$VAR_DIR/scheduler_loop.pid" "scheduler_loop.sh" "планировщик"
  stop_loop_process "$VAR_DIR/watchdog_loop.pid" "watchdog_loop.sh" "watchdog-петля"
  printf 'состояние слотов оставлено: %s/ops_schedule.json\n' "$VAR_DIR"
  printf 'сам desk_app не останавливается — при необходимости остановите его вручную\n'
}

schedule_value() {
  local key="$1" file="$VAR_DIR/ops_schedule.json" val=""
  if [[ -f "$file" ]]; then
    val="$(sed -n "s/.*\"$key\": *\"\\([^\"]*\\)\".*/\\1/p" "$file" 2>/dev/null | head -n1 || true)"
  fi
  printf '%s' "${val:-—}"
}

do_status() {
  local state="" body="" pid=""
  state="$(systemd_state || true)"
  printf 'checkout: %s\n' "$ROOT"
  printf 'var:      %s\n' "$VAR_DIR"
  printf 'порт:     %s (%s)\n' "$PORT" "$HOST"
  printf 'python:   %s\n' "$PYTHON"
  if systemd_state >/dev/null; then
    printf 'systemd:  доступен (%s)\n' "$state"
    printf '  liquidity-desk.service: %s\n' "$(systemctl is-active liquidity-desk.service 2>/dev/null || true)"
    printf '  watchdog.timer: %s\n' "$(systemctl is-active liquidity-desk-watchdog.timer 2>/dev/null || true)"
    printf '  backup.timer: %s\n' "$(systemctl is-active liquidity-desk-backup.timer 2>/dev/null || true)"
    printf '  backfill.timer: %s\n' "$(systemctl is-active liquidity-desk-backfill.timer 2>/dev/null || true)"
  else
    printf 'systemd:  недоступен (%s) — используется fallback-планировщик\n' "$state"
  fi
  body="$(curl -m 3 -fsS "http://127.0.0.1:$PORT/api/desk/health" 2>/dev/null || true)"
  if [[ "${body// /}" == *'"ok":true'* ]]; then
    printf 'health:   ok (http://127.0.0.1:%s/api/desk/health)\n' "$PORT"
  else
    printf 'health:   не отвечает (http://127.0.0.1:%s/api/desk/health)\n' "$PORT"
  fi
  pid="$(find_our_pid || true)"
  if [[ -n "$pid" ]]; then
    printf 'desk_app: работает pid=%s\n' "$pid"
  else
    printf 'desk_app: не запущен (в этом checkout/порту)\n'
  fi
  if scheduler_loop_pid_alive; then
    printf 'планировщик: работает pid=%s (лог %s/ops_scheduler.log)\n' \
      "$(tr -dc '0-9' < "$VAR_DIR/scheduler_loop.pid" 2>/dev/null || true)" "$LOG_DIR"
  else
    printf 'планировщик: не запущен\n'
  fi
  if watchdog_loop_pid_alive; then
    printf 'watchdog-петля (устаревшая): работает pid=%s — ops/install.sh install заменит её планировщиком\n' \
      "$(tr -dc '0-9' < "$VAR_DIR/watchdog_loop.pid" 2>/dev/null || true)"
  fi
  printf 'расписание: бэкап=%s, бэкфилл=%s (%s/ops_schedule.json)\n' \
    "$(schedule_value last_backup_date)" "$(schedule_value last_backfill_week)" "$VAR_DIR"
  exit 0
}

case "$ACTION" in
  status) do_status ;;
  print|--print) print_instructions ;;
  install) do_install ;;
  uninstall) do_uninstall ;;
  help|-h|--help)
    cat <<EOF
Использование: ops/install.sh [status|print|install|uninstall|help]
  status     — показать состояние desk_app/health/systemd/fallback-петли (по умолчанию ничего не меняет)
  print      — напечатать инструкции по включению (режим по умолчанию)
  install    — установить systemd-юниты или включить fallback-планировщик (scheduler_loop.sh)
  uninstall  — остановить и удалить юниты/планировщик/старую watchdog-петлю
EOF
    ;;
  *)
    printf 'неизвестное действие: %s\n' "$ACTION" >&2
    printf 'см. ops/install.sh help\n' >&2
    exit 2
    ;;
esac
