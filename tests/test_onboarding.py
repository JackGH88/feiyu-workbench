import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch, Mock

from fastapi.testclient import TestClient
from app import main as m
from app.workspace import WorkspaceStore
from app.radar import RadarStore
from app.monitor import MonitorStore


class OnboardingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = WorkspaceStore(self.root / 'workspace', self.root / 'downloads')
        self.account = self.store.create_account('新账号', 'douyin')
        self.id = self.account['id']

    def tearDown(self):
        self.tmp.cleanup()

    def view(self, works=None):
        return self.store.onboarding_view(self.id, works or [])

    def test_new_legacy_and_platform_visibility(self):
        self.assertFalse(self.view()['collapsed'])
        path = self.root / 'workspace' / 'onboarding.json'
        path.unlink()
        self.assertFalse(self.view()['collapsed'])
        other = self.store.create_account('视频号', 'channels')
        self.assertTrue(self.store.onboarding_view(other['id'], [])['visible'])

    def test_create_api_without_platform_and_legacy_requests(self):
        with patch.object(m, 'workspace_store', self.store):
            client = TestClient(m.app)
            for stage in ('existing', 'new'):
                response = client.post('/api/accounts', json={'name': '跨平台工作台', 'onboardingStage': stage})
                self.assertEqual(response.status_code, 200, response.text)
                account = response.json()
                self.assertEqual(account['platform'], 'both')
                self.assertEqual(self.store.onboarding_view(account['id'], [])['stage'], stage)
                for platform in ('douyin', 'channels'):
                    self.assertEqual(self.store.validate_publish_platform(account['id'], platform)['id'], account['id'])
            response = client.post('/api/accounts', json={'name': '旧客户端', 'platform': 'channels'})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['platform'], 'channels')
            legacy = response.json()
            self.assertEqual(self.store.validate_publish_platform(legacy['id'], 'douyin')['id'], legacy['id'])

    def test_content_sources_require_both_for_current_account(self):
        radar = RadarStore(self.root / 'workspace')
        monitor = MonitorStore(self.root / 'workspace')
        review = Mock()
        review.list_works.return_value = []
        review.get_config.return_value = {'status': 'idle', 'running': False}
        self.store.save_account_positioning(self.id, '工具实操', '职场新人')
        other = self.store.create_account('另一个账号', 'both')['id']
        blogger = monitor.upsert_blogger({'secUserId': 'source-test', 'nickname': '对标博主'})
        monitor.follow(other, blogger['id'])
        radar.add_keyword(other, '其他账号关键词')
        with patch.object(m, 'workspace_store', self.store), patch.object(m, 'radar_store', radar), patch.object(m, 'monitor_store', monitor), patch.object(m, 'review_store', review):
            client = TestClient(m.app)
            url = f'/api/accounts/{self.id}/onboarding'
            def progress():
                response = client.get(url)
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()
            view = progress()
            self.assertEqual(view['currentStep'], 'sources')
            self.assertFalse(view['current']['hasKeywords'])
            self.assertFalse(view['current']['hasBloggers'])
            monitor.follow(self.id, blogger['id'])
            view = progress()
            self.assertTrue(view['current']['hasBloggers'])
            self.assertFalse(view['steps']['sources']['completed'])
            monitor.unfollow(self.id, blogger['id'])
            radar.add_keyword(self.id, 'AI 办公')
            view = progress()
            self.assertTrue(view['current']['hasKeywords'])
            self.assertFalse(view['steps']['sources']['completed'])
            self.assertEqual(view['currentStep'], 'sources')
            monitor.follow(self.id, blogger['id'])
            view = progress()
            self.assertTrue(view['steps']['sources']['completed'])
            self.assertEqual(view['currentStep'], 'creation')
            self.assertEqual(list(view['steps']), ['preparation', 'sources', 'creation', 'publication', 'review'])
            self.assertEqual(client.put(url, json={'steps': {'sources': True}}).status_code, 422)
            # Existing milestones and dismissal survive the new step and reload.
            self.store.save_onboarding(self.id, {'dismissed': True})
            self.assertTrue(progress()['dismissed'])
            self.assertTrue(self.store.onboarding_view(self.id, [])['steps']['sources']['completed'])

    def test_content_and_placeholders_do_not_fake_first_creation(self):
        script = self.store.create_blank_script(self.id, '空白')
        self.assertFalse(self.view()['steps']['creation']['completed'])
        seeded = {**script, 'content': '选题：标题\n一句话大纲：（未填写）\n准备素材：（未填写）'}
        self.store._write_json(self.store._script_path(script['id']), seeded)
        self.store._invalidate_script_cache()
        self.assertFalse(self.view()['steps']['creation']['completed'])
        self.store.save_blank_content(script['id'], '这是已保存的原创文稿。')
        self.assertTrue(self.view()['steps']['creation']['completed'])
        self.store.delete_script(script['id'])
        view = self.view()
        self.assertTrue(view['steps']['creation']['completed'])
        self.assertIsNone(view['targets']['scriptId'])

    def test_original_transcript_excluded_rewrite_included(self):
        script = self.store._create_script(account_id=self.id, title='参考视频', source='link', processing_status='ready', content='原始视频转写')
        self.assertFalse(self.view()['steps']['creation']['completed'])
        self.store.save_writing_content(script['id'], '保存的仿写稿')
        self.assertTrue(self.view()['steps']['creation']['completed'])

    def test_independent_historical_evidence_and_retained_milestones(self):
        works = [{'id': 'w1', 'platform': 'douyin', 'note': '下次展示结果', 'reviewedAt': '2026-10-06', 'scriptId': ''}]
        view = self.view(works)
        self.assertEqual(view['currentStep'], 'preparation')
        self.assertTrue(view['steps']['publication']['completed'])
        self.assertTrue(view['steps']['review']['completed'])
        self.store.save_account_positioning(self.id, '工具实操', '职场新人')
        self.assertTrue(self.view()['steps']['preparation']['completed'])
        self.store.save_account_positioning(self.id, '', '')
        view = self.view()
        self.assertTrue(view['steps']['preparation']['completed'])
        self.assertFalse(view['current']['profileReady'])
        self.assertTrue(view['steps']['review']['completed'])
        self.assertIsNone(view['targets']['workId'])

    def test_note_and_review_marker_both_required(self):
        for work in [{'id': 'w', 'note': '笔记'}, {'id': 'w', 'reviewedAt': 'today'}, {'id': 'w', 'platform': 'channels', 'note': '笔记', 'reviewedAt': 'today'}]:
            self.assertFalse(self.view([work])['steps']['review']['completed'])

    def test_saved_writing_draft_counts_without_applying_to_editor(self):
        script = self.store._create_script(account_id=self.id, title='仿写', source='link', processing_status='ready', content='原视频转写')
        self.store.save_writing_content(script['id'], '保存在创作模块中的原创稿')
        self.store.delete_script(script['id'])
        self.assertTrue(self.view()['steps']['creation']['completed'])

    def test_generated_content_is_remembered_before_any_home_read(self):
        script = self.store.create_blank_script(self.id, '原创')
        self.store.start_writing_generation(script['id'], 'job', 'content')
        self.store.complete_writing_generation(script['id'], 'job', node='content', content='已完成的原创稿')
        self.store.delete_script(script['id'])
        self.assertTrue(self.view()['steps']['creation']['completed'])

    def test_first_sync_override_does_not_modify_collection_config(self):
        with patch.object(m, 'workspace_store', self.store), patch.object(m, '_start_review_collection', return_value='started') as start:
            client = TestClient(m.app)
            response = client.post(f'/api/accounts/{self.id}/review/collect?scope=recent30')
            self.assertEqual(response.status_code, 200)
            start.assert_called_once_with(self.id, trigger='manual', scope_override='recent30')

    def test_progress_read_preserves_business_profile(self):
        path = self.store._account_profiles_path
        before = path.read_bytes() if path.exists() else None
        self.view()
        self.assertEqual(path.read_bytes() if path.exists() else None, before)

    def test_drafts_isolation_reload_and_delete(self):
        other = self.store.create_account('另一个', 'both')['id']
        self.store.save_onboarding(self.id, {'collapsed': True, 'dismissed': True, 'draft': {'offer': '产品'}, 'connectionSkipped': True})
        reopened = WorkspaceStore(self.root / 'workspace', self.root / 'downloads')
        self.assertEqual(reopened.onboarding_view(self.id, [])['draft']['offer'], '产品')
        self.assertEqual(reopened.onboarding_view(other, [])['draft']['offer'], '')
        self.assertTrue(reopened.onboarding_view(self.id, [])['dismissed'])
        self.assertFalse(reopened.onboarding_view(other, [])['dismissed'])
        self.store.delete_account(self.id)
        self.assertNotIn(self.id, json.loads((self.root / 'workspace' / 'onboarding.json').read_text())['accounts'])

    def test_api_rejects_client_completion_and_never_launches_external_services(self):
        publisher = Mock()
        review = Mock()
        review.list_works.return_value = []
        review.get_config.return_value = {'status': 'idle', 'running': False}
        with patch.object(m, 'workspace_store', self.store), patch.object(m, 'review_store', review), patch.object(m, 'publisher_service', publisher):
            client = TestClient(m.app)
            url = f'/api/accounts/{self.id}/onboarding'
            self.assertEqual(client.get(url).status_code, 200)
            self.assertEqual(client.put(url, json={'steps': {'creation': True}}).status_code, 422)
            self.assertEqual(client.put(url, json={'draft': {'offer': 'x' * 2001}}).status_code, 422)
            self.assertEqual(client.put(url, json={'collapsed': True, 'draft': {'offer': '工具'}}).status_code, 200)
            self.assertEqual(client.get(url).json()['draft']['offer'], '工具')
            publisher.check_login.assert_not_called()
            publisher.open_login.assert_not_called()


if __name__ == '__main__':
    unittest.main()
