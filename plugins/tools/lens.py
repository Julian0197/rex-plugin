"""Find actionable references in text or VT output from a Rex pane on its source host.

Optional ~/.config/rex/lens-rules.json is an array of local rules, for example
[{"name":"LogID", "url":"https://logs.example/search?q={value}"},
 {"name":"Ticket", "pattern":"TKT-([0-9]+)", "url":"https://example/t/{value}"}].
The first capture (or whole match) is escaped as one URL component. No commands.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import quote, unquote, urlsplit


_LOCAL = {'localhost', '127.0.0.1', '0.0.0.0', '::1', '::'}
_WEB = re.compile(
    r'''(?<![\w./@-])(?:https?://|(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]):[0-9])'''
    r'''[^\s<>"'`，。；：、！？【】（）]+''', re.I)
_LOG = re.compile(r'''\blog[ _-]?id["']?\s*[:=：]\s*["']?([\w-]{6,128})\b''', re.I | re.ASCII)
_SHA = re.compile(r'\b[0-9a-fA-F]{7,40}\b')
_CONTROLS = re.compile(r'[\x00-\x1f\x7f-\x9f‪-‮⁦-⁩]')


# Rex emits OSC 8 links terminated by ST. Also handle BEL and remove other
# terminal styling before matching visible paths, URLs and user-defined IDs.
_VT = re.compile(r'\x1b(?:\](?P<osc>[^\x07\x1b]*)(?:\x07|\x1b\\)|\[[0-?]*[ -/]*[@-~])')


def _spans(row):
    # Rex can omit the closing OSC 8 at the right edge of a captured line.
    target, start, text = '', 0, []
    for match in _VT.finditer(row):
        text.append(row[start:match.start()])
        start = match.end()
        osc = match['osc']
        if osc and osc.startswith('8;'):
            yield target, ''.join(text)
            target = osc[2:].partition(';')[2]
            text = []
    yield target, ''.join(text) + row[start:]


def _terminal_row(row):
    visible, items = [], []
    for target, text in _spans(row):
        text = _CONTROLS.sub(' ', text)
        if target and not target.startswith(('file:///', 'file://localhost/')) and text.strip():
            item = _web_item(target, text.strip(), embedded=True)
            if item:
                items.append(item)
                # A link's caption is not a second URL or a commit candidate.
                visible.append(' ')
                continue
        visible.append(text)
    return ''.join(visible).rstrip(), items


def _web(value):
    try:
        parts = urlsplit(value)
        if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.port == 0
                or parts.username is not None or '\\' in value or re.search(r'\s', value)
                or _CONTROLS.search(value)):
            return None
    except ValueError:
        return None
    return parts


def _web_item(value, label, embedded=False):
    parts = _web(value)
    if not parts:
        return None
    preview = parts.hostname in _LOCAL
    is_mr = bool(re.search(r'/(?:pull|merge_requests|pull_requests)/\d+(?:/|$)', parts.path))
    detail = 'Local service' if preview else parts.hostname
    icon = 'server' if preview else 'link'
    if is_mr:
        detail = 'Pull / merge request'
        icon = 'branch'
    if embedded:
        # Show the actual destination even when the terminal presents an alias.
        detail = parts.netloc + parts.path
        if _WEB.search(label):
            label = value
    return dict(kind='preview' if preview else 'url', label=label, detail=detail, value=value, icon=icon)


def _links(text):
    for match in _WEB.finditer(text):
        raw = match.group().rstrip('.,;:!?')
        for left, right in [('(', ')'), ('[', ']'), ('{', '}')]:
            while raw.endswith(right) and raw.count(right) > raw.count(left):
                raw = raw[:-1]
        value = raw if raw.lower().startswith(('http://', 'https://')) else 'http://' + raw
        item = _web_item(value, raw)
        if item:
            yield item


def _rules():
    try:
        rules = json.loads((Path.home() / '.config/rex/lens-rules.json').read_text(encoding='utf-8'))
    except (ValueError, OSError):
        rules = []
    result = [('LogID', _LOG, '')]
    for rule in rules if isinstance(rules, list) else []:
        if not isinstance(rule, dict):
            continue
        name, template = rule.get('name'), rule.get('url', '')
        if not isinstance(name, str) or not name or _CONTROLS.search(name) or not isinstance(template, str):
            continue
        if template:
            parsed = _web(template)
            if not parsed or '{value}' not in template or '{value}' in parsed.netloc:
                continue
        if name.lower() == 'logid' and 'pattern' not in rule:
            result[0] = ('LogID', _LOG, template)
        elif isinstance(rule.get('pattern'), str):
            try:
                result.append((name, re.compile(rule['pattern']), template))
            except (re.error, OverflowError):
                continue
    return result


def _commits(root, shas):
    """Verify all candidates in one local git process. Partial clones must stay offline."""
    if not shas:
        return {}
    try:
        proc = subprocess.run(['git', '-C', str(root), '--no-replace-objects', '-c',
                               'protocol.allow=never', 'cat-file', '--batch-check=%(objecttype) %(objectname)'],
                              input=''.join(s + '\n' for s in shas), capture_output=True, text=True,
                              timeout=1, env={**os.environ, 'GIT_NO_LAZY_FETCH': '1', 'GIT_TERMINAL_PROMPT': '0'})
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return {s: row[7:] for s, row in zip(shas, proc.stdout.splitlines())
            if row.startswith('commit ' + s.lower())}


def scan(text, cwd):
    """Return newest lines first, preserving original URL paths."""
    root = Path(cwd).absolute() if cwd else None
    rules = _rules()
    candidates, shas = [], {}
    rows = [_terminal_row(row) for row in text.splitlines()]
    for i in reversed(range(len(rows))):
        row, embedded = rows[i]
        candidates.extend(embedded)
        candidates.extend(_links(row))
        row = _WEB.sub(' ', row)
        for name, pattern, template in rules:
            for match in pattern.finditer(row):
                value = match[1] if pattern.groups else match[0]
                if not value:
                    continue
                item = dict(kind='logid' if name.lower() == 'logid' else 'custom', label=value,
                            detail=name, value=value, icon='tag')
                if template:
                    url = template.replace('{value}', quote(value, safe=''))
                    if _web(url):
                        item['url'] = url
                candidates.append(item)
        if root:
            for sha in _SHA.findall(row):
                shas[sha] = None
                candidates.append(dict(kind='commit', label=sha, detail=str(root), value=sha, icon='code'))
    commits = _commits(root, shas)
    seen, result = set(), []
    for item in candidates:
        if item['kind'] == 'commit':
            if item['value'] not in commits:
                continue
            item['value'] = commits[item['value']]
        key = (item['kind'], item['value'], item.get('url'))
        if key not in seen:
            result.append(item)
            seen.add(key)
    return result
