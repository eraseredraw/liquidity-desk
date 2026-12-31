#!/bin/bash
# Перезапуск long-polling Telegram-бота (telegram_bot.py) в отдельной tmux-сессии.
source "$(dirname "$0")/_common.sh"
require_tmux
LOG_FILE="$LOG_DIR/telegram_bot.log"

command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock

tmux kill-session -t ld-bot 2>/dev/null || true
tmux new-session -d -s ld-bot \
  "cd '$ROOT' && exec '$PYTHON' -u -m liquidity_desk.trading.telegram_bot >> '$LOG_FILE' 2>&1"

sleep 2
if tmux has-session -t ld-bot 2>/dev/null; then
  echo "bot: сессия ld-bot живая, лог $LOG_FILE"
else
  echo "bot: не поднялась"; tail -20 "$LOG_FILE" 2>/dev/null || true; exit 1
fi
