#!/usr/bin/env python3
"""ContextVault hook entrypoint.

Reads hook JSON from stdin and writes durable, human-readable handoffs under
CONTEXTVAULT_HOME, defaulting to ~/ContextVault. The hook is deliberately local
only: no network calls, no destructive actions, and no dependency outside the
Python standard library.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


HOME = Path.home()
VAULT = Path(os.environ.get("CONTEXTVAULT_HOME", str(HOME / "ContextVault"))).expanduser()
HANDOFFS = VAULT / "handoffs"
RAW_CLAUDE = VAULT / "raw" / "claude"
RAW_CODEX = VAULT / "raw" / "codex"
PROJECTS = VAULT / "projects"
ACTIVITY_INDEX = VAULT / "activity" / "index.md"
INBOX_CLAUDE = VAULT / "inbox" / "claude.md"


def now_stamp() -> tuple[str, str]:
    dt = datetime.now().astimezone()
    return dt.strftime("%Y%m%d-%H%M%S"), dt.isoformat(timespec="seconds")


def sanitize(value: str, fallback: str = "unknown") -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-._" else "-" for ch in value)
    cleaned = "-".join(part for part in cleaned.split("-") if part)
    return cleaned[:80] or fallback


def read_hook_input() -> dict[str, Any]:
    raw = sys.stdin.read().strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {"_parse_error": str(exc), "_raw_input": raw[:4000]}
    return data if isinstance(data, dict) else {"_raw_input": raw[:4000]}


def run(cmd: list[str], cwd: str | None = None, timeout: int = 3) -> str:
    try:
        result = subprocess.run(
            cmd,
            cwd=cwd or None,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except Exception as exc:  # pragma: no cover - hook safety fallback
        return f"(unavailable: {exc})"
    output = (result.stdout or result.stderr or "").strip()
    return output[:12000] if output else ""


def text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text" and isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif isinstance(item.get("content"), str):
                    parts.append(item["content"])
                elif isinstance(item.get("text"), str):
                    parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return ""


def extract_recent_turns(transcript_path: str | None, limit: int = 8) -> list[dict[str, str]]:
    if not transcript_path:
        return []
    path = Path(transcript_path).expanduser()
    if not path.exists():
        return []

    turns: list[dict[str, str]] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue

                role = ""
                text = ""
                message = event.get("message") if isinstance(event, dict) else None
                if isinstance(message, dict):
                    role = str(message.get("role") or event.get("type") or "")
                    text = text_from_content(message.get("content"))
                elif isinstance(event, dict):
                    payload = event.get("payload")
                    if isinstance(payload, dict) and event.get("type") == "event_msg":
                        payload_type = payload.get("type")
                        if payload_type == "user_message":
                            role = "user"
                            text = str(payload.get("message") or "")
                        elif payload_type == "agent_message":
                            role = "assistant"
                            text = str(payload.get("message") or "")
                    if not text:
                        role = str(event.get("role") or event.get("type") or "")
                        text = text_from_content(event.get("content"))
                        if not text and isinstance(event.get("text"), str):
                            text = event["text"]

                role = role.lower()
                if role not in {"user", "assistant"} or not text.strip():
                    continue
                compact = " ".join(text.strip().split())
                turns.append({"role": role, "text": compact[:2200]})
    except OSError:
        return []

    return turns[-limit:]


def git_snapshot(cwd: str | None) -> dict[str, str]:
    if not cwd or not Path(cwd).exists():
        return {"root": "", "branch": "", "status": ""}
    root = run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], timeout=2)
    if root.startswith("fatal:") or not root:
        return {"root": "", "branch": "", "status": ""}
    branch = run(["git", "-C", cwd, "branch", "--show-current"], timeout=2)
    status = run(["git", "-C", cwd, "status", "--short"], timeout=3)
    return {"root": root, "branch": branch, "status": status}


def copy_raw_transcript(
    transcript_path: str | None,
    session_id: str,
    stamp: str,
    raw_dir: Path = RAW_CLAUDE,
) -> str:
    if not transcript_path:
        return ""
    source = Path(transcript_path).expanduser()
    if not source.exists():
        return ""
    raw_dir.mkdir(parents=True, exist_ok=True)
    target = raw_dir / f"{stamp}-{sanitize(session_id, 'session')}.jsonl"
    try:
        shutil.copy2(source, target)
    except OSError as exc:
        return f"(copy failed: {exc})"
    return str(target)


def format_turns(turns: list[dict[str, str]]) -> str:
    if not turns:
        return "- No recent turns extracted. Use the raw transcript backup.\n"
    lines: list[str] = []
    for turn in turns:
        lines.append(f"### {turn['role']}")
        lines.append(turn["text"])
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build_handoff(data: dict[str, Any], mode: str) -> tuple[str, str, str]:
    stamp, iso = now_stamp()
    cwd = str(data.get("cwd") or os.getcwd())
    project_name = sanitize(Path(cwd).name if cwd else "unknown")
    session_id = str(data.get("session_id") or data.get("conversation_id") or "unknown-session")
    trigger = str(data.get("trigger") or data.get("source") or data.get("reason") or mode)
    transcript_path = str(data.get("transcript_path") or data.get("transcriptPath") or "")
    git = git_snapshot(cwd)
    is_codex = mode.startswith("codex-")
    should_copy_raw = mode == "precompact" or mode in {"codex-precompact", "codex-postcompact"}
    raw_dir = RAW_CODEX if is_codex else RAW_CLAUDE
    raw_backup = copy_raw_transcript(transcript_path, session_id, stamp, raw_dir) if should_copy_raw else ""
    turns = extract_recent_turns(transcript_path)

    compact_summary = str(data.get("compact_summary") or "").strip()
    custom_instructions = str(data.get("custom_instructions") or "").strip()
    last_assistant_message = str(data.get("last_assistant_message") or "").strip()

    title_by_mode = {
        "precompact": "Precompact Handoff",
        "postcompact": "Postcompact Record",
        "codex-precompact": "Codex Native Pre-Compact Handoff",
        "codex-postcompact": "Codex Native Post-Compact Handoff",
        "codex-stop": "Codex Stop Handoff",
    }
    title = title_by_mode.get(mode, f"ContextVault {mode} Handoff")
    filename = f"{stamp}-{project_name}-{mode}.md"
    path = HANDOFFS / filename

    body = [
        f"# {title}",
        "",
        "## Metadata",
        "",
        f"- created_at: {iso}",
        f"- mode: {mode}",
        f"- trigger: {trigger}",
        f"- hook_event_name: {data.get('hook_event_name') or '(unknown)'}",
        f"- turn_id: {data.get('turn_id') or '(none)'}",
        f"- model: {data.get('model') or '(unknown)'}",
        f"- cwd: {cwd}",
        f"- session_id: {session_id}",
        f"- transcript_path: {transcript_path or '(none)'}",
        f"- raw_transcript_backup: {raw_backup or '(not copied)'}",
        f"- git_root: {git['root'] or '(not a git repo)'}",
        f"- git_branch: {git['branch'] or '(none)'}",
        "",
        "## Git Status",
        "",
        "```text",
        git["status"] or "(clean or unavailable)",
        "```",
        "",
    ]

    if custom_instructions:
        body.extend(["## Compact Instructions", "", custom_instructions, ""])
    if compact_summary:
        body.extend(["## Compact Summary", "", compact_summary[:20000], ""])
    if last_assistant_message:
        body.extend(["## Last Assistant Message", "", last_assistant_message[:6000], ""])

    body.extend(
        [
            "## Recent Transcript Extract",
            "",
            format_turns(turns),
            "## Recovery Instructions",
            "",
            "1. Read this file first.",
            "2. If details are missing, read the raw transcript backup listed above.",
            "3. Inspect project files and git status before continuing work.",
            "",
        ]
    )

    return filename, str(path), "\n".join(body)


def append_activity(message: str, actor: str = "ContextVault hook") -> None:
    ACTIVITY_INDEX.parent.mkdir(parents=True, exist_ok=True)
    _, iso = now_stamp()
    if not ACTIVITY_INDEX.exists():
        ACTIVITY_INDEX.write_text("# Cross-Agent Activity Index\n\n", encoding="utf-8")
    with ACTIVITY_INDEX.open("a", encoding="utf-8") as handle:
        handle.write(f"- {iso} | {actor} | {message}\n")


def write_peer_inbox(event: str, handoff_path: str, data: dict[str, Any], note: str) -> None:
    INBOX_CLAUDE.parent.mkdir(parents=True, exist_ok=True)
    _, iso = now_stamp()
    body = [
        "# Inbox For Claude",
        "",
        "## Latest From Codex",
        "",
        f"- updated_at: {iso}",
        f"- event: {event}",
        f"- thread: {data.get('session_id') or '(unknown thread)'}",
        f"- cwd: {data.get('cwd') or '(unknown)'}",
        f"- handoff: {handoff_path}",
        f"- note: {note}",
        "",
        f"Read `{VAULT / 'shared-agent-rules.md'}` first, then the handoff above.",
        "If details conflict, raw rollout files and current project files beat summaries.",
        "",
    ]
    INBOX_CLAUDE.write_text("\n".join(body), encoding="utf-8")


def write_codex_pointers(
    mode: str,
    filename: str,
    path: str,
    body: str,
    data: dict[str, Any],
) -> None:
    HANDOFFS.mkdir(parents=True, exist_ok=True)
    (HANDOFFS / "current-codex.md").write_text(body, encoding="utf-8")
    (HANDOFFS / "current.md").write_text(body, encoding="utf-8")

    latest_by_mode = {
        "codex-precompact": "latest-codex-precompact.md",
        "codex-postcompact": "latest-codex-postcompact.md",
        "codex-stop": "latest-codex-stop.md",
    }
    latest_name = latest_by_mode.get(mode)
    if latest_name:
        (HANDOFFS / latest_name).write_text(body, encoding="utf-8")

    append_index(filename, path, data, mode)
    append_activity(f"Captured {mode} handoff: {path}")

    if mode == "codex-postcompact":
        write_peer_inbox(
            "codex-postcompact",
            path,
            data,
            "Codex compacted this thread; use this as the latest Codex recovery point.",
        )
    elif mode == "codex-stop":
        write_peer_inbox(
            "codex-stop",
            path,
            data,
            "Codex finished a turn and wrote a short handoff.",
        )


def append_index(filename: str, path: str, data: dict[str, Any], mode: str) -> None:
    HANDOFFS.mkdir(parents=True, exist_ok=True)
    index = HANDOFFS / "index.md"
    _, iso = now_stamp()
    cwd = str(data.get("cwd") or os.getcwd())
    trigger = str(data.get("trigger") or data.get("source") or mode)
    entry = f"- {iso} | {mode} | {trigger} | `{cwd}` | [{filename}]({path})\n"
    with index.open("a", encoding="utf-8") as handle:
        handle.write(entry)


def write_snapshot(mode: str) -> int:
    data = read_hook_input()
    HANDOFFS.mkdir(parents=True, exist_ok=True)
    PROJECTS.mkdir(parents=True, exist_ok=True)
    filename, path, body = build_handoff(data, mode)
    Path(path).write_text(body, encoding="utf-8")
    wrote_index = False

    if mode == "precompact":
        (HANDOFFS / "current-claude.md").write_text(body, encoding="utf-8")
        (HANDOFFS / "current.md").write_text(body, encoding="utf-8")
    elif mode == "postcompact":
        (HANDOFFS / "current-claude.md").write_text(body, encoding="utf-8")
        (HANDOFFS / "current.md").write_text(body, encoding="utf-8")
        (HANDOFFS / "latest-postcompact.md").write_text(body, encoding="utf-8")
    elif mode.startswith("codex-"):
        write_codex_pointers(mode, filename, path, body, data)
        wrote_index = True

    if not wrote_index:
        append_index(filename, path, data, mode)

    print(json.dumps({"continue": True, "suppressOutput": True}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Write ContextVault hook snapshots.")
    parser.add_argument(
        "mode",
        choices=[
            "precompact",
            "postcompact",
            "codex-precompact",
            "codex-postcompact",
            "codex-stop",
        ],
    )
    args = parser.parse_args()
    try:
        return write_snapshot(args.mode)
    except Exception as exc:  # pragma: no cover - hooks must fail closed softly
        print(f"ContextVault hook failed: {exc}", file=sys.stderr)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
