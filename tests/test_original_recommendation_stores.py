import json
import tempfile
import unittest
from pathlib import Path

from app.monitor import MonitorStore, recommendation_key as monitor_key, normalize_douyin_aweme
from app.radar import RadarStore, recommendation_key as radar_key, normalize_search_work, normalize_low_fans_work


class OriginalRecommendationStoresTests(unittest.TestCase):
    def item(self):
        title = '完整原作品标题' * 40
        return {'schemaVersion': 2, 'sourceWorkId': '123', 'title': title,
                'sourceWork': {'id': '123', 'title': title, 'shareUrl': 'https://example.com/123'},
                'reason': 'reason', 'references': ['123']}

    def save(self, store, items):
        if isinstance(store, MonitorStore):
            return store.save_recommendation('a', items=items, window={}, inputs={}, schema_version=2)
        return store.save_recommendation('a', items, schema_version=2)

    def test_identity_snapshot_dismissal_and_adoption_survive_regeneration(self):
        for cls, key_fn in [(MonitorStore, monitor_key), (RadarStore, radar_key)]:
            with self.subTest(store=cls.__name__), tempfile.TemporaryDirectory() as temp:
                store = cls(Path(temp))
                first = self.item()
                view = self.save(store, [first])
                key = view['items'][0]['key']
                self.assertEqual(key_fn({**first, 'title': 'changed'}), key)
                mark = getattr(store, 'mark_recommendation_topic', None) or store.attach_recommendation_topic
                mark('a', key, 'topic-1')
                store.dismiss_recommendation('a', key)
                view = self.save(store, [first])
                self.assertEqual(view['items'][0]['topicId'], 'topic-1')
                self.assertTrue(view['items'][0]['dismissed'])
                self.assertEqual(view['items'][0]['sourceWork'], first['sourceWork'])
                self.assertFalse(store.restore_recommendation('a', key)['items'][0]['dismissed'])
                with self.assertRaises(ValueError):
                    self.save(store, [{'title': 'old direction'}])
                self.assertEqual(self.save(store, [])['schemaVersion'], 2)

    def test_migration_backup_is_idempotent_and_scoped(self):
        for cls in (MonitorStore, RadarStore):
            with self.subTest(store=cls.__name__), tempfile.TemporaryDirectory() as temp:
                store = cls(Path(temp))
                data = store._read()
                data['works'] = {'123': {'title': 'keep'}}
                data['usage'] = {'requests': 9}
                data['accounts']['a'] = {'follows': {'x': {}}, 'saves': {'123': {}},
                    'dismissed': {'old': {'title': 'old direction'}},
                    'recommendation': {'items': [{'key': 'old', 'title': 'old direction'}], 'dismissed': ['old'], 'analysis': {'old': True}},
                    'recommendationJob': {'status': 'pending', 'taskId': 'old-task', 'prepared': {'context': {}}}}
                store._write(data)
                original = store._path.read_bytes()
                report = store.migrate_original_recommendations()
                self.assertEqual(Path(report['backupPath']).read_bytes(), original)
                after = store._read()
                self.assertEqual(after['works'], data['works'])
                self.assertEqual(after['usage'], data['usage'])
                self.assertEqual(after['accounts']['a']['saves'], {'123': {}})
                view = store.get_recommendation('a')
                self.assertEqual(view['items'], [])
                self.assertEqual(view['message'], '推荐方式已升级，请更新建议')
                self.assertNotIn('prepared', after['accounts']['a']['recommendationJob'])
                self.save(store, [self.item()])
                self.assertFalse(store.migrate_original_recommendations()['migrated'])
                self.assertEqual(len(store.get_recommendation('a')['items']), 1)

    def test_monitor_rejects_legacy_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            store = MonitorStore(Path(temp))
            with self.assertRaises(ValueError):
                store.remember_recommendation_task('a', 'old-task', {'context': {}})
            store.set_recommendation_job('a', 'pending')
            store.remember_recommendation_task('a', 'new-task', {'schemaVersion': 2})
            self.assertEqual(store.recommendation_recovery('a')['taskId'], 'new-task')

    def test_ingestion_preserves_long_original_titles(self):
        title = "原作品完整标题" * 60
        raw = {"aweme_id": "123", "desc": title, "title": title}
        self.assertEqual(normalize_douyin_aweme(raw, blogger_id="b", discovered_at="")["title"], title)
        self.assertEqual(normalize_search_work(raw)["title"], title)
        self.assertEqual(normalize_low_fans_work({**raw, "awemeId": "123"})["title"], title)

    def test_migration_preserves_already_v2_records_and_jobs(self):
        for cls in (MonitorStore, RadarStore):
            with self.subTest(store=cls.__name__), tempfile.TemporaryDirectory() as temp:
                store = cls(Path(temp))
                self.save(store, [self.item()])
                before = store._read()["accounts"]["a"]
                store.migrate_original_recommendations()
                self.assertEqual(store._read()["accounts"]["a"], before)

    def test_archived_dismissal_can_be_restored_after_an_empty_batch(self):
        for cls in (MonitorStore, RadarStore):
            with self.subTest(store=cls.__name__), tempfile.TemporaryDirectory() as temp:
                store = cls(Path(temp))
                key = self.save(store, [self.item()])["items"][0]["key"]
                store.dismiss_recommendation("a", key)
                view = self.save(store, [])
                self.assertEqual(view["items"], [])
                self.assertEqual(view["dismissedItems"][0]["key"], key)
                view = store.restore_recommendation("a", key)
                self.assertEqual(view["items"], [])
                self.assertEqual(view["dismissedItems"], [])
                view = self.save(store, [self.item()])
                self.assertFalse(view["items"][0]["dismissed"])

    def test_radar_auxiliary_reference_snapshots_are_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            store = RadarStore(Path(temp))
            item = self.item()
            item["referenceSnapshots"] = [item["sourceWork"], {"id": "456", "title": "完整辅助标题"}]
            view = self.save(store, [item])
            self.assertEqual(view["items"][0]["references"], item["referenceSnapshots"])

    def test_migration_marks_today_skipped_without_losing_generation_date(self):
        for cls in (MonitorStore, RadarStore):
            with self.subTest(store=cls.__name__), tempfile.TemporaryDirectory() as temp:
                store = cls(Path(temp))
                data = store._read()
                data["accounts"]["a"] = {"recommendation": {"generatedAt": "2020-01-01T00:00:00Z"},
                    "recommendationJob": {"lastRunDay": "2020-01-01", "finishedAt": "2020-01-01T00:00:00Z"}}
                store._write(data)
                store.migrate_original_recommendations()
                self.assertEqual(store.get_recommendation("a")["generatedAt"], "2020-01-01T00:00:00Z")
                job = store._read()["accounts"]["a"]["recommendationJob"]
                self.assertEqual(job["status"], "skipped")
                self.assertEqual(job["previousLastRunDay"], "2020-01-01")
                self.assertNotEqual(job["lastRunDay"], "2020-01-01")
                if isinstance(store, RadarStore):
                    self.assertFalse(store.recommendation_due_today("a"))
