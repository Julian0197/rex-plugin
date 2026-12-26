"""No Rex connections or reads of live preferences, configuration or caches."""
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime
import importlib.util
import io
import json
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


BADGES = Path(__file__).resolve().parents[1] / 'plugins/status-badges'


def load(name):
    spec = importlib.util.spec_from_file_location(name, BADGES / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


supervisor = load('rex-status-badges-supervisor')
reader = load('rex-read-seen')


class BadgeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name)
        for mock in [patch.object(supervisor, 'CACHE', self.cache),
                     patch.object(supervisor, 'CONFIG', self.cache / 'config'),
                     patch.object(supervisor.rex_core, 'binary', return_value='/mock/rex')]:
            mock.start()
            self.addCleanup(mock.stop)

    def discover(self, labels, allowed):
        response = json.dumps({'hosts': [{'host': {'label': item}} for item in labels]})
        with patch.object(supervisor.rex_core, 'settings', return_value={'trusted_hosts': allowed}), \
             patch.object(subprocess, 'check_output', return_value=response) as run:
            result = supervisor.discover_hosts()
            if allowed == []:
                run.assert_not_called()
            else:
                self.assertEqual(run.call_args.args[0], ['/mock/rex', 'hosts', '--json'])
            return {name: slug for slug, name in result}

    def test_trust_and_legacy_compatibility(self):
        labels = ['Linux A', 'Linux B', 'Linux A', 'This Mac']
        self.assertEqual(self.discover(labels, []), {None: 'local'})
        self.assertEqual(self.discover(labels, ['Linux A']), {None: 'local', 'Linux A': 'linux_a'})
        self.assertEqual(self.discover(labels, None),
                         {None: 'local', 'Linux A': 'linux_a', 'Linux B': 'linux_b'})
        with patch.object(supervisor.rex_core, 'settings', side_effect=ValueError('invalid')), \
             patch.object(subprocess, 'check_output') as run, redirect_stderr(io.StringIO()):
            self.assertEqual(supervisor.discover_hosts(), [('local', None)])
            run.assert_not_called()

    def test_skip_badge_hosts_preserves_slugs_and_local(self):
        labels = ['Home Mini', 'CN Devbox', 'a_b', 'A B']
        response = json.dumps({'hosts': [{'host': {'label': item}} for item in labels]})
        settings_with_skip = {
            'trusted_hosts': ['Home Mini', 'CN Devbox', 'a_b', 'A B'],
            'skip_badge_hosts': ['Home Mini', 'A B'],
        }
        settings_without_skip = {
            'trusted_hosts': ['Home Mini', 'CN Devbox', 'a_b', 'A B'],
        }
        with patch.object(subprocess, 'check_output', return_value=response):
            with patch.object(supervisor.rex_core, 'settings', return_value=settings_without_skip):
                full = {name: slug for slug, name in supervisor.discover_hosts()}
            with patch.object(supervisor.rex_core, 'settings', return_value=settings_with_skip):
                filtered = {name: slug for slug, name in supervisor.discover_hosts()}
        self.assertEqual(set(filtered), {None, 'CN Devbox', 'a_b'})
        self.assertEqual(filtered[None], 'local')
        self.assertEqual(filtered['CN Devbox'], full['CN Devbox'])
        self.assertEqual(filtered['a_b'], full['a_b'])

    def test_unicode_and_collisions_are_safe_and_stable(self):
        labels = ['上海', '北京', 'CN 上海', 'CN 北京', 'cn', 'A B', 'a_b', 'local', 'x' * 300]
        result = self.discover(labels, None)
        self.assertEqual(result, self.discover(reversed(labels), None))
        self.assertEqual(set(result), {None, *labels})
        self.assertEqual(len(set(result.values())), len(result))
        self.assertEqual(result[None], 'local')
        for slug in result.values():
            self.assertRegex(slug, r'^[a-z0-9_-]{1,100}$')
        self.assertEqual(result['a_b'], self.discover(labels, ['a_b'])['a_b'])

    def test_only_unambiguous_trusted_legacy_state_is_migrated(self):
        supervisor.CONFIG.mkdir()
        original = supervisor.CONFIG / '.status-badges-labels-host'
        history = self.cache / 'events-host.json'
        original.write_text('saved labels')
        history.write_text('saved history')
        self.discover(['上海', '北京'], ['上海'])
        self.discover(['上海'], ['another'])
        self.assertTrue(original.exists())
        name = self.discover(['上海'], ['上海'])['上海']
        self.assertFalse(original.exists())
        self.assertFalse(history.exists())
        target = supervisor.CONFIG / ('.status-badges-labels-' + name)
        self.assertEqual(target.read_text(), 'saved labels')
        self.assertEqual((self.cache / f'events-{name}.json').read_text(), 'saved history')
        original.write_text('unrelated')
        self.discover(['上海'], ['上海'])
        self.assertEqual(target.read_text(), 'saved labels')
        self.assertEqual(original.read_text(), 'unrelated')

    def test_watcher_and_clean_flags(self):
        args = supervisor.build_cmd('linux_a', 'Linux A')
        self.assertEqual(args[:5], ['/mock/rex', '-S', 'Linux A', 'do', '--all'])
        self.assertEqual(args[-3:], ['host=linux_a', 'history=true', 'shared_seen=true'])
        clean = supervisor.build_cmd('local', None, clean=True)
        self.assertEqual(clean, ['/mock/rex', 'do', '--all', supervisor.LUA_SCRIPT, 'host=local', 'clean=true'])

    def test_one_export_per_request_batch_preserves_last_good_snapshot(self):
        request, seen = self.cache / 'seen.request', self.cache / 'seen.tsv'
        response = b'FOCUSED\ts\nRECEIPT\tb\t123.000000\n'
        with patch.object(subprocess, 'check_output', return_value=response) as run:
            self.assertFalse(supervisor.refresh_seen())
            run.assert_not_called()
            for _ in range(5):
                request.touch()
            self.assertTrue(supervisor.refresh_seen())
            self.assertFalse(supervisor.refresh_seen())
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], [sys.executable, str(self.cache / 'config/bin/rex-read-seen.py')])
            self.assertEqual(seen.read_bytes(), response)
            self.assertEqual(seen.stat().st_mode & 0o077, 0)
            stamp = seen.stat().st_mtime_ns
            run.side_effect = subprocess.CalledProcessError(1, 'helper')
            request.touch()
            with redirect_stderr(io.StringIO()):
                supervisor.refresh_seen()
            self.assertEqual(seen.read_bytes(), response)
            self.assertEqual(seen.stat().st_mtime_ns, stamp)
            self.assertEqual(list(self.cache.iterdir()), [seen])

    def test_requests_arriving_during_export_are_not_lost(self):
        request = self.cache / 'seen.request'
        request.touch()
        def export(*args, **kwargs):
            request.touch()
            return b''
        with patch.object(subprocess, 'check_output', side_effect=export):
            supervisor.refresh_seen()
        self.assertTrue(request.exists())
        self.assertEqual((self.cache / 'seen.tsv').read_bytes(), b'')

    def test_helper_tsv_latest_receipt_and_failed_export(self):
        data = {'Workspace.lastFocusedSession': b'{"sessionID":"s"}',
                'Workspace.programActivitySeen': {'receipts': [
                    {'block': 'b', 'date': datetime(1970, 1, 1, 0, 0, 10)},
                    {'block': 'b', 'date': datetime(1970, 1, 1)},
                    {'block': 'bad', 'date': 'invalid'}]}}
        output = io.StringIO()
        with patch.object(subprocess, 'check_output', return_value=plistlib.dumps(data)), redirect_stdout(output):
            self.assertEqual(reader.main(), 0)
        self.assertEqual(output.getvalue(), 'FOCUSED\ts\nRECEIPT\tb\t10.000000\n')
        with patch.object(subprocess, 'check_output', side_effect=OSError()):
            self.assertNotEqual(reader.main(), 0)

    def test_copied_install_layout_imports_rex_core(self):
        bin_dir = self.cache / 'copied' / 'bin'
        tools_dir = bin_dir / 'tools'
        tools_dir.mkdir(parents=True)
        copied_supervisor = bin_dir / 'rex-status-badges-supervisor.py'
        copied_core = tools_dir / 'rex_core.py'
        copied_supervisor.write_bytes((BADGES / 'rex-status-badges-supervisor.py').read_bytes())
        copied_core.write_bytes((BADGES.parent / 'tools' / 'rex_core.py').read_bytes())
        code = (
            'import importlib.util\n'
            'from pathlib import Path\n'
            f'spec = importlib.util.spec_from_file_location("sup", {str(copied_supervisor)!r})\n'
            'mod = importlib.util.module_from_spec(spec)\n'
            'spec.loader.exec_module(mod)\n'
            'print(Path(mod.rex_core.__file__).resolve())\n'
        )
        result = subprocess.run([sys.executable, '-I', '-c', code], check=True, capture_output=True, text=True)
        self.assertEqual(result.stdout.strip(), str(copied_core.resolve()))


if __name__ == '__main__':
    unittest.main()
