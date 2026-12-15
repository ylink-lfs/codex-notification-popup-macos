#!/bin/bash

set -euo pipefail

readonly LABEL="local.codex.notify-pretty"
readonly BUNDLE_ID="com.codex.notifier.v1"

fail() {
    printf 'ERROR: %s\n' "$1" >&2
    exit 1
}

root_dir=$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
codex_dir="${HOME:?HOME is not set}/.codex"
config_file="$codex_dir/config.toml"
hooks_file="$codex_dir/hooks.json"
notifier_app="$codex_dir/codex-notifier.app"
launch_agents_dir="$HOME/Library/LaunchAgents"
launch_agent="$launch_agents_dir/$LABEL.plist"
launch_domain="gui/$(id -u)"

[ "$(uname -s)" = "Darwin" ] || fail "this installer supports macOS only"
[ -x /usr/bin/python3 ] || fail "/usr/bin/python3 is required"
[ -x /usr/bin/codesign ] || fail "/usr/bin/codesign is required"

[ ! -e "$hooks_file" ] || fail "merge $hooks_file manually before installing"
node=$(command -v node) || fail "Node.js is required"
command -v npm >/dev/null || fail "npm is required"
observer_label="local.codex.notify-observer"
observer_agent="$launch_agents_dir/$observer_label.plist"
temp_dir=$(mktemp -d "${TMPDIR:-/tmp}/codex-notification-macos.XXXXXX")
trap 'rm -rf "$temp_dir"' EXIT HUP INT TERM
staged_app="$temp_dir/codex-notifier.app"

if [[ -d "$notifier_app" ]]; then
    /usr/bin/codesign --verify --deep --strict "$notifier_app"
    [[ $(plutil -extract CFBundleIdentifier raw "$notifier_app/Contents/Info.plist") == "$BUNDLE_ID" ]] || fail "Unexpected notifier identity"
else
    brew_bin=$(command -v brew) || fail "Homebrew is required for a fresh install"
    if ! "$brew_bin" list --versions terminal-notifier >/dev/null 2>&1; then
        "$brew_bin" install terminal-notifier
    fi
    homebrew_notifier_app="$("$brew_bin" --prefix terminal-notifier)/terminal-notifier.app"
    /usr/bin/ditto "$homebrew_notifier_app" "$staged_app"
    iconset="$temp_dir/codex.iconset"
    mkdir "$iconset"
    for size in 16 32 128 256 512; do
        sips -z "$size" "$size" "$root_dir/assets/codex-icon-1024.png" \
            --out "$iconset/icon_${size}x${size}.png" >/dev/null
        sips -z "$((size * 2))" "$((size * 2))" "$root_dir/assets/codex-icon-1024.png" \
            --out "$iconset/icon_${size}x${size}@2x.png" >/dev/null
    done
    iconutil -c icns "$iconset" -o "$temp_dir/codex.icns"
    /bin/cp "$temp_dir/codex.icns" \
        "$staged_app/Contents/Resources/Terminal.icns"
    /bin/cp "$temp_dir/codex.icns" \
        "$staged_app/Contents/Resources/AppIcon.icns"
    /usr/bin/plutil -replace CFBundleIdentifier -string "$BUNDLE_ID" \
        "$staged_app/Contents/Info.plist"
    /usr/bin/plutil -replace NSUserNotificationAlertStyle -string alert \
        "$staged_app/Contents/Info.plist"
    /usr/bin/codesign --force --deep --sign - "$staged_app"
    /usr/bin/codesign --verify --deep --strict "$staged_app"
fi

cp "$root_dir"/package{,-lock}.json "$temp_dir/"
(cd "$temp_dir" && npm ci --omit=dev --ignore-scripts --no-audit --no-fund --prefer-offline)
/usr/bin/python3 -m venv "$temp_dir/config-venv"
config_python="$temp_dir/config-venv/bin/python"
"$config_python" -m pip install --disable-pip-version-check --no-input -r "$root_dir/requirements.txt"

mkdir -p "$codex_dir/scripts/node_modules" "$codex_dir/icons" "$codex_dir/logs" "$launch_agents_dir"
mkdir -p "$temp_dir/stage"
if [[ -e "$config_file" ]]; then
    cp -p "$config_file" "$temp_dir/original.toml"
    cp -p "$temp_dir/original.toml" "$temp_dir/stage/config.toml"
fi
"$config_python" "$root_dir/scripts/upsert-codex-hooks.py" \
    "$temp_dir/stage/config.toml" "$codex_dir/scripts/notify-pretty.sh"

/usr/bin/python3 - "$temp_dir" "$codex_dir" "$node" <<'PYTHON'
import os, plistlib, sys
from pathlib import Path
temp, root, node = map(Path, sys.argv[1:])
proxies = {k: v for k, v in os.environ.items()
           if v and k.lower() in ('http_proxy', 'https_proxy', 'all_proxy', 'no_proxy')}
for label, executable, script in [
    ('local.codex.notify-pretty', '/usr/bin/python3', 'notify-pretty-server.py'),
    ('local.codex.notify-observer', str(node), 'notify-observer.cjs'),
]:
    job = dict(Label=label, ProgramArguments=[executable, str(root/'scripts'/script)],
               RunAtLoad=True, KeepAlive=True, EnvironmentVariables=proxies,
               StandardErrorPath=str(root/'logs'/(label+'.log')))
    with (temp/(label+'.plist')).open('wb') as file:
        plistlib.dump(job, file)
PYTHON
plutil -lint "$temp_dir/$LABEL.plist" "$temp_dir/$observer_label.plist"

private_dir="$HOME/Library/Application Support/Codex Notifications"
mkdir -p "$private_dir"
chmod 700 "$private_dir"
backup=$(mktemp -d "$private_dir/backup.XXXXXXXX")
echo "Rollback files: $backup"
for old in "$config_file" "$launch_agent" "$observer_agent" "$codex_dir"/scripts/notify-{pretty.sh,pretty-server.py,observer.cjs} "$codex_dir/scripts/node_modules/ws" "$codex_dir/scripts/tomlkit"; do
    if [[ -e "$old" ]]; then
        /usr/bin/ditto "$old" "$backup/$(basename "$old")"
    fi
done
if [[ -f "$HOME/.claude/telegram-bot.json" && ! -e "$codex_dir/telegram-bot.json" && ! -L "$codex_dir/telegram-bot.json" ]]; then
    if [[ ! -e "$private_dir/telegram-bot.json" ]]; then
        install -m 0600 "$HOME/.claude/telegram-bot.json" "$private_dir/telegram-bot.json"
    fi
    ln -s "$private_dir/telegram-bot.json" "$codex_dir/telegram-bot.json"
fi
if [[ -d "$staged_app" ]]; then
    mv "$staged_app" "$notifier_app"
fi
if [[ -f "$temp_dir/original.toml" ]]; then
    cmp -s "$config_file" "$temp_dir/original.toml" || fail "Config changed during install"
fi
for label in "$observer_label" "$LABEL"; do
    if launchctl print "$launch_domain/$label" >/dev/null 2>&1; then
        launchctl bootout "$launch_domain/$label"
    fi
done
/usr/bin/ditto "$temp_dir/node_modules/ws" "$codex_dir/scripts/node_modules/ws"
/usr/bin/ditto "$temp_dir"/config-venv/lib/python*/site-packages/tomlkit "$codex_dir/scripts/tomlkit"
install -m 0755 "$root_dir"/scripts/notify-{pretty.sh,pretty-server.py,observer.cjs} "$codex_dir/scripts/"
install -m 0644 "$root_dir/assets/codex-icon-256.png" "$codex_dir/icons/codex_icon.png"
mv "$temp_dir/stage/config.toml" "$config_file"
for label in "$LABEL" "$observer_label"; do
    install -m 0600 "$temp_dir/$label.plist" "$launch_agents_dir/$label.plist"
    launchctl bootstrap "$launch_domain" "$launch_agents_dir/$label.plist"
done
echo "Reload the shared Codex daemon when idle. Review Stop in /hooks if requested."
