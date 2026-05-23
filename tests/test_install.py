import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))

import install


class InstallTests(unittest.TestCase):
    def test_merge_claude_hooks_preserves_unrelated_settings_and_refreshes_contextvault_hooks(self):
        existing = {
            "model": "claude-test",
            "hooks": {
                "PreCompact": [
                    {
                        "matcher": "manual|auto",
                        "hooks": [
                            {
                                "type": "command",
                                "command": "python /old/ContextVault/bin/context_guard.py precompact",
                                "timeout": 30,
                            }
                        ],
                    },
                    {
                        "matcher": "custom",
                        "hooks": [{"type": "command", "command": "echo keep", "timeout": 5}],
                    },
                ]
            },
        }

        merged = install.merge_claude_hooks(
            existing,
            "python /new/ContextVault/bin/context_guard.py precompact",
            "python /new/ContextVault/bin/context_guard.py postcompact",
        )

        self.assertEqual(merged["model"], "claude-test")
        precompact_groups = merged["hooks"]["PreCompact"]
        self.assertEqual(len(precompact_groups), 2)
        commands = [group["hooks"][0]["command"] for group in precompact_groups]
        self.assertIn("echo keep", commands)
        self.assertIn("python /new/ContextVault/bin/context_guard.py precompact", commands)
        self.assertIn("PostCompact", merged["hooks"])

    def test_render_codex_hooks_points_to_installed_context_guard(self):
        hooks = install.render_codex_hooks("/usr/bin/python3", Path("/tmp/ContextVault"))

        command = hooks["hooks"]["Stop"][0]["hooks"][0]["command"]
        self.assertIn("/usr/bin/python3", command)
        self.assertIn("/tmp/ContextVault/bin/context_guard.py", command)
        self.assertIn("codex-stop", command)

    def test_launch_agent_plist_has_no_personal_label(self):
        plist = install.launch_agent_plist(Path("/tmp/ContextVault"), "/usr/bin/python3", "70,80,90", 15)

        self.assertEqual(plist["Label"], "io.github.contextvault.codex-watchdog")
        self.assertNotIn("elninozhong", plist["Label"])
        self.assertEqual(plist["EnvironmentVariables"]["CONTEXTVAULT_HOME"], "/tmp/ContextVault")


if __name__ == "__main__":
    unittest.main()
