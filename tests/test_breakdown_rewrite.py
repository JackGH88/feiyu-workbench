import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch, Mock

from fastapi.testclient import TestClient
import app.main as main
from app.workspace import WorkspaceStore
from app.writing_assistants import AssistantError
from assistant_fixture import configured_manager, context_from_response


class BreakdownRewriteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.store = WorkspaceStore(root / 'workspace', root / 'downloads')
        self.account = self.store.create_account('仿写测试', 'douyin')['id']
        self.record = self.store.create_breakdown(self.account, 'source-task')
        self.analysis = {'topic': '如何做好口播', 'audience': '创作者', 'hook': '痛点开场',
                         'sections': [{'name': '痛点', 'purpose': '共鸣', 'keyPoint': '没有人看'},
                                      {'name': '方法', 'purpose': '示范', 'keyPoint': '先说结果'}]}
        self.store.save_breakdown_analysis(self.record['id'], self.analysis)
        self.source = {'phase': 'complete', 'transcript': '原文内容。' * 2500 + '完整尾部标记', 'title': '口播技巧'}
        self.tasks = Mock()
        self.tasks.workspace.return_value = self.source
        self.manager = configured_manager(self.store)
        self.manager.configure('workbuddy', select_default=False)
        for name, value in [('workspace_store', self.store), ('task_store', self.tasks),
                            ('_assistant_manager', lambda: self.manager)]:
            patcher = patch.object(main, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(main.app)
        self.url = f"/api/accounts/{self.account}/breakdowns/{self.record['id']}/rewrite"
        self.payload = {'requirements': '换成餐饮行业', 'agentId': 'codex', 'requestId': str(uuid.uuid4())}

    def test_preview_is_read_only_and_long_source_is_complete(self):
        with patch('app.writing_assistants.open_assistant_uri') as launch:
            response = self.client.post(self.url + '/preview', json=self.payload)
        self.assertEqual(response.status_code, 200, response.text)
        prompt = response.json()['prompt']
        for text in ['完整尾部标记', '换成餐饮行业', '没有人看', '先说结果']:
            self.assertIn(text, prompt)
        self.assertEqual(self.store.list_scripts(self.account), [])
        launch.assert_not_called()

    def test_both_assistants_and_return_to_new_script(self):
        for agent in ['codex', 'workbuddy']:
            with self.subTest(agent=agent), patch('app.writing_assistants.open_assistant_uri') as launch:
                payload = {**self.payload, 'agentId': agent, 'requestId': str(uuid.uuid4())}
                response = self.client.post(self.url, json=payload)
                self.assertEqual(response.status_code, 200, response.text)
                result = response.json()
                self.assertTrue(result['opened'])
                self.assertEqual(launch.call_args.args[0], agent)
                self.assertIn('完整尾部标记', context_from_response(self.store, response))
                self.assertNotIn('完整尾部标记', launch.call_args.args[1])
                descriptor = json.loads(self.store.writing_agent_descriptor_path(result['taskId']).read_text())
                returned = self.client.post('/api/writing-agent-tasks/' + result['taskId'],
                    headers={'X-Writing-Agent-Token': descriptor['token']}, json={'content': '新的定稿'})
                self.assertEqual(returned.status_code, 200, returned.text)
                self.assertEqual(self.store.get_script(result['scriptId'])['content'], '新的定稿')
                self.assertEqual(self.store.get_breakdown(self.record['id'])['analysis'], self.analysis)

    def test_retry_and_lost_response_reuse_one_script(self):
        with patch('app.writing_assistants.open_assistant_uri', side_effect=AssistantError('启动失败')):
            first = self.client.post(self.url, json=self.payload)
        self.assertFalse(first.json()['opened'])
        with patch('app.writing_assistants.open_assistant_uri'):
            second = self.client.post(self.url, json=self.payload)
            third = self.client.post(self.url, json=self.payload)
        self.assertTrue(second.json()['opened'], second.text)
        self.assertEqual(first.json()['scriptId'], second.json()['scriptId'])
        self.assertEqual(second.json()['taskId'], third.json()['taskId'])
        self.assertEqual(len(self.store.list_scripts(self.account)), 1)
        changed = self.client.post(self.url, json={**self.payload, 'requirements': '修改要求'})
        self.assertEqual(changed.status_code, 409)

    def test_missing_sources_cross_account_and_external_origin_rejected(self):
        other = self.store.create_account('其他', 'douyin')['id']
        url = self.url.replace(self.account, other)
        self.assertEqual(self.client.post(url, json=self.payload).status_code, 404)
        self.assertEqual(self.client.post(self.url, json=self.payload, headers={'Origin': 'https://evil.example'}).status_code, 403)
        self.source['transcript'] = ''
        self.assertEqual(self.client.post(self.url, json=self.payload).status_code, 409)
        self.assertEqual(self.store.list_scripts(self.account), [])

    def test_unconfigured_and_pending_analysis_do_not_create_script(self):
        self.manager.config_path.unlink()
        self.assertEqual(self.client.post(self.url, json=self.payload).status_code, 409)
        self.assertEqual(self.store.list_scripts(self.account), [])
        self.assertEqual(self.client.post(self.url + '/preview', json=self.payload).status_code, 200)
        pending = self.store.create_breakdown(self.account, 'pending-task')
        url = self.url.replace(self.record['id'], pending['id'])
        self.assertEqual(self.client.post(url + '/preview', json=self.payload).status_code, 409)

    def test_account_profile_is_scoped_and_matches_preview_for_both_agents(self):
        self.store.save_account_positioning(self.account, '帮助餐饮门店提升复购\n主营会员运营服务', '社区餐饮店老板与店长')
        other = self.store.create_account('其他账号', 'douyin')['id']
        self.store.save_account_positioning(other, '其他账号的教育培训业务', '其他账号的学生受众')
        preview = self.client.post(self.url + '/preview', json=self.payload)
        self.assertEqual(preview.status_code, 200, preview.text)
        prompt = preview.json()['prompt']
        for text in ['## 当前账号定位', '帮助餐饮门店提升复购\n主营会员运营服务', '## 目标受众', '社区餐饮店老板与店长', '补充仿写要求优先']:
            self.assertIn(text, prompt)
        self.assertNotIn('其他账号的', prompt)
        for agent in ['codex', 'workbuddy']:
            with self.subTest(agent=agent), patch('app.writing_assistants.open_assistant_uri'):
                response = self.client.post(self.url, json={**self.payload, 'agentId': agent, 'requestId': str(uuid.uuid4())})
                self.assertTrue(response.json()['opened'], response.text)
                self.assertEqual(context_from_response(self.store, response), prompt)

    def test_unset_profile_is_explicit_and_does_not_send_placeholder_as_fact(self):
        response = self.client.post(self.url + '/preview', json={'requirements': ''})
        self.assertEqual(response.status_code, 200, response.text)
        prompt = response.json()['prompt']
        self.assertIn('## 当前账号定位\n未设置', prompt)
        self.assertIn('## 目标受众\n未设置', prompt)
        self.assertNotIn('【待完善】', prompt)
        self.assertIn('不得编造', prompt)
        self.store.save_account_positioning(self.account, '仅填写商业定位', '')
        prompt = self.client.post(self.url + '/preview', json=self.payload).json()['prompt']
        self.assertIn('仅填写商业定位', prompt)
        self.assertIn('## 目标受众\n未设置', prompt)
