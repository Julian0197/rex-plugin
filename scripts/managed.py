"""Reversible installation of files, links and launchd jobs under HOME."""
from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import time

import rex_core

HOME = Path.home()
STATE = HOME / '.local/state/rex-plugin'
MANIFEST = STATE / 'manifest.json'
PENDING = STATE / 'pending.json'
GUI = f'gui/{os.getuid()}'


def manifest():
    if not MANIFEST.exists():
        return {'files': {}, 'options': {}, 'jobs': {}}
    return json.loads(MANIFEST.read_text())


def file(data, mode=0o600):
    return {'content': base64.b64encode(data).decode(), 'mode': mode}


def current(path):
    if path.is_symlink():
        return {'link': os.readlink(path)}
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError(f'Expected file or link at {path}')
    return file(path.read_bytes(), path.stat().st_mode & 0o777)


def fingerprint(item):
    return hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()


def write(path, item):
    if item is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / 'item'
        if 'link' in item:
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            staged.symlink_to(item['link'])
        else:
            staged.write_bytes(base64.b64decode(item['content'], validate=True))
            staged.chmod(item['mode'])
        os.replace(staged, path)


def loaded(name):
    return sp.run(['launchctl', 'print', f'{GUI}/{name}'], stdout=sp.DEVNULL, stderr=sp.DEVNULL).returncode == 0


def stop(name):
    if not loaded(name):
        return
    sp.run(['launchctl', 'bootout', f'{GUI}/{name}'], check=True)
    for _ in range(50):
        if not loaded(name):
            return
        time.sleep(.1)
    raise RuntimeError(f'{name} did not stop')


def start(name):
    sp.run(['launchctl', 'bootstrap', GUI, str(HOME / 'Library/LaunchAgents' / (name + '.plist'))], check=True)


def check_rex(rex, bindings, reload=False):
    def call(*args):
        result = json.loads(sp.check_output([rex, *args], timeout=15))
        if result.get('diagnostics'):
            raise ValueError(f"Rex diagnostics: {result['diagnostics']}")
        return result
    if reload:
        call('api', 'call', 'server.config_reload', '{}')
    keymap = call('keymap', '--json')
    actual = {(b['action'], tuple(b['keys'])) for b in keymap['bindings']}
    for action, key in bindings.items():
        if (action, (key,)) not in actual:
            raise ValueError(f'Missing Rex binding {key} → {action}')


def destination(name):
    path = HOME / name
    if Path(name).is_absolute() or '..' in Path(name).parts or not path.parent.resolve().is_relative_to(HOME.resolve()):
        raise ValueError(f'Unsafe destination {name}')
    return path


def apply(options, files, jobs, bindings, rex, *, replace=False, dry_run=False):
    if dry_run:
        return transact(options, files, jobs, bindings, rex, replace, True)
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        transact(options, files, jobs, bindings, rex, replace, False)


def transact(options, files, jobs, bindings, rex, replace, dry_run):
    if PENDING.exists():
        raise ValueError(f'Interrupted transaction. Inspect the private backup at {PENDING} before retrying.')
    old = manifest()
    replaced_links = {
        name for name in old['files']
        if name not in files and any(n.startswith(name + '/') for n in files)
    }
    records, changes, conflicts = {}, {}, []
    for name in sorted(set(files) | set(old['files'])):
        under_replaced = any(name.startswith(prefix + '/') for prefix in replaced_links)
        if under_replaced:
            if Path(name).is_absolute() or '..' in Path(name).parts:
                raise ValueError(f'Unsafe destination {name}')
            path = HOME / name
            before = None
        else:
            path = destination(name)
            before = current(path)
        record = old['files'].get(name)
        if record and fingerprint(before) != record['digest']:
            raise ValueError(f'Modified since install. Preserved {path}. Restore the managed version before retrying.')
        if not record and before is not None:
            conflicts.append(str(path))
        original = record['original'] if record else before
        after = None if name in replaced_links else files.get(name, original)
        if name in files:
            records[name] = {'original': original, 'digest': fingerprint(after)}
        if before != after:
            changes[path] = before, after
            print('install' if name in files else 'restore', path)
    if conflicts:
        print('Existing destinations to back up:', *conflicts, sep='\n  ')
        if not replace and not dry_run:
            raise ValueError('Review --dry-run and pass --replace to back up these files and continue.')
    services = set(jobs) | set(old['jobs'])
    if services and not shutil.which('launchctl'):
        raise ValueError('The usage and badges background jobs require launchctl on macOS.')
    if dry_run:
        print('Dry run complete. No changes made.')
        return
    active = {name: loaded(name) for name in services}
    saved = {name: old['jobs'].get(name, active[name]) for name in jobs}
    for name in services - old['jobs'].keys():
        if active[name] and not (HOME / 'Library/LaunchAgents' / (name + '.plist')).is_file():
            raise ValueError(f'Cannot restore existing job {name} without its plist')
    # Save previous bytes on disk before touching launchd or replacing any files.
    rex_core.atomic_json(PENDING, {'previous': old, 'active': active,
                                  'files': {str(p.relative_to(HOME)): pair[0] for p, pair in changes.items()}})
    applied, stopped, started = [], [], []
    try:
        for name in services:
            if active[name]:
                stopped.append(name)
                stop(name)
        if 'local.rex.status-badges' in old['jobs'] and 'local.rex.status-badges' not in jobs:
            sp.run([sys.executable, str(HOME / '.config/rex/bin/rex-status-badges-supervisor.py'), '--clean'], check=True, timeout=60)
        for path, (_, after) in changes.items():
            write(path, after)
            applied.append(path)
        if options.get('remote'):
            (HOME / '.cache/rex-tools').mkdir(mode=0o700, parents=True, exist_ok=True)
        check_rex(rex, bindings, reload=True)
        for name in services:
            if name in jobs or old['jobs'].get(name):
                start(name)
                started.append(name)
        if records:
            rex_core.atomic_json(MANIFEST, {'files': records, 'options': options, 'jobs': saved})
        else:
            MANIFEST.unlink(missing_ok=True)
    except BaseException:
        # Restore files before reloading Rex or relaunching prior jobs.
        for name in started:
            try:
                stop(name)
            except Exception as err:
                print('Rollback could not stop job:', err, file=sys.stderr)
        for path in reversed(applied):
            write(path, changes[path][0])
        try:
            check_rex(rex, {}, reload=True)
        except Exception as err:
            print('Check restored Rex configuration:', err, file=sys.stderr)
        for name in stopped:
            if not loaded(name):
                start(name)
        PENDING.unlink()
        raise
    PENDING.unlink()
