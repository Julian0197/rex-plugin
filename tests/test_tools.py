import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/tools'))
import card
import host


class CardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        cache = patch.object(host, 'CACHE', Path(temp.name))
        cache.start()
        self.addCleanup(cache.stop)

    def test_lens_capture_preserves_web_links_and_limits_rows(self):
        capture = 'https://old.example\n\x1b]8;id=1;https://new.example/docs\x07Read me\x1b]8;;\x07\n'
        reply = dict(cwd=str(host.CACHE), rows=1, text=capture)
        with patch.object(host, 'run', return_value=json.dumps(reply)) as run:
            refs = host.query('lens', 'block:a')
            run.assert_called_once()
            self.assertEqual([r['value'] for r in refs], ['https://new.example/docs'])

    def test_preview_only_loopback_preserves_path(self):
        with patch.object(host, 'forward', return_value='127.0.0.1:54321') as forward:
            url = host.preview('CN','s','http://localhost:3000/test?x=1#section')
            self.assertEqual(url,'http://127.0.0.1:54321/test?x=1#section')
            forward.assert_called_once_with('CN','s',3000,'127.0.0.1',False)
            for url in ['file:///tmp/test','https://example.com', 'http://attacker@localhost:80']:
                with self.assertRaises(ValueError):
                    host.preview('CN','s',url)

    def test_manual_forward_is_not_managed(self):
        manual = dict(direction='local',block_id='not-ours',state='active',listen='127.0.0.1:3333',connect='127.0.0.1:3000')
        with patch.object(host, 'run',return_value=json.dumps({'forwards':[manual]})) as call:
            with self.assertRaisesRegex(ValueError, 'No managed'):
                host.forward('CN','s',3000,close=True)
            self.assertEqual(call.call_count,1)

    def test_frame_styles_and_cell_clipping(self):
        line = 'A\033[36m━\033[39m订单X'
        out = card.frame([line], 6, 1, 6, 1).decode()
        self.assertIn(line[:-1], out)
        self.assertNotIn('X', out)
        out = card.frame(['\033[8mhidden\033]52;data\a\033[3J'], 40, 1, 40, 1)
        for bad in (b'\033[8m', b'\033]', b'\x07', b'\033[3J'):
            self.assertNotIn(bad, out)


if __name__=='__main__':
    unittest.main()
