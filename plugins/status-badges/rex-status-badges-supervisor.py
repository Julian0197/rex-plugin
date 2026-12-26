#!/usr/bin/env python3
"""Multi-host supervisor for Rex status-badges.lua.

Watches the local Rex server and trusted remote hosts from `rex hosts --json`
(e.g. remote Linux servers), running one `rex do --all status-badges.lua` per host
with independent auto-reconnect backoff and periodic host discovery.

Usage:
  rex-status-badges-supervisor.py          # run supervisor (for LaunchAgent)
  rex-status-badges-supervisor.py --clean  # strip all status badges across all hosts
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

_here = Path(__file__).resolve().parent
_tools = _here / 'tools' if (_here / 'tools').is_dir() else _here.parent / 'tools'
sys.path.insert(0, str(_tools))
import rex_core

CONFIG = Path.home() / '.config/rex'
CACHE = Path.home() / '.cache/rex-tools'
LUA_SCRIPT = str(CONFIG / 'status-badges.lua')
SEEN_INTERVAL = 0.5

DISCOVER_INTERVAL = 60.0
BACKOFF_STEPS = (3.0, 10.0, 30.0)


def legacy_slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip().lower()).strip("_") or "host"


def slugify(name: str) -> str:
    base = legacy_slug(name)
    if name.isascii() and base != 'local' and len(base) <= 80:
        return base
    return base[:64] + '-' + hashlib.sha256(name.encode()).hexdigest()[:12]


def migrate_legacy_files(old: str, new: str) -> None:
    """Move only unambiguous v1 files, never overwrite an existing owner."""
    for directory, pattern in [(CONFIG, '.status-badges-labels-{}'), (CACHE, 'events-{}.json')]:
        source = directory / pattern.format(old)
        target = directory / pattern.format(new)
        try:
            if source.is_file() and not source.is_symlink() and not target.exists():
                source.rename(target)
        except OSError as exc:
            print(f'[supervisor] could not migrate {source.name}: {exc}', file=sys.stderr, flush=True)


def discover_hosts() -> list[tuple[str, str | None]]:
    """Keep local and legacy ASCII filenames. Resolve ties before filtering trust."""
    targets = [('local', None)]
    try:
        settings = rex_core.settings()
        allowed = settings['trusted_hosts'] if settings is not None else None
        skipped = set(settings.get('skip_badge_hosts') or []) if settings is not None else set()
        if allowed == []:
            return targets
        out = subprocess.check_output(
            [rex_core.binary('rex'), 'hosts', '--json'],
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True, timeout=5,
        )
        labels = {(item.get('host') or {}).get('label') for item in json.loads(out).get('hosts') or []}
        names = sorted(s for s in labels if isinstance(s, str) and s.strip() and s != 'This Mac')
        owners = Counter(map(legacy_slug, names))
        used = {'local'}
        for label in names:
            slug = slugify(label)
            if slug in used:
                slug += '-' + hashlib.sha256(label.encode()).hexdigest()[:12]
                while slug in used:
                    slug += '_'
            used.add(slug)
            if (allowed is None or label in allowed) and label not in skipped:
                targets.append((slug, label))
        for slug, label in targets[1:]:
            old = legacy_slug(label)
            if old not in used and owners[old] == 1 and len(old) <= 230:
                migrate_legacy_files(old, slug)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError, KeyError) as exc:
        print(f'[supervisor] host discovery failed: {exc}', file=sys.stderr, flush=True)
    return targets


def build_cmd(slug: str, server: str | None, clean: bool = False) -> list[str]:
    cmd = [rex_core.binary('rex')]
    if server:
        cmd.extend(["-S", server])
    cmd.extend(["do", "--all", LUA_SCRIPT, f"host={slug}"])
    if clean:
        cmd.append("clean=true")
    else:
        cmd.extend(['history=true', 'shared_seen=true'])
    return cmd


def refresh_seen() -> bool:
    """Consume one shared request. Never refresh the cache mtime on export failure."""
    try:
        (CACHE / 'seen.request').unlink()
    except FileNotFoundError:
        return False
    try:
        snapshot = subprocess.check_output(
            [sys.executable, str(CONFIG / 'bin/rex-read-seen.py')],
            stdin=subprocess.DEVNULL, timeout=3,
        )
        with tempfile.NamedTemporaryFile(dir=CACHE, delete=False) as tmp:
            try:
                tmp.write(snapshot)
                tmp.close()
                os.replace(tmp.name, CACHE / 'seen.tsv')
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f'[supervisor] receipt export failed: {exc}', file=sys.stderr, flush=True)
    return True


def clean_all_hosts() -> int:
    for slug, server in discover_hosts():
        name = server or "This Mac"
        try:
            r = subprocess.run(
                build_cmd(slug, server, clean=True),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=15,
            )
            msg = (r.stdout or r.stderr or "").strip()
            print(f"[{name}] {msg or ('ok' if r.returncode == 0 else f'exit {r.returncode}')}")
        except Exception as exc:
            print(f"[{name}] skipped: {exc}")
    return 0


def run_supervisor() -> int:
    stopping = False
    workers: dict[str, dict] = {}

    def handle_stop(signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)

    CACHE.mkdir(parents=True, mode=0o700, exist_ok=True)
    last_discover = -DISCOVER_INTERVAL
    next_seen = 0.0
    desired: dict[str, str | None] = {}

    while not stopping:
        now = time.monotonic()
        if now >= next_seen and (CACHE / 'seen.request').exists() and refresh_seen():
            next_seen = time.monotonic() + SEEN_INTERVAL

        # Periodically discover local + remote hosts
        if now - last_discover >= DISCOVER_INTERVAL:
            last_discover = now
            desired = dict(discover_hosts())
            # Stop workers for hosts that were removed
            for slug in list(workers.keys()):
                if slug not in desired or workers[slug]['server'] != desired[slug]:
                    proc = workers[slug].get("proc")
                    if proc and proc.poll() is None:
                        proc.terminate()
                    workers.pop(slug, None)

        # Ensure every desired host has a running worker (respecting backoff)
        for slug, server in desired.items():
            w = workers.setdefault(slug, {"server": server, "proc": None, "started_at": 0.0, "retry_at": 0.0, "fails": 0})
            w["server"] = server
            proc = w["proc"]
            if proc is not None:
                rc = proc.poll()
                if rc is None:
                    continue
                # Process exited; compute backoff
                uptime = now - w["started_at"]
                if uptime >= 60.0:
                    w["fails"] = 0
                else:
                    w["fails"] = min(w["fails"] + 1, len(BACKOFF_STEPS) - 1)
                delay = BACKOFF_STEPS[w["fails"]]
                w["proc"] = None
                w["retry_at"] = now + delay
                print(
                    f"[supervisor] {server or 'local'} exited (rc={rc}, uptime={uptime:.0f}s); retry in {delay:.0f}s",
                    flush=True,
                )

            if w["proc"] is None and now >= w["retry_at"]:
                try:
                    cmd = build_cmd(slug, server, clean=False)
                    w["proc"] = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
                    w["started_at"] = now
                    print(f"[supervisor] started watcher for {server or 'local'} (pid={w['proc'].pid})", flush=True)
                except Exception as exc:
                    w["fails"] = min(w["fails"] + 1, len(BACKOFF_STEPS) - 1)
                    w["retry_at"] = now + BACKOFF_STEPS[w["fails"]]
                    print(f"[supervisor] failed starting {server or 'local'}: {exc}", flush=True)

        time.sleep(0.2)

    # Graceful shutdown
    for w in workers.values():
        proc = w.get("proc")
        if proc and proc.poll() is None:
            proc.terminate()
    deadline = time.time() + 3.0
    for w in workers.values():
        proc = w.get("proc")
        if proc and proc.poll() is None:
            rem = max(0.1, deadline - time.time())
            try:
                proc.wait(timeout=rem)
            except subprocess.TimeoutExpired:
                proc.kill()
    return 0


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--clean":
        return clean_all_hosts()
    return run_supervisor()


if __name__ == "__main__":
    sys.exit(main())
