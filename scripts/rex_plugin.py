#!/usr/bin/env python3
"""Install and manage a Rex plugin selection from a local checkout."""
from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import plistlib
import shlex
import shutil
import subprocess as sp
import sys
import zipfile
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'plugins/tools'))
import rex_core
import managed

HOME = Path.home()
CFG = '.config/rex/'
BIN = CFG + 'bin/'
PLUGINS = {
    'lens': {'rex_lens': 'shift+cmd+x'},
    'usage': {'usage_card': 'shift+cmd+u'},
    'vitals': {'vitals_card': 'shift+cmd+i'},
    'diagram': {'diagram_viewer': 'alt+cmd+g'},
    'badges': {},
    'keymap': {'pane.focus.left': 'alt+cmd+h', 'pane.focus.down': 'alt+cmd+j',
               'pane.focus.up': 'alt+cmd+k', 'pane.focus.right': 'alt+cmd+l',
               'pane.move_to_tab': 'shift+cmd+m', 'pane.move_to_new_tab': 'alt+shift+cmd+t',
               'client.sidebar.filter.focus': 'shift+cmd+f', 'session.collapse_others': 'alt+shift+cmd+c',
               'star_tab': 'shift+cmd+s', 'jump_pane': 'shift+cmd+j',
               'client.mode.enter': 'alt+cmd+r', 'client.appearance.switch_mode': 'shift+cmd+l'},
}
JOBS = {'usage': 'local.rex.usage-cache', 'badges': 'local.rex.status-badges'}
PROVIDERS = ('codex', 'antigravity')


def options_for(args, old):
    opts = dict(old)
    if args.command == 'install':
        profile = args.profile or opts.get('profile', 'standard')
        opts['profile'] = profile
        if args.plugins is not None:
            opts['plugins'] = args.plugins.split(',')
        elif args.profile or not old:
            opts['plugins'] = list(PLUGINS) if profile == 'personal' else ['lens']
        if args.providers is not None:
            opts['providers'] = args.providers.split(',') if args.providers else []
        for name in ('trusted_hosts', 'usage_hosts', 'skip_badge_hosts'):
            values = getattr(args, name)
            if values is not None:
                opts[name] = list(dict.fromkeys(filter(None, values)))
            if name != 'skip_badge_hosts':
                opts.setdefault(name, [])
            elif not opts.get(name):
                opts.pop(name, None)
        opts['refresh_seconds'] = args.refresh_seconds or opts.get('refresh_seconds', 5)
        if args.shell is not None:
            opts['shell'] = args.shell
    elif args.command in ('enable', 'disable'):
        plugins = set(opts['plugins'])
        if args.command == 'enable':
            plugins.update(args.names)
        else:
            plugins.difference_update(args.names)
        opts['plugins'] = sorted(plugins)
    unknown = set(opts['plugins']) - PLUGINS.keys()
    if unknown:
        raise ValueError(f'Unknown plugins {sorted(unknown)}')
    if set(opts.get('providers', [])) - set(PROVIDERS):
        raise ValueError(f'Choose providers from {PROVIDERS}')
    if not set(opts['usage_hosts']).issubset(opts['trusted_hosts']):
        raise ValueError('Each --usage-host must also be selected with --trust-host')
    if not set(opts.get('skip_badge_hosts', [])).issubset(opts['trusted_hosts']):
        raise ValueError('Each --skip-badge-host must also be selected with --trust-host')
    if opts.get('shell') and opts['profile'] != 'personal':
        raise ValueError('Personal shell requires --profile personal. Use --no-shell to remove it.')
    return opts


def bindings(opts):
    return {action: key for plugin in opts['plugins'] for action, key in PLUGINS[plugin].items()}


def runtime_lua(opts):
    data = {'enabled': dict.fromkeys(opts['plugins'], True), 'trusted': dict.fromkeys(opts['trusted_hosts'], True),
            'python': sys.executable}
    literal = json.dumps(json.dumps(data, ensure_ascii=False), ensure_ascii=False)
    source = (ROOT / 'config/init.lua').read_text()
    marker = 'local runtime = nil -- managed runtime'
    if source.count(marker) != 1:
        raise ValueError('Missing runtime marker in config/init.lua')
    return source.replace(marker, f'local runtime = rex.json.decode({literal})').encode()


def tool_modules(plugins):
    """Keep the installer checks and remote payload on one explicit allowlist."""
    names = {'rex_core.py'}
    if 'keymap' in plugins:
        names.add('jump.py')
    if 'usage' in plugins:
        names.add('rex_meter.py')
    if 'lens' in plugins:
        names.update(('host.py', 'lens.py'))
    if 'vitals' in plugins:
        names.update(('card.py', 'host.py', 'lens.py', 'vitals.py', 'rex_meter.py'))
    return sorted(names)


def _tcc_protected(path: Path) -> bool:
    if sys.platform != 'darwin':
        return False
    try:
        rel = path.resolve().relative_to(HOME.resolve())
        return bool(rel.parts) and rel.parts[0] in ('Documents', 'Desktop', 'Downloads')
    except ValueError:
        return False


def plan(opts, rex):
    remote = opts.get('remote', False)
    copy_files = remote or _tcc_protected(ROOT)
    plugins = set(opts['plugins'])
    files = {CFG + 'init.lua': managed.file(runtime_lua(opts)),
             CFG + 'plugin-runtime.json': managed.file(json.dumps(opts).encode())}
    jobs = []

    def add(name, source, executable=False):
        path = ROOT / source
        if not path.exists():
            raise ValueError(f'Missing source {source}')
        if executable and not remote and not os.access(path, os.X_OK):
            raise ValueError(f'Missing executable permission on {source}')
        if path.suffix == '.py':
            compile(path.read_bytes(), str(path), 'exec')
        files[name] = managed.file(path.read_bytes(), 0o700 if executable else 0o600) if copy_files else {'link': str(path)}

    if plugins & {'lens', 'vitals', 'usage', 'badges', 'keymap'}:
        tools = ROOT / 'plugins/tools'
        for name in tool_modules(plugins):
            module = tools / name
            if not module.is_file():
                raise ValueError(f'Missing module {name}')
            if copy_files:
                add(BIN + 'tools/' + name, module)
            elif module.suffix == '.py':
                compile(module.read_bytes(), str(module), 'exec')
        if not copy_files:
            add(BIN + 'tools', tools)
    if 'usage' in plugins:
        for name in ('rex-usage-card.py', 'rex_usage_providers.py'):
            add(BIN + name, 'plugins/usage-card/' + name, name == 'rex-usage-card.py')
    if 'diagram' in plugins:
        add(BIN + 'rex-diagram.py', 'plugins/diagram/rex-diagram.py', True)
        files['.local/bin/rex-diagram'] = {'link': str(HOME / BIN / 'rex-diagram.py')}
        for directory in ('.agents', '.claude'):
            add(directory + '/skills/rex-diagram/SKILL.md', 'plugins/diagram/SKILL.md')
    if remote:
        return files, jobs
    wrapper = '#!/bin/sh\nexec ' + shlex.join([sys.executable, str(ROOT / 'scripts/rex_plugin.py')]) + ' "$@"\n'
    files['.local/bin/rex-plugin'] = managed.file(wrapper.encode(), 0o700)
    if 'badges' in plugins:
        add(CFG + 'status-badges.lua', 'plugins/status-badges/status-badges.lua')
        for name in ('rex-read-seen.py', 'rex-status-badges-supervisor.py'):
            add(BIN + name, 'plugins/status-badges/' + name, True)
    if opts.get('shell'):
        print('WARNING: shell.zsh aliases codex to full access with approvals disabled.')
        add(CFG + 'shell.zsh', 'config/shell.zsh')
    if opts['profile'] == 'personal':
        for theme in (ROOT / 'config/themes').glob('*.ghostty'):
            add(CFG + 'themes/' + theme.name, theme)
    for plugin, name in JOBS.items():
        if plugin not in plugins:
            continue
        jobs.append(name)
        template = (ROOT / 'launchagents' / (name + '.plist.tmpl')).read_text()
        spec = plistlib.loads(template.replace('__HOME__', escape(str(HOME))).replace(
            '__PYTHON__', escape(sys.executable)).encode())
        spec['EnvironmentVariables']['REX_BIN'] = rex
        files['Library/LaunchAgents/' + name + '.plist'] = managed.file(plistlib.dumps(spec))
    return files, jobs


def sync(opts, args):
    labels = args.host or opts['trusted_hosts']
    if not labels or set(labels) - set(opts['trusted_hosts']):
        raise ValueError('Select a trusted host first with ./install.sh --trust-host LABEL')
    machines = rex_core.targets()
    if set(labels) - machines.keys():
        raise ValueError('Missing or unsupported SSH endpoint. Check rex hosts --json.')
    remote = dict(profile='standard', remote=True, trusted_hosts=[], usage_hosts=[],
                  refresh_seconds=opts['refresh_seconds'], plugins=[p for p in opts['plugins'] if p != 'badges'])
    if 'providers' in opts:
        remote['providers'] = opts['providers']
    # Include only the runtime, selected plugin sources and the same transaction code.
    sources = ['config/init.lua', 'scripts/managed.py', 'scripts/rex_plugin.py']
    sources.extend('plugins/tools/' + name for name in tool_modules(remote['plugins']))
    if 'usage' in remote['plugins']:
        sources.extend(['plugins/usage-card/rex-usage-card.py', 'plugins/usage-card/rex_usage_providers.py'])
    if 'diagram' in remote['plugins']:
        sources.extend(['plugins/diagram/rex-diagram.py', 'plugins/diagram/SKILL.md'])
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as bundle:
        for name in sorted(set(sources)):
            bundle.write(ROOT / name, name)
        bundle.writestr('selection.json', json.dumps(remote))
    run = '''import io, sys, subprocess, tempfile, zipfile
with tempfile.TemporaryDirectory() as d:
    zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())).extractall(d)
    subprocess.run([sys.executable, d + '/scripts/rex_plugin.py', '_remote', *sys.argv[1:]], check=True)
'''
    cmd = ['python3', '-I', '-c', run]
    for flag in ('replace', 'dry_run', 'uninstall'):
        if getattr(args, flag):
            cmd.append('--' + flag.replace('_', '-'))
    for label in dict.fromkeys(labels):
        print('Checking' if args.dry_run else 'Syncing', label, flush=True)
        sp.run(['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
                '-o', 'StrictHostKeyChecking=yes', '--', machines[label], shlex.join(cmd)],
               input=archive.getvalue(), check=True, timeout=90)


def doctor(opts, rex):
    print('Python', sys.version.split()[0], sys.executable, '\nRex', rex)
    if opts:
        for module in tool_modules(opts['plugins']):
            if not (ROOT / 'plugins/tools' / module).is_file():
                raise ValueError(f'Missing module {module}')
        for name, info in managed.manifest()['files'].items():
            path = managed.destination(name)
            if not path.exists() or managed.fingerprint(managed.current(path)) != info['digest']:
                raise ValueError(f'Missing or changed {path}')
        for job in managed.manifest()['jobs']:
            if not managed.loaded(job):
                raise ValueError(f'Inactive job {job}')
    managed.check_rex(rex, bindings(opts) if opts else {})
    if not opts:
        print('No managed installation yet.')
    if 'usage' in opts.get('plugins', []):
        sys.path.insert(0, str(ROOT / 'plugins/usage-card'))
        import rex_usage_providers
        found = rex_usage_providers.available_tasks()
        print('Usage sources:', ', '.join(sorted(found)) or 'none detected. Check provider selection and PATH.')
    if 'diagram' in opts.get('plugins', []):
        for name in ('d2', 'rsvg-convert', 'resvg', 'mmdc'):
            print(name, shutil.which(rex_core.binary(name)) or 'optional, not found')
    if 'vitals' in opts.get('plugins', []):
        if not any((HOME / name).exists() for name in (CFG + 'komari.json', 'Library/LaunchAgents/local.komari.tunnel.plist')):
            print('Optional: configure komari.json to use Vitals.')
    print('Local checks passed.')


def main():
    parser = argparse.ArgumentParser(prog='rex-plugin')
    commands = parser.add_subparsers(dest='command', required=True)
    for cmd in ('list', 'doctor'):
        commands.add_parser(cmd)
    for cmd in ('install', 'enable', 'disable', 'update', 'uninstall', 'sync', '_remote'):
        sub = commands.add_parser(cmd)
        sub.add_argument('--dry-run', action='store_true')
        sub.add_argument('--replace', action='store_true', help='back up conflicting files before installation')
        if cmd == 'install':
            sub.add_argument('--profile', choices=['standard', 'personal'])
            sub.add_argument('--plugins', help='comma-separated plugin names')
            sub.add_argument('--providers', help='comma-separated usage providers')
            sub.add_argument('--refresh-seconds', type=int, choices=range(2, 61), metavar='2..60')
            sub.add_argument('--trust-host', action='append', dest='trusted_hosts', metavar='LABEL')
            sub.add_argument('--usage-host', action='append', dest='usage_hosts', metavar='LABEL')
            sub.add_argument('--skip-badge-host', action='append', dest='skip_badge_hosts', metavar='LABEL')
            sub.add_argument('--shell', action=argparse.BooleanOptionalAction, help='personal shell with full-access Codex alias')
        if cmd in ('enable', 'disable'):
            sub.add_argument('names', choices=list(PLUGINS), nargs='+')
        if cmd in ('sync', '_remote'):
            sub.add_argument('--uninstall', action='store_true')
            sub.add_argument('--host', action='append')
    args = parser.parse_args()
    old = managed.manifest()['options']
    if args.command == 'list':
        for name, actions in PLUGINS.items():
            print('on ' if name in old.get('plugins', []) else 'off', name, *actions.values())
        for key in ('profile', 'trusted_hosts', 'usage_hosts', 'skip_badge_hosts', 'providers', 'refresh_seconds'):
            if key in old:
                print(key, old[key])
        return
    if args.command not in ('install', 'doctor', '_remote') and not old:
        raise ValueError('No managed installation. Run ./install.sh --dry-run first.')
    configured = os.environ.get('REX_BIN') or old.get('rex')
    rex = shutil.which(configured or rex_core.find_binary('rex'))
    if not rex:
        raise ValueError('Rex CLI missing. Add rex to PATH or set REX_BIN.')
    rex = str(Path(rex).absolute())
    if args.command == 'doctor':
        return doctor(old, rex)
    if args.command == 'sync':
        return sync(old, args)
    if args.command == 'uninstall' or getattr(args, 'uninstall', False):
        if not old or bool(old.get('remote')) != (args.command == '_remote'):
            raise ValueError('No matching managed installation to remove.')
        return managed.apply({}, {}, [], {}, rex, dry_run=args.dry_run)
    if args.command == '_remote':
        opts = json.loads((ROOT / 'selection.json').read_text())
        if old and not old.get('remote'):
            raise ValueError('This host has its own local installation.')
    else:
        opts = options_for(args, old)
    opts['rex'] = rex
    files, jobs = plan(opts, rex)
    managed.apply(opts, files, jobs, bindings(opts), rex, replace=args.replace, dry_run=args.dry_run)


if __name__ == '__main__':
    try:
        if sys.version_info < (3, 9):
            raise ValueError('Python 3.9+ required')
        main()
    except (OSError, ValueError, RuntimeError, sp.SubprocessError, KeyError) as error:
        sys.exit(f'rex-plugin: {error}')
