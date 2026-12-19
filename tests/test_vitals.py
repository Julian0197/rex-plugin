import json
import os
import tempfile
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/tools'))
import vitals


class VitalsTests(unittest.TestCase):
    def setUp(self):
        self.now = vitals._timestamp('2026-12-16T14:35:00Z')
        self.client = vitals._Client('https://example.invalid', None, '')
        self.inventory = {'node1': {'uuid': 'node1', 'name': 'LinuxB', 'token': 'PRIVATE'},
                          'node2': {'uuid': 'node2', 'name': 'Mac', 'ipv4': 'PRIVATE', 'mem_total': 1024}}
        self.status = {'node2': {'online': True, 'cpu': 91, 'time': '2026-12-16T14:34:58.123456789Z',
                                'ram': 512, 'disk': 2000, 'disk_total': 4000, 'private': 'PRIVATE'}}
        self.records = [{'time': '2026-12-16T14:33:00Z', 'cpu': 76, 'ram': 256, 'client': 'PRIVATE'},
                        {'time': '2026-12-16T14:05:00Z', 'cpu': 65, 'ram': 1024}]
        self.client.rpc = lambda method, **kw: {'getNodes': self.inventory,
            'getNodesLatestStatus': self.status, 'getRecords': {'records': {'node2': self.records}}}[method]
        for mock in [patch.object(vitals, '_settings', return_value=()),
                     patch.object(vitals, '_client', return_value=self.client),
                     patch.object(vitals.time, 'time', return_value=self.now)]:
            mock.start()
            self.addCleanup(mock.stop)

    def test_history_cache_keys_and_expiry(self):
        with patch.object(self.client, 'rpc', wraps=self.client.rpc) as rpc, \
                patch.object(vitals.time, 'monotonic', return_value=100) as clock:
            first = self.client.history('node2', 15, 1024)
            self.assertEqual(first, self.client.history('node2', 15, 1024))
            self.assertEqual(rpc.call_count, 1)
            self.client.history('node2', 60, 1024)
            self.client.history('node1', 15, 1024)
            clock.return_value += 31
            self.client.history('node2', 15, 1024)
            self.assertEqual(rpc.call_count, 4)

    def test_cache_age_schema_and_config_change(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vitals, 'CONFIG', Path(tmp)/'config'), \
                patch.object(vitals, 'TUNNEL', Path(tmp)/'tunnel'):
            path = Path(tmp)/'snapshot'
            data = vitals.snapshot()
            for raw in ('{', '{}', json.dumps(dict(data, updated_at=self.now-86400)),
                        json.dumps(dict(data, updated_at=self.now+1)), json.dumps(dict(data, nodes=[{}]))):
                path.write_text(raw)
                self.assertEqual(vitals.cached_snapshot(path), {})
            path.write_text(json.dumps(data))
            self.assertTrue(vitals.cached_snapshot(path)['cached'])
            os.utime(path, (1, 1))
            vitals.CONFIG.touch()
            self.assertEqual(vitals.cached_snapshot(path), {})

    def test_inventory_seed_expires_without_renewal(self):
        cached = vitals.snapshot()
        for age in (300, 3600):
            client = vitals._Client('https://example.invalid', None, '')
            cached['inventory_at'] = self.now - age
            with patch.object(client, 'rpc', wraps=self.client.rpc) as rpc, \
                    patch.object(vitals.time, 'monotonic', return_value=100) as clock:
                client.seed_inventory(cached)
                client.nodes()
                if age == 300:
                    rpc.assert_called_once_with('getNodesLatestStatus', uuids=['node2', 'node1'])
                    self.assertEqual(client.inventory_at, self.now - age)
                    clock.return_value += 5
                    client.nodes()
                self.assertEqual(rpc.call_args_list[-2].args, ('getNodes',))
                self.assertEqual(client.inventory_at, self.now)

    def test_remote_frame_uses_observation_time(self):
        import card
        data = dict(vitals.snapshot(), origin='This Mac')
        for node in data['nodes']:
            del node['id']
        with patch.object(vitals.time, 'time', return_value=self.now + 300):
            frame = card.preview_frame(json.dumps(data), 84, 24).decode()
            self.assertIn('Cached · 5m ago', frame)
            self.assertIn('91%', frame)
            self.assertIn('No report', frame)
            self.assertNotIn('reporting', frame)
            self.assertNotIn(vitals.rex_meter.RED, frame)
            self.assertIn('Connecting to Mac', frame)
            data['nodes'][0]['time'] -= 40
            self.assertIn(b'Stale', card.preview_frame(json.dumps(data), 84, 24))
            data['updated_at'] -= 86400
            self.assertIsNone(card.preview_frame(json.dumps(data), 84, 24))
            self.assertIsNone(card.preview_frame('{', 84, 24))

    def test_refresh_failure_keeps_cache_until_live_frame(self):
        import card
        with tempfile.TemporaryDirectory() as tmp, patch.object(card.host, 'CACHE', Path(tmp)):
            ui = card.Card('vitals', 'This Mac')
            ui.next = float('inf')
            ui.pending.add('Komari')
            self.assertEqual(ui.wait_timeout(), .02)
            self.assertIn(b'Loading', ui.draw(84, 24))
            ui.data = vitals.snapshot()
            ui.jobs.put(('Komari', None))
            ui.tick()
            failed = ui.draw(84, 24).decode()
            self.assertIn('Cached', failed)
            self.assertIn('Unavailable', failed)
            self.assertNotIn(vitals.rex_meter.RED, failed)
            ui.jobs.put(('Komari', vitals.snapshot('node2')))
            ui.tick()
            live = ui.draw(84, 24).decode()
            self.assertNotIn('Cached', live)
            self.assertIn(vitals.rex_meter.RED, live)
            self.assertEqual(ui.wait_timeout(), .12)
            self.assertEqual(set(json.loads(ui.cache.read_text())), {'updated_at', 'inventory_at', 'nodes'})

    def test_safe_payload_and_history(self):
        data = vitals.snapshot('node2')
        self.assertNotIn('PRIVATE', json.dumps(data))
        self.assertEqual([n['id'] for n in data['nodes']], ['node2', 'node1'])
        self.assertEqual(data['history'], [[self.now - 120, 76, 25]])
        self.assertEqual(len(vitals.snapshot('node2', 60)['history']), 2)
        self.assertNotIn('history', vitals.snapshot('other'))
        with self.assertRaises(ValueError):
            vitals.snapshot('node2', 99)

    def test_refresh_and_host_selection(self):
        view = vitals.View('Linux B')
        data = vitals.snapshot()
        overview = '\n'.join(view.render(data, 66, 24))
        self.assertIn('› LinuxB', overview)
        self.assertIn('No report', overview)
        self.assertIn('91%', overview)
        self.assertFalse(view.key('j', data))
        self.assertTrue(view.key(' ', data))
        self.assertEqual(view.request(), {'node_id': 'node2', 'minutes': 15})
        self.assertIn('peak 76%', '\n'.join(view.render(vitals.snapshot(**view.request()), 60, 20)))
        self.assertTrue(view.key('\t', data))
        self.assertEqual(view.request()['minutes'], 60)
        self.assertFalse(view.key(' ', data))
        self.assertIsNone(view.request()['node_id'])
        for width, height in [(36, 10), (52, 14), (64, 22)]:
            lines = view.render(data, width, height)
            self.assertLessEqual(len(lines), height)
            self.assertLessEqual(max(len(re.sub(r'\033\[[0-9;]*m', '', line)) for line in lines), width)

    def test_meters_stay_separate_and_numbers_survive_narrow_windows(self):
        def plain(text):
            return re.sub(r'\033\[[0-9;]*m', '', text)
        self.assertEqual(plain(vitals._meter(0, 6)), '······    0%')
        self.assertEqual(plain(vitals._meter(50, 6)), '▮▮▮···   50%')
        self.assertEqual(plain(vitals._meter(100, 6)), '▮▮▮▮▮▮ !100%')
        self.assertEqual(plain(vitals._meter(None, 6)).strip(), '—')
        view = vitals.View('Mac')
        data = vitals.snapshot()
        data['nodes'][0]['net_in'] = 2048
        for width in range(24, 81):
            for height in (9, 20):
                lines = list(map(plain, view.render(data, width, height)))
                self.assertLessEqual(max(map(len, lines)), width)
                self.assertLessEqual(len(lines), height)
                self.assertIn('91%', lines[3])
                self.assertEqual(lines[3].count('50%'), 2)
                self.assertNotRegex(lines[3], '[▀-▟]')
                if width >= 36:
                    self.assertTrue(lines[3].endswith('2.0K/s'))
                if width >= 60:
                    self.assertIn('Download', lines[2])
                    self.assertIn('▮', lines[3])
                if height == 20:
                    self.assertEqual(lines[4], '')
                self.assertIn('No report', '\n'.join(lines))
        data['nodes'][0]['time'] -= 42
        row = plain(view.render(data, 70, 20)[3])
        self.assertIn('Stale', row)
        self.assertNotIn('%', row)
        self.assertNotIn('▮', row)
        self.assertNotIn('/s', row)

    def test_status_colors_survive_terminal_rendering(self):
        import card
        from rex_meter import GREEN, AMBER, RED
        for pct, color, mark in ((79.9, GREEN, ' '), (80, AMBER, '▲'), (89.9, AMBER, '▲'), (90, RED, '!')):
            meter = vitals._meter(pct, 10)
            raw = card.frame([meter], 16, 1, 16, 1).decode()
            self.assertIn(color + '▮', raw)
            self.assertIn(mark, raw)
        self.assertNotIn('\033[38;2;1;2;3m', card.frame(['\033[38;2;1;2;3m'], 15, 1, 15, 1).decode())

    def test_stale_is_not_offline(self):
        node = vitals.snapshot()['nodes'][0]
        self.assertEqual(vitals._state(node, self.now), '')
        self.assertIn('Stale', vitals._state(node, self.now + 30))
        self.assertIn('No report', vitals._state(node, self.now + 120))
        self.assertIsNone(vitals._percent(1000, 0))
        self.assertIsNone(vitals._number(float('nan')))
        self.assertEqual(vitals._spark([[self.now, 0]], 1, 4, 60, self.now), '   ▁')

    def test_history_failure_preserves_overview(self):
        with patch.object(self.client, 'history', side_effect=OSError('PRIVATE')):
            data = vitals.snapshot('node2')
            self.assertTrue(data['history_error'])
            self.assertEqual(len(data['nodes']), 2)
            self.assertNotIn('PRIVATE', json.dumps(data))

    def test_detail_view_enter_click_and_dashboard_url(self):
        self.inventory['node2'].update(cpu_name='Apple M2 Pro', cpu_cores=12, os='macOS', arch='arm64', swap_total=8192)
        self.status['node2'].update(swap=2048, load=1.5, load5=2.0, load15=2.5, process=420,
                                    connections=120, connections_udp=30, net_in=1024, net_out=2048,
                                    net_total_down=1048576, net_total_up=2097152, uptime=7200)
        view = vitals.View('Mac')
        data = vitals.snapshot()
        view.render(data, 74, 22)
        # Click unselected host selects it; clicking again opens detail view.
        linux_row = next(r for r, nid in view._row_map.items() if nid == 'node1')
        self.assertFalse(view.click(linux_row, data))
        self.assertEqual(view.selected, 'node1')
        self.assertTrue(view.click(linux_row, data))
        self.assertTrue(view.expanded)
        # Enter closes detail view, then re-opens on Mac.
        self.assertFalse(view.key('\r', data))
        self.assertFalse(view.expanded)
        view.selected = 'node2'
        self.assertTrue(view.key('\r', data))
        detail = '\n'.join(re.sub(r'\033\[[0-9;]*m', '', line)
                           for line in view.render(vitals.snapshot(**view.request()), 74, 22))
        for expected in ('Apple M2 Pro', '12c', 'macOS', 'Load 1.50 / 2.00 / 2.50',
                         'Procs 420', 'Conn 120 TCP / 30 UDP', 'Swap 2.0K/8.0K', 'Total ↓'):
            self.assertIn(expected, detail)
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / 'komari.json'
            cfg.write_text(json.dumps({'dashboard_url': 'https://10.37.202.178:25774'}))
            with patch.object(vitals, 'CONFIG', cfg):
                self.assertEqual(vitals.dashboard_url(), 'https://10.37.202.178:25774/')


if __name__ == '__main__':
    unittest.main()
