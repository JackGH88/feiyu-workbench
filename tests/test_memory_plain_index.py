import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from app.memory_store import MemoryLibrary, format_memory_file

class PlainIndexTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lib = MemoryLibrary(self.root, self.root / 'config.json')

    def test_body_only_and_rename_preserves_paused_state(self):
        item = self.lib.create_memory('a', content='片尾总结之后补一句关注引导。', enabled=False)
        folder = self.lib.account_directory('a')
        path = next(folder.rglob('*.md'))
        self.assertEqual(path.read_text().strip(), item['content'])
        index = json.loads((folder / '.memory-index.json').read_text())
        self.assertTrue(all('content' not in value and 'text' not in value for value in index['files'].values()))
        path.rename(folder / '改名.md')
        found = self.lib.list_memories('a')['items'][0]
        self.assertEqual(found['id'], item['id'])
        self.assertFalse(found['enabled'])

    def test_plain_import_and_lost_index(self):
        folder = self.lib.ensure_account_directory('a')
        (folder / '偏好.md').write_text('保持口语化。')
        found = self.lib.list_memories('a')['items'][0]
        self.assertEqual(found['content'], '保持口语化。')
        self.assertEqual(found['scope'], 'both')
        self.assertEqual(found['category'], 'preference')
        self.lib.set_enabled('a', found['id'], False)
        (folder / '.memory-index.json').unlink()
        recovered = self.lib.list_memories('a')
        self.assertFalse(recovered['items'][0]['enabled'])
        self.assertTrue(recovered['errors'])
        for path in folder.glob('.memory-index*'):
            path.unlink()
        recovered = self.lib.list_memories('a')
        self.assertEqual(recovered['items'][0]['content'], '保持口语化。')
        self.assertTrue(recovered['errors'])

    def test_legacy_conversion_preserves_identity_and_source(self):
        folder = self.lib.ensure_account_directory('a')
        old = dict(id='old-id', accountId='a', title='旧偏好', category='preference', scope='content', enabled=False,
                   source='manual', content='旧正文', evidence='用户要求', createdAt='2026-01-01', updatedAt='2026-01-01')
        path = folder / '旧偏好.md'
        path.write_text(format_memory_file(old))
        item = self.lib.list_memories('a')['items'][0]
        self.assertEqual(item['id'], 'old-id')
        self.assertFalse(item['enabled'])
        self.assertEqual(item['evidence'], '用户要求')
        self.assertEqual((folder / '写作偏好' / path.name).read_text().strip(), '旧正文')

    def test_ambiguous_rename_warns_and_does_not_enable(self):
        folder = self.lib.ensure_account_directory('a')
        a = self.lib.create_memory('a', title='a', content='相同正文', enabled=False)
        self.lib.create_memory('a', title='b', content='相同正文')
        for path in folder.rglob('*.md'):
            path.unlink()
        (folder / '无法匹配.md').write_text('相同正文')
        result = self.lib.list_memories('a')
        self.assertTrue(result['errors'])
        self.assertFalse(result['items'][0]['enabled'])

    def test_toggle_does_not_rewrite_body_and_move_keeps_index(self):
        item = self.lib.create_memory('a', content='正文', enabled=False)
        folder = self.lib.account_directory('a')
        path = next(folder.rglob('*.md'))
        path.write_text('正文\n\n')
        before = path.read_bytes()
        self.lib.set_enabled('a', item['id'], True)
        self.assertEqual(path.read_bytes(), before)
        self.lib.set_enabled('a', item['id'], False)
        target = self.root / 'new-folder'
        target.mkdir()
        self.lib.save_account_settings('a', str(target), ['a'])
        result = self.lib.list_memories('a')['items'][0]
        self.assertEqual(result['id'], item['id'])
        self.assertFalse(result['enabled'])
        self.assertTrue((target / '.memory-index.json').exists())

    def test_markdown_frontmatter_and_headings_remain_content(self):
        folder = self.lib.ensure_account_directory('a')
        text = '---\ntitle: ordinary\n---\n## 记忆内容\n保留格式'
        path = folder / '笔记.md'
        path.write_text(text)
        item = self.lib.list_memories('a')['items'][0]
        self.assertEqual(item['content'], text)
        self.assertEqual((folder / '写作偏好' / path.name).read_text(), text)
        self.assertEqual(self.lib.scan(folder)[0][0]['content'], text)

    def test_corrupt_primary_recovers_without_changing_pause(self):
        item = self.lib.create_memory('a', content='正文', enabled=False)
        folder = self.lib.account_directory('a')
        (folder / '.memory-index.json').write_bytes(b'\xff')
        result = self.lib.list_memories('a')
        self.assertEqual(result['items'][0]['id'], item['id'])
        self.assertFalse(result['items'][0]['enabled'])
        self.assertTrue(result['errors'])
        self.assertTrue(self.lib.list_memories('a')['errors'])
