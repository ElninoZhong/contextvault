import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))

import install_codex_native_hooks


class InstallCodexNativeHooksTests(unittest.TestCase):
    def test_merge_hooks_refreshes_existing_matching_command_group(self):
        existing = {
            "hooks": {
                "Stop": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": "python context_guard.py codex-stop",
                                "timeout": 20,
                                "statusMessage": "Old status",
                            }
                        ]
                    }
                ]
            }
        }
        incoming = {
            "hooks": {
                "Stop": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": "python context_guard.py codex-stop",
                                "timeout": 20,
                                "statusMessage": "ContextVault: writing turn handoff",
                            }
                        ]
                    }
                ]
            }
        }

        merged = install_codex_native_hooks.merge_hooks(existing, incoming)

        stop_groups = merged["hooks"]["Stop"]
        self.assertEqual(len(stop_groups), 1)
        self.assertEqual(
            stop_groups[0]["hooks"][0]["statusMessage"],
            "ContextVault: writing turn handoff",
        )

    def test_merge_hooks_removes_contextvault_groups_missing_from_staged_config(self):
        existing = {
            "hooks": {
                "PreCompact": [
                    {
                        "matcher": "manual|auto",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "python /Users/test/ContextVault/bin/context_guard.py codex-precompact",
                                "timeout": 30,
                                "statusMessage": "Saving ContextVault pre-compact handoff",
                            }
                        ],
                    }
                ],
                "Stop": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": "python /Users/test/ContextVault/bin/context_guard.py codex-stop",
                                "timeout": 20,
                                "statusMessage": "Saving ContextVault turn handoff",
                            }
                        ],
                    }
                ],
            }
        }
        incoming = {
            "hooks": {
                "Stop": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": "python /Users/test/ContextVault/bin/context_guard.py codex-stop",
                                "timeout": 20,
                                "statusMessage": "ContextVault: writing turn handoff",
                            }
                        ],
                    }
                ]
            }
        }

        merged = install_codex_native_hooks.merge_hooks(existing, incoming)

        self.assertNotIn("PreCompact", merged["hooks"])
        self.assertEqual(
            merged["hooks"]["Stop"][0]["hooks"][0]["statusMessage"],
            "ContextVault: writing turn handoff",
        )


if __name__ == "__main__":
    unittest.main()
