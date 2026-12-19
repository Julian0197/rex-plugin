"""Read Komari on the Mac. Only the allowlisted snapshot crosses into the UI."""
from __future__ import annotations

from datetime import datetime, timezone
import functools
import json
import math
from pathlib import Path
import plistlib
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse

import rex_meter


CONFIG = Path.home() / '.config/rex/komari.json'
TUNNEL = Path.home() / 'Library/LaunchAgents/local.komari.tunnel.plist'
_LOCK = threading.Lock()


def _validate_url(url):
    parts = urllib.parse.urlsplit(url)
    if (not parts.hostname or parts.username is not None or parts.query or parts.fragment
            or not (parts.scheme == 'https' or (parts.scheme == 'http' and parts.hostname == '127.0.0.1'))):
        raise ValueError('Komari requires HTTPS or a loopback tunnel')
    return url.rstrip('/')


def _settings():
    config = json.loads(CONFIG.read_text()) if CONFIG.is_file() else {}
    url = config.get('url')
    if not url:
        args = plistlib.loads(TUNNEL.read_bytes())['ProgramArguments']
        host, port, _, _ = args[args.index('-L') + 1].split(':')
        if host != '127.0.0.1' or not port.isdigit():
            raise ValueError('Expected a loopback Komari tunnel')
        url = f'http://127.0.0.1:{port}'
    return _validate_url(url), config.get('keychain_service'), config.get('account', 'admin')


def dashboard_url():
    config = json.loads(CONFIG.read_text()) if CONFIG.is_file() else {}
    custom = config.get('dashboard_url')
    if isinstance(custom, str) and custom:
        return _validate_url(custom) + '/'
    return _settings()[0] + '/'


class _Client:
    def __init__(self, url, service, account):
        # Load TLS and cookie support in the fetch worker, after the first frame.
        import http.cookiejar
        import urllib.request

        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args):
                return None

        self.url, self.service, self.account = url, service, account
        self.http = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect(),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.inventory = {}
        self.histories = {}
        self.next_inventory = 0
        self.inventory_at = 0

    def seed_inventory(self, cached):
        # Reuse only the node IDs and capacity metadata. A seed never renews
        # its own expiry, and the next poll rechecks inventory if it's due.
        stamp = cached.get('inventory_at', 0)
        age = time.time() - stamp
        if self.inventory or not 0 <= age < 3600:
            return
        self.inventory = {n['id']: (n['name'], n['ram_total'], n['disk_total'],
                                    n.get('swap_total'), n.get('cpu_cores'),
                                    n.get('cpu_name', ''), n.get('os', ''), n.get('arch', ''))
                          for n in cached['nodes'] if re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', n['id'])}
        if self.inventory:
            self.inventory_at = stamp
            self.next_inventory = time.monotonic() + max(1, 60 - age)

    def _post(self, path, body):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers={'Content-Type': 'application/json'})
        with self.http.open(req, timeout=4) as response:
            return json.loads(response.read(4 * 1024 * 1024))

    def rpc(self, method, **params):
        body = {'id': 1, 'method': 'common:' + method, 'params': params, 'jsonrpc': '2.0'}
        try:
            result = self._post('/api/rpc2', body)
        except urllib.error.HTTPError as exc:
            if exc.code != 401 or not self.service:
                raise
            # The account is configured locally. No credentials in arguments, cache or logs.
            secret = subprocess.run(['/usr/bin/security', 'find-generic-password',
                                     '-a', self.account, '-s', self.service, '-w'],
                                    capture_output=True, check=True, timeout=5).stdout
            self._post('/api/login', {'username': self.account, 'password': secret.decode().rstrip('\n')})
            result = self._post('/api/rpc2', body)
        if result.get('error') or 'result' not in result:
            raise RuntimeError('Komari read failed')
        return result['result']

    def nodes(self):
        if time.monotonic() >= self.next_inventory:
            raw = self.rpc('getNodes')
            rows = raw.values() if isinstance(raw, dict) else raw
            self.inventory = {
                row['uuid']: (_name(row.get('name')), _number(row.get('mem_total')),
                              _number(row.get('disk_total')), _number(row.get('swap_total')),
                              _number(row.get('cpu_cores')), _text(row.get('cpu_name'), 40),
                              _text(row.get('os'), 24), _text(row.get('arch'), 16))
                for row in rows if not row.get('hidden') and re.fullmatch('[a-zA-Z0-9_-]{1,80}', row.get('uuid', ''))
            }
            self.inventory_at = time.time()
            self.next_inventory = time.monotonic() + 60
        latest = self.rpc('getNodesLatestStatus', uuids=list(self.inventory)) if self.inventory else {}
        nodes = []
        for uid, meta in self.inventory.items():
            name, ram_total, disk_total, swap_total, cpu_cores, cpu_name, os_name, arch = meta
            status = latest.get(uid) or {}
            node = {k: _number(status.get(k)) for k in (
                'cpu', 'ram', 'disk', 'swap', 'net_in', 'net_out', 'net_total_down',
                'net_total_up', 'uptime', 'load', 'load5', 'load15', 'process',
                'connections', 'connections_udp')}
            node.update(id=uid, name=name, online=status.get('online') is True,
                        time=_timestamp(status.get('time')), ram_total=_number(status.get('ram_total')) or ram_total,
                        disk_total=_number(status.get('disk_total')) or disk_total,
                        swap_total=_number(status.get('swap_total')) or swap_total,
                        cpu_cores=cpu_cores, cpu_name=cpu_name, os=os_name, arch=arch)
            nodes.append(node)
        return sorted(nodes, key=lambda n: (_order(n['name']), n['name'].lower(), n['id']))

    def history(self, uid, minutes, ram_total):
        key = (uid, minutes, ram_total)
        now = time.monotonic()
        start = time.time() - minutes * 60
        if key in self.histories:
            expires, samples = self.histories[key]
            if now < expires:
                return [row for row in samples if row[0] >= start]
        records = self.rpc('getRecords', uuid=uid, type='load',
                           start=datetime.fromtimestamp(start, timezone.utc).isoformat())['records']
        rows = records.get(uid, []) if isinstance(records, dict) else records
        samples = []
        for row in rows:
            ts = _timestamp(row.get('time'))
            if ts and ts >= start:
                samples.append([ts, _number(row.get('cpu')),
                                _percent(_number(row.get('ram')), _number(row.get('ram_total')) or ram_total)])
        samples.sort(key=lambda r: r[0])
        self.histories = {k: v for k, v in self.histories.items() if v[0] > now}
        self.histories[key] = (now + 30, samples)
        return samples


_client = functools.lru_cache(maxsize=1)(_Client)


def cached_snapshot(path):
    """Read a bounded, local last observation. Never infer live status from disk."""
    try:
        if any(p.exists() and p.stat().st_mtime_ns > path.stat().st_mtime_ns for p in (CONFIG, TUNNEL)):
            return {}
        data = json.loads(path.read_text())
        if not data['nodes'] or not 0 <= time.time() - data['updated_at'] < 86400:
            return {}
        if _number(data.get('inventory_at', 0)) is None:
            return {}
        for node in data['nodes']:
            if not isinstance(node.get('name'), str) or not isinstance(node.get('id'), str):
                return {}
            for key in ('time', 'cpu', 'ram', 'ram_total', 'disk', 'disk_total', 'uptime', 'net_in', 'net_out'):
                if node[key] is not None and _number(node[key]) is None:
                    return {}
        return dict(data, cached=True)
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        return {}


def snapshot(node_id=None, minutes=15, cached=None):
    """Return sanitized values only. A history outage must not hide live readings."""
    if minutes not in (15, 60):
        raise ValueError('Unexpected history range')
    with _LOCK:
        client = _client(*_settings())
        if cached:
            client.seed_inventory(cached)
        nodes = client.nodes()
        data = {'nodes': nodes, 'updated_at': time.time(), 'inventory_at': client.inventory_at}
        node = next((n for n in nodes if n['id'] == node_id), None)
        if node:
            data.update(history_id=node_id, minutes=minutes)
            try:
                data['history'] = client.history(node_id, minutes, node['ram_total'])
            except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError):
                data['history_error'] = True
        return data


def _name(name):
    return re.sub(r'[^\w. ()-]', '', str(name or ''), flags=re.ASCII).strip()[:48] or 'Node'


def _text(value, limit=48):
    cleaned = re.sub(r'\((?:R|TM)\)', '', str(value or ''), flags=re.I)
    cleaned = re.sub(r'[^\w. ()/@+-]', '', cleaned, flags=re.ASCII)
    return re.sub(r'\s+', ' ', cleaned).strip()[:limit]


def _identity(name):
    slug = re.sub('[^a-z0-9]', '', name.lower())
    return 'mac' if slug in ('thismac', 'local', 'macbookpro') else slug


def _order(name):
    return {'mac': 0}.get(_identity(name), 1)


def _number(value):
    if type(value) in (float, int) and math.isfinite(value) and value >= 0:
        return value


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        # Older macOS Python accepts only three or six fractional digits.
        iso = re.sub(r'(\.\d{6})\d+', r'\1', value).replace('Z', '+00:00')
        return datetime.fromisoformat(iso).timestamp()
    except ValueError:
        return None


def _percent(used, total):
    return used * 100 / total if used is not None and total else None


def _pct(value):
    return f'{value:.0f}%' if value is not None else '—'


def _bytes(value):
    if value is None:
        return '—'
    for unit in ('B', 'K', 'M', 'G', 'T', 'P'):
        if value < 1024:
            return f'{value:.1f}{unit}' if 0 < value < 10 and unit != 'B' else f'{value:.0f}{unit}'
        value /= 1024
    return '>1E'


def _duration(seconds):
    for scale, suffix in [(86400, 'd'), (3600, 'h'), (60, 'm'), (1, 's')]:
        if seconds >= scale:
            return f'{int(seconds / scale)}{suffix}'
    return '0s'


def _state(node, now):
    if not node.get('time'):
        return 'No report'
    age = max(0, now - node['time'])
    if age > 90 or not node.get('online'):
        return 'No report ' + _duration(age)
    if age > 20:
        return 'Stale ' + _duration(age)
    return ''


def _spark(samples, index, width, seconds, now):
    buckets = [None] * width
    for row in samples:
        age = now - row[0]
        if row[index] is None or not 0 <= age <= seconds:
            continue
        i = max(0, width - 1 - int(width * age / seconds))
        buckets[i] = max(buckets[i] or 0, row[index])
    return ''.join(' ' if v is None else '▁▂▃▄▅▆▇█'[min(7, int(v * 8 / 100))] for v in buckets)


def _meter(value, width, cached=False):
    gap = ' ' if width else ''
    mark = ' ' if cached else rex_meter.marker(value)
    return rex_meter.bar(value, width, stale=cached) + gap + mark + _pct(value).rjust(4)


def _rate(value):
    return _bytes(value) + '/s' if value is not None else '—'


def _overview(nodes, index, width, capacity, now, cached=False):
    # Reserve the same number of cells for every meter. Keep percentages on small screens.
    net = 10 if width >= 48 else 8 if width >= 36 else 0
    names = min(14, max(8, max(len(n['name']) for n in nodes)), max(4, width - net - 21))
    gap = '  ' if width >= 54 else ' '
    cells = max(0, (width - names - 2 - net) // 3 - 6 - len(gap))
    if cells < 4:
        cells = 0
    field = cells + 5 + bool(cells)
    heading = '  ' + 'Host'.ljust(names)
    for label in ('CPU', 'MEM', 'DISK'):
        heading += gap + (label.ljust(field) if cells else label.rjust(field))
    if net:
        heading += ('↓ Down' if net == 8 else 'Download').rjust(width - len(heading))
    lines = [heading]
    start = max(0, min(index - capacity // 2, len(nodes) - capacity))
    for i, node in enumerate(nodes[start:start+capacity], start):
        name = ('› ' if i == index else '  ') + node['name'][:names].ljust(names)
        row = f'\033[1m{name}\033[0m' if i == index else name
        state = _state(node, now)
        if state:
            row += gap + state[:max(0, width - len(name) - len(gap))]
        else:
            values = (node['cpu'], _percent(node['ram'], node['ram_total']), _percent(node['disk'], node['disk_total']))
            row += ''.join(gap + _meter(value, cells, cached) for value in values)
            if net:
                row += _rate(node['net_in']).rjust(width - len(name) - 3 * (len(gap) + field))
        lines.append(row)
    return lines


class View:
    def __init__(self, host):
        self.host = _identity(host or 'This Mac')
        self.selected = None
        self.expanded = False
        self.minutes = 15
        self._row_map = {}

    def _index(self, nodes):
        target = next((i for i, n in enumerate(nodes) if n['id'] == self.selected), None)
        if target is None:
            target = next((i for i, n in enumerate(nodes) if _identity(n['name']) == self.host), 0)
        self.selected = nodes[target]['id']
        return target

    def request(self):
        return {'node_id': self.selected if self.expanded else None, 'minutes': self.minutes}

    def key(self, key, data):
        nodes = data.get('nodes', [])
        if not nodes:
            return False
        index = self._index(nodes)
        if key in ('j', 'k'):
            self.selected = nodes[(index + (1 if key == 'j' else -1)) % len(nodes)]['id']
        elif key in (' ', '\r', '\n'):
            self.expanded = not self.expanded
        elif key == 'l' and not self.expanded:
            self.expanded = True
        elif key in ('h', '\x7f', '\x08') and self.expanded:
            self.expanded = False
        elif key == '\t' and self.expanded:
            self.minutes = 60 if self.minutes == 15 else 15
        else:
            return False
        return self.expanded

    def click(self, line_index, data):
        nodes = data.get('nodes', [])
        if not nodes:
            return False
        if self.expanded:
            if line_index <= 1 or line_index >= self._footer_row:
                self.expanded = False
                return False
            return False
        node_id = self._row_map.get(line_index)
        if not node_id:
            return False
        if node_id == self.selected:
            self.expanded = True
            return True
        self.selected = node_id
        return False

    def _detail_lines(self, current, width, height, now, data):
        DIM, BOLD, RESET = '\033[2m', '\033[1m', '\033[0m'
        rule = f'{DIM}{"─" * width}{RESET}'
        lines = []

        # Row 1: Host name (bold) + concise right-aligned specs (uptime · cores · arch)
        right_meta = []
        if current.get('uptime') is not None:
            right_meta.append('up ' + _duration(current['uptime']))
        if current.get('cpu_cores'):
            right_meta.append(f'{int(current["cpu_cores"])}c')
        if current.get('arch'):
            right_meta.append(current['arch'])
        right_str = ' · '.join(right_meta)
        host_name = current['name'][:max(1, width - len(right_str) - 2)]
        gap = max(1, width - len(host_name) - len(right_str))
        if right_str and len(host_name) + len(right_str) + 2 <= width:
            lines.append(f'{BOLD}{host_name}{RESET}{" " * gap}{DIM}{right_str}{RESET}')
        else:
            lines.append(f'{BOLD}{current["name"][:width]}{RESET}')

        # Row 2: Clean hardware / OS subtitle (dim, never crowding host name)
        hw_parts = []
        if current.get('cpu_name'):
            hw_parts.append(current['cpu_name'])
        if current.get('os'):
            os_short = re.sub(r'\s*\([^)]*$', '', current['os']).strip()
            if os_short:
                hw_parts.append(os_short)
        if hw_parts:
            hw = ' · '.join(hw_parts)
            if len(hw) > width:
                hw = hw[:max(1, width - 1)] + '…'
            lines.append(f'{DIM}{hw}{RESET}')

        if height >= 16:
            lines.append('')

        # Segmented meters with bold capacity numbers & clear free/swap/load details
        bar_w = 12 if width >= 62 else 8 if width >= 48 else 0
        cached = bool(data.get('cached'))

        def metric_row(label, pct_val, detail, extra=''):
            head = f'{DIM}{label:<7}{RESET}'
            meter = _meter(pct_val, bar_w, cached) if bar_w else (
                f'{rex_meter.marker(pct_val)}{_pct(pct_val).rjust(4)}')
            meter_plain_len = (bar_w + 6) if bar_w else 5
            used_w = 7 + meter_plain_len
            line = head + meter
            if detail:
                line += f'   {BOLD}{detail}{RESET}'
                used_w += 3 + len(detail)
            if extra and used_w + 2 + len(extra) <= width:
                line += ' ' * (width - used_w - len(extra)) + f'{DIM}{extra}{RESET}'
            return line

        loads = [current.get(k) for k in ('load', 'load5', 'load15')]
        load_str = ('Load ' + ' / '.join(f'{v:.2f}' if v is not None else '—' for v in loads)
                    if any(v is not None for v in loads) else '')
        lines.append(metric_row('CPU', current.get('cpu'), '', load_str))

        ram, ram_total = current.get('ram'), current.get('ram_total')
        mem_pct = _percent(ram, ram_total)
        mem_detail = f'{_bytes(ram)} / {_bytes(ram_total)}'
        mem_extra_parts = []
        if ram is not None and ram_total is not None and ram_total >= ram:
            mem_extra_parts.append(f'Free {_bytes(ram_total - ram)}')
        if current.get('swap_total'):
            mem_extra_parts.append(f'Swap {_bytes(current.get("swap"))}/{_bytes(current.get("swap_total"))}')
        lines.append(metric_row('Memory', mem_pct, mem_detail, ' · '.join(mem_extra_parts)))

        disk, disk_total = current.get('disk'), current.get('disk_total')
        disk_pct = _percent(disk, disk_total)
        disk_detail = f'{_bytes(disk)} / {_bytes(disk_total)}'
        disk_extra = (f'Free {_bytes(disk_total - disk)}'
                      if disk is not None and disk_total is not None and disk_total >= disk else '')
        lines.append(metric_row('Disk', disk_pct, disk_detail, disk_extra))

        net_left = f'↓ {_rate(current.get("net_in"))}   ↑ {_rate(current.get("net_out"))}'
        net_right = ''
        if current.get('net_total_down') is not None or current.get('net_total_up') is not None:
            net_right = f'Total ↓ {_bytes(current.get("net_total_down"))}  ↑ {_bytes(current.get("net_total_up"))}'
        if net_right and 7 + len(net_left) + 2 + len(net_right) <= width:
            pad = ' ' * (width - 7 - len(net_left) - len(net_right))
            lines.append(f'{DIM}{"Net":<7}{RESET}{net_left}{pad}{DIM}{net_right}{RESET}')
        else:
            lines.append(f'{DIM}{"Net":<7}{RESET}{net_left}')

        sys_parts = []
        if current.get('process') is not None:
            sys_parts.append(f'Procs {int(current["process"])}')
        if current.get('connections') is not None:
            udp = current.get('connections_udp')
            conn = f'{int(current["connections"])} TCP / {int(udp)} UDP' if udp is not None else f'{int(current["connections"])} TCP'
            sys_parts.append(f'Conn {conn}')
        if sys_parts:
            lines.append(f'{DIM}{"System":<7}{RESET}{DIM}{" · ".join(sys_parts)[:max(1, width - 7)]}{RESET}')

        lines.append(rule)
        lines.append(f'{DIM}History · Last {self.minutes}m{RESET}')
        if data.get('history_id') != self.selected or data.get('minutes') != self.minutes:
            lines.append(f'{DIM}Loading history…{RESET}')
        elif data.get('history_error') or not data.get('history'):
            msg = 'History unavailable' if data.get('history_error') else 'No samples in range'
            lines.append(f'{DIM}{msg}{RESET}')
        else:
            samples = data['history']
            for i, label in ((1, 'CPU'), (2, 'Memory')):
                vals = [row[i] for row in samples if row[i] is not None]
                average = sum(vals) / len(vals) if vals else None
                peak = max(vals, default=None)
                stats = f'avg {_pct(average)}  peak {_pct(peak)}'
                inline_w = width - 7 - len(stats) - 3
                if inline_w >= 8:
                    chart_w = min(max(self.minutes, 20), inline_w)
                    chart = _spark(samples, i, chart_w, self.minutes * 60, now)
                    ink = DIM if cached else rex_meter.color(peak)
                    pad = ' ' * max(2, width - 7 - chart_w - len(stats))
                    lines.append(f'{DIM}{label:<7}{RESET}{ink}{chart}{RESET}{pad}{DIM}{stats}{RESET}')
                else:
                    chart = _spark(samples, i, max(1, min(self.minutes, width - 8)), self.minutes * 60, now)
                    ink = DIM if cached else rex_meter.color(peak)
                    lines += [f'{DIM}{label:<7}{RESET}{ink}{chart}{RESET}', f'       {DIM}{stats}{RESET}']
        return lines

    def render(self, data, width, height):
        now = time.time()
        nodes = data.get('nodes', [])
        self._row_map = {}
        self._footer_row = max(0, height - 1)
        if not nodes:
            return ['Vitals', '', 'No Komari samples', '', 'r refresh   o Komari   q close'][:height]
        index = self._index(nodes)
        current = nodes[index]
        cached = bool(data.get('cached'))
        # Evaluate cached reports at the time the snapshot was taken. Distinguish
        # an old local snapshot from a node already missing at collection time.
        observed = data['updated_at'] if cached else now
        age = _duration(now - data['updated_at'])
        if cached:
            headline = f'Cached · {age} ago' if width >= 25 else f'Cached {age}'
        else:
            count = sum(not _state(n, now) for n in nodes)
            headline = f'{count}/{len(nodes)} reporting · {age} ago'
            if len(headline) + 8 > width:
                headline = f'{count}/{len(nodes)} reporting'
        header = 'Vitals' + headline.rjust(max(0, width - 6))
        rule = '\033[2m' + '─' * width + '\033[0m'
        lines = [f'\033[1m{header[:width]}\033[0m', rule]
        if self.expanded:
            lines += self._detail_lines(current, width, height, now, data)
            footer = 'enter/esc back   j/k host   tab range   o Komari   q close'
            if len(footer) > width:
                footer = 'enter/esc back · tab range · q close'
            out = [line if '\033' in line else line[:width] for line in lines[:max(0, height - 1)] + [f'\033[2m{footer}\033[0m']]
            self._footer_row = len(out) - 1
            return out
        else:
            capacity = max(1, height - 5)
            table = _overview(nodes, index, width, capacity, observed, cached)
            start = max(0, min(index - capacity // 2, len(nodes) - capacity))
            spaced = height >= 2 * len(nodes) + 8
            for i, row in enumerate(table):
                if spaced and i > 1:
                    lines.append('')
                if i >= 1 and start + (i - 1) < len(nodes):
                    self._row_map[len(lines)] = nodes[start + (i - 1)]['id']
                lines.append(row)
            footer = 'j/k/click select   enter detail   o Komari   r refresh   q close'
        stale = _state(current, observed)
        lines += [rule]
        if stale:
            lines += [f'{current["name"]} · {stale}', 'Last CPU ' + _pct(current['cpu']) + '   Last MEM ' + _pct(_percent(current['ram'], current['ram_total']))]
        else:
            uptime = ' · up ' + _duration(current['uptime']) if current['uptime'] is not None else ''
            memory = f'Memory  {_bytes(current["ram"])} / {_bytes(current["ram_total"])}'
            disk = f'Disk  {_bytes(current["disk"])} / {_bytes(current["disk_total"])}'
            net = f'↑ {_rate(current["net_out"])}'
            if self.expanded or width < 36:
                net = f'↓ {_rate(current["net_in"])}   ' + net
            else:
                net = 'Upload  ' + _rate(current['net_out'])
            title = current['name'] + uptime
            lines += [title + net.rjust(width - len(title))] if len(title + net) + 3 <= width else [title, net]
            lines += [memory + disk.rjust(width - len(memory))] if len(memory + disk) + 3 <= width else [memory, disk]
        if len(footer) > width:
            footer = 'j/k · enter detail · o · r · q'
        out = [line if '\033' in line else line[:width] for line in lines[:max(0, height-1)] + [footer]]
        self._footer_row = len(out) - 1
        return out
