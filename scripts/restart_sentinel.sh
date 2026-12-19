#!/bin/bash
# Перезапуск фонового sentinel (agent loop + автозапись signals_log).
#
# Отдельная tmux-сессия `ld-sentinel`: рестарт webui (`ld`) и alerts
# (`ld-alerts`) не должен молча убивать наблюдение за рынком.
cd /root/work/liquidity-desk || exit 1

command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock

tmux kill-session -t ld-sentinel 2>/dev/null
tmux new-session -d -s ld-sentinel \
  "cd $(pwd) && exec /root/venvs/ld/bin/python -u -m liquidity_desk.trading.sentinel >> /tmp/opencode/sentinel.log 2>&1"

sleep 2
if tmux ls 2>/dev/null | grep -q '^ld-sentinel:'; then
  echo "sentinel: сессия ld-sentinel живая, лог /tmp/opencode/sentinel.log"
else
  echo "sentinel: не поднялся"; tail -20 /tmp/opencode/sentinel.log; exit 1
fi
