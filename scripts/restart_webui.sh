#!/bin/bash
# Перезапуск webui на телефоне (Termux).
#
# Зачем tmux: обычный `setsid ... &` Android выгружает вместе с приложением
# Termux, и localhost «перестаёт открываться» без единой строки в логе — так и
# случилось 15.12. tmux-сессия переживает закрытие оболочки, wake-lock не даёт
# системе усыпить процесс.
#
#   LD_HOST=0.0.0.0 bash scripts/restart_webui.sh   # доступ по Wi-Fi с других устройств
#
cd /root/work/liquidity-desk || exit 1

HOST="${LD_HOST:-127.0.0.1}"
PORT="${LD_PORT:-8000}"
# Автономный paper-контур внутри деска (без брокера и реальных денег):
# фоновый тик раз в закрытую H1-свечу + paper-only сигнал/ордер-лайфсайкл.
# Каждый тик пишет наблюдаемую выборку в var/paper_samples.jsonl через
# fail-closed quality/integrity gate; LD_PAPER_* можно переопределить снаружи.
PAPER_TICK_S="${LD_PAPER_TICK_S:-3600}"
PAPER_AUTO="${LD_PAPER_AUTO:-1}"

command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock

# старую сессию и осиротевшие процессы — вниз
tmux kill-session -t ld 2>/dev/null
for pid in $(pgrep -f 'ld/bin/python.*liquidity_desk\.webui|ld/bin/python.*webui\.py' 2>/dev/null); do
  cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)
  case "$cmd" in
    *bash*|*pgrep*|*tmux*) continue ;;
  esac
  kill "$pid" 2>/dev/null
done
sleep 1

tmux new-session -d -s ld \
  "cd $(pwd) && LD_HOST=$HOST LD_PORT=$PORT LD_PAPER_TICK_S=$PAPER_TICK_S LD_PAPER_AUTO=$PAPER_AUTO exec /root/venvs/ld/bin/python -u -m liquidity_desk.webui > /tmp/opencode/webui.log 2>&1"

# прогрев кэша свечей и импортов занимает до ~1 мин при медленной сети
for _ in $(seq 1 30); do
  code=$(curl -s -m 3 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/health")
  [ "$code" = "200" ] && break
  sleep 2
done

echo "деск:  http://$HOST:$PORT/ (health /api/health -> $code)"
echo "лог:   /tmp/opencode/webui.log"
if [ "$code" != "200" ]; then
  echo "не поднялось:"
  tail -20 /tmp/opencode/webui.log
  exit 1
fi
