from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/tools'))
import card
import host
import rex_core


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.conf = self.root / 'plugin-runtime.json'
        for mock in (patch.object(host, 'CACHE', self.root), patch.object(rex_core, 'CONFIG', self.conf)):
            mock.start()
            self.addCleanup(mock.stop)

    def test_local_only_blocks_sidecar_before_any_connection(self):
        with patch.object(rex_core.subprocess, 'check_output') as discover, patch.object(card.socket, 'socket') as sock:
            self.assertEqual(host.hosts(), {host.LOCAL:None})
            with self.assertRaises(ValueError):
                card.serve('vitals', 'unknown', 'session:1', 'token')
            with self.assertRaises(ValueError):
                host.source('unknown', 'lens', 'block:1', destination='untrusted')
            discover.assert_not_called()
            sock.assert_not_called()
