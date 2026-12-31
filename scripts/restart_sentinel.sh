#!/bin/bash
# Перезапуск фонового sentinel (agent loop + автозапись signals_log).
#
# Отдельная tmux-сессия `ld-sentinel`: рестарт webui (`ld`) и alerts
# (`ld-alerts`) не должен молча убивать наблюдение за рынком.
source "$(dirname "$0")/_common.sh"
require_tmux
LOG_FILE="$LOG_DIR/sentinel.log"

command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock

tmux kill-session -t ld-sentinel 2>/dev/null || true
tmux new-session -d -s ld-sentinel \
  "cd '$ROOT' && exec '$PYTHON' -u -m liquidity_desk.trading.sentinel >> '$LOG_FILE' 2>&1"

sleep 2
if tmux has-session -t ld-sentinel 2>/dev/null; then
  echo "sentinel: сессия ld-sentinel живая, лог $LOG_FILE"
else
  echo "sentinel: не поднялся"; tail -20 "$LOG_FILE" 2>/dev/null || true; exit 1
fi
