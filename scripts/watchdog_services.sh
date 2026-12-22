#!/bin/bash
# Наблюдатель за всеми фоновыми tmux-сессиями Liquidity Desk.
# Поднимает только упавшую сессию, живые не трогает. Идемпотентен.
#
#   bash scripts/watchdog_services.sh          # проверить и поднять
#   bash scripts/watchdog_services.sh --dry-run # только сообщить о павших
cd /root/work/liquidity-desk || exit 1

DRY_RUN=0
[ "${1:-}" = "--dry-run" ] && DRY_RUN=1

declare -A RESTART=(
  [ld]="restart_webui.sh"
  [ld-sentinel]="restart_sentinel.sh"
  [ld-alerts]="restart_alerts.sh"
  [ld-bot]="restart_bot.sh"
)

failed=0
for sess in ld ld-sentinel ld-alerts ld-bot; do
  if tmux has-session -t "$sess" 2>/dev/null; then
    continue
  fi
  echo "watchdog: $sess DOWN"
  failed=$((failed + 1))
  if [ "$DRY_RUN" = "0" ]; then
    bash "scripts/${RESTART[$sess]}" || echo "watchdog: $sess не поднялась"
  fi
done

if [ "$failed" = "0" ]; then
  echo "watchdog: все 4 сессии живы"
fi

curl -s -m 5 http://127.0.0.1:8000/api/health | /root/venvs/ld/bin/python -c "
import sys, json
try:
    d = json.load(sys.stdin)
except Exception:
    print('watchdog: /api/health недоступен'); sys.exit(1)
s = d.get('services', {})
print('watchdog: health ok=', d.get('ok'), '|', {k: v.get('alive') for k, v in s.items()})
" || true
