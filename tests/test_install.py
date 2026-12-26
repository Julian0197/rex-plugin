"""Run the real entry points with isolated HOME, Rex, launchctl and SSH."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class InstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / 'user & space'
        self.remote = self.base / 'remote'
        self.bin = self.base / 'path'
        for directory in (self.home, self.remote, self.bin):
            directory.mkdir()
        self.env = dict(HOME=str(self.home), PATH=f'{self.bin}:/usr/bin:/bin', PYTHON_BIN=sys.executable,
                        REMOTE=str(self.remote), PYTHONDONTWRITEBYTECODE='1')
        self.cli = self.home / '.local/bin/rex-plugin'
        self.state = self.home / '.local/state/rex-plugin/manifest.json'
        self.cfg = self.home / '.config/rex'
        self.cfg.mkdir(parents=True)
        self.executable('rex', '''import json, os, sys
from pathlib import Path
args = sys.argv[1:]
home = Path.home()
if args[0] == 'hosts':
    print(json.dumps({'hosts':[{'host':{'label':label,'endpoints':['ssh://'+target]}}
        for label,target in [('北京','box'),('other','elsewhere'),('bad','-bad')]]}))
elif args[0] == 'api':
    print(json.dumps({'diagnostics':['bad lua'] if os.getenv('BAD') == 'reload' else []}))
elif args[0] == 'keymap':
    actions = {'rex_lens':'shift+cmd+x',
        'usage_card':'shift+cmd+u','vitals_card':'shift+cmd+i','diagram_viewer':'alt+cmd+g'}
    if os.getenv('BAD') == 'key': actions.pop('rex_lens')
    print(json.dumps({'bindings':[{'keys':[key], 'action':act} for act,key in actions.items()]}))
else:
    assert args[0] == 'do'
''')
        self.executable('ssh', '''import os, sys
from pathlib import Path
assert sys.argv[-2] == 'box'
Path.home().joinpath('ssh-called').touch()
os.environ['HOME'] = os.environ['REMOTE']
os.execl('/bin/sh','sh','-c',sys.argv[-1])
''')
        self.executable('launchctl', '''import sys, os
from pathlib import Path
cmd, name = sys.argv[1], Path(sys.argv[-1]).name.removesuffix('.plist')
path = Path.home() / name
if cmd == 'print': sys.exit(0 if path.exists() else 1)
if cmd == 'bootout': path.unlink()
if cmd == 'bootstrap':
    if os.getenv('BAD') == 'bootstrap': sys.exit(5)
    path.touch()
''')
        (self.bin / 'python3').symlink_to(sys.executable)

    def executable(self, name, source):
        path = self.bin / name
        path.write_text('#!' + sys.executable + '\n' + source)
        path.chmod(0o700)

    def run_cmd(self, *args, fails=False, **env):
        r = subprocess.run(args, env=dict(self.env, **env), cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode != 0, fails, (args, r.stdout, r.stderr))
        return r.stdout + r.stderr

    def test_minimal_path_only_and_switches(self):
        shell = self.cfg / 'shell.zsh'
        shell.write_text('mine')
        self.run_cmd('./install.sh', '--dry-run')
        self.assertFalse(self.state.exists())
        self.assertFalse(self.cli.exists())
        self.run_cmd('./install.sh')
        self.assertEqual(json.loads((self.cfg/'plugin-runtime.json').read_text())['plugins'], ['lens'])
        self.assertFalse((self.home / 'Library/LaunchAgents').exists())
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        self.run_cmd(self.cli, 'enable', 'usage', 'diagram')
        self.assertTrue((self.home / 'local.rex.usage-cache').exists())
        self.assertTrue((self.home / '.local/bin/rex-diagram').exists())
        self.run_cmd(self.cli, 'doctor')
        self.run_cmd(self.cli, 'disable', 'usage', 'diagram')
        self.assertFalse((self.home / 'local.rex.usage-cache').exists())
        self.assertFalse((self.home / '.local/bin/rex-diagram').exists())
        self.run_cmd(self.cli, 'update')
        self.run_cmd(self.cli, 'uninstall')
        self.assertFalse(self.cli.exists())
        self.assertFalse((self.home/'ssh-called').exists())
        self.assertEqual(shell.read_text(), 'mine')

    def test_backups_survive_reinstall_and_restore_links(self):
        paths = [self.cfg/'init.lua', self.cfg/'shell.zsh', self.cfg/'themes/Kaku Dark.ghostty',
                 self.home/'.claude/skills/rex-diagram/SKILL.md']
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'original')
        alias = self.home / '.local/bin/rex-diagram'
        alias.parent.mkdir(parents=True)
        alias.symlink_to('original-diagram')
        args = ['./install.sh', '--profile', 'personal', '--plugins', 'diagram,lens', '--shell']
        self.run_cmd(*args, fails=True)
        self.assertEqual(paths[0].read_bytes(), b'original')
        self.run_cmd(*args, '--replace')
        self.run_cmd(*args)
        self.assertTrue(paths[1].is_symlink())
        self.run_cmd('./uninstall.sh')
        for path in paths:
            self.assertEqual(path.read_bytes(), b'original')
        self.assertEqual(os.readlink(alias), 'original-diagram')

    def test_edited_file_blocks_uninstall_before_changes(self):
        self.run_cmd('./install.sh')
        (self.cfg/'init.lua').write_text('user changes')
        self.run_cmd('./uninstall.sh', fails=True)
        self.assertEqual((self.cfg/'init.lua').read_text(), 'user changes')
        self.assertTrue(self.cli.exists())

    def test_failure_rolls_back(self):
        path = self.cfg/'init.lua'
        path.write_text('original')
        for failure in ('reload', 'key', 'bootstrap'):
            self.run_cmd('./install.sh', '--plugins', 'usage,lens', '--replace', BAD=failure, fails=True)
            self.assertEqual(path.read_text(), 'original')
            self.assertFalse(self.cli.exists())
            self.assertFalse(self.state.exists())
            self.assertFalse((self.cfg/'bin/tools').is_symlink())

    def test_pending_transaction_is_preserved(self):
        pending = self.state.with_name('pending.json')
        pending.parent.mkdir(parents=True)
        pending.write_text('private recovery data')
        self.assertIn('Interrupted transaction', self.run_cmd('./install.sh', '--replace', fails=True))
        self.assertEqual(pending.read_text(), 'private recovery data')
        self.assertFalse((self.cfg/'init.lua').exists())

    def test_missing_module_stops_before_install(self):
        checkout = self.base/'checkout'
        for name in ('config/init.lua', 'scripts/managed.py', 'scripts/rex_plugin.py', 'plugins/tools/rex_core.py'):
            (checkout/name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT/name, checkout/name)
        result = self.run_cmd(sys.executable, checkout/'scripts/rex_plugin.py', 'install', '--plugins', 'lens', fails=True)
        self.assertIn('Missing module', result)
        self.assertFalse((self.cfg/'init.lua').exists())
        self.assertFalse(self.state.exists())

    def test_lens_only_remote_installs_no_card_or_usage(self):
        self.run_cmd('./install.sh', '--plugins', 'lens', '--trust-host', '北京')
        self.run_cmd(self.cli, 'sync')
        root = self.remote/'.config/rex/bin'
        self.assertEqual({p.name for p in (root/'tools').iterdir()}, {'host.py', 'lens.py', 'rex_core.py'})
        self.assertFalse((root/'rex-usage-card.py').exists())
        self.assertFalse((self.remote/'.local/bin/rex-diagram').exists())

    def test_preflight_and_host_scope(self):
        for args in (['--plugins','typo'], ['--usage-host','unknown'], ['--shell']):
            self.run_cmd('./install.sh', *args, fails=True)
        self.run_cmd('./install.sh', REX_BIN='/missing/rex', fails=True)
        self.assertFalse((self.cfg/'init.lua').exists())
        self.run_cmd('./install.sh', '--trust-host', 'bad')
        self.run_cmd(self.cli, 'sync', '--host', 'other', fails=True)
        self.run_cmd(self.cli, 'sync', fails=True)
        self.assertFalse((self.home/'ssh-called').exists())

    def test_skip_badge_host_option_and_validation(self):
        self.run_cmd('./install.sh', '--skip-badge-host', 'unknown', fails=True)
        self.run_cmd('./install.sh', '--trust-host', '北京', '--skip-badge-host', '北京')
        conf = self.cfg / 'plugin-runtime.json'
        self.assertEqual(json.loads(conf.read_text())['skip_badge_hosts'], ['北京'])
        listed = self.run_cmd(self.cli, 'list')
        self.assertIn("skip_badge_hosts ['北京']", listed)
        self.run_cmd('./install.sh', '--trust-host', '北京', '--skip-badge-host', '')
        self.assertNotIn('skip_badge_hosts', json.loads(conf.read_text()))

        import importlib.util
        spec = importlib.util.spec_from_file_location('rc', ROOT / 'plugins/tools/rex_core.py')
        rc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rc)
        rc.CONFIG = conf
        for bad in ('北京', [''], [123]):
            conf.write_text(json.dumps({'trusted_hosts': ['北京'], 'usage_hosts': [], 'skip_badge_hosts': bad}))
            with self.assertRaises(ValueError):
                rc.settings()

    def test_remote_transaction_without_data_transfer(self):
        original = self.remote / '.config/rex/init.lua'
        original.parent.mkdir(parents=True)
        original.write_text('remote original')
        cache = self.home / '.cache/rex-usage-card.json'
        cache.parent.mkdir()
        cache.write_text('{"identity":"private"}')
        self.run_cmd('./install.sh', '--trust-host', '北京', '--plugins', 'vitals,lens,diagram,usage')
        self.assertFalse((self.home/'ssh-called').exists())
        self.run_cmd(self.cli, 'sync', '--dry-run')
        self.assertEqual(original.read_text(), 'remote original')
        self.run_cmd(self.cli, 'sync', fails=True)
        self.run_cmd('./scripts/sync-remote-hosts.sh', '--replace')
        self.assertTrue((self.remote/'.local/bin/rex-diagram').is_file())
        self.assertTrue((self.remote/'.agents/skills/rex-diagram/SKILL.md').is_file())
        self.assertTrue((self.remote/'.claude/skills/rex-diagram/SKILL.md').is_file())
        self.assertFalse((self.remote/'.cache/rex-usage-card.json').exists())
        self.assertNotIn('北京', original.read_text())
        self.run_cmd(sys.executable, '-c', 'import runpy,sys; runpy.run_path(sys.argv[1])',
                     self.remote/'.config/rex/bin/rex-usage-card.py', HOME=str(self.remote))
        self.run_cmd(self.cli, 'sync', '--uninstall')
        self.assertEqual(original.read_text(), 'remote original')
        self.assertFalse((self.remote/'.local/bin/rex-diagram').exists())

    def test_tcc_protected_checkout_copies_and_upgrades_dir_symlink(self):
        # Simulate an older symlink-based install under .config/rex/bin/tools
        tools_link = self.cfg / 'bin/tools'
        tools_link.parent.mkdir(parents=True, exist_ok=True)
        tools_link.symlink_to(ROOT / 'plugins/tools')
        self.run_cmd('./install.sh', '--plugins', 'lens,usage', '--replace')
        # Reinstall with _tcc_protected returning True (simulating ~/Documents on macOS)
        # First verify _tcc_protected logic across macOS protected and normal folders.
        import importlib.util
        sys.path.insert(0, str(ROOT / 'scripts'))
        sys.path.insert(0, str(ROOT / 'plugins/tools'))
        try:
            spec = importlib.util.spec_from_file_location('rp', ROOT / 'scripts/rex_plugin.py')
            rp = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(rp)
        finally:
            sys.path.remove(str(ROOT / 'scripts'))
            sys.path.remove(str(ROOT / 'plugins/tools'))
        orig_home = rp.HOME
        rp.HOME = Path('/Users/example')
        orig_platform = sys.platform
        try:
            sys.platform = 'darwin'
            self.assertTrue(rp._tcc_protected(Path('/Users/example/Documents/rex-plugin')))
            self.assertTrue(rp._tcc_protected(Path('/Users/example/Desktop/rex-plugin')))
            self.assertTrue(rp._tcc_protected(Path('/Users/example/Downloads/rex-plugin')))
            self.assertFalse(rp._tcc_protected(Path('/Users/example/Code/rex-plugin')))
        finally:
            rp.HOME = orig_home
            sys.platform = orig_platform
        # Now run a real upgrade from directory symlink -> copied files via subprocess.
        driver = self.base / 'upgrade_tcc.py'
        driver.write_text(f'''import sys, importlib.util
from pathlib import Path
sys.path.insert(0, {str(ROOT / "scripts")!r})
sys.path.insert(0, {str(ROOT / "plugins/tools")!r})
import rex_plugin
rex_plugin._tcc_protected = lambda p: True
sys.argv = ['rex_plugin.py', 'update']
rex_plugin.main()
''')
        # Start from a clean symlinked manifest first
        self.run_cmd('./uninstall.sh')
        sym_driver = self.base / 'install_sym.py'
        sym_driver.write_text(f'''import sys
sys.path.insert(0, {str(ROOT / "scripts")!r})
sys.path.insert(0, {str(ROOT / "plugins/tools")!r})
import rex_plugin
rex_plugin._tcc_protected = lambda p: False
sys.argv = ['rex_plugin.py', 'install', '--plugins', 'lens,usage', '--replace']
rex_plugin.main()
''')
        self.run_cmd(sys.executable, str(sym_driver))
        self.assertTrue((self.cfg / 'bin/tools').is_symlink())
        self.assertTrue((self.cfg / 'bin/rex-usage-card.py').is_symlink())
        self.run_cmd(sys.executable, str(driver))
        self.assertTrue((self.cfg / 'bin/tools').is_dir())
        self.assertFalse((self.cfg / 'bin/tools').is_symlink())
        self.assertTrue((self.cfg / 'bin/tools/rex_core.py').is_file())
        self.assertFalse((self.cfg / 'bin/rex-usage-card.py').is_symlink())
        self.assertTrue((self.cfg / 'bin/rex-usage-card.py').is_file())
        self.run_cmd(self.cli, 'doctor')
