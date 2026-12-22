#!/bin/bash
# Перезапуск long-polling Telegram-бота (telegram_bot.py) в отдельной tmux-сессии.
cd /root/work/liquidity-desk || exit 1

command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock

tmux kill-session -t ld-bot 2>/dev/null
tmux new-session -d -s ld-bot \
  "cd $(pwd) && exec /root/venvs/ld/bin/python -u -m liquidity_desk.trading.telegram_bot >> /tmp/opencode/telegram_bot.log 2>&1"

sleep 2
if tmux ls 2>/dev/null | grep -q '^ld-bot:'; then
  echo "bot: сессия ld-bot живая, лог /tmp/opencode/telegram_bot.log"
else
  echo "bot: не поднялась"; tail -20 /tmp/opencode/telegram_bot.log; exit 1
fi
