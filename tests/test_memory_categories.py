import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import memory_index
from app.memory_store import MemoryLibrary, MemoryStoreError


class CategoryDirectoriesTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lib = MemoryLibrary(self.root, self.root / 'config.json')
        self.folder = self.lib.ensure_account_directory('a')

    def old_memory(self):
        item = self.lib.create_memory('a', content='保留我的语气。', enabled=False)
        path = self.lib._find('a', item['id'])[1]
        old = self.folder / '旧文件.md'
        path.rename(old)
        memory_index.record(self.folder, old, item)
        return item, old

    def test_new_and_existing_files_keep_identity(self):
        item, old = self.old_memory()
        body = old.read_bytes()
        for _ in range(2):
            result = self.lib.list_memories('a')['items']
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0]['id'], item['id'])
            self.assertFalse(result[0]['enabled'])
        self.assertFalse(old.exists())
        self.assertEqual((self.folder / '写作偏好' / old.name).read_bytes(), body)
        copy = self.lib.create_memory('a', category='reference_copy', content='参考正文')
        self.assertEqual(self.lib._find('a', copy['id'])[1].parent.name, '爆款文案')

    def test_unindexed_category_import_and_category_change(self):
        directory = self.folder / '爆款文案'
        directory.mkdir(exist_ok=True)
        (directory / '外部.md').write_text('外部正文')
        item = self.lib.list_memories('a')['items'][0]
        self.assertEqual(item['category'], 'reference_copy')
        self.assertEqual(item['scope'], 'content')
        self.lib.update_memory('a', item['id'], category='preference')
        self.assertEqual(self.lib._find('a', item['id'])[1].parent.name, '写作偏好')

    def test_conflict_keeps_both_files(self):
        item, old = self.old_memory()
        directory = self.folder / '写作偏好'
        directory.mkdir(exist_ok=True)
        target = directory / old.name
        target.write_text('不要覆盖')
        result = self.lib.list_memories('a')
        self.assertTrue(result['errors'])
        self.assertTrue(old.exists())
        self.assertEqual(target.read_text(), '不要覆盖')
        self.assertFalse(next(x for x in result['items'] if x['id'] == item['id'])['enabled'])

    def test_interrupted_move_recovers(self):
        item, old = self.old_memory()
        unlink = Path.unlink
        def fail_source(path, *args, **kwargs):
            if path == old:
                raise PermissionError('interrupted')
            return unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', fail_source):
            self.assertTrue(self.lib.list_memories('a')['errors'])
            self.assertEqual(len(self.lib.list_memories('a')['items']), 1)
            with self.assertRaises(MemoryStoreError):
                self.lib.delete_memory('a', item['id'])
        result = self.lib.list_memories('a')
        self.assertEqual([x['id'] for x in result['items']], [item['id']])
        self.assertFalse(result['items'][0]['enabled'])
        self.assertFalse(old.exists())
        index = json.loads((self.folder / memory_index.INDEX).read_text())
        self.assertFalse(index.get('pendingMoves'))

    def test_symlink_directory_never_written(self):
        item, old = self.old_memory()
        directory = self.folder / '写作偏好'
        if directory.exists():
            directory.rmdir()
        outside = self.root / 'outside'
        outside.mkdir()
        directory.symlink_to(outside, target_is_directory=True)
        result = self.lib.list_memories('a')
        self.assertTrue(result['errors'])
        self.assertTrue(old.exists())
        self.assertEqual(list(outside.iterdir()), [])

    def test_index_category_wins_and_experience_stays_put(self):
        item = self.lib.create_memory('a', category='reference_copy', content='参考正文', enabled=False)
        path = self.lib._find('a', item['id'])[1]
        wrong = self.folder / '写作偏好' / path.name
        path.rename(wrong)
        result = self.lib.list_memories('a')['items'][0]
        self.assertEqual(result['category'], 'reference_copy')
        self.assertFalse(result['enabled'])
        self.assertTrue(path.exists())
        experience = self.lib.create_memory('a', category='experience', content='我的经历')
        original = self.lib._find('a', experience['id'])[1]
        self.lib.list_memories('a')
        self.assertEqual(original.parent, self.folder)
        self.assertTrue(original.exists())

    def test_recovery_after_unlink_before_index_commit(self):
        item, old = self.old_memory()
        save = memory_index.save
        def crash(root, data):
            if not old.exists():
                raise KeyboardInterrupt('simulated process exit')
            save(root, data)
        with patch.object(memory_index, 'save', crash):
            with self.assertRaises(KeyboardInterrupt):
                self.lib.list_memories('a')
        result = self.lib.list_memories('a')['items']
        self.assertEqual([x['id'] for x in result], [item['id']])
        self.assertFalse(result[0]['enabled'])

    def test_switch_directory_carries_both_categories(self):
        pref = self.lib.create_memory('a', content='偏好')
        copy = self.lib.create_memory('a', category='reference_copy', content='参考', enabled=False)
        target = self.root / 'new'
        target.mkdir()
        self.lib.save_account_settings('a', str(target), ['a'])
        items = self.lib.list_memories('a')['items']
        self.assertEqual({x['id'] for x in items}, {pref['id'], copy['id']})
        self.assertTrue((target / '写作偏好').is_dir())
        self.assertTrue((target / '爆款文案').is_dir())
        self.assertFalse(next(x for x in items if x['id'] == copy['id'])['enabled'])
