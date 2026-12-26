"""Runtime shared by the installer, Mac helpers and copied Linux tools."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

HOME = Path.home()
CONFIG = HOME / '.config/rex/plugin-runtime.json'


def settings():
    try:
        data = json.loads(CONFIG.read_text())
    except FileNotFoundError:
        # Only an existing v1 checkout has init.lua linked straight to config/.
        legacy = CONFIG.with_name('init.lua')
        if legacy.is_symlink() and legacy.resolve() == Path(__file__).resolve().parents[2] / 'config/init.lua':
            return {'trusted_hosts': None, 'usage_hosts': []}
        return {'trusted_hosts': [], 'usage_hosts': []}
    if not isinstance(data, dict) or not all(
            isinstance(data.get(key), list) and all(isinstance(v, str) and v for v in data[key])
            for key in ('trusted_hosts', 'usage_hosts')):
        raise ValueError('Invalid plugin-runtime.json. Run rex-plugin doctor.')
    if 'skip_badge_hosts' in data and not (
            isinstance(data['skip_badge_hosts'], list)
            and all(isinstance(v, str) and v for v in data['skip_badge_hosts'])):
        raise ValueError('Invalid plugin-runtime.json. Run rex-plugin doctor.')
    return data


def binary(name):
    if name == 'rex':
        configured = os.environ.get('REX_BIN') or settings().get('rex')
        if configured:
            return configured
    return find_binary(name)


def find_binary(name):
    found = shutil.which(name)
    if found:
        return str(Path(found).absolute())
    for folder in (HOME / '.local/bin', Path('/opt/homebrew/bin'), Path('/usr/local/bin')):
        path = folder / name
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return name


def targets():
    allowed = settings()['trusted_hosts']
    if allowed == []:
        return {}
    raw = subprocess.check_output([binary('rex'), 'hosts', '--json'], timeout=8)
    result = {}
    for item in json.loads(raw).get('hosts') or []:
        machine = item.get('host') or {}
        label = machine.get('label')
        if not label or label == 'This Mac' or (allowed is not None and label not in allowed):
            continue
        if label in result:
            raise ValueError(f'Ambiguous Rex host label {label!r}')
        for endpoint in machine.get('endpoints') or []:
            if isinstance(endpoint, str) and re.fullmatch(r'ssh://(?:[\w.][\w.-]*@)?[\w.][\w.-]*/?', endpoint):
                result[label] = endpoint[6:].rstrip('/')
                break
    return result


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as tmp:
        try:
            json.dump(data, tmp, ensure_ascii=False, allow_nan=False)
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
