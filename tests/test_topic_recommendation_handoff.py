import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from app.workspace import WorkspaceStore


class RecommendationHandoffTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        root = Path(self.temp.name)
        self.store = WorkspaceStore(root / 'workspace', root / 'downloads')
        self.account = self.store.create_account('A', 'both')['id']
        self.other = self.store.create_account('B', 'both')['id']
        self.hook = self.store.list_writing_assets(self.account)['hooks'][0]

    def tearDown(self):
        self.temp.cleanup()

    def topic(self, account=None, **extra):
        return self.store.create_topic(account or self.account, {
            'title': '推荐选题', 'sourceRecommendationId': 'recommendation-1',
            'sourceWorkIds': ['123'], 'sourceWork': {'id': '123', 'platform': 'douyin'},
            'hook': self.hook, 'hookId': self.hook['id'], **extra,
        })

    def test_content_topic_starts_without_hook_and_allows_user_choice(self):
        topic = self.topic(hook=None, hookId='')
        script = self.store.create_script_draft(self.account, {'topicId': topic['id']})
        self.assertFalse(script['creation']['hook'])
        self.assertFalse(script['creation']['topicHookSnapshot'])
        chosen = self.store.create_script_draft(self.account, {'topicId': topic['id'], 'hook': self.hook})
        self.assertEqual(chosen['creation']['hook']['id'], self.hook['id'])
        self.assertFalse(self.store.list_topics(self.account)['items'][0].get('hook'))

    def test_snapshot_immutable_and_current_hook_handoff(self):
        topic = self.topic()
        before = dict(topic['hook'])
        self.hook['content'] = '调用方修改'
        self.assertEqual(self.store.list_topics(self.account)['items'][0]['hook'], before)
        script = self.store.create_script_from_topic(topic['id'])['script']
        self.assertEqual(script['creation']['hook'], before)
        self.assertEqual(script['creation']['topicHookSnapshot'], before)

    def test_changed_library_keeps_generation_snapshot(self):
        topic = self.topic()
        self.store.update_account_writing_asset(self.account, self.hook['id'], {'content': '最新钩子'})
        script = self.store.create_script_draft(self.account, {'topicId': topic['id']})
        self.assertEqual(script['creation']['hook']['content'], '最新钩子')
        self.assertEqual(script['creation']['topicHookSnapshot'], topic['hook'])
        self.assertEqual(script['creation']['topicHookStatus'], 'changed')

    def test_removed_hook_is_historical_not_selected_even_with_stale_client(self):
        topic = self.topic()
        self.store.delete_account_writing_asset(self.account, self.hook['id'])
        self.assertEqual(self.store.list_topics(self.account)['items'][0]['hookAvailability'], 'historical')
        script = self.store.create_script_draft(self.account, {'topicId': topic['id'], 'hook': self.hook})
        self.assertEqual(script['creation']['hook'], {})
        self.assertEqual(script['creation']['topicHookSnapshot'], topic['hook'])
        self.assertEqual(script['creation']['topicHookStatus'], 'historical')

    def test_user_can_change_hook_without_rewriting_topic(self):
        topic = self.topic()
        replacement = self.store.list_writing_assets(self.account)['hooks'][1]
        script = self.store.create_script_draft(self.account, {'topicId': topic['id'], 'hook': replacement})
        self.assertEqual(script['creation']['hook']['id'], replacement['id'])
        self.assertEqual(self.store.list_topics(self.account)['items'][0]['hook'], topic['hook'])

    def test_atomic_dedup_scoped_by_account_and_platform(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            topics = list(pool.map(lambda _: self.topic(), range(8)))
        self.assertEqual(len({t['id'] for t in topics}), 1)
        self.assertNotEqual(self.topic(self.other)['id'], topics[0]['id'])
        other_platform = self.topic(sourceWork={'id': '123', 'platform': 'channels'})
        self.assertNotEqual(other_platform['id'], topics[0]['id'])
        regenerated = self.topic(hook={**self.hook, 'content': '重新生成的钩子'})
        self.assertEqual(regenerated['hook'], topics[0]['hook'])

    def test_cross_account_handoff_does_not_copy_or_link(self):
        topic = self.topic()
        script = self.store.create_script_draft(self.other, {'topicId': topic['id']})
        self.assertEqual(script['creation']['topicId'], "")
        self.assertEqual(script['creation']['topicHookSnapshot'], {})
        self.assertEqual(script['creation']['hook'], {})


if __name__ == '__main__':
    unittest.main()
