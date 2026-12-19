import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch


path = Path(__file__).resolve().parents[1] / 'plugins/usage-card/rex-usage-card.py'
spec = importlib.util.spec_from_file_location('usage', path)
usage = importlib.util.module_from_spec(spec)
# Import our own copy of the shared helpers without touching another suite's HOME.
with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, HOME=home), \
        patch.dict(sys.modules), patch.object(sys, 'path', list(sys.path)):
    for name in ('rex_core', 'rex_usage_providers', 'rex_meter'):
        sys.modules.pop(name, None)
    spec.loader.exec_module(usage)
providers = usage.providers


def sample():
    quota = {'ok': True, 'w5h': {'used_pct': 88}, 'wtotal': {'used_pct': 11}}
    return {
        'updated_at': time.time(),
        'codex': quota,
        'antigravity': {'ok': True, 'groups': [
            dict(quota, label='AGY · Gemini'), dict(quota, label='AGY · Claude/GPT')]},
    }


def plain(text):
    return re.sub(r'\x1b\[[0-9;]*[mJH]', '', text)


class UsageTests(unittest.TestCase):
    def test_responsive_layout(self):
        for size in ((80, 36), (62, 26), (50, 22), (36, 15), (26, 8), (18, 7)):
            with self.subTest(size=size), patch.object(usage, 'term_size', return_value=size):
                for view in ('today', 'd7'):
                    for details in (True, False, None):
                        frame, limit, _ = usage.card_frame(sample(), '', view, details)
                        for page in (frame, usage.render_card(sample(), '', view, details, limit)):
                            rows = plain(page).splitlines()
                            self.assertLessEqual(len(rows), size[1])
                            self.assertLessEqual(max(map(usage.vis_len, rows)), size[0])

    @patch.object(usage, 'term_size', return_value=(36, 6))
    def test_can_scroll_to_last_row(self, _):
        frame, limit, expanded = usage.card_frame(sample())
        self.assertGreater(limit, 0)
        self.assertFalse(expanded)
        self.assertIn('j/k', plain(frame))

    def test_meter_thresholds_and_stale_quota(self):
        for size in ((80, 36), (62, 22), (50, 22)):
            with patch.object(usage, 'term_size', return_value=size):
                data = sample()
                data['codex']['w5h'] = {'used_pct': 90}
                rows = usage.render_card(data).splitlines()
                for value, color in (('! 90.0%', usage.rex_meter.RED), ('▲ 88.0%', usage.rex_meter.AMBER),
                                     ('  11.0%', usage.rex_meter.GREEN)):
                    row = next(r for r in rows if value in plain(r))
                    self.assertIn(color + '▮', row)
                data['codex']['stale'] = True
                row = next(r for r in usage.render_card(data).splitlines() if '90.0%' in r)
                self.assertNotIn(usage.rex_meter.RED, row)
                self.assertNotIn('!', plain(row))
        self.assertEqual(usage.HIGH_USAGE_ALERT_PCT, 85)

    def test_reset_time(self):
        now = datetime(2026, 12, 12, 11, 0, tzinfo=usage.BJT)
        with patch.object(time, 'time', return_value=now.timestamp()):
            self.assertEqual(usage.fmt_reset_dt((now + timedelta(hours=1)).timestamp()), '12:00')
            self.assertEqual(usage.fmt_reset_dt((now + timedelta(days=1)).timestamp()), '12/13 11:00')

    def test_minimal_sources_keep_card_compact(self):
        frame = plain(usage.render_card({'codex': sample()['codex']}))
        self.assertIn('Codex', frame)
        self.assertNotIn('Antigravity', frame)
        self.assertIn('rex-plugin doctor', plain(usage.render_card({})))

    def test_compact_tab_label_formats_and_thresholds(self):
        now = time.time()
        data = {
            'updated_at': now,
            'codex': {'ok': True, 'w5h': None, 'wtotal': {'used_pct': 42.0}},
            'antigravity': {'ok': True, 'groups': [
                {'label': 'AGY · Gemini', 'w5h': {'used_pct': 18.8}, 'wtotal': {'used_pct': 92.0}},
                {'label': 'AGY · Claude/GPT', 'w5h': {'used_pct': 0.0}, 'wtotal': {'used_pct': 0.0}},
            ]},
        }
        self.assertEqual(usage.compact_tab_label(data), '⚡ Cdx 42% · Gem 19%/92% 🔴')
        data['antigravity']['groups'][0]['wtotal']['used_pct'] = 84.0
        self.assertEqual(usage.compact_tab_label(data), '⚡ Cdx 42% · Gem 19%/84% 🟡')
        data['antigravity']['groups'][0]['wtotal']['used_pct'] = 50.0
        self.assertEqual(usage.compact_tab_label(data), '⚡ Cdx 42% · Gem 19%/50% 🟢')
        data['antigravity']['groups'][1]['wtotal']['used_pct'] = 25.0
        self.assertEqual(usage.compact_tab_label(data), '⚡ Cdx 42% · Gem 50% · Cld 25% 🟢')
        data['antigravity']['stale'] = True
        self.assertEqual(usage.compact_tab_label(data), '⚡ Cdx 42% · Gem 50% · Cld 25% ⚪')
        self.assertEqual(usage.compact_tab_label({}), '⚡ Usage')


class RefreshTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        cache = self.home / '.cache'
        self.config = self.home / '.config/rex/plugin-runtime.json'
        self.config.parent.mkdir(parents=True)
        for ctx in (patch.dict(os.environ, {'HOME': str(self.home), 'PATH': str(self.home)}, clear=True),
                    patch.multiple(usage.rex_core, HOME=self.home, CONFIG=self.config),
                    patch.multiple(usage, IS_MACOS=True, CACHE_DIR=cache,
                                   CACHE_FILE=cache / 'rex-usage-card.json',
                                   LOCK_FILE=cache / 'rex-usage-card.lock',
                                   ALERT_FILE=cache / 'rex-usage-alerts.json')):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.write_settings()

    def write_settings(self, **changes):
        values = dict(trusted_hosts=[], usage_hosts=[])
        self.config.write_text(json.dumps(dict(values, **changes)))

    def test_three_opens_with_fresh_codex_only_do_not_refresh(self):
        usage.save_cache({'codex': sample()['codex'], 'updated_at': time.time()})
        with patch.object(providers, 'available_tasks', return_value={'codex': Mock()}), \
                patch.object(usage, 'refresh_streaming') as refresh, \
                patch.object(sys.stdin, 'isatty', return_value=False), patch.object(sys, 'stdout'):
            for _ in range(3):
                self.assertEqual(usage.run_card(), 0)
            refresh.assert_not_called()

    def test_independent_source_ages(self):
        data = sample()
        data['updated_at'] -= 900
        previous = data['updated_at']
        failed = {'ok': False, 'error': 'timeout'}
        usage.save_cache(data)
        tasks = {'codex': lambda: failed, 'antigravity': lambda: data['antigravity']}
        progress = []
        with patch.object(providers, 'available_tasks', return_value=tasks), \
                patch.object(usage, 'maybe_notify_high_usage'), patch.object(usage, 'sync_cache_to_remote_hosts'):
            refreshed = usage.refresh_streaming(lambda data, done, total: progress.append((done, total)))
            self.assertEqual(usage.due_tasks(refreshed), {})
            with patch.object(time, 'time', return_value=time.time() + usage.RETRY_SECONDS + 1):
                self.assertEqual(set(usage.due_tasks(refreshed)), {'codex'})
        self.assertEqual(progress, [(1, 2), (2, 2)])
        self.assertEqual(refreshed['codex']['updated_at'], previous)
        self.assertTrue(refreshed['codex']['stale'])
        self.assertGreater(refreshed['antigravity']['updated_at'], previous)
        self.assertEqual(plain(usage.render_card(refreshed)).count('stale'), 1)

    def test_only_due_sources_and_explicit_override(self):
        data = sample()
        data['codex']['updated_at'] = time.time() - providers.TTL['codex']
        data['antigravity']['updated_at'] = time.time()
        usage.save_cache(data)
        codex_fn = Mock(return_value={'ok': False, 'error': 'timeout'})
        agy_fn = Mock(return_value=data['antigravity'])
        tasks = {'codex': codex_fn, 'antigravity': agy_fn}
        with patch.object(providers, 'available_tasks', return_value=tasks), \
                patch.object(usage, 'maybe_notify_high_usage'), patch.object(usage, 'sync_cache_to_remote_hosts'):
            usage.refresh_streaming()
            usage.refresh_streaming()
            codex_fn.assert_called_once_with()
            agy_fn.assert_not_called()
            usage.refresh_streaming(force=True)
            self.assertEqual(codex_fn.call_count, 2)
            agy_fn.assert_called_once_with()

    def test_linux_refresh_distinguishes_local_and_mirrored_sources(self):
        data = sample()
        data['updated_at'] -= 300
        data['codex']['mirrored'] = True
        tasks = {'codex': Mock(), 'antigravity': Mock()}
        with patch.object(usage, 'IS_MACOS', False), patch.object(providers, 'available_tasks', return_value=tasks):
            self.assertEqual(set(usage.due_tasks(data)), {'antigravity'})
            data['updated_at'] -= 301
            self.assertEqual(usage.due_tasks(data), tasks)

    def test_lock_shared_by_all_writers_and_forced_refresh(self):
        original = sample()
        usage.save_cache(original)
        with usage.refresh_lock() as acquired, patch.object(providers, 'available_tasks') as tasks, \
                patch.object(usage, 'should_skip_bg_refresh', return_value=False), \
                patch.object(sys, 'stdout', io.StringIO()):
            self.assertTrue(acquired)
            for flags in (['--refresh-quiet'], ['--refresh'], ['--json', '--refresh']):
                with patch.object(sys, 'argv', ['card', *flags]):
                    self.assertEqual(usage.main(), 0)
            self.assertEqual(usage.refresh_streaming(force=True), original)
            with patch.object(sys, 'stdin', io.StringIO(json.dumps(sample()))):
                self.assertNotEqual(usage.receive_cache(), 0)
            tasks.assert_not_called()
        self.assertEqual(usage.load_cache(), original)
        with usage.refresh_lock() as acquired:
            self.assertTrue(acquired)

    def test_private_cache_alert_and_lock(self):
        data = sample()
        usage.save_cache(data)
        usage.CACHE_FILE.chmod(0o644)
        with usage.refresh_lock(), patch.object(subprocess, 'run') as run:
            usage.save_cache(data)
            usage.maybe_notify_high_usage(data)
            usage.maybe_notify_high_usage(data)
            run.assert_called_once()
        for file in (usage.CACHE_FILE, usage.LOCK_FILE, usage.ALERT_FILE):
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(usage.load_cache(), data)

    def test_discovery_and_explicit_providers(self):
        def binary(name):
            return str(self.home / name)
        with patch.object(usage.rex_core, 'binary', side_effect=binary), \
                patch.object(subprocess, 'run') as run:
            self.assertEqual(providers.available_tasks(), {})
            (self.home / 'agy').touch(mode=0o700)
            folder = self.home / '.codex/sessions/2026/12/16'
            folder.mkdir(parents=True)
            row = {'payload': {'rate_limits': {'primary': {'window_minutes': 300, 'used_percent': 48}}}}
            (folder / 'test.jsonl').write_text(json.dumps(row))
            tasks = providers.available_tasks()
            self.assertEqual(set(tasks), set(providers.TTL))
            self.assertEqual(tasks['codex']()['w5h']['used_pct'], 48)
            self.assertEqual(tasks['antigravity'].args[0], binary('agy'))
            self.write_settings(providers=['codex'])
            self.assertEqual(set(providers.available_tasks()), {'codex'})
            usage.save_cache(sample())
            self.assertEqual(set(usage.load_cache()), {'updated_at', 'codex'})
            self.write_settings(providers=[])
            self.assertEqual(providers.available_tasks(), {})
            run.assert_not_called()

    def test_retry_is_bounded(self):
        timeout = subprocess.TimeoutExpired('agy', 30)
        with patch.object(subprocess, 'run', side_effect=timeout) as run:
            self.assertFalse(providers.fetch_antigravity('agy')['ok'])
            self.assertEqual(run.call_count, 2)

    def test_no_implicit_remote_sync(self):
        usage.save_cache(sample())
        with patch.object(usage.rex_core, 'targets') as targets, patch.object(subprocess, 'run') as run:
            for settings in ({}, {'trusted_hosts': None, 'usage_hosts': ['dev']},
                             {'trusted_hosts': ['dev']}, {'trusted_hosts': ['dev'], 'usage_hosts': []},
                             {'trusted_hosts': ['dev'], 'usage_hosts': ['other']}):
                with patch.object(usage.rex_core, 'settings', return_value=settings):
                    usage.sync_cache_to_remote_hosts()
            self.config.unlink()
            usage.sync_cache_to_remote_hosts()
            self.config.write_text('{')
            usage.sync_cache_to_remote_hosts()
            targets.assert_not_called()
            run.assert_not_called()

    def test_only_opted_in_trusted_hosts_receive_summary(self):
        self.write_settings(trusted_hosts=['dev', 'other'], usage_hosts=['dev', 'unknown'])
        data = sample()
        data['codex'].update(error='private', plan='private', stale=True)
        data['codex']['w5h'].update(details='private', reset_ts='private')
        data['antigravity']['groups'][0]['label'] = 'private'
        usage.save_cache(data)
        hosts = {'dev': 'user@dev', 'other': 'other', 'unknown': 'unknown'}
        with patch.object(usage.rex_core, 'targets', return_value=hosts), \
                patch.object(usage.rex_core, 'binary', return_value='ssh'), patch.object(subprocess, 'run') as run:
            usage.sync_cache_to_remote_hosts()
            run.assert_called_once()
            argv = run.call_args.args[0]
            self.assertEqual(argv[-3:-1], ['--', 'user@dev'])
            self.assertIn('--receive-cache', argv[-1])
            payload = run.call_args.kwargs['input']
        for secret in ('private', 'error', 'details'):
            self.assertNotIn(secret, payload.decode())
        summary = json.loads(payload)
        self.assertEqual(summary['codex']['w5h'], {'used_pct': 88})
        self.assertTrue(summary['codex']['stale'])
        self.assertEqual(usage.load_cache(), data)

    def test_remote_receiver_and_import_layouts(self):
        # A separate isolated interpreter ensures cached imports cannot mask a bad sys.path.
        script = self.config.parent / 'bin/rex-usage-card.py'
        script.parent.mkdir()
        script.symlink_to(path)
        data = sample()
        expected = usage.remote_summary(data)
        for block in (expected['codex'], expected['antigravity']):
            block['mirrored'] = True

        def receive(payload):
            return subprocess.run([sys.executable, '-I', '-B', str(script), '--receive-cache'],
                                  cwd=self.home, input=payload, text=True, capture_output=True, timeout=5)
        for layout in ('symlink', 'flat', 'tools'):
            with self.subTest(layout=layout):
                if layout == 'flat':
                    script.unlink()
                    for source in (path, Path(providers.__file__), Path(usage.rex_core.__file__),
                                   Path(usage.rex_meter.__file__)):
                        shutil.copy(source, script.parent)
                if layout == 'tools':
                    tools = script.parent / 'tools'
                    tools.mkdir()
                    for name in ('rex_core.py', 'rex_meter.py'):
                        (script.parent / name).rename(tools / name)
                result = receive(json.dumps(data))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(usage.load_cache(), expected)
                self.assertEqual(usage.CACHE_FILE.stat().st_mode & 0o777, 0o600)
                self.assertNotEqual(receive('{"codex":').returncode, 0)
                self.assertEqual(usage.load_cache(), expected)


if __name__ == '__main__':
    unittest.main()
