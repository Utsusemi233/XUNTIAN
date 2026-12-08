"""Local article projections: no fetches, credentials, client or pixel reads."""
from contextlib import redirect_stdout
from pathlib import Path
import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
from unittest.mock import patch

WORKSPACE = next(p for p in Path(__file__).resolve().parents if (p/'tools/prepare_wechat_actor_read.py').is_file())
SPEC = importlib.util.spec_from_file_location('_article_reader_under_test', WORKSPACE/'tools/prepare_wechat_actor_read.py')
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)


class ArticleReadTests(unittest.TestCase):
    def setUp(self):
        root = WORKSPACE/'private/tmp'; root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='article-reader-', dir=root)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.snapshot = self.root/'exports/wechat-fixture'
        (self.snapshot/'article_files').mkdir(parents=True)
        self.md = b'original normalized article; not a credential'
        self.body_sha = hashlib.sha256(self.md).hexdigest()
        self.html = ('<html><script>private-outside</script><div id="js_content" style="visibility:hidden">'
                     '<p>开头<a href="https://example.invalid/a(b)?token=[REDACTED]">标签</a>后文</p>'
                     '<div><p>嵌套正文</p></div><img src="https://example.invalid/private.jpg">'
                     '<script>hidden-script</script><style>hidden-style</style>'
                     '<p>末尾</p></div><p>outside-footer</p></html>')
        self.md_file = self.snapshot/'article_files/body.md'
        self.html_file = self.snapshot/'article_files/body.html'
        self.md_file.write_bytes(self.md)
        self.html_file.write_text(self.html, encoding='utf-8')
        self.entry = {'account_name': 'publisher', 'title': 'article', 'body_obtained': True,
                      'source_push_ts': 123, 'obtained_at': '2026-10-22T10:00:00+08:00',
                      'url': 'https://example.invalid/original?token=[REDACTED]',
                      'local_files': [self.asset(self.md_file), self.asset(self.html_file)]}
        self.index = self.snapshot/'articles.json'; self.write_index([self.entry])

    def asset(self, path):
        return {'path': path.relative_to(self.snapshot).as_posix(),
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}

    def write_index(self, entries):
        self.index.write_text(json.dumps(entries, ensure_ascii=False), encoding='utf-8')

    def packet(self):
        return M.prepare_article_read(self.snapshot, self.body_sha)

    def test_visible_text_keeps_labels_and_following_text_without_targets(self):
        before = [p.read_bytes() for p in (self.index, self.md_file, self.html_file)]
        packet = self.packet(); text = packet['visibleText']
        for word in ('开头', '标签', '后文', '嵌套正文', '末尾'): self.assertIn(word, text)
        for word in ('SIGNED_TARGET', 'SOURCE_TARGET', 'private-outside', 'hidden-script', 'hidden-style', 'outside-footer', 'https://'):
            self.assertNotIn(word, json.dumps(packet, ensure_ascii=False))
        self.assertEqual(packet['references']['imagesNotOpened'], 1)
        self.assertFalse(packet['semanticRead']); self.assertFalse(packet['pixelsRead'])
        self.assertEqual(packet['markdown']['sha256'], self.body_sha)
        self.assertEqual(before, [p.read_bytes() for p in (self.index, self.md_file, self.html_file)])

    def test_paired_markdown_or_html_hash_change_is_rejected(self):
        for path in (self.md_file, self.html_file):
            old = path.read_bytes(); path.write_bytes(old+b' changed')
            with self.subTest(path=path.name), self.assertRaisesRegex(ValueError, 'HASH'):
                self.packet()
            path.write_bytes(old)

    def test_file_reference_cannot_escape_article_directory(self):
        other = self.snapshot/'outside.html'; other.write_text(self.html, encoding='utf-8')
        self.entry['local_files'][1] = self.asset(other); self.write_index([self.entry])
        with self.assertRaisesRegex(ValueError, 'ARTICLE_FILE'):
            self.packet()

    def test_missing_ambiguous_and_unclosed_body_container_are_rejected(self):
        for html in ('<p>no body</p>', '<div id="js_content">one</div><div id="js_content">two</div>',
                     '<div id="js_content"><p>unclosed</p>'):
            self.html_file.write_text(html, encoding='utf-8')
            self.entry['local_files'][1] = self.asset(self.html_file); self.write_index([self.entry])
            with self.subTest(html=html), self.assertRaisesRegex(ValueError, 'ARTICLE_BODY'):
                self.packet()

    def test_duplicate_body_selection_or_unobtained_body_is_not_guessed(self):
        self.write_index([self.entry, dict(self.entry)])
        with self.assertRaisesRegex(ValueError, 'ONE_ARTICLE'): self.packet()
        self.entry['body_obtained'] = False; self.write_index([self.entry])
        with self.assertRaisesRegex(ValueError, 'OBTAINED'): self.packet()

    def test_raw_url_and_auth_shapes_inside_body_text_are_projected(self):
        fake = 'sk-'+'fixture_only_'+'0'*16
        self.html_file.write_text('<div id="js_content">说明'+fake+' https://example.invalid/secret 结束</div>', encoding='utf-8')
        self.entry['local_files'][1] = self.asset(self.html_file); self.write_index([self.entry])
        text = self.packet()['visibleText']
        self.assertNotIn(fake, text); self.assertNotIn('https://', text); self.assertIn('结束', text)

    def test_new_skills_auth_shapes_hidden_in_body_and_source_labels(self):
        fake='mkt_'+'fixture_only_'+'3'*16
        self.html_file.write_text('<div id="js_content">正文'+fake+' 结束</div>',encoding='utf-8')
        self.entry['local_files'][1]=self.asset(self.html_file)
        self.entry['title']='标题'+fake.upper()
        self.entry['account_name']='来源'+fake
        self.write_index([self.entry])
        original=[p.read_bytes() for p in (self.index,self.md_file,self.html_file)]
        packet=self.packet()
        serialized=json.dumps(packet,ensure_ascii=False)
        self.assertNotIn(fake,serialized)
        self.assertNotIn(fake.upper(),serialized)
        self.assertIn('正文[认证串已隐藏] 结束',packet['visibleText'])
        self.assertEqual(packet['article']['title'],'标题[认证串已隐藏]')
        self.assertEqual(packet['html']['sha256'],hashlib.sha256(original[2]).hexdigest())
        self.assertEqual(original,[p.read_bytes() for p in (self.index,self.md_file,self.html_file)])
        self.assertFalse(packet['semanticRead'])

    def test_existing_publisher_keeps_source_and_previous_output(self):
        packet = self.packet(); output = self.root/'article.json'
        M.write_packet(output, packet); before = output.read_bytes()
        with self.assertRaises(FileExistsError): M.write_packet(output, packet)
        self.assertEqual(before, output.read_bytes())
        with self.assertRaisesRegex(ValueError, 'SOURCE_EXPORT'):
            M.write_packet(self.snapshot/'derived.json', packet)

    def test_article_cli_uses_same_entry_without_group_or_dates(self):
        output = self.root/'cli-article.json'
        args = ['--snapshot', str(self.snapshot), '--article-body-sha256', self.body_sha, '--output', str(output)]
        with patch.object(M, 'SOURCE_HOME', self.snapshot.parent), redirect_stdout(io.StringIO()):
            self.assertEqual(M.main(args), 0)
            with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                M.main(args+['--group', 'yangshen', '--start', '2026-10-20'])
        self.assertFalse(json.loads(output.read_bytes())['semanticRead'])


if __name__ == '__main__': unittest.main(verbosity=2)
