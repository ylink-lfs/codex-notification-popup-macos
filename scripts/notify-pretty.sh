#!/usr/bin/env bash

set -u

TYPE="${1:-stop}"
PROJECT_DIR="${CODEX_PROJECT_DIR:-$PWD}"
PROJECT_NAME="${CODEX_PROJECT_NAME:-$(basename "$PROJECT_DIR")}"
CODEX_HOME_DIR="${CODEX_HOME:-$HOME/.codex}"

CODEX_ICON_PNG="$CODEX_HOME_DIR/icons/codex_icon.png"
CODEX_ICON_URL="file://$CODEX_ICON_PNG"
NOTIFIER_BIN="$CODEX_HOME_DIR/codex-notifier.app/Contents/MacOS/terminal-notifier"

notify() {
    if [ -n "${CODEX_NOTIFICATION_OPEN_COMMAND:-}" ]; then
        /bin/bash -c '"$1" "${@:3}" -execute "$2" >/dev/null 2>&1 || true' \
            _ "$NOTIFIER_BIN" "$CODEX_NOTIFICATION_OPEN_COMMAND" "$@" >/dev/null 2>&1 || true
    else
        /bin/bash -c '"$1" "${@:2}" >/dev/null 2>&1 || true' \
            _ "$NOTIFIER_BIN" "$@" >/dev/null 2>&1 || true
    fi
}

case "$TYPE" in
    stop)
        notify \
            -title "${CODEX_NOTIFICATION_STOP_TITLE:-Codex task complete}" \
            -subtitle "Project: $PROJECT_NAME" \
            -message "${CODEX_NOTIFICATION_STOP_MESSAGE:-Codex finished the current turn.}" \
            -sound "${CODEX_NOTIFICATION_STOP_SOUND:-Glass}" \
            -appIcon "$CODEX_ICON_URL" \
            -group "codex-stop-$PROJECT_NAME"
        ;;
    permission | permission-request)
        notify \
            -title "${CODEX_NOTIFICATION_PERMISSION_TITLE:-Codex needs approval}" \
            -subtitle "Project: $PROJECT_NAME" \
            -message "${CODEX_NOTIFICATION_PERMISSION_MESSAGE:-Codex is waiting for your permission.}" \
            -sound "${CODEX_NOTIFICATION_PERMISSION_SOUND:-Submarine}" \
            -appIcon "$CODEX_ICON_URL" \
            -group "codex-permission-$PROJECT_NAME"
        ;;
esac

# Codex hooks expect JSON on stdout for successful hook exits.
printf '{}\n'
