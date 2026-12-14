#!/usr/bin/env python3

import json
import os
import shlex
import stat
import sys
import tempfile
from collections.abc import Mapping, MutableSequence
from pathlib import Path

import tomlkit


EVENTS = {
    "Stop": "stop",
    "PermissionRequest": "permission",
}
NOTIFY_SCRIPT_SUFFIX = "/.codex/scripts/notify-pretty.sh"


def is_notification_handler(handler, argument):
    if handler.get("type") != "command":
        return False
    command = handler.get("command")
    if not isinstance(command, str):
        return False
    try:
        parts = shlex.split(command)
    except ValueError:
        return False
    return (
        len(parts) == 2
        and parts[0].endswith(NOTIFY_SCRIPT_SUFFIX)
        and parts[1] == argument
    )


def new_group(command, array_of_tables=False):
    handler = tomlkit.table() if array_of_tables else tomlkit.inline_table()
    handler["type"] = "command"
    handler["command"] = command

    handlers = tomlkit.aot() if array_of_tables else tomlkit.array()
    handlers.append(handler)

    group = tomlkit.table() if array_of_tables else tomlkit.inline_table()
    group["matcher"] = ""
    group["hooks"] = handlers

    return group


def merge_hooks(document, notify_script):
    document["thread_unload_delay_secs"] = 0
    if "hooks" not in document:
        document["hooks"] = tomlkit.table()

    hooks = document["hooks"]
    if not isinstance(hooks, Mapping):
        raise ValueError("hooks must be a TOML table")

    for event, argument in EVENTS.items():
        command = f'"{notify_script}" {argument}'
        if event not in hooks:
            if event == "PermissionRequest":
                continue
            hooks[event] = tomlkit.array()
        groups = hooks[event]
        if not isinstance(groups, MutableSequence):
            raise ValueError(f"hooks.{event} must be an array")

        found = False
        empty_group_indexes = []
        for group_index, group in enumerate(groups):
            if not isinstance(group, Mapping):
                raise ValueError(f"each hooks.{event} entry must be a table")
            handlers = group.get("hooks")
            if not isinstance(handlers, MutableSequence):
                raise ValueError(f"each hooks.{event}.hooks value must be an array")

            remove_indexes = []
            for index, handler in enumerate(handlers):
                if not isinstance(handler, Mapping):
                    raise ValueError(f"each hooks.{event}.hooks entry must be a table")
                if not is_notification_handler(handler, argument):
                    continue
                if event == "Stop" and group.get("matcher") == "" and not found:
                    if shlex.split(handler["command"])[0] != str(notify_script):
                        handler["command"] = command
                    found = True
                else:
                    remove_indexes.append(index)
            for index in reversed(remove_indexes):
                del handlers[index]
            if remove_indexes and not handlers:
                empty_group_indexes.append(group_index)
        for group_index in reversed(empty_group_indexes):
            del groups[group_index]
        if event == "PermissionRequest":
            if empty_group_indexes and not groups:
                del hooks[event]
        elif not found:
            groups.append(
                new_group(command, isinstance(groups, tomlkit.items.AoT))
            )


def write_atomic(config_path, contents, mode):
    config_path.parent.mkdir(parents=True, exist_ok=True)
    file_descriptor, temporary_name = tempfile.mkstemp(
        dir=str(config_path.parent), prefix=f".{config_path.name}."
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as temporary_file:
            os.fchmod(temporary_file.fileno(), mode)
            temporary_file.write(contents)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, config_path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def main():
    if len(sys.argv) != 3:
        print(f"usage: {Path(sys.argv[0]).name} CONFIG NOTIFY_SCRIPT", file=sys.stderr)
        return 2

    config_path = Path(sys.argv[1])
    notify_script = Path(sys.argv[2])
    try:
        if config_path.exists():
            mode = stat.S_IMODE(config_path.stat().st_mode)
            document = tomlkit.parse(config_path.read_text(encoding="utf-8"))
        else:
            mode = 0o600
            document = tomlkit.document()

        merge_hooks(document, notify_script)
        workspaces = [str(Path(path).resolve()) for path, project in document.get("projects", {}).items()
                      if project.get("trust_level") == "trusted" and Path(path).is_absolute()]
        write_atomic(config_path.parent / "scripts/notify-workspaces.json", json.dumps(workspaces), 0o600)
        write_atomic(config_path, tomlkit.dumps(document), mode)
    except (OSError, ValueError, tomlkit.exceptions.ParseError) as error:
        print(f"ERROR: cannot update {config_path}: {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
