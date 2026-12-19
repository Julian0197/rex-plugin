#!/usr/bin/env python3
"""SessionStart context and a per-pane mailbox readable via Rex terminal.list_dir."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata

HOME = Path.home()
ROOT = HOME / '.cache/rex-tools/titles-v1'
HELPER = HOME / '.local/share/rex-smart-titles/rex-title.py'
CONFIGS = {
    'claude': HOME / '.claude/settings.json',
    'codex': HOME / '.codex/hooks.json',
    'antigravity': HOME / '.gemini/config/hooks.json',
}
APPS = {
    'claude': {'claude', 'claude-code'},
    'codex': {'codex'},
    'antigravity': {'antigravity'},
}
AGY_HOOK_NAME = 'rex-smart-titles'
ID = re.compile(r'block:([0-9a-fA-F-]{8,40})')
TTL = 86400
COMMAND = 'python3 -I "$HOME/.local/share/rex-smart-titles/rex-title.py"'


def validate(value, limit):
    value = unicodedata.normalize('NFC', value).strip(' ')
    if (not 2 <= len(value) <= limit or len(value.encode()) > 96 or not any(c.isalpha() for c in value)
            or any(not (c.isalnum() or c in ' .+#-') for c in value)
            or re.search(r'\d{7}|[a-z0-9-]{22}|sk-|gh[pousr]-|bearer |password |secret |token |api[ -]?key ', value, re.I)
            or value.lower() in {'shell', 'codex', 'claude', 'claude code', 'antigravity', 'agy', 'title', 'topic'}):
        raise ValueError('Use a short, non-sensitive task name without symbols or identifiers')
    return value


def agent_owner(bid, agent):
    rex = os.environ.get('REX_BIN') or shutil.which('rex') or str(HOME / '.local/bin/rex')
    response = subprocess.check_output([rex, '--autostart=false', 'block', 'call', '-s', bid,
                                        '-b', bid, 'program_status', '{}'], timeout=3)
    records = json.loads(response).get('records') or []
    # Only the agent that spawned this tool can submit a name for its pane.
    pid = os.getppid()
    for _ in range(12):
        if pid <= 1:
            break
        for record in records:
            owner = record.get('owner') or {}
            app = record.get('effective_app') or record.get('app')
            if (app in APPS[agent] and owner.get('pid') == pid
                    and re.fullmatch(r'[\w. +\-]{1,48}', owner.get('name') or '')):
                return pid, app, owner['name']
        pid = int(subprocess.check_output(['ps', '-o', 'ppid=', '-p', str(pid)], timeout=1))
    raise ValueError('No matching agent in this pane')


def prune(now):
    for path in ROOT.iterdir():
        if not re.fullmatch('[0-9a-fA-F-]{8,40}', path.name) or path.is_symlink():
            continue
        try:
            if path.stat().st_mtime < now - TTL:
                for entry in path.glob('v1~*'):
                    entry.unlink()
                path.rmdir()
        except OSError:
            pass


def mailbox(args):
    bid = os.getenv('REX_BLOCK', '')
    match = ID.fullmatch(bid)
    start = args.action == 'hook'
    is_agy = args.agent == 'antigravity'
    if not match or not os.getenv('REX_SERVER'):
        if start and is_agy:
            print('{}')
        return
    now = int(time.time())
    if start:
        event = json.loads(sys.stdin.buffer.read(65536))
        if is_agy:
            session = event.get('conversationId')
            root_id = event.get('rootConversationId')
            if (event.get('hookEventName') != 'SessionStart'
                    or (root_id and root_id != session)
                    or not isinstance(session, str) or not session):
                print('{}')
                return
        else:
            session = event.get('session_id')
            if (event.get('hook_event_name') != 'SessionStart' or event.get('agent_id')
                    or not isinstance(session, str) or not session):
                return
        key = hashlib.sha256(f'{bid}:{args.agent}:{session}'.encode()).hexdigest()[:16]
    else:
        key = args.key
        title, topic = validate(args.title, 32), validate(args.topic, 12)
        pid, app, name = agent_owner(bid, args.agent)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if ROOT.is_symlink():
        raise ValueError('Invalid cache directory')
    with (ROOT / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if start:
            prune(now)
        directory = ROOT / match[1]
        directory.mkdir(mode=0o700, exist_ok=True)
        if directory.is_symlink():
            raise ValueError('Invalid pane directory')
        entries = list(directory.glob('v1~*'))
        if len(entries) > 1:
            raise ValueError('Ambiguous pane identity')
        current = entries[0] if entries else None
        prefix = f'v1~{key}~'
        if start:
            if not current:
                (directory / prefix).touch(mode=0o600)
            elif not current.name.startswith(prefix):
                current.rename(directory / prefix)
        else:
            if not re.fullmatch('[a-f0-9]{16}', key) or not current or not current.name.startswith(prefix):
                raise ValueError('Expired conversation')
            # The filename is the whole record. Atomic rename prevents a reader on
            # another host seeing half a title. No file downloads or shell expansion.
            record = f'{prefix}{pid}~{app}~{name}~{now}~{topic}~{title}'
            if len(record.encode()) > 250:
                raise ValueError('Shorten the title')
            current.rename(directory / record)
            return
    instruction = (
        'Rex pane naming (main agent only): When the first task is clear or the main goal changes, '
        'summarize the current user goal in their language. If shell tools are permitted, run once '
        f"`{COMMAND} set {args.agent} {key} 'TITLE' 'TOPIC'`. "
        'Replace TITLE with a specific short task (8–16 Chinese characters or 2–4 words, max 32 chars), '
        'TOPIC with a compact tab topic (2–12 chars). Use only letters, digits, spaces or hyphens. '
        'Never copy commands, prompts, paths, secrets, personal details, emoji or tool output. '
        'Skip follow-ups on the same goal and subagents. Respect tool restrictions. Never rename the session.'
    )
    if is_agy:
        print(json.dumps({'injectSteps': [{'systemMessage': {'systemMessage': instruction}}]}, ensure_ascii=False))
    else:
        print(instruction)


def hook_group(agent):
    if agent == 'antigravity':
        command = f'[ -n "$REX_BLOCK" ] && {COMMAND} hook {agent} 2>/dev/null || printf \'{{}}\''
        return {'SessionStart': [{'type': 'command', 'command': command, 'timeout': 5}]}
    command = f'[ -n "$REX_BLOCK" ] && {COMMAND} hook {agent} 2>/dev/null || true'
    return {'matcher': '^(startup|resume|clear|compact|fork|new|reset)$',
            'hooks': [{'type': 'command', 'command': command, 'timeout': 5}]}


def replace(path, data, mode):
    if data is None:
        path.unlink()
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            tmp.chmod(mode)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def configure(install, dry_run):
    # These are shared settings. Never take ownership of a whole file, reorder
    # another integration, or write the agent's separate approval state.
    changes = []
    for agent, path in CONFIGS.items():
        if agent == 'antigravity':
            if not path.exists():
                if not install or not path.parent.is_dir() or path.parent.is_symlink():
                    continue
                before, data, mode = None, {}, 0o600
            else:
                if path.is_symlink():
                    raise ValueError(f'Please configure the symlink target separately: {path}')
                before = path.read_bytes()
                data = json.loads(before)
                mode = path.stat().st_mode & 0o777
            if not isinstance(data, dict):
                raise ValueError(f'Invalid hooks object in {path}')
            group = hook_group(agent)
            existing = data.get(AGY_HOOK_NAME)
            if existing is not None and existing != group:
                raise ValueError(f'Custom Rex title hook in {path}, preserving it')
            if install == (existing == group):
                continue
            if install:
                data[AGY_HOOK_NAME] = group
            else:
                data.pop(AGY_HOOK_NAME, None)
            after = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False).encode()
            if before is None or before.endswith(b'\n'):
                after += b'\n'
            changes.append((path, before, after, mode))
            continue
        if not path.exists():
            continue
        if path.is_symlink():
            raise ValueError(f'Please configure the symlink target separately: {path}')
        before = path.read_bytes()
        data = json.loads(before)
        groups = data.setdefault('hooks', {}).setdefault('SessionStart', [])
        group = hook_group(agent)
        if not isinstance(groups, list):
            raise ValueError(f'Invalid SessionStart array in {path}')
        for existing in groups:
            if existing != group and any(COMMAND in item.get('command', '') for item in existing['hooks']):
                raise ValueError(f'Custom Rex title hook in {path}, preserving it')
        if install == (group in groups):
            continue
        if install:
            groups.append(group)
        else:
            groups.remove(group)
        after = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False).encode()
        if before.endswith(b'\n'):
            after += b'\n'
        changes.append((path, before, after, path.stat().st_mode & 0o777))
    if install and not any(path.exists() or (agent == 'antigravity' and path.parent.is_dir())
                           for agent, path in CONFIGS.items()):
        raise ValueError('Set up Claude Code, Codex or Antigravity hooks first')
    if HELPER.is_symlink():
        raise ValueError('Unexpected helper symlink')
    before = HELPER.read_bytes() if HELPER.exists() else None
    after = Path(__file__).read_bytes() if install else None
    if before != after:
        if before and not before.startswith(b'#!/usr/bin/env python3\n"""SessionStart context and a per-pane mailbox'):
            raise ValueError('Unrecognized helper, preserving it')
        changes.insert(0 if install else len(changes), (HELPER, before, after, 0o600))
    applied = []
    try:
        for path, before, after, mode in changes:
            print('Update' if after else 'Remove', path)
            if dry_run:
                continue
            if path == HELPER:
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if (path.read_bytes() if path.exists() else None) != before:
                raise ValueError(f'Concurrent edit to {path}')
            replace(path, after, mode)
            applied.append((path, before, after, mode))
    except Exception:
        for path, before, after, mode in reversed(applied):
            if (path.read_bytes() if path.exists() else None) == after:
                replace(path, before, mode)
        raise
    if not install and not dry_run and ROOT.is_dir() and not ROOT.is_symlink():
        with (ROOT / '.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            prune(float('inf'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    for action in ('hook', 'set'):
        cmd = sub.add_parser(action)
        cmd.add_argument('agent', choices=CONFIGS)
        if action == 'set':
            for arg in ('key', 'title', 'topic'):
                cmd.add_argument(arg)
    for action in ('install', 'remove'):
        sub.add_parser(action).add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    try:
        if args.action in ('install', 'remove'):
            configure(args.action == 'install', args.dry_run)
        else:
            mailbox(args)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
