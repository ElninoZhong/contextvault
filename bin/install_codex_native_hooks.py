#!/usr/bin/env python3
"""Install ContextVault Codex native hooks into ~/.codex/hooks.json.

The generated hook config lives at $CONTEXTVAULT_HOME/codex-hooks.json so users
can review it before merging. This installer refreshes ContextVault-managed
entries without removing unrelated Codex hooks.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any


HOME = Path.home()
VAULT = Path(os.environ.get("CONTEXTVAULT_HOME", str(HOME / "ContextVault"))).expanduser()
SOURCE = VAULT / "codex-hooks.json"
TARGET = HOME / ".codex" / "hooks.json"


def load_json(path: Path, default: dict[str, Any] | None = None) -> dict[str, Any]:
    if not path.exists():
        return copy.deepcopy(default or {})
    return json.loads(path.read_text(encoding="utf-8"))


def command_key(group: dict[str, Any]) -> tuple[str | None, tuple[str, ...]]:
    hooks = group.get("hooks") if isinstance(group, dict) else None
    commands: list[str] = []
    if isinstance(hooks, list):
        for hook in hooks:
            if isinstance(hook, dict) and isinstance(hook.get("command"), str):
                commands.append(hook["command"])
    return (group.get("matcher") if isinstance(group, dict) else None, tuple(commands))


def is_contextvault_codex_group(group: dict[str, Any]) -> bool:
    hooks = group.get("hooks") if isinstance(group, dict) else None
    if not isinstance(hooks, list):
        return False
    return any(
        isinstance(hook, dict)
        and isinstance(hook.get("command"), str)
        and "context_guard.py" in hook["command"]
        and "codex-" in hook["command"]
        for hook in hooks
    )


def merge_hooks(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(existing) if existing else {"hooks": {}}
    merged.setdefault("hooks", {})
    for event_name in list(merged["hooks"].keys()):
        event_groups = merged["hooks"].get(event_name)
        if not isinstance(event_groups, list):
            continue
        filtered_groups = [
            group
            for group in event_groups
            if not (isinstance(group, dict) and is_contextvault_codex_group(group))
        ]
        if filtered_groups:
            merged["hooks"][event_name] = filtered_groups
        else:
            del merged["hooks"][event_name]

    for event_name, incoming_groups in incoming.get("hooks", {}).items():
        event_groups = merged["hooks"].setdefault(event_name, [])
        existing_by_key = {
            command_key(group): index
            for index, group in enumerate(event_groups)
            if isinstance(group, dict)
        }
        for group in incoming_groups:
            key = command_key(group)
            if key in existing_by_key:
                event_groups[existing_by_key[key]] = copy.deepcopy(group)
            else:
                event_groups.append(copy.deepcopy(group))
                existing_by_key[key] = len(event_groups) - 1
    return merged


def backup_target(target: Path) -> str:
    if not target.exists():
        return ""
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    backup = target.with_name(f"{target.name}.backup-{stamp}")
    shutil.copy2(target, backup)
    return str(backup)


def install_hooks(source: Path = SOURCE, target: Path = TARGET, dry_run: bool = False) -> dict[str, Any]:
    incoming = load_json(source)
    existing = load_json(target, {"hooks": {}})
    merged = merge_hooks(existing, incoming)
    if dry_run:
        return merged
    backup = backup_target(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"target": str(target), "backup": backup, "hooks": merged.get("hooks", {})}


def main() -> int:
    parser = argparse.ArgumentParser(description="Install ContextVault Codex hooks.")
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--target", type=Path, default=TARGET)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    result = install_hooks(args.source.expanduser(), args.target.expanduser(), args.dry_run)
    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result.get("backup"):
        print(f"Installed ContextVault Codex hooks; backup: {result['backup']}")
    else:
        print("Installed ContextVault Codex hooks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
