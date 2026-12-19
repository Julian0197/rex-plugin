"""Keyboard-driven Rex cards. Mac owns the data and actions, even for remote panes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import re
import select
import shutil
import signal
import socket
import subprocess as sp
import sys
import tempfile
import termios
import threading
import time
import tty
import unicodedata

import host
import rex_meter
import rex_core
import vitals

# Only pass styles emitted by the cards, including the three fixed meter colors.
SGR = re.compile(r'(\033\[(?:0|1|2|22|33|36|39|1;36)m|' + '|'.join(map(re.escape, rex_meter.COLORS)) + ')')
HELP = ['j/k or ↑/↓    select', 'r             refresh', 'q / Esc       close', '?             return']


def clean(s):
    return ''.join(c if not unicodedata.category(c).startswith('C') else ' ' for c in str(s or ''))


def cell_width(c):
    return 0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in 'WF' else 1


def frame(lines, width, height, cols, rows):
    output = ['\033[2J\033[H']
    top = max(0, (rows - len(lines))//2)
    for i, line in enumerate(lines[:height]):
        output.append(f'\033[{top+i+1};{1+(cols-width)//2}H')
        remaining = width
        for j, span in enumerate(SGR.split(line)):
            if j % 2:
                output.append(span)
                continue
            for char in clean(span):
                remaining -= cell_width(char)
                if remaining < 0:
                    break
                output.append(char)
            if remaining < 0:
                break
        output.append('\033[0m')
    return ''.join(output).encode()


class Card:
    def __init__(self, mode, origin):
        self.vitals = True
        self.view = vitals.View(origin)
        self.cache = host.CACHE / 'vitals.json'
        self.data = vitals.cached_snapshot(self.cache)
        self.jobs = queue.Queue()
        self.pending = set()
        self.failed = set()
        self.interval = rex_core.settings().get('refresh_seconds', 5)
        self.next = 0
        self.note = ''
        self.help = False
        self.dirty = True
        self.top = 0

    def fetch(self, key, function, *args, **kwargs):
        if key in self.pending:
            return
        self.pending.add(key)
        def worker():
            try:
                self.jobs.put((key, function(*args, **kwargs)))
            except Exception:
                self.jobs.put((key, None))
        threading.Thread(target=worker, daemon=True).start()

    def tick(self):
        now = time.monotonic()
        if now >= self.next:
            self.next = now + self.interval
            req = self.view.request()
            self.fetch('Komari', vitals.snapshot, req['node_id'], req['minutes'], self.data)
            if not self.data:
                self.dirty = True
        while not self.jobs.empty():
            name, value = self.jobs.get()
            self.pending.discard(name)
            self.dirty = True
            if value is None:
                self.failed.add(name)
                if self.data:
                    self.data['cached'] = True
                continue
            self.failed.discard(name)
            previous, self.data = self.data, value
            req = self.view.request()
            if req['node_id'] and (req['node_id'], req['minutes']) != (value.get('history_id'), value.get('minutes')):
                self.next = 0
            try:
                fields = ('nodes', 'updated_at', 'inventory_at')
                if not self.cache.exists() or any(value[k] != previous.get(k) for k in fields):
                    rex_core.atomic_json(self.cache, {k: value[k] for k in fields})
            except OSError:
                pass

    def wait_timeout(self):
        # Poll more closely only while waiting for the first live sample.
        if self.pending and (not self.data or self.data.get('cached')):
            return .02
        return .12

    def key(self, key):
        self.dirty = True
        if isinstance(key, list) and len(key) == 3 and key[0] == 'click':
            _, _, row = key
            line_index = row - 1 - self.top
            if self.view.click(line_index, self.data):
                self.next = time.monotonic() + .12
            return True
        if key in ('q', '\x03'):
            return False
        if key == '\x1b':
            if self.help:
                self.help = False
                return True
            if self.view.expanded:
                self.view.expanded = False
                return True
            return False
        if key == '?' or self.help:
            self.help = not self.help
            return True
        self.note = ''
        try:
            if key == 'r':
                self.next = 0
            elif key == 'o':
                host.open_url(vitals.dashboard_url())
            elif self.view.key(key, self.data):
                self.next = time.monotonic() + .12
        except ValueError as e:
            self.note = str(e)[:72]
        except (OSError, KeyError, sp.SubprocessError):
            self.note = 'Host request failed · check connection and refresh'
        return True

    def draw(self, cols, rows):
        width, height = min(80, max(1, cols-2)), max(1, rows-1)
        if self.help:
            extra = ['Enter / Space  host detail & history', 'Click          select / open detail', 'Tab            15m / 1h', 'o              open Komari']
            lines = ['\033[1mShortcuts', *extra, *HELP]
        else:
            note = self.note or ('Unavailable · ' + ', '.join(sorted(self.failed)) if self.failed else '')
            if not note and self.pending and not self.data:
                note = 'Loading…'
            if self.pending and not self.data:
                lines = ['\033[1mVitals', '']
            else:
                lines = self.view.render(self.data, width, max(1, height-bool(note)))
            if note:
                lines.insert(1, '\033[33m' + clean(note))
        self.top = max(0, (rows - len(lines)) // 2)
        self.dirty = False
        return frame(lines, width, height, cols, rows)


def read_key(fd):
    raw = os.read(fd, 1)
    if raw == b'\x1b' and select.select([fd], [], [], .035)[0]:
        nxt = os.read(fd, 1)
        if nxt == b'[' and select.select([fd], [], [], .035)[0]:
            code = os.read(fd, 1)
            if code == b'<':
                seq = b''
                while len(seq) < 32 and select.select([fd], [], [], .035)[0]:
                    ch = os.read(fd, 1)
                    seq += ch
                    if ch in (b'M', b'm'):
                        break
                m = re.fullmatch(rb'(\d+);(\d+);(\d+)([Mm])', seq)
                if m and m.group(4) == b'M' and int(m.group(1)) == 0:
                    return ['click', int(m.group(2)), int(m.group(3))]
                return ''
            return {b'A': 'k', b'B': 'j', b'C': 'l', b'D': 'h'}.get(code, '')
        return ''
    return raw.decode('ascii', 'ignore') if raw else 'q'


def preview_frame(raw, cols, rows):
    """Render the Mac's last observation without reading the remote filesystem."""
    try:
        data = json.loads(raw)
        if not data['nodes'] or not -2 <= time.time() - data['updated_at'] < 86400:
            return None
        data['cached'] = True
        for i, node in enumerate(data['nodes']):
            node['id'] = str(i)
            node['name'] = vitals._name(node['name'])
            for key in ('time','cpu','ram','ram_total','disk','disk_total','net_in','net_out','uptime'):
                node[key] = vitals._number(node.get(key))
        width, height = min(80, max(1, cols-2)), max(1, rows-1)
        lines = vitals.View(data['origin']).render(data, width, height)
        lines[-1] = 'Connecting to Mac…   q close'
        return frame(lines, width, height, cols, rows)
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def terminal(mode, token=None):
    peer = socket.socket(socket.AF_UNIX) if token else None
    card = None if peer else Card(mode, host.LOCAL)
    old = termios.tcgetattr(0)
    last = None
    try:
        tty.setcbreak(0)
        os.write(1, b'\033[?1049h\033[?25l\033[?1000h\033[?1006h')
        if peer:
            preview = os.environ.pop('REX_VITALS_PREVIEW', '') if mode == 'vitals' else ''
            first = preview and preview_frame(preview, *shutil.get_terminal_size())
            os.write(1, first or 'Connecting to Mac…'.encode())
            deadline = time.monotonic() + 12
            while True:
                try:
                    peer.connect(str(host.CACHE / token))
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        os.write(1, b'\033[2J\033[HMac unavailable. Press q to close.')
                        select.select([0], [], [], 3)
                        return
                    if select.select([0], [], [], .05)[0] and read_key(0) in ('q', '\x1b', '\x03'):
                        return
            peer.sendall((json.dumps(os.environ.get('REX_BLOCK'))+'\n').encode())
        if card and card.vitals and card.data:
            last = shutil.get_terminal_size()
            os.write(1, card.draw(*last))
        while True:
            size = shutil.get_terminal_size()
            if size != last and peer:
                peer.sendall((json.dumps(list(size))+'\n').encode())
            if card:
                card.tick()
                if card.dirty or last != size:
                    os.write(1,card.draw(*size))
            last = size
            ready = select.select([0,peer] if peer else [0], [], [], card.wait_timeout() if card else .12)[0]
            if peer and peer in ready:
                output = peer.recv(65536)
                if not output:
                    break
                os.write(1,output)
            if 0 in ready:
                key = read_key(0)
                if not key:
                    continue
                if peer:
                    peer.sendall((json.dumps(key)+'\n').encode())
                    if key in ('q', '\x03'):
                        break
                elif not card.key(key):
                    break
    finally:
        if peer:
            peer.close()
        # Closing the Rex layer directly can disconnect the PTY before cleanup.
        try:
            termios.tcsetattr(0, termios.TCSADRAIN, old)
            os.write(1, b'\033[?1006l\033[?1000l\033[?25h\033[?1049l')
        except (termios.error, OSError):
            pass


def serve(mode, origin, sid, token):
    host.require_trusted(origin)
    # One private socket per invocation. No TCP port, RPC dispatch or credential on Linux.
    with tempfile.TemporaryDirectory(dir='/tmp',prefix='rx-') as tmp, socket.socket(socket.AF_UNIX) as server:
        path = tmp + '/ui'
        server.bind(path)
        server.listen(1)
        server.settimeout(14)
        tunnel = sp.Popen(host.rex(origin) + ['forward','new','-s',sid,'-R',
                          f'~/.cache/rex-tools/{token}:{path}'], stdin=sp.DEVNULL,
                          stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        card = None
        try:
            # Overlap the first Komari RPCs with the reverse forward and Linux startup.
            if mode == 'vitals':
                card = Card(mode, origin)
                card.tick()
            with server.accept()[0] as peer:
                peer.settimeout(4)
                card, buf, size = card or Card(mode, origin), b'', None
                while tunnel.poll() is None:
                    card.tick()
                    if size and card.dirty:
                        peer.sendall(card.draw(*size))
                    if not select.select([peer], [], [], card.wait_timeout())[0]:
                        continue
                    packet = peer.recv(4096)
                    if not packet:
                        break
                    buf += packet
                    if len(buf)>8192:
                        break
                    while b'\n' in buf:
                        line, buf = buf.split(b'\n',1)
                        event = json.loads(line)
                        if isinstance(event,list) and len(event)==2 and all(type(n)==int and 0<n<=8192 for n in event):
                            size = event
                            card.dirty = True
                        elif isinstance(event,list) and len(event)==3 and event[0]=='click' and all(type(n)==int and 0<n<=8192 for n in event[1:]):
                            card.key(event)
                        elif isinstance(event,str) and len(event)==1 and not card.key(event):
                            return
        finally:
            if tunnel.poll() is None:
                tunnel.terminate()
                tunnel.wait(timeout=5)


if __name__ == '__main__':
    host.CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        if sys.argv[1] == 'serve':
            serve(*sys.argv[2:])
        else:
            signal.signal(signal.SIGHUP, lambda *_: sys.exit(0))
            terminal(*sys.argv[1:])
    except (KeyboardInterrupt, BrokenPipeError, ConnectionResetError):
        pass
