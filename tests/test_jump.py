"""Unit tests for cross-host tab & pane inventory helper (jump.py)."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/tools'))
import jump


class JumpTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name)
        patcher = patch.object(jump, 'CACHE', self.cache)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_sort_order_starred_status_and_local_first(self):
        inventories = [
            ('Home Mini', [
                {'id': 's-m', 'label': 'Mini', 'windows': [
                    {'id': 'w-err', 'label': '🔴 Broken', 'blocks': [{'id': 'b1', 'label': 'shell', 'kind': 'tiled'}]},
                    {'id': 'w-star-done', 'label': '✅ ⭐ Pinned Done', 'blocks': [{'id': 'b2', 'label': 'shell', 'kind': 'tiled'}]},
                ]},
            ]),
            ('This Mac', [
                {'id': 's-l', 'label': 'Local', 'windows': [
                    {'id': 'w-plain', 'label': 'Plain', 'blocks': [{'id': 'b3', 'label': 'shell', 'kind': 'tiled'}]},
                    {'id': 'w-done', 'label': '✅ Done', 'blocks': [{'id': 'b4', 'label': 'shell', 'kind': 'tiled'}]},
                    {'id': 'w-work', 'label': '⏳ Work', 'blocks': [{'id': 'b5', 'label': 'shell', 'kind': 'tiled'}]},
                    {'id': 'w-blk', 'label': '🟠 Wait', 'blocks': [{'id': 'b6', 'label': 'shell', 'kind': 'tiled'}]},
                    {'id': 'w-star-plain', 'label': '⭐ Pinned Plain', 'blocks': [{'id': 'b7', 'label': 'shell', 'kind': 'tiled'}]},
                ]},
            ]),
        ]
        items = jump.build_items(inventories)
        self.assertEqual(
            [i['title'] for i in items],
            ['✅ ⭐ Pinned Done', '⭐ Pinned Plain', '🔴 Broken', '🟠 Wait', '⏳ Work', '✅ Done', 'Plain'],
        )

    def test_single_multi_pane_and_overlay_filtering(self):
        inventories = [
            ('This Mac', [
                {'id': 'session:1', 'label': 'Dev', 'windows': [
                    {'id': 'window:11111111', 'label': 'Single', 'blocks': [
                        {'id': 'block:11111111', 'label': 'API Server', 'kind': 'tiled'},
                        {'id': 'block:u1', 'label': 'Usage', 'kind': 'floating'},
                        {'id': 'block:v1', 'label': 'Vitals', 'kind': 'floating'},
                        {'id': 'block:d1', 'label': 'Diagram: Auth', 'kind': 'floating'},
                    ]},
                    {'id': 'window:22222222', 'label': 'Split', 'blocks': [
                        {'id': 'block:aaaa1111', 'label': 'Frontend', 'kind': 'tiled'},
                        {'id': 'block:bbbb2222', 'label': 'shell', 'kind': 'tiled'},
                    ]},
                    {'id': 'window:33333333', 'label': 'Match', 'blocks': [
                        {'id': 'block:cccc3333', 'label': 'Match', 'kind': 'tiled'},
                    ]},
                ]},
            ]),
        ]
        items = jump.build_items(inventories)
        self.assertEqual(len(items), 4)
        self.assertEqual(items[0]['title'], 'Single')
        self.assertEqual(items[0]['subtitle'], 'Dev · API Server')
        self.assertEqual(items[0]['block_id'], 'block:11111111')
        self.assertEqual(items[1]['title'], 'Split › Frontend')
        self.assertEqual(items[1]['subtitle'], 'Dev')
        self.assertEqual(items[1]['block_id'], 'block:aaaa1111')
        self.assertEqual(items[2]['title'], 'Split › Pane #2')
        self.assertEqual(items[2]['block_id'], 'block:bbbb2222')
        self.assertEqual(items[3]['title'], 'Match')
        self.assertEqual(items[3]['subtitle'], 'Dev')

    def test_fresh_snapshot_avoids_remote_query_and_stale_falls_back(self):
        fresh_sessions = [{'id': 's1', 'label': 'FreshS', 'windows': [
            {'id': 'w1', 'label': 'FreshWin', 'blocks': [{'id': 'b1', 'label': 'shell', 'kind': 'tiled'}]},
        ]}]
        (self.cache / 'panes-home_mini.json').write_text(json.dumps({
            'ts': time.time(), 'sessions': fresh_sessions,
        }))
        (self.cache / 'panes-cn_devbox.json').write_text(json.dumps({
            'ts': time.time() - 300, 'sessions': [],
        }))

        queried = []

        def fake_query(label):
            queried.append(label)
            if label is None:
                return [{'id': 'sl', 'label': 'Loc', 'windows': [
                    {'id': 'wl', 'label': 'LocWin', 'blocks': []},
                ]}]
            if label == 'CN Devbox':
                return [{'id': 'sc', 'label': 'CN', 'windows': [
                    {'id': 'wc', 'label': 'CNWin', 'blocks': []},
                ]}]
            return []

        buf = io.StringIO()
        with patch.object(jump, 'discover_remote_hosts',
                          return_value=[('home_mini', 'Home Mini'), ('cn_devbox', 'CN Devbox'), ('sg_devbox', 'SG Devbox')]), \
             patch.object(jump, 'query_host', side_effect=fake_query), \
             redirect_stdout(buf):
            self.assertEqual(jump.cmd_list(), 0)

        self.assertNotIn('Home Mini', queried)
        self.assertIn(None, queried)
        self.assertIn('CN Devbox', queried)
        self.assertIn('SG Devbox', queried)
        titles = [item['title'] for item in json.loads(buf.getvalue())]
        self.assertEqual(titles, ['LocWin', 'FreshWin', 'CNWin'])

    def test_unreachable_remote_host_does_not_crash(self):
        with patch.object(jump.rex_core, 'binary', return_value='/mock/rex'), \
             patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired('rex', 4)):
            self.assertEqual(jump.query_host('Offline Box'), [])


if __name__ == '__main__':
    unittest.main()
