"""End-to-end smoke test with an isolated Rex server and a synthetic agent."""
import json
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import time


BADGES = Path(__file__).resolve().parents[1] / 'plugins/status-badges'
AGENT = r'''
import json, os, pathlib, re, subprocess, sys, time
home = pathlib.Path.home()
helper = [sys.executable, '-I', str(home / '.local/share/rex-smart-titles/rex-title.py')]
def status(state):
    print('\033]7501;state=' + state + ':app=codex\033\\', flush=True)
print('\033]2;Native title\007', flush=True)
status('working')
try:
    hook = json.dumps({'hook_event_name':'SessionStart','session_id':'synthetic'})
    context = subprocess.check_output(helper + ['hook','codex'], input=hook, text=True)
    key = re.search('set codex ([a-f0-9]+)', context)[1]
    time.sleep(.5)
    subprocess.run(helper + ['set','codex',key,'优化登录流程','登录'], check=True)
    status('blocked')
    while not (home / 'next').exists(): time.sleep(.05)
    status('error')
except Exception as exc:
    (home / 'failure').write_text(str(exc))
time.sleep(30)
'''


def main(tmp):
    exe = shutil.which('rex')
    socket = tmp / 'rex.sock'
    address = 'unix://' + str(socket)
    config = tmp / '.config/rex/init.lua'
    config.parent.mkdir(parents=True)
    config.touch()
    (tmp / '.codex').mkdir()
    (tmp / '.codex/hooks.json').write_text('{"hooks":{}}')
    env = dict(HOME=str(tmp), PATH='/usr/bin:/bin', SHELL='/bin/sh', REX_SERVER=address, REX_BIN=exe)
    sp.run([sys.executable, '-I', str(BADGES / 'rex-title.py'), 'install'], env=env, check=True)
    cli = [exe, '--autostart=false', '-S', address]

    def rex(*args):
        return sp.check_output(cli + list(args), env=env, timeout=5, stdin=sp.DEVNULL)

    def expect(pane, tab):
        for _ in range(60):
            if (tmp / 'failure').exists():
                raise RuntimeError((tmp / 'failure').read_text())
            view = json.loads(rex('api', 'call', 'session.view', json.dumps({'session_id': sid})))
            win = view['windows'][0]
            labels = win['layers'][0]['blocks'][0]['label'], win['label']
            if labels == (pane, tab):
                print('PASS', labels)
                return
            time.sleep(.05)
        raise AssertionError((labels, pane, tab, list(tmp.rglob('v1~*'))))

    workers = [sp.Popen([exe, 'server', 'run', '--listen', address, '--state-dir', str(tmp / 'state'),
                         '--restore=false', '--config', str(config), '--log-level', 'error'],
                        env=env, stdin=sp.DEVNULL, stdout=sp.DEVNULL)]
    try:
        for _ in range(250):
            if socket.exists():
                break
            time.sleep(.02)
        session = json.loads(rex('session', 'new', 'fixture', '--json', '--shell', 'none', '--',
                                 sys.executable, '-I', '-c', AGENT))
        sid, bid = session['session_id'], session['initial_windows'][0]['block_ids'][0]
        workers.append(sp.Popen(cli + ['do', '--all', '--fail-fast', '--for', '4s', str(BADGES / 'status-badges.lua'),
                                       'shared_seen=true'], env=env, stdin=sp.DEVNULL))
        expect('优化登录流程', '优化登录流程 🟠')
        rex('api', 'call', 'session.set_block_label', json.dumps(dict(session_id=sid, block_id=bid, label='Manual')))
        (tmp / 'next').touch()
        expect('Manual', 'Manual 🔴')
        sessions = json.loads(rex('api', 'call', 'session.list', '{}'))
        assert sessions['sessions'][0]['label'] == 'fixture'
        assert workers[-1].wait(6) == 0
    finally:
        for proc in reversed(workers):
            proc.terminate()
            proc.wait(5)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir='/tmp', prefix='rex-title-') as directory:
        main(Path(directory))
