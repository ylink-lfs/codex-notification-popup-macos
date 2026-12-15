#!/usr/bin/python3
"""Host delivery service. Never connects to the Codex control socket."""
import html
import json
import logging
from logging.handlers import RotatingFileHandler
import ssl
import subprocess
import threading
import urllib.request
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote

import tomlkit

ROOT = Path.home() / ".codex"
NOTIFIER = ROOT / "codex-notifier.app/Contents/MacOS/terminal-notifier"
BOT = ROOT / "telegram-bot.json"
MESSAGES = {
    "stop": ("Codex task complete", "Codex finished the current turn.", "Glass"),
    "permission": ("Codex needs approval", "Codex is waiting for your permission.", "Submarine"),
    "input": ("Codex needs input", "Codex is waiting for your answer.", "Submarine"),
    "apierror": ("Codex response interrupted", "The turn failed.", "Funk"),
}


def workspace_url(directory):
    if not directory or not Path(directory).is_absolute():
        return None
    try:
        path = Path(directory).resolve(strict=True)
        projects = tomlkit.parse((ROOT / "config.toml").read_text(encoding="utf-8")).get("projects")
        if not path.is_dir() or not isinstance(projects, Mapping):
            return None
        for name, project in projects.items():
            if not isinstance(project, Mapping) or project.get("trust_level") != "trusted":
                continue
            workspace = Path(name)
            if workspace.is_absolute() and workspace.resolve() == path:
                return "vscode://file" + quote(str(path))
    except (ValueError, OSError, RuntimeError):
        return None


def send_chat(title, project, message):
    try:
        config = json.loads(BOT.read_text())
        token, chat = config["token"], config["chat_id"]
        context = ssl.create_default_context()
        if not context.cert_store_stats()["x509_ca"]:
            import certifi
            context.load_verify_locations(certifi.where())
        text = (f"<b>{html.escape(title)}</b>\nProject: {html.escape(project)}"
                f"\n{html.escape(message)}")
        body = json.dumps({"chat_id": chat, "text": text, "parse_mode": "HTML"}).encode()
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, context=context, timeout=8) as response:
            if not json.load(response).get("ok"):
                raise ValueError("Telegram delivery failed")
        logging.info("Telegram delivery succeeded")
    except (OSError, ValueError, ImportError, KeyError, TypeError) as exc:
        # URL errors may include the bot token.
        logging.error("Telegram delivery failed (%s)", type(exc).__name__)


def deliver(kind, project, directory, detail):
    title, message, sound = MESSAGES[kind]
    if kind == "apierror" and detail:
        message += " " + detail[:120]
    args = [str(NOTIFIER), "-title", title, "-subtitle", f"Project: {project}",
            "-message", message, "-sound", sound, "-appIcon",
            (ROOT / "icons/codex_icon.png").as_uri(), "-group", f"codex-{kind}-{project}"]
    url = workspace_url(directory)
    if url:
        args.extend(["-open", url])
    if kind != "stop":
        threading.Thread(target=send_chat, args=(title, project, message), daemon=True).start()
    try:
        subprocess.run(args, check=True, timeout=10, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        logging.info("Desktop delivered %s", kind)
    except (OSError, subprocess.SubprocessError) as exc:
        logging.error("Desktop delivery failed (%s)", type(exc).__name__)
        return False
    return True


class Handler(BaseHTTPRequestHandler):
    def respond(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.respond(200 if self.path == "/health" else 404)

    def do_POST(self):
        if self.path != "/notify":
            return self.respond(404)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16384:
                return self.respond(400)
            self.connection.settimeout(2)
            form = parse_qs(self.rfile.read(size).decode(), strict_parsing=True,
                            keep_blank_values=True, max_num_fields=4)
            if any(len(values) != 1 for values in form.values()):
                return self.respond(400)
            fields = {key: values[0] for key, values in form.items()}
            kind, project = fields["type"], fields["project"].strip()
            if kind not in MESSAGES or not project or not project.isprintable():
                return self.respond(400)
        except (ValueError, KeyError, OSError):
            return self.respond(400)
        ok = deliver(kind, project[:200], fields.get("directory"), fields.get("detail"))
        self.respond(204 if ok else 500)


if __name__ == "__main__":
    (ROOT / "logs").mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[RotatingFileHandler(ROOT / "logs/notify-server.log",
                                                      maxBytes=1_000_000, backupCount=3)])
    ThreadingHTTPServer(("0.0.0.0", 51245), Handler).serve_forever()
