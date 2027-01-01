#!/usr/bin/env bash
# ops/install.sh — установка/печать инструкций по эксплуатации liquidity-desk.
# Режимы: status (по умолчанию — печать инструкций), install, uninstall, help.
# systemd определяется по /run/systemd/system и systemctl is-system-running;
# если его нет — включается fallback: watchdog-петля через nohup + cron-строки.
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

print_cron_lines() {
  printf '15 3 * * * %s/ops/backup_journal.sh >> %s/backup.log 2>&1\n' "$ROOT" "$LOG_DIR"
  printf '30 4 * * 0 %s/ops/backfill_weekly.sh >> %s/backfill.log 2>&1\n' "$ROOT" "$LOG_DIR"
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
  # вручную:
  setsid nohup $ROOT/ops/watchdog_loop.sh >> $LOG_DIR/watchdog.log 2>&1 < /dev/null &
  # бэкап и бэкфилл — через cron (или вручную):
$(print_cron_lines)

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

loop_pid_alive() {
  local pid=""
  [[ -f "$VAR_DIR/watchdog_loop.pid" ]] || return 1
  pid="$(tr -dc '0-9' < "$VAR_DIR/watchdog_loop.pid" 2>/dev/null || true)"
  [[ -n "$pid" ]] || return 1
  pid_alive "$pid" || return 1
  local cmdline
  cmdline="$({ tr '\0' ' ' < "/proc/$pid/cmdline"; } 2>/dev/null || true)"
  [[ "$cmdline" == *"watchdog_loop.sh"* ]]
}

start_fallback_loop() {
  mkdir -p "$VAR_DIR" "$LOG_DIR"
  if loop_pid_alive; then
    printf 'watchdog-петля уже запущена pid=%s\n' \
      "$(tr -dc '0-9' < "$VAR_DIR/watchdog_loop.pid" 2>/dev/null || true)"
    return 0
  fi
  setsid nohup "$ROOT/ops/watchdog_loop.sh" >> "$LOG_DIR/watchdog.log" 2>&1 < /dev/null &
  sleep 0.5
  if loop_pid_alive; then
    printf 'watchdog-петля запущена pid=%s (лог: %s/watchdog.log)\n' \
      "$(tr -dc '0-9' < "$VAR_DIR/watchdog_loop.pid" 2>/dev/null || true)" "$LOG_DIR"
  else
    printf 'watchdog-петля не подтвердилась; проверьте %s/watchdog.log\n' "$LOG_DIR"
  fi
}

install_cron() {
  local current=""
  if command -v crontab >/dev/null 2>&1; then
    current="$(crontab -l 2>/dev/null || true)"
    if [[ "$current" != *"# liquidity-desk ops"* ]]; then
      {
        if [[ -n "$current" ]]; then printf '%s\n' "$current"; fi
        printf '# liquidity-desk ops\n'
        print_cron_lines
      } | crontab -
      printf 'cron: задачи добавлены\n'
    else
      printf 'cron: задачи уже установлены\n'
    fi
  else
    printf 'cron недоступен (нет crontab); добавьте строки вручную:\n'
    print_cron_lines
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
  printf 'systemd недоступен (%s); включаю fallback-режим\n' "$state"
  start_fallback_loop
  install_cron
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
  if loop_pid_alive; then
    local pid
    pid="$(tr -dc '0-9' < "$VAR_DIR/watchdog_loop.pid" 2>/dev/null || true)"
    kill -TERM "$pid" 2>/dev/null || true
    sleep 0.5
    if loop_pid_alive; then kill -KILL "$pid" 2>/dev/null || true; fi
    rm -f "$VAR_DIR/watchdog_loop.pid"
    printf 'watchdog-петля остановлена pid=%s\n' "$pid"
  else
    printf 'watchdog-петля не запущена\n'
  fi
  printf 'cron-строки (если ставили) удалите вручную: crontab -e (блок «# liquidity-desk ops»)\n'
  printf 'сам desk_app не останавливается — при необходимости остановите его вручную\n'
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
    printf 'systemd:  недоступен (%s) — используется fallback-петля\n' "$state"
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
  if loop_pid_alive; then
    printf 'watchdog-петля: работает pid=%s\n' \
      "$(tr -dc '0-9' < "$VAR_DIR/watchdog_loop.pid" 2>/dev/null || true)"
  else
    printf 'watchdog-петля: не запущена\n'
  fi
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
  install    — установить systemd-юниты или включить fallback-петлю + cron
  uninstall  — остановить и удалить юниты/петлю
EOF
    ;;
  *)
    printf 'неизвестное действие: %s\n' "$ACTION" >&2
    printf 'см. ops/install.sh help\n' >&2
    exit 2
    ;;
esac
