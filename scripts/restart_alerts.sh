#!/bin/bash
# Перезапуск двухстадийных алертов (alerts.py) в отдельной tmux-сессии.
#
# Отдельной — потому что scripts/restart_webui.sh убивает сессию `ld` целиком,
# и если гонять алерты внутри неё, рестарт веб-морды молча ронял бы уведомления.
#
#   LD_ALERTS_LIVE=1 bash scripts/restart_alerts.sh   # включить реальную отправку
source "$(dirname "$0")/_common.sh"
require_tmux
LOG_FILE="$LOG_DIR/alerts.log"

command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock

if [ "${LD_ALERTS_LIVE:-0}" = "1" ]; then
  "$PYTHON" -c "from liquidity_desk.trading import alerts; c=alerts.load_config(); c['live_send']=True; alerts.save_config(c)"
  echo "alerts: живая отправка в Telegram включена"
fi

tmux kill-session -t ld-alerts 2>/dev/null || true
tmux new-session -d -s ld-alerts \
  "cd '$ROOT' && exec '$PYTHON' -u -m liquidity_desk.trading.alerts --loop >> '$LOG_FILE' 2>&1"

sleep 2
if tmux has-session -t ld-alerts 2>/dev/null; then
  echo "alerts: сессия ld-alerts живая, лог $LOG_FILE"
else
  echo "alerts: не поднялась"; tail -20 "$LOG_FILE" 2>/dev/null || true; exit 1
fi
grep -c . alerts_log.jsonl 2>/dev/null | sed 's/^/событий в журнале: /' || true
