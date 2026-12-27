#!/usr/bin/env python3
"""Cross-host tab and pane inventory + focus helper for Rex jump_pane."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

_here = Path(__file__).resolve().parent
if str(_here) not in sys.path:
    sys.path.insert(0, str(_here))
import rex_core

CACHE = Path.home() / '.cache/rex-tools'
SNAPSHOT_TTL = 120.0
LOCAL_HOST = 'This Mac'
STATUS_BADGES = (('🔴', 0), ('🟠', 1), ('⏳', 2), ('✅', 3))
STAR_PREFIX = '⭐ '
OVERLAY_LABELS = {'Usage', 'Vitals', 'Diagram'}

LUA_QUERY = """
local sl = rex.call("session.list", {})
local out = {}
for _, s in ipairs((sl and sl.sessions) or {}) do
  local v = rex.call("session.view", {session_id = s.session_id})
  if not v then
    local a = rex.call("session.attach", {session_id = s.session_id})
    v = a and a.view
  end
  if v then
    local wins = {}
    for _, w in ipairs(v.windows or {}) do
      local blks = {}
      for _, l in ipairs(w.layers or {}) do
        for _, b in ipairs(l.blocks or {}) do
          table.insert(blks, {id = b.block_id, label = b.label or "", kind = l.kind or "tiled"})
        end
      end
      table.insert(wins, {id = w.window_id, label = w.label or "", blocks = blks})
    end
    table.insert(out, {id = s.session_id, label = s.label or v.label or "", windows = wins})
  end
end
print(rex.json.encode(out))
"""


def legacy_slug(name: str) -> str:
    return re.sub(r'[^A-Za-z0-9_-]+', '_', name.strip().lower()).strip('_') or 'host'


def slugify(name: str) -> str:
    base = legacy_slug(name)
    if name.isascii() and base != 'local' and len(base) <= 80:
        return base
    return base[:64] + '-' + hashlib.sha256(name.encode()).hexdigest()[:12]


def discover_remote_hosts() -> list[tuple[str, str]]:
    """Return allowed (slug, label) pairs using the same slug rules as the supervisor."""
    settings = rex_core.settings()
    allowed = settings['trusted_hosts'] if settings is not None else None
    if allowed == []:
        return []
    try:
        out = subprocess.check_output(
            [rex_core.binary('rex'), 'hosts', '--json'],
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True, timeout=4,
        )
        labels = {(item.get('host') or {}).get('label') for item in json.loads(out).get('hosts') or []}
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        return []
    names = sorted(s for s in labels if isinstance(s, str) and s.strip() and s != LOCAL_HOST)
    used = {'local'}
    targets: list[tuple[str, str]] = []
    for label in names:
        slug = slugify(label)
        if slug in used:
            slug += '-' + hashlib.sha256(label.encode()).hexdigest()[:12]
            while slug in used:
                slug += '_'
        used.add(slug)
        if allowed is None or label in allowed:
            targets.append((slug, label))
    return targets


def load_fresh_snapshot(slug: str, now: float | None = None) -> list[dict] | None:
    path = CACHE / f'panes-{slug}.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get('sessions'), list):
        return None
    ts = data.get('ts')
    if not isinstance(ts, (int, float)):
        return None
    current = time.time() if now is None else now
    age = current - ts
    if age < -5 or age > SNAPSHOT_TTL:
        return None
    return data['sessions']


def query_host(label: str | None) -> list[dict]:
    cmd = [rex_core.binary('rex')]
    if label:
        cmd.extend(['-S', label])
    cmd.extend(['--timeout', '3s', 'do', '-e', LUA_QUERY])
    try:
        result = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=4,
        )
        if result.returncode != 0:
            return []
        data = json.loads(result.stdout)
        return data if isinstance(data, list) else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def parse_label(label: str) -> tuple[bool, int, str]:
    """Return (starred, status_rank, plain_body) for a window label."""
    s = label or ''
    rank = len(STATUS_BADGES)
    while True:
        matched = False
        for badge, prio in STATUS_BADGES:
            prefix = badge + ' '
            if s.startswith(prefix):
                if prio < rank:
                    rank = prio
                s = s[len(prefix):]
                matched = True
                break
        if not matched:
            break
    starred = s.startswith(STAR_PREFIX)
    plain = s[len(STAR_PREFIX):] if starred else s
    return starred, rank, plain


def is_overlay_block(blk: dict) -> bool:
    if blk.get('kind', 'tiled') == 'tiled':
        return False
    label = (blk.get('label') or '').strip()
    return label in OVERLAY_LABELS or label.startswith('Diagram')


def is_meaningful_pane_label(blk: dict, win_plain: str) -> bool:
    label = (blk.get('label') or '').strip()
    if not label or label == 'shell':
        return False
    bid = blk.get('id') or ''
    if len(bid) >= 8 and label == f'Block {bid[-8:]}':
        return False
    return label != win_plain.strip()


def build_items(host_inventories: list[tuple[str, list[dict]]]) -> list[dict]:
    """Flatten and sort per-host session inventories into picker items."""
    ranked: list[tuple[tuple, dict]] = []
    for host_idx, (host, sessions) in enumerate(host_inventories):
        is_remote = 0 if host == LOCAL_HOST else 1
        for sess_idx, sess in enumerate(sessions or []):
            if not isinstance(sess, dict) or not sess.get('id'):
                continue
            sid = sess['id']
            sess_label = (sess.get('label') or '').strip() or sid[-8:]
            for win_idx, win in enumerate(sess.get('windows') or []):
                if not isinstance(win, dict) or not win.get('id'):
                    continue
                wid = win['id']
                raw_win_label = (win.get('label') or '').strip()
                win_label = raw_win_label or f'Window {wid[-8:]}'
                starred, status_rank, win_plain = parse_label(raw_win_label)

                blocks = [
                    b for b in (win.get('blocks') or [])
                    if isinstance(b, dict) and b.get('id') and not is_overlay_block(b)
                ]
                if len(blocks) <= 1:
                    blk = blocks[0] if blocks else None
                    subtitle = sess_label
                    if blk and is_meaningful_pane_label(blk, win_plain):
                        subtitle = f"{sess_label} · {(blk.get('label') or '').strip()}"
                    item = {
                        'title': win_label,
                        'subtitle': subtitle,
                        'detail': host,
                        'host': host,
                        'session_id': sid,
                        'window_id': wid,
                        'block_id': blk['id'] if blk else None,
                    }
                    key = (0 if starred else 1, status_rank, is_remote, host_idx, sess_idx, win_idx, 0)
                    ranked.append((key, item))
                else:
                    for blk_idx, blk in enumerate(blocks):
                        raw_pane = (blk.get('label') or '').strip()
                        bid = blk['id']
                        if not raw_pane or raw_pane == 'shell' or (len(bid) >= 8 and raw_pane == f'Block {bid[-8:]}'):
                            pane_label = f'Pane #{blk_idx + 1}'
                        else:
                            pane_label = raw_pane
                        item = {
                            'title': f'{win_label} › {pane_label}',
                            'subtitle': sess_label,
                            'detail': host,
                            'host': host,
                            'session_id': sid,
                            'window_id': wid,
                            'block_id': bid,
                        }
                        key = (0 if starred else 1, status_rank, is_remote, host_idx, sess_idx, win_idx, blk_idx)
                        ranked.append((key, item))
    ranked.sort(key=lambda pair: pair[0])
    return [item for _, item in ranked]


def cmd_list() -> int:
    remote_hosts = discover_remote_hosts()
    inventories: dict[str, list[dict]] = {}
    stale_hosts: list[str] = []

    for slug, label in remote_hosts:
        cached = load_fresh_snapshot(slug)
        if cached is not None:
            inventories[label] = cached
        else:
            stale_hosts.append(label)

    query_targets: list[tuple[str, str | None]] = [(LOCAL_HOST, None)]
    query_targets.extend((label, label) for label in stale_hosts)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [(name, pool.submit(query_host, server)) for name, server in query_targets]
        for name, fut in futures:
            inventories[name] = fut.result()

    ordered = [(LOCAL_HOST, inventories.get(LOCAL_HOST, []))]
    for _, label in remote_hosts:
        ordered.append((label, inventories.get(label, [])))

    print(json.dumps(build_items(ordered), ensure_ascii=False))
    return 0


def cmd_focus(host: str, session_id: str, block_id: str) -> int:
    cmd = [rex_core.binary('rex')]
    if host and host != LOCAL_HOST:
        cmd.extend(['-S', host])
    cmd.extend([
        '--timeout', '4s', 'api', 'call', 'session.focus_block',
        json.dumps({'session_id': session_id, 'block_id': block_id}),
    ])
    subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, check=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ['list']:
        return cmd_list()
    if len(args) == 4 and args[0] == 'focus':
        return cmd_focus(args[1], args[2], args[3])
    print('Usage: jump.py list | jump.py focus <host> <session_id> <block_id>', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
