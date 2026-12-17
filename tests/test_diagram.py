import base64
import importlib.util
import io
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch


script = Path(__file__).resolve().parents[1] / 'plugins/diagram/rex-diagram.py'
spec = importlib.util.spec_from_file_location('rex_diagram', script)
diagram = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diagram)


class DiagramTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name) / 'cache'
        paths = patch.multiple(diagram, CACHE_DIR=self.cache, LAST_META=self.cache / 'last.json')
        paths.start()
        self.addCleanup(paths.stop)

    def test_prune_only_owned_outputs(self):
        self.cache.mkdir()
        for name in ('last.json', 'last.d2', 'unrelated.png', 'd2_abcdef123456.png'):
            (self.cache / name).write_bytes(b'data')
        (self.cache / 'mmd_abcdef123456.svg').symlink_to('last.d2')
        self.assertEqual(diagram.prune_cache(max_bytes=0), 1)
        self.assertFalse((self.cache / 'd2_abcdef123456.png').exists())
        self.assertEqual(len(list(self.cache.iterdir())), 4)

    def test_clipboard_detection(self):
        for text in ('{\n  "settings": {\n  }\n}', 'def f():\n    return {}', 'just text'):
            self.assertEqual(diagram.detect_kind(text), '')
        self.assertEqual(diagram.detect_kind('a -> b'), 'd2')
        self.assertEqual(diagram.detect_kind('组件: {\n  a -> b\n}'), 'd2')
        lang, src = diagram.strip_code_fences('```mermaid\nflowchart LR\nA --> B\n```')
        self.assertEqual(diagram.detect_kind(src, fence_lang=lang), 'mermaid')
        self.assertIn('A -> B', diagram.mermaid_flowchart_to_d2(src))
        self.assertIsNone(diagram.mermaid_flowchart_to_d2('sequenceDiagram\nA->>B: hello'))

    def test_extract_diagram_from_pane_text(self):
        sample = (
            'some log line\n'
            '```json\n{"a": {"b": 1}}\n```\n'
            '  ```d2\n'
            '  a -> b\n'
            '  ```\n'
            'later output:\n'
            '  │ ```mermaid\n'
            '  │ flowchart LR\n'
            '  │   A[Client] --> B[Server]\n'
            '  │ ```\n'
        )
        self.assertEqual(
            diagram.extract_diagram_from_text(sample),
            ('mermaid', 'flowchart LR\n  A[Client] --> B[Server]'),
        )
        self.assertIsNone(diagram.extract_diagram_from_text('```json\n{"x": 1}\n```\n'))

    def test_viewer_prefers_clipboard_then_pane_then_same_pane_last(self):
        diagram.save_last_meta('d2', 'old -> node', None, 'Old', block_id='block:other-pane')
        pane_out = 'Here is the flow:\n```d2\nnew -> node\n```\n'
        captured = []

        def fake_viewer(kind, src_text, src_path, title='Diagram', init_theme='', init_sketch=False):
            captured.append((kind, src_text, title))
            return 0

        # Empty clipboard & empty pane must NOT leak another pane's cached diagram
        with patch.object(diagram, 'read_clipboard', return_value=''), \
             patch.object(diagram, 'capture_pane_text', return_value='just ascii art'), \
             patch.object(diagram, 'run_viewer', side_effect=fake_viewer), \
             patch('sys.argv', ['rex-diagram.py', '--viewer', '--source-block', 'block:0123-abcd']):
            self.assertEqual(diagram.main(), 0)
        self.assertEqual(captured[-1], ('', None, 'Diagram'))

        # Same pane can still reopen its own cached diagram
        with patch.object(diagram, 'read_clipboard', return_value=''), \
             patch.object(diagram, 'capture_pane_text', return_value=''), \
             patch.object(diagram, 'run_viewer', side_effect=fake_viewer), \
             patch('sys.argv', ['rex-diagram.py', '--viewer', '--source-block', 'block:other-pane']):
            self.assertEqual(diagram.main(), 0)
        self.assertEqual(captured[-1], ('d2', 'old -> node', 'Old'))

        with patch.object(diagram, 'read_clipboard', return_value=''), \
             patch.object(diagram, 'capture_pane_text', return_value=pane_out), \
             patch.object(diagram, 'run_viewer', side_effect=fake_viewer), \
             patch('sys.argv', ['rex-diagram.py', '--viewer', '--source-block', 'block:0123-abcd']):
            self.assertEqual(diagram.main(), 0)
        self.assertEqual(captured[-1], ('d2', 'new -> node', 'Pane Diagram'))

        with patch.object(diagram, 'read_clipboard', return_value='clip -> node'), \
             patch.object(diagram, 'capture_pane_text', return_value=pane_out), \
             patch.object(diagram, 'run_viewer', side_effect=fake_viewer), \
             patch('sys.argv', ['rex-diagram.py', '--viewer', '--source-block', 'block:0123-abcd']):
            self.assertEqual(diagram.main(), 0)
        self.assertEqual(captured[-1], ('d2', 'clip -> node', 'Clipboard Diagram'))

    def test_last_source_round_trip(self):
        self.assertIsNone(diagram.load_last_meta())
        saved = diagram.save_last_meta('d2', 'a -> b', None, 'Example')
        meta = diagram.load_last_meta()
        self.assertEqual(Path(meta['src_path']), saved)
        self.assertEqual(saved.read_text(), 'a -> b')
        self.assertEqual(meta['title'], 'Example')

    def test_chunked_kitty_output(self):
        raw = bytes(range(256)) * 40
        path = self.cache.parent / 'payload.png'
        path.write_bytes(raw)
        with patch('sys.stdout', new_callable=io.StringIO) as out:
            diagram.emit_kitty_png(path, 25, 12)
        chunks = re.findall(r'\x1b_G([^;]+);([^\x1b]+)\x1b\\', out.getvalue())
        self.assertIn('c=25,r=12', chunks[0][0])
        self.assertTrue(all('m=1' in header for header, _ in chunks[:-1]))
        self.assertIn('m=0', chunks[-1][0])
        self.assertEqual(base64.b64decode(''.join(data for _, data in chunks)), raw)

    @unittest.skipUnless(shutil.which(diagram.D2_BIN) and diagram.RSVG_BIN, 'requires d2 and librsvg')
    def test_local_d2_and_mermaid_render(self):
        with patch.object(diagram, 'MMDC_BIN', None):
            for kind, src in [('d2', 'a -> b'), ('mermaid', 'graph LR\n A[Start] --> B[End]')]:
                svg, png = diagram.compile_to_png(kind, src, None, 'light')
                self.assertTrue(svg.is_file())
                self.assertEqual(png.read_bytes()[:8], b'\x89PNG\r\n\x1a\n')
                self.assertTrue(all(n > 0 for n in diagram.png_dimensions(png)))


if __name__ == '__main__':
    unittest.main()
