#!/usr/bin/env bash
set -euo pipefail

VAULT="${CONTEXTVAULT_HOME:-$HOME/ContextVault}"
LABEL="${CONTEXTVAULT_LAUNCH_AGENT_LABEL:-io.github.contextvault.codex-watchdog}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if command -v launchctl >/dev/null 2>&1 && [[ -f "$PLIST" ]]; then
  launchctl bootout "gui/$(id -u)" "$PLIST" >/dev/null 2>&1 || true
fi

if [[ -f "$PLIST" ]]; then
  rm -f "$PLIST"
fi

echo "ContextVault launch agent removed."
echo "Runtime data was not deleted: $VAULT"
echo "Remove that directory manually if you no longer need its handoffs/raw backups."
