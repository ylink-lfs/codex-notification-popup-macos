import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote


scripts = Path(__file__).resolve().parents[1] / 'scripts'
spec = importlib.util.spec_from_file_location('relay', scripts / 'notify-pretty-server.py')
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bot = self.root / 'bot.json'
        settings = patch.multiple(relay, ROOT=self.root, BOT=self.bot)
        settings.start()
        self.addCleanup(settings.stop)

    def test_credentials_reload_and_html(self):
        with patch.object(relay.urllib.request, 'urlopen') as send:
            send.return_value.__enter__.return_value.read.return_value = b'{"ok":true}'
            for chat in ['old', 'new']:
                self.bot.write_text(json.dumps(dict(token='dummy', chat_id=chat)))
                relay.send_chat('title', '<work>', 'A & B')
                request = send.call_args.args[0]
                payload = json.loads(request.data)
                self.assertEqual(payload['chat_id'], chat)
                self.assertIn('&lt;work&gt;', payload['text'])
                self.assertIn('A &amp; B', payload['text'])
                self.assertTrue(send.call_args.kwargs['context'].check_hostname)

    def test_only_trusted_directory_can_open_and_stop_never_posts(self):
        project = self.root / "work & 'test'"
        project.mkdir()
        config = self.root / 'config.toml'
        table = f'[projects."{project}"]\n'
        config.write_text(table + 'trust_level = "trusted"')
        with patch.object(relay.subprocess, 'run') as run, patch.object(relay.threading, 'Thread') as worker:
            for directory in [str(self.root), '../', 'https://example.com', '/nonexistent']:
                relay.deliver('stop', 'demo', directory, '')
                self.assertNotIn('-open', run.call_args.args[0])
            relay.deliver('stop', 'demo', str(project), '')
            args = run.call_args.args[0]
            self.assertEqual(unquote(args[args.index('-open')+1]), 'vscode://file' + str(project.resolve()))
            self.assertNotIn('-execute', args)
            config.write_text(table + 'trust_level = "untrusted"')
            relay.deliver('stop', 'demo', str(project), '')
            self.assertNotIn('-open', run.call_args.args[0])
            worker.assert_not_called()

    def test_invalid_config_keeps_notification_without_click_action(self):
        config = self.root / 'config.toml'
        with patch.object(relay.subprocess, 'run') as run:
            for contents in ['[projects.', 'projects = false', f'[projects]\n"{self.root}" = "trusted"']:
                config.write_text(contents)
                self.assertTrue(relay.deliver('stop', 'demo', str(self.root), ''))
                self.assertNotIn('-open', run.call_args.args[0])

    def test_remote_delivery_independent_of_desktop_failure(self):
        with patch.object(relay.subprocess, 'run', side_effect=OSError), patch.object(relay.threading, 'Thread') as worker:
            with self.assertLogs(level='ERROR'):
                self.assertFalse(relay.deliver('apierror', 'test', '', 'x'*300))
            worker.return_value.start.assert_called_once()
            self.assertNotIn('x'*121, worker.call_args.kwargs['args'][2])

    def test_container_bypasses_proxy_and_passes_host_path(self):
        curl = self.root / 'curl'
        curl.write_text('#!/bin/bash\nprintf "%s\\n" "$@" >> "$HOME/request"\necho 204\n')
        curl.chmod(0o755)
        env = dict(os.environ, HOME=str(self.root), DEVCONTAINER='true',
                   CODEX_NOTIFY_PROJECT_NAME='actual-container', CODEX_NOTIFY_HOST_WORKSPACE='/host/work',
                   PATH=str(self.root)+':'+os.environ['PATH'])
        subprocess.run(['bash', scripts / 'notify-pretty.sh', 'input', '/workspace'], env=env, check=True)
        args = (self.root / 'request').read_text().splitlines()
        self.assertEqual(args[args.index('--noproxy')+1], 'host.docker.internal')
        self.assertIn('project=actual-container', args)
        self.assertIn('directory=/host/work', args)

    def test_missing_host_service_restarts_and_falls_back_to_signed_notifier(self):
        for command, body in [('curl', 'exit 7'), ('launchctl', 'touch "$HOME/restart"'), ('sleep', 'exit 0')]:
            tool = self.root / command
            tool.write_text('#!/bin/bash\n'+body+'\n')
            tool.chmod(0o755)
        notifier = self.root / '.codex/codex-notifier.app/Contents/MacOS/terminal-notifier'
        notifier.parent.mkdir(parents=True)
        notifier.write_text('#!/bin/bash\necho "$@" >> "$HOME/desktop"\n')
        notifier.chmod(0o755)
        env = dict(os.environ, HOME=str(self.root), DEVCONTAINER='false',
                   PATH=str(self.root)+':'+os.environ['PATH'])
        result = subprocess.run(['bash', scripts / 'notify-pretty.sh', 'stop', '/local/project'],
                                env=env, check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(result.stdout), {})
        self.assertTrue((self.root / 'restart').exists())
        self.assertIn('codex-stop-project', (self.root / 'desktop').read_text())
