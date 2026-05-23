#!/usr/bin/env python3
"""Codex ContextVault watchdog.

Polls Codex's local thread database and rollout JSONL files. When the current
prompt input approaches configured percentages of the model context window, it
writes a durable handoff and raw rollout backup.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any


HOME = Path.home()
CODEX_DB = Path(os.environ.get("CODEX_STATE_DB", str(HOME / ".codex" / "state_5.sqlite"))).expanduser()
VAULT = Path(os.environ.get("CONTEXTVAULT_HOME", str(HOME / "ContextVault"))).expanduser()
HANDOFFS = VAULT / "handoffs"
RAW_CODEX = VAULT / "raw" / "codex"
STATE_DIR = VAULT / "state"
LOG_DIR = VAULT / "logs"
STATE_FILE = STATE_DIR / "codex_watchdog.json"
ACTIVITY_INDEX = VAULT / "activity" / "index.md"
INBOX_CLAUDE = VAULT / "inbox" / "claude.md"


def now_stamp() -> tuple[str, str]:
    dt = datetime.now().astimezone()
    return dt.strftime("%Y%m%d-%H%M%S"), dt.isoformat(timespec="seconds")


def sanitize(value: str, fallback: str = "unknown") -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-._" else "-" for ch in value)
    cleaned = "-".join(part for part in cleaned.split("-") if part)
    return cleaned[:90] or fallback


def parse_thresholds(raw: str) -> list[int]:
    thresholds = sorted({int(part.strip()) for part in raw.split(",") if part.strip()})
    return [value for value in thresholds if 1 <= value <= 100]


def latest_token_info(rollout_path: Path) -> dict[str, Any]:
    latest: dict[str, Any] = {}
    if not rollout_path.exists():
        return latest

    try:
        with rollout_path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("type") != "event_msg":
                    continue
                payload = event.get("payload")
                if not isinstance(payload, dict) or payload.get("type") != "token_count":
                    continue
                info = payload.get("info")
                if not isinstance(info, dict):
                    continue
                last = info.get("last_token_usage")
                context_window = info.get("model_context_window")
                if not isinstance(last, dict) or not isinstance(context_window, int):
                    continue
                input_tokens = last.get("input_tokens")
                if not isinstance(input_tokens, int) or context_window <= 0:
                    continue
                latest = {
                    "timestamp": event.get("timestamp") or "",
                    "input_tokens": input_tokens,
                    "context_window": context_window,
                    "percent": round(input_tokens / context_window * 100, 2),
                    "last_token_usage": last,
                    "total_token_usage": info.get("total_token_usage") or {},
                }
    except OSError:
        return {}

    return latest


def latest_compaction_info(rollout_path: Path) -> dict[str, Any]:
    latest: dict[str, Any] = {}
    if not rollout_path.exists():
        return latest

    try:
        with rollout_path.open("r", encoding="utf-8", errors="replace") as handle:
            for line_no, line in enumerate(handle, 1):
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("type") != "event_msg":
                    continue
                payload = event.get("payload")
                if not isinstance(payload, dict) or payload.get("type") != "context_compacted":
                    continue
                timestamp = str(event.get("timestamp") or "")
                latest = {
                    "id": f"{timestamp or 'no-timestamp'}:{line_no}",
                    "timestamp": timestamp,
                    "line": line_no,
                }
    except OSError:
        return {}

    return latest


def crossed_thresholds(percent: float, thresholds: list[int], fired: list[int]) -> list[int]:
    fired_set = set(fired)
    return [threshold for threshold in thresholds if percent >= threshold and threshold not in fired_set]


def snapshot_threshold(crossed: list[int]) -> int:
    return max(crossed)


def reset_cycle_if_compacted(
    thread_state: dict[str, Any],
    percent: float,
    input_tokens: int,
    thresholds: list[int],
) -> bool:
    fired = thread_state.get("fired") or []
    if not fired or not thresholds:
        return False

    previous_input = thread_state.get("last_input_tokens")
    if not isinstance(previous_input, int) or previous_input <= 0:
        return False

    first_threshold = min(thresholds)
    material_drop = input_tokens <= int(previous_input * 0.75)
    below_first_threshold = percent < first_threshold
    if not (material_drop and below_first_threshold):
        return False

    thread_state["fired"] = []
    thread_state["cycle"] = int(thread_state.get("cycle") or 0) + 1
    thread_state["reset_at"] = now_stamp()[1]
    return True


def load_state() -> dict[str, Any]:
    if not STATE_FILE.exists():
        return {"threads": {}}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"threads": {}}
    return data if isinstance(data, dict) else {"threads": {}}


def save_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def active_threads(limit: int = 5) -> list[dict[str, Any]]:
    if not CODEX_DB.exists():
        return []
    query = """
        SELECT id, title, tokens_used, rollout_path, cwd, model, reasoning_effort, updated_at
        FROM threads
        WHERE archived = 0
        ORDER BY updated_at DESC
        LIMIT ?
    """
    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(str(CODEX_DB), timeout=3)
        con.row_factory = sqlite3.Row
        rows = con.execute(query, (limit,)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        if con is not None:
            con.close()
    return [dict(row) for row in rows]


def watch_threads(threads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Watch only the newest active thread by default."""
    return threads[:1]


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
    except Exception as exc:
        return f"(unavailable: {exc})"
    output = (result.stdout or result.stderr or "").strip()
    return output[:12000] if output else ""


def git_snapshot(cwd: str | None) -> dict[str, str]:
    if not cwd or not Path(cwd).exists():
        return {"root": "", "branch": "", "status": ""}
    root = run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], timeout=2)
    if root.startswith("fatal:") or not root:
        return {"root": "", "branch": "", "status": ""}
    return {
        "root": root,
        "branch": run(["git", "-C", cwd, "branch", "--show-current"], timeout=2),
        "status": run(["git", "-C", cwd, "status", "--short"], timeout=3),
    }


def text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return ""


def recent_turns(rollout_path: Path, limit: int = 10) -> list[dict[str, str]]:
    turns: list[dict[str, str]] = []
    if not rollout_path.exists():
        return turns
    try:
        with rollout_path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                event_type = event.get("type")
                payload = event.get("payload")
                role = ""
                text = ""
                if event_type == "response_item" and isinstance(payload, dict):
                    if payload.get("type") == "message":
                        role = str(payload.get("role") or "")
                        text = text_from_content(payload.get("content"))
                elif event_type == "event_msg" and isinstance(payload, dict):
                    if payload.get("type") == "user_message":
                        role = "user"
                        text = str(payload.get("message") or "")
                    elif payload.get("type") == "agent_message":
                        role = "assistant"
                        text = str(payload.get("message") or "")
                if role not in {"user", "assistant"} or not text.strip():
                    continue
                compact = " ".join(text.strip().split())
                if turns and turns[-1]["role"] == role and turns[-1]["text"] == compact[:2200]:
                    continue
                turns.append({"role": role, "text": compact[:2200]})
    except OSError:
        return []
    return turns[-limit:]


def format_turns(turns: list[dict[str, str]]) -> str:
    if not turns:
        return "- No recent turns extracted. Use the raw rollout backup.\n"
    lines: list[str] = []
    for turn in turns:
        lines.append(f"### {turn['role']}")
        lines.append(turn["text"])
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def copy_rollout(rollout_path: Path, thread_id: str, stamp: str) -> str:
    if not rollout_path.exists():
        return ""
    RAW_CODEX.mkdir(parents=True, exist_ok=True)
    target = RAW_CODEX / f"{stamp}-{sanitize(thread_id, 'thread')}.jsonl"
    try:
        shutil.copy2(rollout_path, target)
    except OSError as exc:
        return f"(copy failed: {exc})"
    return str(target)


def append_index(filename: str, path: str, thread: dict[str, Any], threshold: int, percent: float) -> None:
    HANDOFFS.mkdir(parents=True, exist_ok=True)
    _, iso = now_stamp()
    entry = (
        f"- {iso} | codex-watchdog | {threshold}% threshold | "
        f"{percent:.2f}% | `{thread.get('cwd') or ''}` | [{filename}]({path})\n"
    )
    with (HANDOFFS / "index.md").open("a", encoding="utf-8") as handle:
        handle.write(entry)


def append_postcompact_index(filename: str, path: str, thread: dict[str, Any], percent: float) -> None:
    HANDOFFS.mkdir(parents=True, exist_ok=True)
    _, iso = now_stamp()
    entry = (
        f"- {iso} | codex-postcompact | compacted | "
        f"{percent:.2f}% | `{thread.get('cwd') or ''}` | [{filename}]({path})\n"
    )
    with (HANDOFFS / "index.md").open("a", encoding="utf-8") as handle:
        handle.write(entry)


def append_activity(message: str) -> None:
    ACTIVITY_INDEX.parent.mkdir(parents=True, exist_ok=True)
    _, iso = now_stamp()
    line = f"- {iso} | Codex watchdog | {message}\n"
    if not ACTIVITY_INDEX.exists():
        ACTIVITY_INDEX.write_text("# Cross-Agent Activity Index\n\n", encoding="utf-8")
    with ACTIVITY_INDEX.open("a", encoding="utf-8") as handle:
        handle.write(line)


def write_peer_inbox(event: str, handoff_path: str, thread: dict[str, Any], extra: str = "") -> None:
    INBOX_CLAUDE.parent.mkdir(parents=True, exist_ok=True)
    _, iso = now_stamp()
    body = [
        "# Inbox For Claude",
        "",
        "## Latest From Codex",
        "",
        f"- updated_at: {iso}",
        f"- event: {event}",
        f"- thread: {thread.get('title') or '(untitled)'}",
        f"- cwd: {thread.get('cwd') or '(unknown)'}",
        f"- handoff: {handoff_path}",
    ]
    if extra:
        body.append(f"- note: {extra}")
    body.extend(
        [
            "",
            f"Read `{VAULT / 'shared-agent-rules.md'}` first, then the handoff above.",
            "If details conflict, raw rollout files and current project files beat summaries.",
            "",
        ]
    )
    INBOX_CLAUDE.write_text("\n".join(body), encoding="utf-8")


def write_current_codex(body: str) -> None:
    HANDOFFS.mkdir(parents=True, exist_ok=True)
    (HANDOFFS / "current-codex.md").write_text(body, encoding="utf-8")
    (HANDOFFS / "current.md").write_text(body, encoding="utf-8")


def write_handoff(thread: dict[str, Any], info: dict[str, Any], threshold: int, crossed: list[int]) -> str:
    stamp, iso = now_stamp()
    thread_id = str(thread.get("id") or "unknown-thread")
    title = str(thread.get("title") or "Untitled Codex thread")
    cwd = str(thread.get("cwd") or "")
    rollout_path = Path(str(thread.get("rollout_path") or ""))
    git = git_snapshot(cwd)
    raw_backup = copy_rollout(rollout_path, thread_id, stamp)
    filename = f"{stamp}-{sanitize(title, 'codex')}-codex-watch-{threshold}.md"
    path = HANDOFFS / filename

    body = [
        f"# Codex Watchdog Handoff - {threshold}%",
        "",
        "## Metadata",
        "",
        f"- created_at: {iso}",
        f"- thread_id: {thread_id}",
        f"- title: {title}",
        f"- cwd: {cwd}",
        f"- model: {thread.get('model') or '(unknown)'}",
        f"- reasoning_effort: {thread.get('reasoning_effort') or '(unknown)'}",
        f"- rollout_path: {rollout_path}",
        f"- raw_rollout_backup: {raw_backup or '(not copied)'}",
        f"- input_tokens: {info.get('input_tokens')}",
        f"- model_context_window: {info.get('context_window')}",
        f"- context_percent: {info.get('percent'):.2f}%",
        f"- crossed_thresholds: {', '.join(str(x) for x in crossed)}",
        f"- git_root: {git['root'] or '(not a git repo)'}",
        f"- git_branch: {git['branch'] or '(none)'}",
        "",
        "## Git Status",
        "",
        "```text",
        git["status"] or "(clean or unavailable)",
        "```",
        "",
        "## Recent Transcript Extract",
        "",
        format_turns(recent_turns(rollout_path)),
        "## Recovery Instructions",
        "",
        "1. Read this file first.",
        "2. If details are missing, read the raw rollout backup listed above.",
        "3. Continue from the active task state; inspect project files and git status before editing.",
        "",
    ]

    HANDOFFS.mkdir(parents=True, exist_ok=True)
    text = "\n".join(body)
    path.write_text(text, encoding="utf-8")
    write_current_codex(text)
    append_index(filename, str(path), thread, threshold, float(info.get("percent") or 0))
    return str(path)


def write_postcompact_handoff(
    thread: dict[str, Any],
    info: dict[str, Any],
    compaction: dict[str, Any],
) -> str:
    stamp, iso = now_stamp()
    thread_id = str(thread.get("id") or "unknown-thread")
    title = str(thread.get("title") or "Untitled Codex thread")
    cwd = str(thread.get("cwd") or "")
    rollout_path = Path(str(thread.get("rollout_path") or ""))
    git = git_snapshot(cwd)
    raw_backup = copy_rollout(rollout_path, thread_id, stamp)
    filename = f"{stamp}-{sanitize(title, 'codex')}-codex-postcompact.md"
    path = HANDOFFS / filename

    percent = float(info.get("percent") or 0)
    body = [
        "# Codex Post-Compact Handoff",
        "",
        "## Metadata",
        "",
        f"- created_at: {iso}",
        f"- compacted_at: {compaction.get('timestamp') or '(timestamp unavailable)'}",
        f"- compaction_event_id: {compaction.get('id') or '(unknown)'}",
        f"- compaction_event_line: {compaction.get('line') or '(unknown)'}",
        f"- thread_id: {thread_id}",
        f"- title: {title}",
        f"- cwd: {cwd}",
        f"- model: {thread.get('model') or '(unknown)'}",
        f"- reasoning_effort: {thread.get('reasoning_effort') or '(unknown)'}",
        f"- rollout_path: {rollout_path}",
        f"- raw_rollout_backup: {raw_backup or '(not copied)'}",
        f"- input_tokens_after_compact: {info.get('input_tokens')}",
        f"- model_context_window: {info.get('context_window')}",
        f"- context_percent_after_compact: {percent:.2f}%",
        f"- git_root: {git['root'] or '(not a git repo)'}",
        f"- git_branch: {git['branch'] or '(none)'}",
        "",
        "## Git Status",
        "",
        "```text",
        git["status"] or "(clean or unavailable)",
        "```",
        "",
        "## Recent Transcript Extract",
        "",
        format_turns(recent_turns(rollout_path)),
        "## Recovery Instructions",
        "",
        "1. Read this file first after Codex compaction.",
        "2. If details are missing, read the raw rollout backup listed above.",
        "3. Continue from the active task state; inspect project files and git status before editing.",
        "",
    ]

    HANDOFFS.mkdir(parents=True, exist_ok=True)
    text = "\n".join(body)
    path.write_text(text, encoding="utf-8")
    write_current_codex(text)
    (HANDOFFS / "latest-codex-postcompact.md").write_text(text, encoding="utf-8")
    append_postcompact_index(filename, str(path), thread, percent)
    append_activity(f"Captured Codex post-compact handoff: {path}")
    write_peer_inbox(
        "codex-postcompact",
        str(path),
        thread,
        "Codex compacted this thread; use this as the latest Codex recovery point.",
    )
    return str(path)


def check_once(thresholds: list[int]) -> list[str]:
    state = load_state()
    state.setdefault("threads", {})
    written: list[str] = []

    for thread in watch_threads(active_threads()):
        rollout = Path(str(thread.get("rollout_path") or ""))
        info = latest_token_info(rollout)
        if not info:
            continue
        thread_id = str(thread.get("id") or "")
        thread_state = state["threads"].setdefault(thread_id, {"fired": []})
        compaction = latest_compaction_info(rollout)
        if compaction and compaction.get("id") != thread_state.get("last_compaction_id"):
            written.append(write_postcompact_handoff(thread, info, compaction))
            thread_state["last_compaction_id"] = compaction.get("id")
            thread_state["last_compacted_at"] = compaction.get("timestamp") or now_stamp()[1]
            thread_state["fired"] = []
            thread_state["cycle"] = int(thread_state.get("cycle") or 0) + 1
        else:
            reset_cycle_if_compacted(
                thread_state,
                float(info["percent"]),
                int(info["input_tokens"]),
                thresholds,
            )
        fired = [int(value) for value in thread_state.get("fired", [])]
        crossed = crossed_thresholds(float(info["percent"]), thresholds, fired)
        if crossed:
            threshold = snapshot_threshold(crossed)
            written.append(write_handoff(thread, info, threshold, crossed))
            thread_state["fired"] = sorted(set(fired + crossed))
        thread_state["last_percent"] = info["percent"]
        thread_state["last_input_tokens"] = info["input_tokens"]
        thread_state["updated_at"] = now_stamp()[1]

    save_state(state)
    return written


def log(message: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _, iso = now_stamp()
    with (LOG_DIR / "codex_watchdog.log").open("a", encoding="utf-8") as handle:
        handle.write(f"{iso} {message}\n")


def daemon(thresholds: list[int], interval: int) -> int:
    log(f"started thresholds={thresholds} interval={interval}s pid={os.getpid()}")
    while True:
        try:
            written = check_once(thresholds)
            for path in written:
                log(f"wrote {path}")
        except Exception as exc:
            log(f"error {exc}")
        time.sleep(interval)


def main() -> int:
    parser = argparse.ArgumentParser(description="Watch Codex context usage and write ContextVault handoffs.")
    parser.add_argument("command", choices=["once", "daemon"])
    parser.add_argument("--thresholds", default=os.environ.get("CONTEXTVAULT_THRESHOLDS", "70,80,90"))
    parser.add_argument("--interval", type=int, default=int(os.environ.get("CONTEXTVAULT_INTERVAL", "15")))
    args = parser.parse_args()

    thresholds = parse_thresholds(args.thresholds)
    if not thresholds:
        print("No valid thresholds configured", file=sys.stderr)
        return 2

    if args.command == "once":
        for path in check_once(thresholds):
            print(path)
        return 0
    return daemon(thresholds, args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
