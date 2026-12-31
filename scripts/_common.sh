#!/usr/bin/env bash
# Shared portability helpers for Liquidity Desk service scripts.
# Source from scripts/*.sh; never execute directly.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

if [ -n "${LD_PYTHON:-}" ]; then
  if [ -x "${LD_PYTHON}" ]; then
    PYTHON="${LD_PYTHON}"
  else
    PYTHON="$(command -v "${LD_PYTHON}" 2>/dev/null || true)"
  fi
elif [ -x "$ROOT/.venv/bin/python" ]; then
  PYTHON="$ROOT/.venv/bin/python"
elif [ -x "/root/venvs/ld/bin/python" ]; then
  PYTHON="/root/venvs/ld/bin/python"
else
  PYTHON="$(command -v python3 2>/dev/null || command -v python 2>/dev/null || true)"
fi

if [ -z "$PYTHON" ] || [ ! -x "$PYTHON" ]; then
  echo "Liquidity Desk: Python не найден. Установите python3 или задайте LD_PYTHON=/path/to/python" >&2
  exit 1
fi

LOG_DIR="${LD_LOG_DIR:-/tmp/opencode}"
if ! mkdir -p "$LOG_DIR" 2>/dev/null; then
  LOG_DIR="$ROOT/var/logs"
  mkdir -p "$LOG_DIR"
fi

HOST="${LD_HOST:-127.0.0.1}"
PORT="${LD_PORT:-8000}"

require_tmux() {
  if ! command -v tmux >/dev/null 2>&1; then
    echo "Liquidity Desk: tmux не найден (нужен для фоновых сервисов; foreground: $PYTHON -m liquidity_desk.webui)" >&2
    exit 1
  fi
}
