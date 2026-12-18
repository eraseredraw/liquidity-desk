#!/bin/bash
# Перезапуск двухстадийных алертов (alerts.py) в отдельной tmux-сессии.
#
# Отдельной — потому что scripts/restart_webui.sh убивает сессию `ld` целиком,
# и если гонять алерты внутри неё, рестарт веб-морды молча ронял бы уведомления.
#
#   LD_ALERTS_LIVE=1 bash scripts/restart_alerts.sh   # включить реальную отправку
cd /root/work/liquidity-desk || exit 1

command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock

if [ "${LD_ALERTS_LIVE:-0}" = "1" ]; then
  cd $(pwd) && /root/venvs/ld/bin/python -c "from liquidity_desk.trading import alerts; c=alerts.load_config(); c['live_send']=True; alerts.save_config(c)"
  echo "alerts: живая отправка в Telegram включена"
fi

tmux kill-session -t ld-alerts 2>/dev/null
tmux new-session -d -s ld-alerts \
  "cd $(pwd) && exec /root/venvs/ld/bin/python -u -m liquidity_desk.trading.alerts --loop >> /tmp/opencode/alerts.log 2>&1"

sleep 2
if tmux ls 2>/dev/null | grep -q '^ld-alerts:'; then
  echo "alerts: сессия ld-alerts живая, лог /tmp/opencode/alerts.log"
else
  echo "alerts: не поднялась"; tail -20 /tmp/opencode/alerts.log; exit 1
fi
grep -c . alerts_log.jsonl 2>/dev/null | sed 's/^/событий в журнале: /'
