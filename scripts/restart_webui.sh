#!/bin/bash
# Перезапуск webui (локально или на Termux/телефоне).
#
#   bash scripts/restart_webui.sh
#   LD_HOST=0.0.0.0 bash scripts/restart_webui.sh   # доступ по Wi-Fi с других устройств
#   LD_PORT=8001 LD_PYTHON=/path/to/python bash scripts/restart_webui.sh
#
# Портируемо: путь к репозиторию, Python, порт и каталог логов берутся из
# scripts/_common.sh; хардкод /root/work и /root/venvs больше не нужен.
source "$(dirname "$0")/_common.sh"
require_tmux

PAPER_TICK_S="${LD_PAPER_TICK_S:-3600}"
PAPER_AUTO="${LD_PAPER_AUTO:-1}"
START_WAIT_S="${LD_START_WAIT_S:-150}"
LOG_FILE="$LOG_DIR/webui.log"

command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock

# старую сессию и осиротевшие процессы — вниз
tmux kill-session -t ld 2>/dev/null || true
for pid in $(pgrep -f 'python.*liquidity_desk\.webui' 2>/dev/null || true); do
  cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)
  case "$cmd" in
    *bash*|*pgrep*|*tmux*|*restart_webui*) continue ;;
  esac
  kill "$pid" 2>/dev/null || true
done
sleep 1

tmux new-session -d -s ld \
  "cd '$ROOT' && LD_HOST='$HOST' LD_PORT='$PORT' LD_PAPER_TICK_S='$PAPER_TICK_S' LD_PAPER_AUTO='$PAPER_AUTO' exec '$PYTHON' -u -m liquidity_desk.webui >> '$LOG_FILE' 2>&1"

# прогрев кэша свечей и импортов занимает до ~1 мин при медленной сети
code=000
tries=$(( (START_WAIT_S + 1) / 2 ))
for _ in $(seq 1 "$tries"); do
  code=$(curl -s -m 3 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/health" 2>/dev/null || true)
  [ "$code" = "200" ] && break
  sleep 2
done

echo "деск:  http://$HOST:$PORT/ (health /api/health -> ${code:-000})"
echo "лог:   $LOG_FILE"
if [ "$code" != "200" ]; then
  echo "не поднялось:"
  tail -20 "$LOG_FILE" 2>/dev/null || true
  exit 1
fi
