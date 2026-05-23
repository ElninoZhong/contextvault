#!/usr/bin/env python3
"""Install ContextVault into a user's home directory."""

from __future__ import annotations

import argparse
import copy
import json
import os
import plistlib
import platform
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_NAMES = ["context_guard.py", "codex_watchdog.py", "install_codex_native_hooks.py"]
LAUNCH_AGENT_LABEL = "io.github.contextvault.codex-watchdog"


def shell_command(parts: list[str]) -> str:
    return " ".join(shlex.quote(part) for part in parts)


def load_json(path: Path, default: dict[str, Any] | None = None) -> dict[str, Any]:
    if not path.exists():
        return copy.deepcopy(default or {})
    return json.loads(path.read_text(encoding="utf-8"))


def is_contextvault_claude_group(group: dict[str, Any]) -> bool:
    hooks = group.get("hooks") if isinstance(group, dict) else None
    if not isinstance(hooks, list):
        return False
    return any(
        isinstance(hook, dict)
        and isinstance(hook.get("command"), str)
        and "context_guard.py" in hook["command"]
        and (" precompact" in hook["command"] or " postcompact" in hook["command"])
        for hook in hooks
    )


def merge_claude_hooks(
    existing: dict[str, Any],
    precompact_command: str,
    postcompact_command: str,
) -> dict[str, Any]:
    merged = copy.deepcopy(existing) if existing else {}
    hooks = merged.setdefault("hooks", {})
    for event_name in ("PreCompact", "PostCompact"):
        groups = hooks.get(event_name, [])
        if isinstance(groups, list):
            groups = [
                group
                for group in groups
                if not (isinstance(group, dict) and is_contextvault_claude_group(group))
            ]
        else:
            groups = []
        command = precompact_command if event_name == "PreCompact" else postcompact_command
        timeout = 30 if event_name == "PreCompact" else 20
        groups.append(
            {
                "matcher": "manual|auto",
                "hooks": [
                    {
                        "type": "command",
                        "command": command,
                        "timeout": timeout,
                    }
                ],
            }
        )
        hooks[event_name] = groups
    return merged


def render_codex_hooks(python_executable: str, vault: Path) -> dict[str, Any]:
    command = shell_command([python_executable, str(vault / "bin" / "context_guard.py"), "codex-stop"])
    return {
        "hooks": {
            "Stop": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": command,
                            "timeout": 20,
                            "statusMessage": "ContextVault: writing turn handoff",
                        }
                    ]
                }
            ]
        }
    }


def render_shared_rules(vault: Path) -> str:
    return f"""# Shared Agent Rules

Purpose: keep local agents aligned without loading long history by default.

## Startup Read

For resumed work, long-running tasks, project recovery, or cross-agent continuity, read only:

1. `{vault / "shared-agent-rules.md"}`
2. Your inbox:
   - Claude reads `{vault / "inbox" / "claude.md"}`
   - Codex reads `{vault / "inbox" / "codex.md"}`
   - Other agents may use `{vault / "inbox"}`
3. Your current handoff:
   - Claude reads `{vault / "handoffs" / "current-claude.md"}`
   - Codex reads `{vault / "handoffs" / "current-codex.md"}`
   - Fallback: `{vault / "handoffs" / "current.md"}`

Keep this startup set small. Read raw logs only when facts conflict or details are missing.

## Cross-Agent Handoff

After important work, write a short note for the other agent:

- Codex writes `{vault / "inbox" / "claude.md"}`
- Claude writes `{vault / "inbox" / "codex.md"}`
- Other agents write to the relevant target inbox.

Each inbox should stay short and include current goal, what changed, files touched, next action, and raw evidence links.

## Conflict Priority

1. Latest explicit user instruction
2. Current files, git state, and local artifacts
3. Raw rollout/transcript/log
4. Latest handoff or inbox note
5. Automatic summary
6. Older handoffs
"""


def render_installed_readme(vault: Path) -> str:
    return f"""# ContextVault Runtime

This is the local runtime directory for ContextVault.

- `bin/`: hook and watchdog scripts
- `handoffs/`: readable recovery snapshots
- `raw/`: raw transcript or rollout backups
- `inbox/`: short cross-agent handoff notes
- `activity/index.md`: chronological activity index
- `state/`: watchdog state
- `logs/`: watchdog logs

Vault path: `{vault}`

Do not publish this runtime directory directly. Publish the source repository instead.
"""


def write_if_missing(path: Path, text: str, force: bool = False) -> bool:
    if path.exists() and not force:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def copy_scripts(vault: Path) -> list[str]:
    installed: list[str] = []
    target_dir = vault / "bin"
    target_dir.mkdir(parents=True, exist_ok=True)
    for name in SCRIPT_NAMES:
        source = PROJECT_ROOT / "bin" / name
        target = target_dir / name
        shutil.copy2(source, target)
        target.chmod(0o755)
        installed.append(str(target))
    return installed


def create_runtime_files(vault: Path, force_templates: bool = False) -> list[str]:
    created: list[str] = []
    for directory in [
        vault / "handoffs",
        vault / "raw" / "claude",
        vault / "raw" / "codex",
        vault / "inbox",
        vault / "activity",
        vault / "projects",
        vault / "state",
        vault / "logs",
    ]:
        directory.mkdir(parents=True, exist_ok=True)

    files = {
        vault / "README.md": render_installed_readme(vault),
        vault / "shared-agent-rules.md": render_shared_rules(vault),
        vault / "inbox" / "claude.md": "# Inbox For Claude\n\nNo handoff yet.\n",
        vault / "inbox" / "codex.md": "# Inbox For Codex\n\nNo handoff yet.\n",
        vault / "activity" / "index.md": "# Cross-Agent Activity Index\n\n",
        vault / "projects" / "README.md": "# Project Notes\n\nManual project notes can live here.\n",
    }
    for path, text in files.items():
        if write_if_missing(path, text, force_templates):
            created.append(str(path))
    return created


def write_codex_hook_config(vault: Path, python_executable: str) -> Path:
    path = vault / "codex-hooks.json"
    path.write_text(
        json.dumps(render_codex_hooks(python_executable, vault), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def install_claude_hooks(vault: Path, python_executable: str, settings_path: Path) -> Path:
    pre_command = shell_command([python_executable, str(vault / "bin" / "context_guard.py"), "precompact"])
    post_command = shell_command([python_executable, str(vault / "bin" / "context_guard.py"), "postcompact"])
    settings = load_json(settings_path, {})
    merged = merge_claude_hooks(settings, pre_command, post_command)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return settings_path


def install_codex_hooks(vault: Path, python_executable: str) -> Path:
    write_codex_hook_config(vault, python_executable)
    sys.path.insert(0, str(vault / "bin"))
    import install_codex_native_hooks  # type: ignore

    install_codex_native_hooks.install_hooks(vault / "codex-hooks.json", Path.home() / ".codex" / "hooks.json")
    return Path.home() / ".codex" / "hooks.json"


def launch_agent_plist(
    vault: Path,
    python_executable: str,
    thresholds: str,
    interval: int,
    label: str = LAUNCH_AGENT_LABEL,
) -> dict[str, Any]:
    return {
        "Label": label,
        "ProgramArguments": [
            python_executable,
            str(vault / "bin" / "codex_watchdog.py"),
            "daemon",
            "--thresholds",
            thresholds,
            "--interval",
            str(interval),
        ],
        "EnvironmentVariables": {
            "CONTEXTVAULT_HOME": str(vault),
        },
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": str(vault / "logs" / "codex_watchdog.launchd.out.log"),
        "StandardErrorPath": str(vault / "logs" / "codex_watchdog.launchd.err.log"),
    }


def install_launch_agent(
    vault: Path,
    python_executable: str,
    thresholds: str,
    interval: int,
    start: bool,
    label: str = LAUNCH_AGENT_LABEL,
) -> Path | None:
    if platform.system() != "Darwin":
        return None

    launch_agents = Path.home() / "Library" / "LaunchAgents"
    launch_agents.mkdir(parents=True, exist_ok=True)
    plist_path = launch_agents / f"{label}.plist"
    with plist_path.open("wb") as handle:
        plistlib.dump(launch_agent_plist(vault, python_executable, thresholds, interval, label), handle)

    if start:
        domain = f"gui/{os.getuid()}"
        subprocess.run(["launchctl", "bootout", domain, str(plist_path)], check=False, capture_output=True)
        subprocess.run(["launchctl", "bootstrap", domain, str(plist_path)], check=False)
        subprocess.run(["launchctl", "enable", f"{domain}/{label}"], check=False)
        subprocess.run(["launchctl", "kickstart", "-k", f"{domain}/{label}"], check=False)
    return plist_path


def install(args: argparse.Namespace) -> dict[str, Any]:
    vault = args.vault.expanduser()
    python_executable = args.python or sys.executable or "python3"

    copied = copy_scripts(vault)
    created = create_runtime_files(vault, args.force_templates)
    codex_config = write_codex_hook_config(vault, python_executable)

    result: dict[str, Any] = {
        "vault": str(vault),
        "copied_scripts": copied,
        "created_files": created,
        "codex_hook_config": str(codex_config),
        "claude_settings": "",
        "codex_hooks": "",
        "launch_agent": "",
    }

    if not args.no_claude_hooks:
        settings_path = args.claude_settings.expanduser()
        result["claude_settings"] = str(install_claude_hooks(vault, python_executable, settings_path))

    if not args.no_codex_hooks:
        result["codex_hooks"] = str(install_codex_hooks(vault, python_executable))

    if not args.no_launch_agent:
        plist_path = install_launch_agent(
            vault,
            python_executable,
            args.thresholds,
            args.interval,
            start=not args.no_start_launch_agent,
            label=args.launch_agent_label,
        )
        result["launch_agent"] = str(plist_path) if plist_path else "skipped: launchd is macOS-only"

    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Install ContextVault.")
    parser.add_argument("--vault", type=Path, default=Path.home() / "ContextVault")
    parser.add_argument("--python", default=sys.executable or "python3")
    parser.add_argument("--thresholds", default="70,80,90")
    parser.add_argument("--interval", type=int, default=15)
    parser.add_argument("--claude-settings", type=Path, default=Path.home() / ".claude" / "settings.json")
    parser.add_argument("--no-claude-hooks", action="store_true")
    parser.add_argument("--no-codex-hooks", action="store_true")
    parser.add_argument("--no-launch-agent", action="store_true")
    parser.add_argument("--no-start-launch-agent", action="store_true")
    parser.add_argument("--launch-agent-label", default=LAUNCH_AGENT_LABEL)
    parser.add_argument("--force-templates", action="store_true")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    result = install(args)
    print("ContextVault installed")
    for key, value in result.items():
        if isinstance(value, list):
            print(f"- {key}: {len(value)} item(s)")
        else:
            print(f"- {key}: {value or '(not installed)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
