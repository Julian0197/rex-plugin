"""Rex queries, source-host operations and Mac-only loopback previews."""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import re
import select
import shlex
import shutil
import subprocess as sp
import sys
from urllib.parse import urlsplit, unquote

import lens
import rex_core

ROOT = Path(__file__).resolve().parent
CACHE = Path.home() / '.cache/rex-tools'
REX = rex_core.binary('rex')
LOCAL = 'This Mac'
SSH = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=4']


def run(argv, text=None, timeout=8):
    return sp.run(argv, input=text or '', stdout=sp.PIPE, stderr=sp.PIPE,
                  check=True, timeout=timeout, encoding='utf-8', errors='replace').stdout


def rex(host=LOCAL):
    return [REX] if host == LOCAL else [REX, '-S', host]


def hosts():
    return {LOCAL: None, **rex_core.targets()}


def require_trusted(label):
    allowed = rex_core.settings()['trusted_hosts']
    if label != LOCAL and allowed is not None and label not in allowed:
        raise ValueError('Host not trusted. Check rex-plugin list.')


def source(host, mode, *args, destination=None):
    if host == LOCAL:
        return query(mode, *args)
    # Only fixed query modes run remotely. User content never enters a shell command.
    require_trusted(host)
    dest = destination or hosts()[host]
    command = 'python3 ~/.config/rex/bin/tools/host.py query ' + shlex.join([mode, *args])
    return json.loads(run(SSH + [dest, command]))


# Resolve the session once. Keep all block calls (including blob reads) on the
# same Rex connection and return only the metadata and recent output we need.
_PANE_QUERY = r'''
local function get(method, args)
  return assert(rex.call('block.method', {session_id=rex.session_id,
    block_id=rex.args.bid, method=method, args=args or {}}))
end

local function capture(format, rows)
  -- Search backwards for whole logical rows. Slice the original byte string
  -- only at a newline so a partial first row cannot break UTF-8 or OSC 8.
  local function recent(text)
    local back = text:reverse()
    local pos = back:sub(1, 1) == '\n' and 1 or 0
    for i=1,rows do
      pos = back:find('\n', pos + 1, true)
      if not pos then return text, false end
    end
    return text:sub(#text - pos + 2), true
  end
  local first = get('format', {format=format, unwrap=true, trim=true, max_bytes=32768})
  if not first.id then return recent(first.content) end

  -- max_bytes limits the JSON-encoded prefix, not the raw bytes. Seek near
  -- EOF on this snapshot, widening for long logical lines or multibyte text.
  local limit = 4 * 131072
  local function read(offset)
    return get('blob_read', {id=first.id, offset=offset, max_bytes=983040})
  end
  if first.total then
    local offset = math.max(0, first.total - 65536)
    local tail = read(offset)
    local text, enough = recent(tail.data)
    if tail.eof and (offset == 0 or enough) then return text end
    tail = read(math.max(0, first.total - limit))
    if tail.eof then return recent(tail.data) end
  end

  -- Older replies may omit total. For unusually escape-heavy data the
  -- widened read may also span replies. Resume at a known UTF-8 boundary.
  local text, offset = first.content, #first.content
  while true do
    local part = read(offset)
    text = (text .. part.data):sub(-limit)
    if part.eof then return recent(text) end
    assert(#part.data > 0, 'Empty Rex capture chunk')
    offset = offset + #part.data
  end
end

local result = {cwd=(get('process').foreground or {}).cwd}
if not result.cwd or result.cwd == '' then result.pwd = get('pwd').pwd end
result.rows = math.min(1000, math.max(500, get('size').rows or 32))
result.text = capture('vt', result.rows)
return result
'''


def block(bid, mode):
    if mode != 'lens' or not re.fullmatch(r'block:[\da-fA-F-]+', bid or ''):
        raise ValueError('Invalid source')
    return json.loads(run(rex() + ['do', '-s', bid, '--json', '-e', _PANE_QUERY,
                                   'bid=' + bid, 'mode=' + mode], timeout=8))


def query(mode, bid=None):
    pane = block(bid, mode)
    cwd = pane.get('cwd') or unquote(urlsplit(pane.get('pwd', '')).path) or None
    # VT preserves OSC 8 destinations even when the label wraps or is abbreviated.
    rows = min(1000, max(1, pane.get('rows', 500)))
    text = pane['text'].replace('\r\n', '\n')[-262144:]
    return lens.scan('\n'.join(text.splitlines()[-rows:]), cwd)[:80]


def forward(host, sid, port, address='127.0.0.1', close=False):
    """Keep an ownership receipt. Never adopt or close a manually created forward."""
    CACHE.mkdir(parents=True, mode=0o700, exist_ok=True)
    store = CACHE / 'forwards.json'
    with (CACHE / 'forwards.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        receipts = json.loads(store.read_text()) if store.exists() else {}
        target = f'{address}:{port}'
        key = json.dumps([host, sid, target])
        cmd = rex(host) + ['forward']

        def ls():
            return json.loads(run(cmd + ['ls', '-s', sid, '--json'])).get('forwards') or []

        def save():
            tmp = store.with_suffix('.tmp')
            tmp.write_text(json.dumps(receipts))
            tmp.replace(store)

        for f in ls():
            if (f['block_id'] == receipts.get(key) and f['direction'] == 'local'
                    and f['connect'] == target and f['listen'].startswith('127.0.0.1:')):
                if close:
                    run(cmd + ['close', '-s', sid, f['block_id']])
                    del receipts[key]
                    save()
                    return None
                if f['state'] == 'active':
                    return f['listen']
                raise ValueError('Forward disconnected · x to close')
        if close:
            raise ValueError('No managed forward here')
        # The tunnel outlives the popup. Only the port is sent, never URL parameters.
        p = sp.Popen(cmd + ['open', '-s', sid, '--url-only', target], stdin=sp.DEVNULL,
                     stdout=sp.PIPE, stderr=sp.DEVNULL, text=True, start_new_session=True)
        try:
            if not select.select([p.stdout], [], [], 6)[0]:
                raise TimeoutError('Forward timeout')
            listen = '127.0.0.1:' + str(urlsplit(p.stdout.readline().strip()).port)
            match = next((f for f in ls() if f['listen'] == listen and f['connect'] == target
                          and f['direction'] == 'local' and f['state'] == 'active'), None)
            if not match:
                raise ValueError('Could not verify forward')
            receipts[key] = match['block_id']
            save()
            return listen
        except BaseException:
            if p.poll() is None:
                p.terminate()
            raise
        finally:
            p.stdout.close()


def preview(host, sid, url, close=False):
    parts = lens._web(url)
    if not parts or parts.hostname not in lens._LOCAL:
        raise ValueError('Expected loopback URL')
    if host == LOCAL:
        if close:
            raise ValueError('Local service · no forward')
        return parts._replace(netloc=parts.netloc.replace('0.0.0.0', '127.0.0.1').replace('[::]', '[::1]')).geturl()
    address = '[::1]' if ':' in parts.hostname else '127.0.0.1'
    local = forward(host, sid, parts.port or (443 if parts.scheme == 'https' else 80), address, close)
    return None if close else parts._replace(netloc=local).geturl()


def open_url(url):
    if not lens._web(url):
        raise ValueError('Invalid URL')
    run(['/usr/bin/open', url])


def perform(host, sid, bid, item):
    kind, value = item['kind'], item['value']
    if kind == 'preview':
        return open_url(preview(host, sid, value))
    if kind == 'url' or item.get('url'):
        return open_url(item.get('url') or value)
    if kind in ('logid', 'custom'):
        return run(['/usr/bin/pbcopy'], value)
    if kind == 'commit' and re.fullmatch('[0-9a-f]{40}', value):
        argv = ['git', '-C', item['detail'], 'show', '--no-ext-diff', '--no-textconv', value, '--']
    else:
        raise ValueError('Unknown action')
    run(rex(host) + ['split', '-s', sid, '-b', bid, '--split=right', '--', *argv])


if __name__ == '__main__':
    op, *args = sys.argv[1:]
    if op in ('scan', 'select'):
        require_trusted(args[0])
    if op == 'query':
        print(json.dumps(query(*args)))
    elif op == 'scan':
        print(json.dumps(source(args[0], 'lens', args[1]), ensure_ascii=False))
    elif op == 'select':
        perform(*args, json.load(sys.stdin))
