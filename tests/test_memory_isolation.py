"""Workspace directory boundaries and lossless legacy layout upgrades."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.memory_store import format_memory_file, MemoryLibrary, MemoryStoreError
from app.workspace import WorkspaceStore


class MemoryIsolationTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = WorkspaceStore(self.root / 'workspace', self.root / 'downloads')
        self.library = self.store._memory_library

    def test_create_and_reopen_backfill_empty_directories(self):
        a = self.store.create_account('甲', 'both')
        b = self.store.create_account('乙', 'both')
        directory = self.root / 'workspace' / 'memories'
        self.assertTrue((directory / a['id']).is_dir())
        self.assertTrue((directory / b['id']).is_dir())
        (directory / b['id']).rmdir()
        WorkspaceStore(self.root / 'workspace', self.root / 'downloads').list_accounts()
        self.assertTrue((directory / b['id']).is_dir())

    def test_failed_directory_creation_does_not_save_account(self):
        self.store.list_accounts()
        root = self.root / 'workspace' / 'memories'
        if root.exists():
            for child in root.iterdir():
                child.rmdir()
            root.rmdir()
        root.write_text('blocked')
        with self.assertRaises(MemoryStoreError):
            self.store.create_account('不能创建', 'both')
        self.assertNotIn('不能创建', [a['name'] for a in self.store.list_accounts()])

    def test_scan_stays_inside_owner_directory_and_checks_metadata(self):
        a = self.library.create_memory('a', content='A 偏好')
        b = self.library.create_memory('b', content='B 偏好')
        root = self.library.directory()
        # Legacy ownership metadata must still prevent cross-workspace import.
        (root / a['path']).write_text(format_memory_file(a))
        (root / a['path']).rename(root / 'b' / 'misplaced.md')
        (root / 'b' / 'broken.md').write_text('---\nmemoryFormat: 1\n---\n## 记忆内容\nbroken')
        self.assertEqual(self.library.read_entries('a', scope='content'), [])
        self.assertEqual(self.library.list_memories('a')['errors'], [])
        self.assertEqual([x['id'] for x in self.library.list_memories('b')['items']], [b['id']])
        with self.assertRaises(MemoryStoreError):
            self.library.update_memory('b', a['id'], content='wrong')

    def test_layout_upgrade_preserves_bytes_and_unknown_owner(self):
        a = self.store.create_account('甲', 'both')
        memory = self.library.create_memory(a['id'], content='旧正文')
        root = self.library.directory()
        original = root / memory['path']
        original.write_text(format_memory_file(memory))
        before = original.read_bytes()
        legacy = root / 'legacy.md'
        original.rename(legacy)
        unknown = self.library.create_memory('unknown-owner', content='不猜归属')
        reopened = WorkspaceStore(self.root / 'workspace', self.root / 'downloads')
        view = reopened.memory_settings_view(a['id'])
        self.assertFalse(legacy.exists())
        self.assertEqual(original.read_bytes(), before)
        self.assertTrue((root / unknown['path']).exists())
        self.assertTrue(view['migrationWarnings'])
        self.assertEqual(view['accountDirectory'], str(root / a['id']))
        self.assertEqual(len(reopened.list_memories(a['id'])['items']), 1)

    def test_switch_root_preserves_empty_directories_and_source(self):
        a = self.store.create_account('甲', 'both')
        b = self.store.create_account('乙', 'both')
        memory = self.store.create_memory(a['id'], {'content': '正文'})
        source = self.library.directory()
        target = self.root / 'target'
        target.mkdir()
        self.store.save_memory_settings(str(target))
        self.assertTrue((target / b['id']).is_dir())
        self.assertEqual((source / memory['path']).read_bytes(), (target / memory['path']).read_bytes())

    def test_duplicate_legacy_ids_are_left_untouched(self):
        a = self.store.create_account('甲', 'both')
        item = self.library.create_memory(a['id'], content='保留')
        root = self.library.directory()
        original = root / item['path']
        original.write_text(format_memory_file(item))
        old = root / 'old.md'
        original.rename(old)
        duplicate = root / 'duplicate.md'
        duplicate.write_bytes(old.read_bytes())
        reopened = WorkspaceStore(self.root / 'workspace', self.root / 'downloads')
        view = reopened.memory_settings_view(a['id'])
        self.assertTrue(old.exists())
        self.assertTrue(duplicate.exists())
        self.assertFalse(original.exists())
        self.assertTrue(view['migrationWarnings'])

    def test_root_conflict_keeps_configuration_and_original(self):
        a = self.store.create_account('甲', 'both')
        item = self.library.create_memory(a['id'], content='保留')
        source = self.library.directory()
        target = self.root / 'target'
        target.mkdir()
        collision = target / item['path']
        collision.parent.mkdir(parents=True)
        collision.write_text('普通笔记不能被覆盖')
        with self.assertRaises(MemoryStoreError):
            self.store.save_memory_settings(str(target))
        self.assertEqual(self.library.directory(), source)
        self.assertEqual(collision.read_text(), '普通笔记不能被覆盖')
        self.assertTrue((source / item['path']).exists())

    def test_symlink_cannot_import_other_workspace_memory(self):
        a = self.library.create_memory('a', content='A')
        b = self.library.create_memory('b', content='B')
        root = self.library.directory()
        (root / 'a' / 'external.md').symlink_to(root / b['path'])
        self.assertEqual([item['id'] for item in self.library.list_memories('a')['items']], [a['id']])


if __name__ == '__main__':
    unittest.main()
