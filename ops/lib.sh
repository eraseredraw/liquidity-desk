#!/usr/bin/env bash
# ops/lib.sh — общие функции эксплуатационных скриптов liquidity-desk.
# Подключается через source; сама по себе ничего не запускает.

resolve_paths() {
  local lib_dir
  lib_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  ROOT="${LD_REPO_ROOT:-$(cd "$lib_dir/.." && pwd)}"
  VAR_DIR="${LD_VAR_DIR:-$ROOT/var}"
  LOG_DIR="${LD_LOG_DIR:-$VAR_DIR/logs}"
  PORT="${LD_DESK_PORT:-8000}"
  HOST="${LD_DESK_HOST:-127.0.0.1}"
  PID_FILE="${LD_DESK_PID_FILE:-$VAR_DIR/desk_app.pid}"
  LOCK_FILE="${LD_DESK_LOCK_FILE:-$VAR_DIR/desk_app.lock}"
  if [[ -n "${LD_PYTHON:-}" ]]; then
    PYTHON="$LD_PYTHON"
  elif [[ -x "$HOME/.capy/work/ld-venv/bin/python" ]]; then
    PYTHON="$HOME/.capy/work/ld-venv/bin/python"
  elif command -v python3 >/dev/null 2>&1; then
    PYTHON="$(command -v python3)"
  else
    PYTHON="python3"
  fi
}

export_var_env() {
  export LD_DESK_PORT="$PORT"
  export LD_DESK_HOST="$HOST"
  export LD_DESK_JOURNAL="${LD_DESK_JOURNAL:-$VAR_DIR/desk_predictions.jsonl}"
  export LD_DESK_SETTINGS="${LD_DESK_SETTINGS:-$VAR_DIR/desk_settings.json}"
  export LD_DESK_FORWARD_STATE="${LD_DESK_FORWARD_STATE:-$VAR_DIR/desk_forward.json}"
  export LD_DESK_FORWARD_DAILY="${LD_DESK_FORWARD_DAILY:-$VAR_DIR/desk_forward_daily.json}"
  export LD_DESK_REPLAY="${LD_DESK_REPLAY:-$VAR_DIR/desk_replay.json}"
  export LD_DESK_REPLAY_JOURNAL="${LD_DESK_REPLAY_JOURNAL:-$VAR_DIR/desk_replay_journal.jsonl}"
  export LD_DESK_CACHE_DIR="${LD_DESK_CACHE_DIR:-$VAR_DIR/desk_cache}"
  export LD_DESK_BACKFILL_CACHE="${LD_DESK_BACKFILL_CACHE:-$VAR_DIR/desk_cache/backfill}"
  export LD_D1_SIGNALS="${LD_D1_SIGNALS:-$VAR_DIR/d1_signals.json}"
  export LD_MTF_SIGNALS="${LD_MTF_SIGNALS:-$VAR_DIR/mtf_signals.json}"
  export LD_SIGNALS_LOG="${LD_SIGNALS_LOG:-$VAR_DIR/signals_log.json}"
  export LD_PAPER_STATE="${LD_PAPER_STATE:-$VAR_DIR/paper_state.json}"
}

pid_alive() {
  local pid="$1" stat rest state
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  stat="$(cat "/proc/$pid/stat" 2>/dev/null || true)"
  rest="${stat##*) }"
  if [[ -n "$rest" ]]; then
    state="${rest%% *}"
    [[ "$state" != "Z" ]] || return 1
  fi
  return 0
}

# Процесс считается «нашим», только если это desk_app из этого checkout и с этим портом.
# Чужой процесс (другой checkout/порт, в т.ч. продакшн на :8000) никогда не трогаем.
# Первый токен cmdline обязан быть python*, и рядом должны стоять токены
# «-m liquidity_desk.desk_app» — shell/скрипт с текстом имени модуля не подходит.
is_our_desk_pid() {
  local pid="$1" cmdline cwd root_real envport base found i
  local -a argv
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  pid_alive "$pid" || return 1
  cmdline="$({ tr '\0' ' ' < "/proc/$pid/cmdline"; } 2>/dev/null || true)"
  [[ -n "$cmdline" ]] || return 1
  read -r -a argv <<< "$cmdline"
  (( ${#argv[@]} >= 3 )) || return 1
  base="${argv[0]##*/}"
  [[ "$base" == python* ]] || return 1
  found=0
  for ((i = 1; i < ${#argv[@]} - 1; i++)); do
    if [[ "${argv[$i]}" == "-m" && "${argv[$((i + 1))]}" == "liquidity_desk.desk_app" ]]; then
      found=1
      break
    fi
  done
  (( found == 1 )) || return 1
  cwd="$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)"
  root_real="$(readlink -f "$ROOT" 2>/dev/null || printf '%s' "$ROOT")"
  [[ -n "$cwd" && "$cwd" == "$root_real" ]] || return 1
  if [[ -r "/proc/$pid/environ" ]]; then
    envport="$({ tr '\0' '\n' < "/proc/$pid/environ" | sed -n 's/^LD_DESK_PORT=//p' | head -n1; } 2>/dev/null || true)"
    if [[ -n "$envport" && "$envport" != "$PORT" ]]; then
      return 1
    fi
  fi
  return 0
}

pid_from_file() {
  local pid=""
  if [[ -f "$PID_FILE" ]]; then
    pid="$(tr -dc '0-9' < "$PID_FILE" 2>/dev/null || true)"
  fi
  printf '%s' "$pid"
}

find_our_pid() {
  local pid d
  pid="$(pid_from_file)"
  if is_our_desk_pid "$pid"; then
    printf '%s' "$pid"
    return 0
  fi
  for d in /proc/[0-9]*; do
    pid="${d#/proc/}"
    [[ "$pid" == "$$" ]] && continue
    if is_our_desk_pid "$pid"; then
      printf '%s' "$pid"
      return 0
    fi
  done
  return 1
}

stop_pid() {
  local pid="$1" i
  is_our_desk_pid "$pid" || return 0
  kill -TERM "$pid" 2>/dev/null || true
  for i in $(seq 1 20); do
    is_our_desk_pid "$pid" || return 0
    sleep 0.5
  done
  kill -KILL "$pid" 2>/dev/null || true
  for i in $(seq 1 10); do
    is_our_desk_pid "$pid" || return 0
    sleep 0.2
  done
  return 0
}
