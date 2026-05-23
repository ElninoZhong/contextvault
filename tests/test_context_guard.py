import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))

import context_guard


class ContextGuardTests(unittest.TestCase):
    def setUp(self):
        self._original_paths = {
            "HANDOFFS": context_guard.HANDOFFS,
            "RAW_CLAUDE": context_guard.RAW_CLAUDE,
            "RAW_CODEX": context_guard.RAW_CODEX,
            "PROJECTS": context_guard.PROJECTS,
            "ACTIVITY_INDEX": context_guard.ACTIVITY_INDEX,
            "INBOX_CLAUDE": context_guard.INBOX_CLAUDE,
            "VAULT": context_guard.VAULT,
        }

    def tearDown(self):
        for name, value in self._original_paths.items():
            setattr(context_guard, name, value)

    def point_guard_at(self, root: Path):
        context_guard.VAULT = root
        context_guard.HANDOFFS = root / "handoffs"
        context_guard.RAW_CLAUDE = root / "raw" / "claude"
        context_guard.RAW_CODEX = root / "raw" / "codex"
        context_guard.PROJECTS = root / "projects"
        context_guard.ACTIVITY_INDEX = root / "activity" / "index.md"
        context_guard.INBOX_CLAUDE = root / "inbox" / "claude.md"

    def codex_input(self, root: Path, event_name: str, transcript: Path) -> dict:
        data = {
            "session_id": "thread-1",
            "turn_id": "turn-1",
            "transcript_path": str(transcript),
            "cwd": str(root),
            "hook_event_name": event_name,
            "model": "gpt-test",
        }
        if event_name in {"PreCompact", "PostCompact"}:
            data["trigger"] = "auto"
        if event_name == "Stop":
            data["last_assistant_message"] = "Done and verified."
        return data

    def test_codex_precompact_writes_current_pointer_and_raw_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.point_guard_at(root)
            transcript = root / "rollout.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "event_msg",
                        "payload": {"type": "agent_message", "message": "Working note"},
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            filename, path, body = context_guard.build_handoff(
                self.codex_input(root, "PreCompact", transcript),
                "codex-precompact",
            )
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(body, encoding="utf-8")
            context_guard.write_codex_pointers("codex-precompact", filename, path, body, {})

            self.assertIn("codex-precompact", filename)
            self.assertEqual((root / "handoffs" / "current-codex.md").read_text(), body)
            self.assertIn("raw_transcript_backup: " + str(root / "raw" / "codex"), body)

    def test_codex_postcompact_updates_latest_pointer_and_claude_inbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.point_guard_at(root)
            transcript = root / "rollout.jsonl"
            transcript.write_text("", encoding="utf-8")
            data = self.codex_input(root, "PostCompact", transcript)

            filename, path, body = context_guard.build_handoff(data, "codex-postcompact")
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(body, encoding="utf-8")
            context_guard.write_codex_pointers("codex-postcompact", filename, path, body, data)

            self.assertEqual((root / "handoffs" / "latest-codex-postcompact.md").read_text(), body)
            inbox = (root / "inbox" / "claude.md").read_text(encoding="utf-8")
            self.assertIn("event: codex-postcompact", inbox)
            self.assertIn(path, inbox)
            self.assertIn(str(root / "shared-agent-rules.md"), inbox)

    def test_codex_stop_writes_short_handoff_without_raw_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.point_guard_at(root)
            transcript = root / "rollout.jsonl"
            transcript.write_text("{}", encoding="utf-8")
            data = self.codex_input(root, "Stop", transcript)

            filename, _path, body = context_guard.build_handoff(data, "codex-stop")

            self.assertIn("codex-stop", filename)
            self.assertIn("raw_transcript_backup: (not copied)", body)
            self.assertIn("Done and verified.", body)
            self.assertFalse((root / "raw" / "codex").exists())

    def test_codex_hook_output_uses_strict_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.point_guard_at(root)
            transcript = root / "rollout.jsonl"
            transcript.write_text("", encoding="utf-8")
            data = self.codex_input(root, "PostCompact", transcript)
            original_reader = context_guard.read_hook_input
            context_guard.read_hook_input = lambda: data
            output = StringIO()
            try:
                with redirect_stdout(output):
                    context_guard.write_snapshot("codex-postcompact")
            finally:
                context_guard.read_hook_input = original_reader

            self.assertEqual(json.loads(output.getvalue()), {"continue": True, "suppressOutput": True})


if __name__ == "__main__":
    unittest.main()
