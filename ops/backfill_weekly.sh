#!/usr/bin/env bash
# ops/backfill_weekly.sh — недельный прогон backfill с логом в var/logs/backfill.log.
# Перед прогоном сохраняет gzip-копию текущего журнала в var/backups/pre_backfill/
# (сам backfill пишет append-only и копий не делает). Lock не даёт запускать два прогона.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=ops/lib.sh
source "$SCRIPT_DIR/lib.sh"
resolve_paths
export_var_env

LOG="${LD_BACKFILL_LOG:-$LOG_DIR/backfill.log}"
PRE_DIR="${LD_PRE_BACKFILL_DIR:-$VAR_DIR/backups/pre_backfill}"
KEEP_DAYS="${LD_PRE_BACKFILL_KEEP_DAYS:-30}"
LOCK_FILE="${LD_BACKFILL_LOCK:-$VAR_DIR/backfill.lock}"
JOURNAL="$LD_DESK_JOURNAL"

if (( KEEP_DAYS < 1 )); then
  KEEP_DAYS=1
fi

mkdir -p "$VAR_DIR" "$LOG_DIR" "$PRE_DIR" "$(dirname "$LOG")" "$(dirname "$LOCK_FILE")"

log() {
  printf '%s [backfill_weekly] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >> "$LOG"
}

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  log "lock занят: бэкфилл уже идёт, выход"
  exit 0
fi

if [[ -f "$JOURNAL" ]]; then
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  copy="$PRE_DIR/desk_predictions.$stamp.$$.jsonl.gz"
  tmp="$copy.tmp.$$"
  if gzip -c "$JOURNAL" > "$tmp" && mv -f "$tmp" "$copy"; then
    log "копия журнала перед бэкфиллом: $copy ($(wc -c < "$copy" | tr -d ' ') байт gz)"
  else
    rm -f "$tmp"
    log "не удалось сохранить копию журнала; прогон продолжается (журнал append-only)"
  fi
  find "$PRE_DIR" -maxdepth 1 -type f -name 'desk_predictions.*.jsonl.gz' \
    -mtime +"$((KEEP_DAYS - 1))" -delete 2>/dev/null || true
else
  log "журнал ещё не создан: $JOURNAL (бэкфилл создаст его с нуля)"
fi

cd "$ROOT"
log "старт бэкфилла: $PYTHON -m liquidity_desk.desk.backfill $*"
set +e
"$PYTHON" -m liquidity_desk.desk.backfill "$@" >>"$LOG" 2>&1
rc=$?
set -e
if (( rc == 0 )); then
  log "бэкфилл завершён успешно"
else
  log "бэкфилл завершился с кодом $rc"
fi
exit "$rc"
