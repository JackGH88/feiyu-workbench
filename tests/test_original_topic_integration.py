from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from app.workspace import WorkspaceStore
from app import main
from app.text_service import TextServiceError


class OriginalTopicIntegrationTest(unittest.TestCase):
    def test_adoption_keeps_evidence_and_source_links_out_of_topic_content(self):
        source = {'id': '123', 'title': '原作品', 'authorName': '作者',
                  'shareUrl': 'https://www.douyin.com/video/123'}
        item = {'key': 'monitor:123', 'sourceWorkId': '123', 'sourceWork': source,
                'angle': '切入角度', 'reason': '推荐理由', 'evidence': '采集指标与判断依据'}
        payload = main.MonitorTopicRequest(accountId='a', title='选题', outline='用户大纲')
        fields = main._original_topic_fields(item, payload)
        self.assertEqual(fields['outline'], '用户大纲\n我的切入角度：切入角度\n推荐理由：推荐理由')
        self.assertEqual(fields['materials'], '')
        self.assertEqual(fields['sourceWork'], source)
        self.assertEqual(fields['sourceWorkIds'], ['123'])
        with TemporaryDirectory() as d:
            store = WorkspaceStore(Path(d) / 'workspace', Path(d) / 'downloads')
            account = store.create_account('A', 'douyin')['id']
            topic = store.create_topic(account, fields)
            script = store.create_script_from_topic(topic['id'])['script']
            self.assertNotIn(item['evidence'], script['content'])
            self.assertNotIn(source['shareUrl'], script['content'])

    def test_finalize_uses_full_source_title_and_rejects_foreign_source(self):
        title = '原始标题' * 45
        work = {'id': '123', 'title': title, 'shareUrl': 'https://www.douyin.com/video/123', 'metrics': {'likes': None}}
        raw = {'sourceWorkId': '123', 'title': '模型改写', 'reason': '理由', 'angle': '角度', 'references': ['123']}
        for finalize in (main._monitor_finalize_items, main._radar_finalize_items):
            item = finalize([raw], [work])[0]
            self.assertEqual(item['title'], title)
            self.assertEqual(item['sourceWork']['metrics']['likes'], None)
            self.assertEqual(item['schemaVersion'], 2)
            with self.assertRaises(TextServiceError):
                finalize([{**raw, 'sourceWorkId': 'foreign'}], [work])

    def test_cross_column_adoption_is_atomic_and_account_scoped(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            store = WorkspaceStore(root / 'workspace', root / 'downloads')
            a = store.create_account('A', 'douyin')['id']
            b = store.create_account('B', 'douyin')['id']
            fields = {'title': '标题', 'weekStart': '2026-10-12', 'category': 'daily', 'format': 'video',
                      'sourceRecommendationId': 'monitor:123', 'sourceWorkIds': ['123'],
                      'materials': 'https://www.douyin.com/video/123'}
            first = store.create_topic(a, fields)
            second = store.create_topic(a, {**fields, 'sourceRecommendationId': 'radar:123'})
            self.assertEqual(first['id'], second['id'])
            self.assertEqual(first['sourceWorkIds'], ['123'])
            third = store.create_topic(b, fields)
            self.assertNotEqual(first['id'], third['id'])
            self.assertEqual(store.find_topic_for_source(a, {'id': '123'})['id'], first['id'])

    def test_legacy_match_requires_real_link_not_similar_title(self):
        with TemporaryDirectory() as d:
            root = Path(d); store = WorkspaceStore(root / 'workspace', root / 'downloads')
            a = store.create_account('A', 'douyin')['id']
            fields = {'title': '相同标题', 'weekStart': '2026-10-12', 'category': 'daily', 'format': 'video'}
            store.create_topic(a, fields)
            self.assertIsNone(store.find_topic_for_source(a, {'id': '123', 'title': '相同标题'}))
            linked = store.create_topic(a, {**fields, 'materials': '参考：https://www.douyin.com/video/123?from=share'})
            self.assertEqual(store.find_topic_for_source(a, {'id': '123', 'shareUrl': 'https://www.iesdouyin.com/share/video/123/'})['id'], linked['id'])

    def test_short_url_and_long_original_are_adopted_without_duplicates(self):
        with TemporaryDirectory() as d:
            root = Path(d); store = WorkspaceStore(root / 'workspace', root / 'downloads')
            a = store.create_account('A', 'douyin')['id']
            base = {'title': '旧选题', 'weekStart': '2026-10-12', 'category': 'daily', 'format': 'video'}
            old = store.create_topic(a, {**base, 'materials': 'https://v.douyin.com/abc/'})
            adopted = store.create_topic(a, {**base, 'sourceRecommendationId': 'radar:123', 'sourceWorkIds': ['123'], 'sourceWork': {'shareUrl': 'https://v.douyin.com/abc/'}})
            self.assertEqual(adopted['id'], old['id'])
            long_title = '原始标题' * 70
            payload = main.MonitorTopicRequest(accountId=a, title=long_title)
            self.assertEqual(payload.title, long_title)
            self.assertEqual(main.RadarRecommendationTopicRequest(accountId=a, title=long_title).title, long_title)
            created = store.create_topic(a, {**base, 'title': long_title, 'sourceRecommendationId': 'radar:456', 'sourceWorkIds': ['456']})
            self.assertEqual(created['title'], long_title)

    def test_migration_completed_source_restore_does_not_require_backup(self):
        from unittest.mock import patch
        from app.monitor import MonitorStore
        from app.radar import RadarStore
        with TemporaryDirectory() as d:
            root = Path(d); workspace = WorkspaceStore(root, root / 'downloads')
            monitor, radar = MonitorStore(root), RadarStore(root)
            for store in (monitor, radar):
                store._write(store._read())
            with patch.object(main, 'workspace_store', workspace), patch.object(main, 'monitor_store', monitor), patch.object(main, 'radar_store', radar):
                main._migrate_original_recommendations()
                for store in (monitor, radar):
                    report = store.migrate_original_recommendations()
                    self.assertTrue(report['sourcesRestored'])
                    Path(report['backupPath']).unlink()
                main._migrate_original_recommendations()
