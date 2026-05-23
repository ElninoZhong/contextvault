#!/usr/bin/env bash
set -euo pipefail

PYTHON_BIN="${PYTHON_BIN:-python3}"
CONTEXTVAULT_REPO="${CONTEXTVAULT_REPO:-https://github.com/elninozhong/contextvault.git}"
CONTEXTVAULT_SOURCE_DIR="${CONTEXTVAULT_SOURCE_DIR:-$HOME/.contextvault/src}"

SCRIPT_SOURCE="${BASH_SOURCE[0]:-$0}"
SCRIPT_DIR="$(cd "$(dirname "$SCRIPT_SOURCE")" 2>/dev/null && pwd || true)"

if [[ -n "$SCRIPT_DIR" && -f "$SCRIPT_DIR/bin/install.py" ]]; then
  exec "$PYTHON_BIN" "$SCRIPT_DIR/bin/install.py" "$@"
fi

if ! command -v git >/dev/null 2>&1; then
  echo "git is required for one-line remote install." >&2
  exit 1
fi

if [[ -d "$CONTEXTVAULT_SOURCE_DIR/.git" ]]; then
  git -C "$CONTEXTVAULT_SOURCE_DIR" pull --ff-only
else
  rm -rf "$CONTEXTVAULT_SOURCE_DIR"
  git clone --depth 1 "$CONTEXTVAULT_REPO" "$CONTEXTVAULT_SOURCE_DIR"
fi

exec "$PYTHON_BIN" "$CONTEXTVAULT_SOURCE_DIR/bin/install.py" "$@"
