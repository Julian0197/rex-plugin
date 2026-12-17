import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins/tools'))
import host
import lens


class QueryTests(unittest.TestCase):
    def test_validate_before_launch_and_propagate_timeout(self):
        with patch.object(host, 'run', side_effect=subprocess.TimeoutExpired('rex', 8)) as run:
            for mode, bid in [('other', 'block:a'), ('lens', None), ('peek', 'block:a'),
                              ('lens', 'block:a\n'), ('lens', 'session:a')]:
                with self.assertRaises(ValueError):
                    host.query(mode, bid)
            run.assert_not_called()
            with self.assertRaises(subprocess.TimeoutExpired):
                host.query('lens', 'block:ab-cd')
            run.assert_called_once()
            argv = run.call_args.args[0]
            self.assertEqual(argv[1:4], ['do', '-s', 'block:ab-cd'])
            self.assertIn('bid=block:ab-cd', argv)
            self.assertEqual(run.call_args.kwargs['timeout'], 8)

    def test_lens_character_row_and_result_limits(self):
        for text, expected in [('old' + '界' * 262144, '界' * 262144),
                               ('old\r\n' + 'row\r\n' * 1000, '\n'.join(['row'] * 1000))]:
            with patch.object(host, 'block', return_value=dict(text=text, rows=1999)), \
                    patch.object(lens, 'scan', return_value=list(range(100))) as scan:
                self.assertEqual(host.query('lens', 'block:a'), list(range(80)))
                scan.assert_called_once_with(expected, None)

    @unittest.skipUnless(shutil.which('lua') or shutil.which('luajit'), 'requires Lua or LuaJIT')
    def test_batched_block_methods_and_snapshot_offsets(self):
        # Exercise the exact inline script with a fake Rex API, never a live pane.
        script = 'local function query()\n' + host._PANE_QUERY + r'''
end
local text, reads, legacy
rex = {session_id='session:a', args={bid='block:b', mode='lens'}}
function rex.call(method, p)
  assert(method == 'block.method' and p.session_id == 'session:a' and p.block_id == 'block:b')
  local a = p.args
  if p.method == 'process' then return {} end
  if p.method == 'pwd' then return {pwd='file:///tmp'} end
  if p.method == 'size' then return {rows=2} end
  if p.method == 'format' then
    assert(a.unwrap and a.trim and a.format == 'vt')
    if #text <= a.max_bytes then return {content=text} end
    local first = {id=7, content=text:sub(1, a.max_bytes)}
    if not legacy then first.total = #text end
    return first
  end
  assert(p.method == 'blob_read' and a.id == 7)
  table.insert(reads, a.offset)
  local data = text:sub(a.offset+1, a.offset+(legacy and 4096 or a.max_bytes))
  return {data=data, eof=(a.offset+#data == #text)}
end
text, reads = ('old\r\n'):rep(200000) .. 'one\r\ntwo', {}
local result = query()
assert(result.rows == 500 and result.pwd == 'file:///tmp' and result.text:sub(-8) == 'one\r\ntwo')
assert(#reads == 1 and reads[1] > 0)
text, reads = ('old\n'):rep(200000) .. 'first\n' .. ('界'):rep(30000), {}
assert(query().text:sub(-90006) == text:sub(-90006) and #reads == 2)
text, reads, legacy = ('line\n'):rep(10000), {}, true
assert(query().text == ('line\n'):rep(500) and #reads > 1)
'''
        subprocess.run([shutil.which('lua') or shutil.which('luajit'), '-'], input=script,
                       text=True, timeout=5, check=True)


class LensTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        home = patch.dict(os.environ, HOME=str(self.root))
        home.start()
        self.addCleanup(home.stop)
        self.rules = self.root / '.config/rex/lens-rules.json'
        self.rules.parent.mkdir(parents=True)

    def test_file_paths_and_file_uris_are_ignored(self):
        (self.root / 'src').mkdir()
        f = self.root / 'src/page.tsx'
        f.touch()
        link = '\x1b]8;id=abc;' + f.as_uri() + '\x1b\\打开文档\x1b]8;;\x1b\\'
        text = f'src/page.tsx:1:2\nFile "{f}", line 29\n{f.as_uri()}:3:1\n{link}'
        self.assertEqual(lens.scan(text, self.root), [])

    def test_mr_caption_keeps_target_even_without_osc_close_at_eol(self):
        url = 'https://code.example/org/repo/merge_requests/670?tab=diff#notes'
        row = f'• \x1b[4m\x1b]8;id=abc;{url}\x1b\\应用 MR !670 · \x1b[36mrelease → master\x1b[0m'
        refs = lens.scan(url + '\n' + row + '\n下一行', None)
        self.assertEqual(refs, [dict(kind='url', label='应用 MR !670 · release → master',
                                     detail='code.example/org/repo/merge_requests/670', value=url, icon='branch')])

    def test_link_icons(self):
        mr = 'https://example.org/org/repo/pull/12'
        web = 'https://example.org/docs'
        local = 'http://localhost:3000/app'
        refs = lens.scan(local + '\n' + web + '\n' + mr, None)
        self.assertEqual([(r['value'], r['icon']) for r in refs],
                         [(mr, 'branch'), (web, 'link'), (local, 'server')])

    def test_embedded_web_aliases_preview_and_validation(self):
        def link(url, caption):
            return f'\x1b]8;;{url}\x07{caption}\x1b]8;;\x07'
        local = 'http://localhost:5173/app?q=2#tab'
        url = 'https://example.org/docs'
        refs = lens.scan(link(local, '预览') + ' ' + link(url, 'https://other.example') + ' 说明', None)
        self.assertEqual([(r['kind'], r['label'], r['value']) for r in refs],
                         [('preview', '预览', local), ('url', url, url)])
        for target in ('https://user:pass@example.org', 'http://localhost:65536', 'javascript:alert(1)',
                       'https://example.org/a b', 'http://[broken', 'https://example.org/‮abc'):
            self.assertEqual(lens.scan(link(target, '打开'), None), [])
        self.assertEqual(lens.scan(link(url, ''), None), [])

    def test_vt_styling_does_not_break_visible_references(self):
        (self.root / 'app.py').touch()
        refs = lens.scan('app.\x1b[31mpy\x1b[0m:12\nhttp://local\x1b[1mhost:3000\x1b[0m', self.root)
        self.assertEqual([r['label'] for r in refs], ['http://localhost:3000'])

    def test_links_and_order(self):
        refs = lens.scan('https://example.org/pull/42\nlocalhost:3000/list?id=8#tab\n'
                         'https://example.org/pull/42\n[docs](https://example.org/wiki/a_(b)).', self.root)
        self.assertEqual([r['kind'] for r in refs], ['url', 'url', 'preview'])
        self.assertEqual(refs[0]['value'], 'https://example.org/wiki/a_(b)')
        self.assertIn('request', refs[1]['detail'])
        self.assertEqual(refs[2]['value'], 'http://localhost:3000/list?id=8#tab')
        for url in ('http://[::1]:8080', '127.0.0.1:3000', 'https://localhost:8080', '0.0.0.0:1234',
                    'Local:http://localhost:5173', 'localhost:5173/?next=https://example.org'):
            self.assertEqual(lens.scan(url, None)[0]['kind'], 'preview')
        self.assertEqual(lens.scan('https://user:pass@example.org localhost:65536 localhost:0 '
                                   'javascript:alert(1) http://[broken example.localhost:33', None), [])

    def test_config(self):
        self.rules.write_text(json.dumps([
            {'name': 'LogID', 'url': 'https://logs.example/?id={value}'},
            {'name': 'Ticket', 'pattern': r'ticket=(\S+)', 'url': 'https://example.org/{value}'},
            {'name': 'Broken', 'pattern': '('},
            {'name': 'Unsafe', 'pattern': 'abc', 'url': 'file:///{value}'},
        ]))
        refs = lens.scan('"log_id": "ABC123abc"\nticket=a&b/2', self.root)
        self.assertEqual([r['url'] for r in refs], ['https://example.org/a%26b%2F2',
                                                   'https://logs.example/?id=ABC123abc'])
        self.rules.write_text('broken')
        self.assertNotIn('url', lens.scan('LogID: 1234ABCD', self.root)[0])

    def test_local_git_only(self):
        repo = Path(__file__).resolve().parents[1]
        sha = subprocess.run(['git', '-C', str(repo), 'rev-parse', '--verify', 'HEAD'],
                             text=True, capture_output=True).stdout.strip()
        if not sha:
            self.skipTest('requires a local commit')
        refs = lens.scan(f'{sha}\ncommit {sha[:8]}\nhttps://example.org/{sha[:9]}', repo)
        self.assertEqual([r['kind'] for r in refs], ['url', 'commit'])
        self.assertEqual(refs[1]['value'], sha)
        self.assertEqual(refs[1]['label'], sha[:8])
        self.assertEqual(lens.scan(sha, self.root), [])


if __name__ == '__main__':
    unittest.main()
