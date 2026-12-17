#!/usr/bin/env python3
"""Measure Lens and raw VT capture on a disposable Rex server with synthetic output."""
import argparse
import json
from pathlib import Path
import shutil
import statistics
import subprocess as sp
import sys
import tempfile
import time


HOST = Path(__file__).resolve().parents[1] / 'plugins/tools/host.py'
URL = 'https://example.org/test'
FIXTURE = r'''
import sys, time
sys.stdout.write(('\033[32m' + 'x' * 60 + '\033[0m\n') * int(sys.argv[1]))
sys.stdout.write('\033]8;;' + sys.argv[2] + '\033\\Open docs\033]8;;\033\\\n')
sys.stdout.flush()
time.sleep(90)
'''


def measure(rex, env, count, repeat):
    session = json.loads(rex('session', 'new', 'lens-bench', '--json', '--shell', 'none', '--',
                             sys.executable, '-I', '-c', FIXTURE, str(count), URL))
    try:
        bid = session['initial_windows'][0]['block_ids'][0]

        def capture():
            return rex('capture', '-s', bid, '-b', bid, '--unwrap', '--trim', '--format=vt')

        deadline = time.monotonic() + 10
        while b'Open docs' not in capture():
            if time.monotonic() >= deadline:
                raise RuntimeError('Synthetic output did not finish')
            time.sleep(0.05)

        scans, captures = [], []
        for _ in range(repeat):
            start = time.monotonic()
            size = len(capture())
            captures.append(1000 * (time.monotonic() - start))
            start = time.monotonic()
            output = sp.check_output([sys.executable, str(HOST), 'scan', 'This Mac', bid],
                                     env=env, timeout=12, stdin=sp.DEVNULL)
            scans.append(1000 * (time.monotonic() - start))
            if not any(r['value'] == URL and r['label'] == 'Open docs' for r in json.loads(output)):
                raise RuntimeError('Lens missed the embedded link')
        print(f'{count:>7} lines  {size:>9} VT bytes  Lens {statistics.median(scans):6.1f} ms  '
              f'capture {statistics.median(captures):6.1f} ms', flush=True)
    finally:
        rex('session', 'kill', session['session_id'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repeat', type=int, default=5, help='samples per median (default 5)')
    args = parser.parse_args()
    exe = shutil.which('rex')
    if not exe or args.repeat < 1:
        parser.error('Requires rex on PATH and a positive repeat count')
    with tempfile.TemporaryDirectory(dir='/tmp', prefix='lens-bench-') as tmp:
        socket = Path(tmp) / 'rex.sock'
        address = 'unix://' + str(socket)
        config = Path(tmp) / 'init.lua'
        config.touch()
        env = dict(HOME=tmp, PATH='/usr/bin:/bin', SHELL='/bin/sh', REX_SERVER=address,
                   REX_BIN=str(Path(exe).absolute()), PYTHONDONTWRITEBYTECODE='1')

        def rex(*args):
            return sp.check_output([exe, '--autostart=false', '-S', address, *args],
                                   env=env, timeout=10, stdin=sp.DEVNULL)

        server = sp.Popen([exe, 'server', 'run', '--listen', address, '--state-dir', tmp + '/state',
                           '--restore=false', '--config', str(config), '--log-level', 'error'],
                          env=env, stdin=sp.DEVNULL, stdout=sp.DEVNULL)
        try:
            deadline = time.monotonic() + 5
            while not socket.exists():
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError('Temporary Rex server failed to start')
                time.sleep(0.02)
            for count in (50, 5000, 50000):
                measure(rex, env, count, args.repeat)
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except sp.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == '__main__':
    main()
