#!/bin/bash
# Перезапуск D1 Breakout сканера/алертов в отдельной tmux-сессии.
# Требует TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID (env) или telegram в data_source.json.
source "$(dirname "$0")/_common.sh"
require_tmux
LOG_FILE="$LOG_DIR/d1_alerts.log"

tmux kill-session -t ld-d1 2>/dev/null || true
tmux new-session -d -s ld-d1 \
  "cd '$ROOT' && exec '$PYTHON' -u -m liquidity_desk.trading.d1_breakout --loop --interval 300 >> '$LOG_FILE' 2>&1"

sleep 2
if tmux has-session -t ld-d1 2>/dev/null; then
  echo "d1 alerts: сессия ld-d1 живая, лог $LOG_FILE"
else
  echo "d1 alerts: не поднялась"; tail -20 "$LOG_FILE" 2>/dev/null || true; exit 1
fi
