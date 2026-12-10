#!/bin/bash
# Перезапуск webui: убиваем только процесс-интерпретатор, не свои оболочки.
cd /root/work/liquidity-desk || exit 1
for pid in $(pgrep -f 'ld/bin/python webui' 2>/dev/null); do
  cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)
  case "$cmd" in
    */bash*|*pgrep*) continue ;;
  esac
  kill "$pid" 2>/dev/null
done
sleep 2
setsid env LD_HOST=0.0.0.0 /root/venvs/ld/bin/python webui.py > /tmp/opencode/webui.log 2>&1 < /dev/null &
sleep 15
for u in / /desk /api/health "/api/chart?symbol=GBPJPY&interval=1h&range_=2mo" "/api/chart?symbol=GBPJPY&interval=99x&range_=2mo" /api/market/quotes /api/report/html /api/assistant-forecast/latest; do
  printf '%-52s ' "$u"
  curl -sS -o /tmp/o.json -w '%{http_code}\n' --max-time 30 "http://127.0.0.1:8000$u"
done
echo '--- chart из кэша (второй вызов):'
curl -sS --max-time 20 'http://127.0.0.1:8000/api/chart?symbol=GBPJPY&interval=1h&range_=2mo' | head -c 70
echo
echo '--- лог:'
tail -3 /tmp/opencode/webui.log
