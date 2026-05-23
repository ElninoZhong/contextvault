import json
import tempfile
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))

import codex_watchdog


class CodexWatchdogTests(unittest.TestCase):
    def setUp(self):
        self._original_paths = {
            "HANDOFFS": codex_watchdog.HANDOFFS,
            "RAW_CODEX": codex_watchdog.RAW_CODEX,
            "STATE_DIR": codex_watchdog.STATE_DIR,
            "LOG_DIR": codex_watchdog.LOG_DIR,
            "STATE_FILE": codex_watchdog.STATE_FILE,
            "ACTIVITY_INDEX": codex_watchdog.ACTIVITY_INDEX,
            "INBOX_CLAUDE": codex_watchdog.INBOX_CLAUDE,
            "VAULT": codex_watchdog.VAULT,
        }
        self._original_active_threads = codex_watchdog.active_threads

    def tearDown(self):
        for name, value in self._original_paths.items():
            setattr(codex_watchdog, name, value)
        codex_watchdog.active_threads = self._original_active_threads

    def point_watchdog_at(self, root: Path):
        codex_watchdog.VAULT = root
        codex_watchdog.HANDOFFS = root / "handoffs"
        codex_watchdog.RAW_CODEX = root / "raw" / "codex"
        codex_watchdog.STATE_DIR = root / "state"
        codex_watchdog.LOG_DIR = root / "logs"
        codex_watchdog.STATE_FILE = codex_watchdog.STATE_DIR / "codex_watchdog.json"
        codex_watchdog.ACTIVITY_INDEX = root / "activity" / "index.md"
        codex_watchdog.INBOX_CLAUDE = root / "inbox" / "claude.md"

    def test_token_event_uses_last_input_tokens_over_context_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            rollout = Path(tmp) / "rollout.jsonl"
            event = {
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "last_token_usage": {"input_tokens": 800},
                        "model_context_window": 1000,
                    },
                },
            }
            rollout.write_text(json.dumps(event) + "\n", encoding="utf-8")

            info = codex_watchdog.latest_token_info(rollout)

        self.assertEqual(info["input_tokens"], 800)
        self.assertEqual(info["context_window"], 1000)
        self.assertEqual(info["percent"], 80.0)

    def test_crossed_thresholds_are_deduplicated(self):
        crossed = codex_watchdog.crossed_thresholds(
            percent=82.0,
            thresholds=[70, 80, 90],
            fired=[70],
        )

        self.assertEqual(crossed, [80])

    def test_only_latest_thread_is_watched_by_default(self):
        threads = [{"id": "newest"}, {"id": "older"}]

        self.assertEqual(codex_watchdog.watch_threads(threads), [{"id": "newest"}])

    def test_cycle_resets_after_context_drops_below_first_threshold(self):
        thread_state = {
            "fired": [70, 80],
            "last_input_tokens": 200_000,
            "cycle": 0,
        }

        codex_watchdog.reset_cycle_if_compacted(
            thread_state,
            percent=45.0,
            input_tokens=100_000,
            thresholds=[70, 80, 90],
        )

        self.assertEqual(thread_state["fired"], [])
        self.assertEqual(thread_state["cycle"], 1)

    def test_threshold_handoff_writes_codex_current_pointer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.point_watchdog_at(root)
            rollout = root / "rollout.jsonl"
            rollout.write_text("", encoding="utf-8")
            thread = {
                "id": "thread-1",
                "title": "context work",
                "cwd": str(root),
                "rollout_path": str(rollout),
                "model": "gpt-test",
            }
            info = {
                "input_tokens": 800,
                "context_window": 1000,
                "percent": 80.0,
            }

            path = codex_watchdog.write_handoff(thread, info, 80, [70, 80])

            self.assertTrue(Path(path).exists())
            self.assertEqual(
                (root / "handoffs" / "current-codex.md").read_text(encoding="utf-8"),
                Path(path).read_text(encoding="utf-8"),
            )

    def test_compaction_event_writes_postcompact_handoff_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.point_watchdog_at(root)
            rollout = root / "rollout.jsonl"
            events = [
                {
                    "timestamp": "2026-04-24T08:00:00Z",
                    "type": "event_msg",
                    "payload": {"type": "context_compacted"},
                },
                {
                    "type": "event_msg",
                    "payload": {
                        "type": "token_count",
                        "info": {
                            "last_token_usage": {"input_tokens": 400},
                            "model_context_window": 1000,
                        },
                    },
                },
            ]
            rollout.write_text(
                "\n".join(json.dumps(event) for event in events) + "\n",
                encoding="utf-8",
            )
            codex_watchdog.active_threads = lambda limit=5: [
                {
                    "id": "thread-1",
                    "title": "context work",
                    "cwd": str(root),
                    "rollout_path": str(rollout),
                    "model": "gpt-test",
                }
            ]

            first = codex_watchdog.check_once([70, 80, 90])
            second = codex_watchdog.check_once([70, 80, 90])

            self.assertEqual(len(first), 1)
            self.assertIn("codex-postcompact", Path(first[0]).name)
            self.assertEqual(second, [])
            self.assertIn(
                "last_compaction_id",
                json.loads((root / "state" / "codex_watchdog.json").read_text(encoding="utf-8"))[
                    "threads"
                ]["thread-1"],
            )


if __name__ == "__main__":
    unittest.main()
