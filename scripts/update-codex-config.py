#!/usr/bin/env python3

import json
import re
import shutil
import sys
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    print("Python 3.11+ is required for TOML parsing.", file=sys.stderr)
    sys.exit(1)


def hook_block(name, command):
    return [
        f"{name} = [\n",
        "  { matcher = \"\", hooks = [\n",
        f"    {{ type = \"command\", command = {json.dumps(command)} }},\n",
        "  ] },\n",
        "]\n",
    ]


def find_hooks_header(lines):
    for index, line in enumerate(lines):
        if re.match(r"^\s*\[hooks\]\s*(?:#.*)?$", line):
            return index
    return None


def find_table_end(lines, start_index):
    for index in range(start_index + 1, len(lines)):
        if re.match(r"^\s*\[", lines[index]):
            return index
    return len(lines)


def insert_hook_blocks(text, entries):
    lines = text.splitlines(keepends=True)
    blocks = []
    for index, (name, command) in enumerate(entries):
        if index:
            blocks.append("\n")
        blocks.extend(hook_block(name, command))

    hooks_header = find_hooks_header(lines)
    if hooks_header is None:
        prefix = [] if not lines or lines[-1].endswith("\n") else ["\n"]
        if lines and any(line.strip() for line in lines):
            prefix.append("\n")
        return "".join(lines + prefix + ["[hooks]\n"] + blocks)

    insert_at = find_table_end(lines, hooks_header)
    prefix = []
    if insert_at > 0 and not lines[insert_at - 1].endswith("\n"):
        prefix.append("\n")
    if insert_at > hooks_header + 1 and lines[insert_at - 1].strip():
        prefix.append("\n")
    return "".join(lines[:insert_at] + prefix + blocks + lines[insert_at:])


def main():
    if len(sys.argv) != 3:
        print(
            "usage: update-codex-config.py /path/to/config.toml /path/to/notify-pretty.sh",
            file=sys.stderr,
        )
        return 1

    config_path = Path(sys.argv[1]).expanduser()
    hook_script = sys.argv[2]
    entries = [
        ("Stop", f"{hook_script} stop"),
        ("PermissionRequest", f"{hook_script} permission"),
    ]

    config_path.parent.mkdir(parents=True, exist_ok=True)
    text = config_path.read_text() if config_path.exists() else ""

    try:
        parsed = tomllib.loads(text) if text.strip() else {}
    except tomllib.TOMLDecodeError as error:
        print(f"Codex config is not valid TOML: {error}", file=sys.stderr)
        return 1

    hooks = parsed.get("hooks", {})
    if hooks is None:
        hooks = {}
    if not isinstance(hooks, dict):
        print("Codex config has a non-table hooks value.", file=sys.stderr)
        return 1

    existing = [name for name, _ in entries if name in hooks]
    if existing:
        print(
            "Codex config already has target hook entries: "
            + ", ".join(f"hooks.{name}" for name in existing),
            file=sys.stderr,
        )
        return 1

    if find_hooks_header(text.splitlines(keepends=True)) is None and "hooks" in parsed:
        print("Codex config defines hooks without a [hooks] table header.", file=sys.stderr)
        return 1

    backup_path = config_path.with_name(config_path.name + ".bak")
    if config_path.exists():
        shutil.copy2(config_path, backup_path)
    else:
        backup_path.write_text("")

    config_path.write_text(insert_hook_blocks(text, entries))
    print(f"Backed up Codex config to: {backup_path}")
    print("Inserted Codex notification hook entries: hooks.Stop, hooks.PermissionRequest")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"Unexpected config updater failure: {error}", file=sys.stderr)
        sys.exit(1)
