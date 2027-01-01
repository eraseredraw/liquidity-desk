#!/usr/bin/env bash
# ops/backup_journal.sh — ежедневный бэкап журнала, состояния forward/replay и config/costs*.json.
# Каталог var/backups/<YYYY-MM-DD>/ (gzip, атомарная публикация), хранение 14 дней.
# Секреты (config/data_source.json, alerts_config.json) не копируются. Отсутствие файлов — не ошибка.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=ops/lib.sh
source "$SCRIPT_DIR/lib.sh"
resolve_paths

BACKUP_DIR="${LD_BACKUP_DIR:-$VAR_DIR/backups}"
KEEP_DAYS="${LD_BACKUP_KEEP_DAYS:-14}"
DATE="${LD_BACKUP_DATE:-$(date -u +%F)}"
LOG="${LD_BACKUP_LOG:-$LOG_DIR/backup.log}"
TARGET="$BACKUP_DIR/$DATE"
STAGING="$BACKUP_DIR/.staging-$DATE-$$"

if (( KEEP_DAYS < 1 )); then
  KEEP_DAYS=1
fi

mkdir -p "$BACKUP_DIR" "$LOG_DIR" "$(dirname "$LOG")"
log() {
  printf '%s [backup] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >> "$LOG"
}

mkdir -p "$STAGING"
cleanup() { rm -rf "$STAGING"; }
trap cleanup EXIT

backup_one() {
  local src="$1" name="$2" dest="$STAGING/$2"
  if [[ -f "$src" ]]; then
    if gzip -c "$src" > "$dest.tmp" && mv -f "$dest.tmp" "$dest"; then
      log "упакован $(basename "$src") -> $name ($(wc -c < "$dest" | tr -d ' ') байт)"
    else
      rm -f "$dest.tmp"
      log "ошибка упаковки $src"
    fi
    return 0
  fi
  log "пропуск: нет файла $(basename "$src")"
  return 0
}

backup_one "$VAR_DIR/desk_predictions.jsonl" "desk_predictions.jsonl.gz"
backup_one "$VAR_DIR/desk_forward.json" "desk_forward.json.gz"
backup_one "$VAR_DIR/desk_forward_daily.json" "desk_forward_daily.json.gz"
backup_one "$VAR_DIR/desk_replay.json" "desk_replay.json.gz"
backup_one "$VAR_DIR/desk_replay_journal.jsonl" "desk_replay_journal.jsonl.gz"
backup_one "$VAR_DIR/desk_settings.json" "desk_settings.json.gz"

for cfg in "$ROOT"/config/costs*.json; do
  [[ -e "$cfg" ]] || continue
  backup_one "$cfg" "$(basename "$cfg").gz"
done

if compgen -G "$STAGING/*" >/dev/null; then
  printf 'created_at_utc=%s\nsource_root=%s\nvar_dir=%s\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$ROOT" "$VAR_DIR" > "$STAGING/manifest.txt"
  if [[ -d "$TARGET" ]]; then
    for f in "$STAGING"/*; do
      mv -f "$f" "$TARGET/$(basename "$f")"
    done
    log "бэкап дополнен: $TARGET"
  else
    mv "$STAGING" "$TARGET"
    log "бэкап создан: $TARGET"
  fi
else
  log "нечего бэкапить: исходных файлов нет"
fi

while IFS= read -r old; do
  [[ -n "$old" ]] || continue
  rm -rf "$old"
  log "удалён старый бэкап: $(basename "$old")"
done < <(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d \
  -name '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' \
  -mtime +"$((KEEP_DAYS - 1))" 2>/dev/null | sort)

find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '.staging-*' -mtime +0 \
  -exec rm -rf {} + 2>/dev/null || true

exit 0
