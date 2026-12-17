#!/usr/bin/env python3
"""Measure cached Vitals startup with a synthetic snapshot and no live credentials."""
import json
import os
from pathlib import Path
import pty
import select
import statistics
import subprocess
import sys
import tempfile
import time


def measure(home, script):
    master, slave = pty.openpty()
    start = time.monotonic()
    env = dict(HOME=home, PATH='/usr/bin:/bin:/opt/homebrew/bin', PYTHONDONTWRITEBYTECODE='1')
    with subprocess.Popen([sys.executable, script, 'vitals'], env=env, stdin=slave, stdout=slave, stderr=slave) as proc:
        try:
            buf = b''
            while b'host3' not in buf and time.monotonic() < start + 4 and select.select([master], [], [], 4)[0]:
                buf += os.read(master, 8192)
            if b'Cached' not in buf or b'host3' not in buf:
                raise RuntimeError('Incomplete first frame')
            elapsed = round(1000 * (time.monotonic() - start))
            os.write(master, b'q')
            deadline = time.monotonic() + 4
            while proc.poll() is None and time.monotonic() < deadline:
                if select.select([master], [], [], .05)[0]:
                    os.read(master, 8192)
            if proc.wait(timeout=1):
                raise RuntimeError('Card failed to exit')
            return elapsed
        finally:
            if proc.poll() is None:
                proc.terminate()
            os.close(master)
            os.close(slave)


def main():
    script = Path(__file__).resolve().parents[1] / 'plugins/tools/card.py'
    with tempfile.TemporaryDirectory() as home:
        cache = Path(home) / '.cache/rex-tools'
        cache.mkdir(parents=True)
        stamp = time.time() - 30
        node = dict(time=stamp, online=True, cpu=21, ram=30, ram_total=100, disk=45, disk_total=100,
                    net_in=2048, net_out=256, uptime=900)
        nodes = [dict(node, name=f'host{i}', id=str(i)) for i in range(4)]
        (cache / 'vitals.json').write_text(json.dumps(dict(updated_at=stamp, inventory_at=stamp, nodes=nodes)))
        samples = [measure(home, script) for _ in range(7)]
        print('Synthetic cached Vitals PTY (ms)', samples, 'median', statistics.median(samples))


if __name__ == '__main__':
    main()
