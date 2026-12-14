#!/bin/bash
# Keep the owned Stop command compatible with existing Codex trust records.
kind=$1
# A session started before migration can still have the old approval hook loaded.
[[ $kind == permission && $# == 1 ]] && exit 0
directory=${2:-${CODEX_PROJECT_DIR:-$PWD}}
detail=${3:-}
project=$(basename "$directory")
host=127.0.0.1
if [[ ${DEVCONTAINER:-} == true ]]; then
    host=${CODEX_NOTIFY_HOST:-host.docker.internal}
    project=${CODEX_NOTIFY_PROJECT_NAME:-${DEVCONTAINER_RUNTIME_NAME:-$project}}
    directory=${CODEX_NOTIFY_HOST_WORKSPACE:-}
fi

if [[ $kind == stop ]]; then
    trap 'printf "{}\n"' EXIT
    if [[ $# == 1 && ! -t 0 ]]; then
        IFS= read -r -d '' -t 2 payload
        # Only send the session ID to the observer, never the assistant response.
        if [[ $payload =~ \"session_id\"[[:space:]]*:[[:space:]]*\"([a-zA-Z0-9_-]+)\" ]]; then
            sock="${CODEX_HOME:-$HOME/.codex}/app-server-control/notify.sock"
            curl -fsS --max-time 1 --noproxy localhost --unix-socket "$sock" \
                "http://localhost/${BASH_REMATCH[1]}" >/dev/null 2>&1 && exit 0
        fi
    fi
fi

base="http://$host:51245"
post() {
    curl -s --noproxy "$host" --max-time 2 -o /dev/null -w '%{http_code}' \
        --data-urlencode "type=$kind" --data-urlencode "project=$project" \
        --data-urlencode "directory=$directory" --data-urlencode "detail=$detail" "$base/notify"
}
code=$(post)
result=$?
[[ $code == 2* ]] && exit 0
if [[ ${DEVCONTAINER:-} == true ]]; then
    echo "Host notification failed (HTTP $code)" >&2
    exit 0
fi
# Only replay a connection failure. A timeout or HTTP 500 can follow Telegram delivery.
if [[ $result == 28 ]] && curl -fs --noproxy "$host" --max-time 1 "$base/health" >/dev/null; then
    exit 0
fi
if [[ $result == 7 ]]; then
    launchctl kickstart "gui/$UID/local.codex.notify-pretty" >/dev/null 2>&1
    for i in {1..10}; do
        sleep .2
        if curl -fs --noproxy "$host" --max-time 1 "$base/health" >/dev/null; then
            [[ $(post) == 2* ]] && exit 0
            break
        fi
    done
fi
case "$kind" in
    stop) title="Codex task complete"; sound=Glass; message="Codex finished the current turn." ;;
    permission) title="Codex needs approval"; sound=Submarine; message="Codex is waiting for your permission." ;;
    input) title="Codex needs input"; sound=Submarine; message="Codex is waiting for your answer." ;;
    apierror) title="Codex response interrupted"; sound=Funk; message="The turn failed. $detail" ;;
    *) exit 0 ;;
esac
"$HOME/.codex/codex-notifier.app/Contents/MacOS/terminal-notifier" \
    -title "$title" -subtitle "Project: $project" -message "$message" -sound "$sound" \
    -group "codex-$kind-$project" -appIcon "file://$HOME/.codex/icons/codex_icon.png" >/dev/null
exit 0
