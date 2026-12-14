import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import tomlkit


PACKAGE_DIR = Path(__file__).resolve().parents[1]
UPDATER = PACKAGE_DIR / "scripts" / "upsert-codex-hooks.py"


class UpsertCodexHooksTests(unittest.TestCase):
    def run_updater(self, config_path):
        return subprocess.run(
            [
                sys.executable,
                str(UPDATER),
                str(config_path),
                "/Users/test/.codex/scripts/notify-pretty.sh",
            ],
            capture_output=True,
            text=True,
        )

    def test_adds_hooks_to_existing_config(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text('model = "gpt-5"\n', encoding="utf-8")

            result = self.run_updater(config_path)

            self.assertEqual(result.returncode, 0, result.stderr)
            updated = config_path.read_text(encoding="utf-8")
            self.assertIn('model = "gpt-5"', updated)
            self.assertIn("[hooks]", updated)
            self.assertIn("Stop", updated)
            self.assertNotIn("PermissionRequest", updated)
            self.assertEqual(tomlkit.parse(updated)["thread_unload_delay_secs"], 0)

    def test_preserves_existing_hook_commands_and_comments(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                '''# keep this comment
model = "gpt-5"

[hooks]
Stop = [
  { matcher = "", hooks = [
    { type = "command", command = "echo existing-stop" },
  ] },
]
PermissionRequest = [
  { matcher = "tool", hooks = [
    { type = "command", command = "echo existing-permission" },
  ] },
]

[hooks.state]
example = { status = "trusted" }
''',
                encoding="utf-8",
            )

            result = self.run_updater(config_path)

            self.assertEqual(result.returncode, 0, result.stderr)
            updated = config_path.read_text(encoding="utf-8")
            document = tomlkit.parse(updated)
            stop_commands = [
                handler["command"]
                for group in document["hooks"]["Stop"]
                for handler in group["hooks"]
            ]
            permission_commands = [
                handler["command"]
                for group in document["hooks"]["PermissionRequest"]
                for handler in group["hooks"]
            ]

            self.assertIn("# keep this comment", updated)
            self.assertIn("echo existing-stop", stop_commands)
            self.assertIn(
                '"/Users/test/.codex/scripts/notify-pretty.sh" stop',
                stop_commands,
            )
            self.assertIn("echo existing-permission", permission_commands)
            self.assertNotIn(
                '"/Users/test/.codex/scripts/notify-pretty.sh" permission',
                permission_commands,
            )
            self.assertEqual(document["hooks"]["state"]["example"]["status"], "trusted")

    def test_updates_existing_notification_handlers_without_duplicates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                '''[hooks]
Stop = [
  { matcher = "", hooks = [
    { type = "command", command = '"$HOME/.codex/scripts/notify-pretty.sh" stop' },
    { type = "command", command = "echo keep-stop" },
  ] },
  { matcher = "", hooks = [
    { type = "command", command = "/Users/duplicate/.codex/scripts/notify-pretty.sh stop" },
  ] },
]
PermissionRequest = [
  { matcher = "", hooks = [
    { type = "command", command = "/Users/old/.codex/scripts/notify-pretty.sh permission" },
  ] },
]
''',
                encoding="utf-8",
            )

            first_result = self.run_updater(config_path)
            second_result = self.run_updater(config_path)

            self.assertEqual(first_result.returncode, 0, first_result.stderr)
            self.assertEqual(second_result.returncode, 0, second_result.stderr)
            document = tomlkit.parse(config_path.read_text(encoding="utf-8"))
            self.assertNotIn("PermissionRequest", document["hooks"])
            for event, argument in (("Stop", "stop"),):
                commands = [
                    handler["command"]
                    for group in document["hooks"][event]
                    for handler in group["hooks"]
                ]
                notification_commands = [
                    command
                    for command in commands
                    if len(shlex.split(command)) == 2
                    and shlex.split(command)[0].endswith(
                        "/.codex/scripts/notify-pretty.sh"
                    )
                    and shlex.split(command)[1] == argument
                ]
                self.assertEqual(
                    notification_commands,
                    [f'"/Users/test/.codex/scripts/notify-pretty.sh" {argument}'],
                )

            self.assertIn(
                "echo keep-stop",
                [
                    handler["command"]
                    for group in document["hooks"]["Stop"]
                    for handler in group["hooks"]
                ],
            )
            self.assertTrue(
                all(group["hooks"] for group in document["hooks"]["Stop"])
            )

    def test_merges_array_of_tables_hook_syntax(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                '''[[hooks.Stop]]
matcher = ""

[[hooks.Stop.hooks]]
type = "command"
command = "echo existing-stop"
''',
                encoding="utf-8",
            )

            result = self.run_updater(config_path)

            self.assertEqual(result.returncode, 0, result.stderr)
            document = tomlkit.parse(config_path.read_text(encoding="utf-8"))
            commands = [
                handler["command"]
                for group in document["hooks"]["Stop"]
                for handler in group["hooks"]
            ]
            self.assertEqual(
                commands,
                [
                    "echo existing-stop",
                    '"/Users/test/.codex/scripts/notify-pretty.sh" stop',
                ],
            )

    def test_new_config_is_private_and_existing_mode_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            new_config = Path(temp_dir) / "new" / "config.toml"
            new_result = self.run_updater(new_config)

            self.assertEqual(new_result.returncode, 0, new_result.stderr)
            self.assertEqual(new_config.stat().st_mode & 0o777, 0o600)

            existing_config = Path(temp_dir) / "existing.toml"
            existing_config.write_text('model = "gpt-5"\n', encoding="utf-8")
            os.chmod(existing_config, 0o640)
            existing_result = self.run_updater(existing_config)

            self.assertEqual(existing_result.returncode, 0, existing_result.stderr)
            self.assertEqual(existing_config.stat().st_mode & 0o777, 0o640)

    def test_rejects_incompatible_hooks_without_changing_config(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            original = 'model = "gpt-5"\nhooks = "not-a-table"\n'
            config_path.write_text(original, encoding="utf-8")

            result = self.run_updater(config_path)

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("hooks must be a TOML table", result.stderr)
            self.assertEqual(config_path.read_text(encoding="utf-8"), original)

    def test_rejects_invalid_toml_without_changing_config(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            original = '[hooks\nStop = "unterminated\n'
            config_path.write_text(original, encoding="utf-8")

            result = self.run_updater(config_path)

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("cannot update", result.stderr)
            self.assertEqual(config_path.read_text(encoding="utf-8"), original)

    def test_moves_owned_handler_from_narrow_matcher_to_catch_all_group(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.toml"
            config_path.write_text(
                '''[hooks]
Stop = [
  { matcher = "narrow", hooks = [
    { type = "command", command = "/Users/old/.codex/scripts/notify-pretty.sh stop" },
    { type = "command", command = "echo keep-narrow" },
  ] },
]
''',
                encoding="utf-8",
            )

            result = self.run_updater(config_path)

            self.assertEqual(result.returncode, 0, result.stderr)
            document = tomlkit.parse(config_path.read_text(encoding="utf-8"))
            stop_groups = document["hooks"]["Stop"]
            narrow_commands = [
                handler["command"]
                for group in stop_groups
                if group["matcher"] == "narrow"
                for handler in group["hooks"]
            ]
            catch_all_commands = [
                handler["command"]
                for group in stop_groups
                if group["matcher"] == ""
                for handler in group["hooks"]
            ]

            self.assertEqual(narrow_commands, ["echo keep-narrow"])
            self.assertEqual(
                catch_all_commands,
                ['"/Users/test/.codex/scripts/notify-pretty.sh" stop'],
            )


if __name__ == "__main__":
    unittest.main()
