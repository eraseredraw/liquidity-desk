#!/usr/bin/env bash
# Backup local state files into var/backups with timestamped copies.
# Keeps LD_BACKUP_KEEP latest files per run (default 7 runs).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${LD_BACKUP_DIR:-$HERE/var/backups}"
KEEP="${LD_BACKUP_KEEP:-7}"
TS="$(date -u +%Y%m%dT%H%M%SZ)"

mkdir -p "$DEST"
copied=0
for rel in \
  var/verdict_journal.json \
  var/signals_log.jsonl \
  var/ui_journal.json \
  var/event_history.json \
  var/journal.json; do
  if [ -f "$HERE/$rel" ]; then
    cp -- "$HERE/$rel" "$DEST/$TS-$(basename "$rel")"
    copied=$((copied + 1))
  fi
done

if [ "$copied" -eq 0 ]; then
  echo "nothing to backup (no state files yet)" >&2
  exit 0
fi

# Retention: newest-first across every state file, keep the newest KEEP files.
find "$DEST" -maxdepth 1 -type f -printf '%T@ %p\n' \
  | sort -rn \
  | awk "NR > $KEEP {print \$2}" \
  | while IFS= read -r old; do rm -f -- "$old"; done

echo "backup $TS: $copied files -> $DEST (keep $KEEP)"
