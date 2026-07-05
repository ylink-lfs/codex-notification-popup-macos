# Codex Notification Popup for macOS

Self-contained setup for macOS desktop notifications from Codex hooks.

## Examples

### Approval request notification

![Codex approval request notification](assets/codex-approval-example.png)

### Task complete notification

![Codex task complete notification](assets/codex-complete-example.png)

## Quick Start

### Prerequisites

- macOS
- Codex CLI
- Homebrew

### AI-Native Approach

Open the Codex CLI at the project root, and ask: "Help me install the codex notification script after investigating the repository."

### Manual Approach

Run the installer from the repository root:

```bash
./scripts/install.sh
```

## Test The Notification

After installation, run:

```bash
~/.codex/scripts/notify-pretty.sh stop
```

> macOS may ask for notification permission for `Codex Notifier` or `terminal-notifier`. Allow notifications in System Settings if the popup does not appear.

## What It Installs

- Hook script: `~/.codex/scripts/notify-pretty.sh`
- Icon PNG: `~/.codex/icons/codex_icon.png`
- Icon ICNS: `~/.codex/icons/codex_icon.icns`
- Custom notifier app: `~/.codex/codex-notifier.app`
- Codex hook entries in `~/.codex/config.toml`

## Troubleshooting

If notifications do not show:

1. Confirm the notifier works: `terminal-notifier -title Test -message Test`.
2. Confirm the hook prints JSON: `~/.codex/scripts/notify-pretty.sh stop`.
3. Open macOS System Settings and allow notifications for the notifier.
4. Re-run `./scripts/install.sh` if the icon remains the stock terminal icon.
