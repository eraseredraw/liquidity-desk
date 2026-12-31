#!/bin/bash
# Наблюдатель за всеми фоновыми tmux-сессиями Liquidity Desk.
# Поднимает только упавшую сессию, живые не трогает. Идемпотентен.
#
#   bash scripts/watchdog_services.sh          # проверить и поднять
#   bash scripts/watchdog_services.sh --dry-run # только сообщить о павших
source "$(dirname "$0")/_common.sh"
require_tmux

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
    bash "$ROOT/scripts/${RESTART[$sess]}" || echo "watchdog: $sess не поднялась"
  fi
done

if [ "$failed" = "0" ]; then
  echo "watchdog: все 4 сессии живы"
fi

HEALTH=$(curl -s -m 5 "http://127.0.0.1:$PORT/api/health" 2>/dev/null || true)
PAPER_TICK=$(printf '%s' "$HEALTH" | "$PYTHON" -c "
import json, sys, time
try:
    d = json.load(sys.stdin)
except Exception:
    print('unavailable'); sys.exit(0)
s = d.get('services', {})
print('watchdog: health ok=', d.get('ok'), '|', {k: v.get('alive') for k, v in s.items()}, file=sys.stderr)
err = d.get('last_paper_tick_error')
sample_err = d.get('last_paper_tick_sample_error')
at = d.get('last_paper_tick_at')
interval = max(3600, int(d.get('paper_tick_interval_s') or 3600))
if float(d.get('uptime_s') or 0) < 180:
    print('OK: startup grace, uptime %.0fs' % float(d.get('uptime_s') or 0))
elif err:
    print('DEAD: last tick error:', str(err)[:160])
elif sample_err:
    print('DEGRADED: sample write error:', str(sample_err)[:160])
elif not at:
    print('DEAD: paper tick never ran')
else:
    age = time.time() - float(at)
    if age > interval + 300:
        print('DEAD: last tick %.0fs ago (interval %ds)' % (age, interval))
    else:
        print('OK: tick age %.0fs / %ds, samples %s' % (age, interval, d.get('paper_samples_count')))
") || true

case "$PAPER_TICK" in
  OK:*|DEGRADED:*|"") echo "watchdog: paper-tick ${PAPER_TICK:-unavailable}" ;;
  DEAD:*)
    echo "watchdog: paper-tick $PAPER_TICK"
    if [ "$DRY_RUN" = "0" ]; then
      bash "$ROOT/scripts/restart_webui.sh" || echo "watchdog: ld не поднялась"
    fi
    ;;
  unavailable) echo "watchdog: /api/health недоступен (paper-tick не проверен)" ;;
esac
