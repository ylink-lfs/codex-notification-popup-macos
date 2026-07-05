#!/usr/bin/env bash

set -euo pipefail

SCRIPT_PATH="${BASH_SOURCE[0]}"
SCRIPT_DIR="${SCRIPT_PATH%/*}"
if [ "$SCRIPT_DIR" = "$SCRIPT_PATH" ]; then
    SCRIPT_DIR="."
fi
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
CODEX_HOME_DIR="${CODEX_HOME:-$HOME/.codex}"
CODEX_CONFIG_PATH="${CODEX_CONFIG:-$CODEX_HOME_DIR/config.toml}"
SCRIPT_DEST="$CODEX_HOME_DIR/scripts/notify-pretty.sh"
ICON_PNG_DEST="$CODEX_HOME_DIR/icons/codex_icon.png"
ICON_ICNS_DEST="$CODEX_HOME_DIR/icons/codex_icon.icns"
NOTIFIER_APP_DEST="$CODEX_HOME_DIR/codex-notifier.app"
SOURCE_ICON_PNG="$ROOT_DIR/assets/codex-icon-1024.png"

print_manual_config() {
    cat <<EOF
Manually add these Codex hook entries to ~/.codex/config.toml:
[hooks]
Stop = [
  { matcher = "", hooks = [
    { type = "command", command = "$SCRIPT_DEST stop" },
  ] },
]

PermissionRequest = [
  { matcher = "", hooks = [
    { type = "command", command = "$SCRIPT_DEST permission" },
  ] },
]
EOF
}

fail_with_manual_config() {
    printf '%s\n' "$1" >&2
    print_manual_config >&2
    exit 1
}

on_error() {
    local line_number="$1"
    printf 'Installation failed at line %s.\n' "$line_number" >&2
    print_manual_config >&2
}

trap 'on_error "$LINENO"' ERR

require_command() {
    local command_name="$1"
    if ! command -v "$command_name" >/dev/null 2>&1; then
        fail_with_manual_config "Missing required command: $command_name"
    fi
}

require_command brew
require_command sips
require_command iconutil
require_command codesign
require_command ditto
require_command python3

if ! brew list --formula terminal-notifier >/dev/null 2>&1; then
    brew install terminal-notifier || \
        fail_with_manual_config "Failed to install terminal-notifier with Homebrew."
fi
TERMINAL_NOTIFIER_PREFIX="$(brew --prefix terminal-notifier)" || \
    fail_with_manual_config "Failed to resolve Homebrew terminal-notifier prefix."
TERMINAL_NOTIFIER_APP="$TERMINAL_NOTIFIER_PREFIX/terminal-notifier.app"

if [ ! -f "$SOURCE_ICON_PNG" ]; then
    fail_with_manual_config "Missing icon asset: $SOURCE_ICON_PNG"
fi

mkdir -p "$CODEX_HOME_DIR/icons" "$CODEX_HOME_DIR/scripts"
cp "$ROOT_DIR/scripts/notify-pretty.sh" "$SCRIPT_DEST"
chmod +x "$SCRIPT_DEST"
cp "$SOURCE_ICON_PNG" "$ICON_PNG_DEST"

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/codex-notifier.XXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT
ICONSET_DIR="$WORK_DIR/codex.iconset"
mkdir -p "$ICONSET_DIR"

sips -z 16 16 "$ICON_PNG_DEST" --out "$ICONSET_DIR/icon_16x16.png" >/dev/null
sips -z 32 32 "$ICON_PNG_DEST" --out "$ICONSET_DIR/icon_16x16@2x.png" >/dev/null
sips -z 32 32 "$ICON_PNG_DEST" --out "$ICONSET_DIR/icon_32x32.png" >/dev/null
sips -z 64 64 "$ICON_PNG_DEST" --out "$ICONSET_DIR/icon_32x32@2x.png" >/dev/null
sips -z 128 128 "$ICON_PNG_DEST" --out "$ICONSET_DIR/icon_128x128.png" >/dev/null
sips -z 256 256 "$ICON_PNG_DEST" --out "$ICONSET_DIR/icon_128x128@2x.png" >/dev/null
sips -z 256 256 "$ICON_PNG_DEST" --out "$ICONSET_DIR/icon_256x256.png" >/dev/null
sips -z 512 512 "$ICON_PNG_DEST" --out "$ICONSET_DIR/icon_256x256@2x.png" >/dev/null
sips -z 512 512 "$ICON_PNG_DEST" --out "$ICONSET_DIR/icon_512x512.png" >/dev/null
sips -z 1024 1024 "$ICON_PNG_DEST" --out "$ICONSET_DIR/icon_512x512@2x.png" >/dev/null
iconutil -c icns "$ICONSET_DIR" -o "$ICON_ICNS_DEST"

rm -rf "$NOTIFIER_APP_DEST"
ditto "$TERMINAL_NOTIFIER_APP" "$NOTIFIER_APP_DEST"
cp "$ICON_ICNS_DEST" "$NOTIFIER_APP_DEST/Contents/Resources/Terminal.icns"
cp "$ICON_ICNS_DEST" "$NOTIFIER_APP_DEST/Contents/Resources/AppIcon.icns"

/usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier com.codex.notifier.v1" \
    "$NOTIFIER_APP_DEST/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleName Codex Notifier" \
    "$NOTIFIER_APP_DEST/Contents/Info.plist" >/dev/null 2>&1 || \
    /usr/libexec/PlistBuddy -c "Add :CFBundleName string Codex Notifier" \
    "$NOTIFIER_APP_DEST/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :NSUserNotificationAlertStyle alert" \
    "$NOTIFIER_APP_DEST/Contents/Info.plist" >/dev/null 2>&1 || \
    /usr/libexec/PlistBuddy -c "Add :NSUserNotificationAlertStyle string alert" \
    "$NOTIFIER_APP_DEST/Contents/Info.plist"

rm -rf "$NOTIFIER_APP_DEST/Contents/_CodeSignature"
codesign --force --deep --sign - "$NOTIFIER_APP_DEST" >/dev/null

LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
if [ -x "$LSREGISTER" ]; then
    "$LSREGISTER" -f "$NOTIFIER_APP_DEST" >/dev/null 2>&1 || true
fi

printf 'Installed Codex notification hook.\n'
printf 'Script: %s\n' "$SCRIPT_DEST"
printf 'Notifier app: %s\n' "$NOTIFIER_APP_DEST"
printf 'Icon PNG: %s\n' "$ICON_PNG_DEST"
printf 'Codex config: %s\n' "$CODEX_CONFIG_PATH"
python3 "$ROOT_DIR/scripts/update-codex-config.py" "$CODEX_CONFIG_PATH" "$SCRIPT_DEST" || \
    fail_with_manual_config "Failed to update Codex config automatically."
