import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / 'plugins/status-badges/rex-title.py'
SPEC = importlib.util.spec_from_file_location('rex_title', SCRIPT)
titles = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(titles)


class SmartTitles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = dict(HOME=tmp.name, PATH=os.environ['PATH'], REX_SERVER='unix:///fixture',
                        REX_BLOCK='block:1234abcd')
        self.helper = self.home / '.local/share/rex-smart-titles/rex-title.py'
        self.root = self.home / '.cache/rex-tools/titles-v1'
        self.configs = {k: self.home / p.relative_to(titles.HOME) for k, p in titles.CONFIGS.items()}
        self.original = {'other': ['α'], 'hooks': {'SessionStart': [
            {'hooks': [{'type': 'command', 'command': 'existing'}]},
            {'matcher': '*', 'hooks': [{'type': 'command', 'command': 'second'}]},
        ]}}
        self.original_agy = {'other-hook': {'PreInvocation': [{'type': 'command', 'command': 'existing'}]}}
        for agent, path in self.configs.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.original_agy if agent == 'antigravity' else self.original))
            path.chmod(0o600)

    def cli(self, *args, check=True):
        return sp.run([sys.executable, '-I', str(SCRIPT), *args], env=self.env, text=True,
                      capture_output=True, check=check, timeout=5)

    def start(self, agent, session='one', **extra):
        saved = json.loads(self.configs[agent].read_bytes())
        if agent == 'antigravity':
            command = saved[titles.AGY_HOOK_NAME]['SessionStart'][0]['command']
            payload = dict(hookEventName='SessionStart', conversationId=session,
                           rootConversationId=extra.pop('rootConversationId', session),
                           lastUserInput='NEVER_RECORD_THIS', **extra)
            out = sp.check_output(['/bin/sh', '-c', command], env=self.env, text=True,
                                  input=json.dumps(payload), timeout=5)
            data = json.loads(out)
            steps = data.get('injectSteps') or []
            return steps[0]['systemMessage']['systemMessage'] if steps else ''
        command = saved['hooks']['SessionStart'][-1]['hooks'][0]['command']
        payload = dict(hook_event_name='SessionStart', source='startup', session_id=session,
                       prompt='NEVER_RECORD_THIS', **extra)
        return sp.check_output(['/bin/sh', '-c', command], env=self.env, text=True,
                               input=json.dumps(payload), timeout=5)

    def test_configuration(self):
        self.cli('install', '--dry-run')
        self.assertFalse(self.helper.exists())
        self.cli('install')
        self.assertEqual(self.cli('install').stdout, '')
        for agent, path in self.configs.items():
            saved = json.loads(path.read_bytes())
            if agent == 'antigravity':
                self.assertEqual(saved[titles.AGY_HOOK_NAME], titles.hook_group(agent))
                self.assertEqual(saved['other-hook'], self.original_agy['other-hook'])
            else:
                self.assertEqual(saved['hooks']['SessionStart'][-1], titles.hook_group(agent))
                self.assertEqual(saved['hooks']['SessionStart'][:-1], self.original['hooks']['SessionStart'])
            saved['later'] = True
            path.write_text(json.dumps(saved))
        self.cli('remove')
        self.cli('remove')
        self.assertFalse(self.helper.exists())
        for agent, path in self.configs.items():
            expected = self.original_agy if agent == 'antigravity' else self.original
            self.assertEqual(json.loads(path.read_bytes()), dict(expected, later=True))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_rollback(self):
        original = titles.replace
        def replace(path, data, mode):
            if path == self.configs['codex']:
                raise OSError('interrupted')
            original(path, data, mode)
        with patch.multiple(titles, HELPER=self.helper, CONFIGS=self.configs, replace=replace):
            with self.assertRaises(OSError):
                titles.configure(True, False)
        self.assertFalse(self.helper.exists())
        self.assertEqual(json.loads(self.configs['claude'].read_bytes()), self.original)

    def test_hooks_and_conversation_isolation(self):
        self.cli('install')
        self.assertEqual(self.start('claude', agent_id='child'), '')
        self.assertEqual(self.start('antigravity', session='child', rootConversationId='parent'), '')
        self.assertFalse(self.root.exists())
        for agent in ('claude', 'codex', 'antigravity'):
            context = self.start(agent)
            self.assertNotIn('NEVER_RECORD_THIS', context)
            key = re.search(f'set {agent} ([a-f0-9]+)', context)[1]
            marker, = self.root.rglob('v1~*')
            self.assertEqual(marker.name, 'v1~' + key + '~')
            self.assertEqual(marker.read_bytes(), b'')
            self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
            self.assertEqual(marker.parent.stat().st_mode & 0o777, 0o700)
            args = titles.argparse.Namespace(action='set', agent=agent, key=key, title='优化启动时间', topic='性能')
            with patch.dict(os.environ, self.env), patch.object(titles, 'ROOT', self.root), \
                    patch.object(titles, 'agent_owner', return_value=(321, agent, 'binary')):
                titles.mailbox(args)
                marker, = self.root.rglob('v1~*')
                self.assertTrue(marker.name.endswith('~性能~优化启动时间'))
                self.start(agent)
                self.assertTrue(marker.exists())
                self.start(agent, 'two')
                self.assertFalse(marker.exists())
                with self.assertRaises(ValueError):
                    titles.mailbox(args)
        for bid in ('', 'block:../../outside'):
            self.env['REX_BLOCK'] = bid
            self.assertEqual(self.start('codex'), '')
            self.assertEqual(self.start('antigravity'), '')
        self.cli('remove')
        self.assertFalse(list(self.root.rglob('v1~*')))

    def test_owner_must_be_an_ancestor(self):
        records = {'records': [{'app': 'codex', 'owner': {'pid': 543, 'name': 'codex'}}]}
        with patch.object(os, 'getppid', return_value=111), patch.object(sp, 'check_output',
                side_effect=[json.dumps(records), b'1', json.dumps(records), b'543']):
            with self.assertRaises(ValueError):
                titles.agent_owner('block:abcdef12', 'codex')
            self.assertEqual(titles.agent_owner('block:abcdef12', 'codex'), (543, 'codex', 'codex'))

    def test_reject_unsafe_names(self):
        for text in ['x\nabc', 'abc✅', 'https://test', '/tmp/key', 'token secret', 'sk-test',
                     '1234567890', '标题‮名字', '太' * 33, 'shell', 'a@b.com', 'abcd~abc']:
            with self.subTest(text=text), self.assertRaises(ValueError):
                titles.validate(text, 32)
