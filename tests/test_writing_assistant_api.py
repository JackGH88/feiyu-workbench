import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import app.main as main
from app.workspace import WorkspaceStore
from app.writing_assistants import AssistantManager, AssistantError
from assistant_fixture import configured_manager, context_from_response


class AssistantApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.store = WorkspaceStore(root / 'workspace', root / 'downloads')
        self.account = self.store.create_account('测试', 'douyin')['id']
        self.manager = configured_manager(self.store)
        for target, value in [('workspace_store', self.store), ('_assistant_manager', lambda: self.manager)]:
            p = patch.object(main, target, value); p.start(); self.addCleanup(p.stop)
        self.client = TestClient(main.app)

    def test_script_configuration_and_probe_leave_global_default_unchanged(self):
        response=self.client.post('/api/writing-assistants/configure',json={'agent':'workbuddy','selectDefault':False})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['selected'],'codex')
        with patch('app.writing_assistants.open_assistant_uri') as launch:
            probe=self.client.post('/api/writing-assistants/test?agent=workbuddy')
        self.assertEqual(probe.status_code,200,probe.text)
        self.assertEqual(launch.call_args.args[0],'workbuddy')
        self.assertEqual(self.manager.settings()['selected'],'codex')
        self.assertEqual(self.client.post('/api/writing-assistants/test?agent=unknown').status_code,422)
        changed=self.client.post('/api/writing-assistants/configure',json={'agent':'workbuddy'})
        self.assertEqual(changed.json()['selected'],'workbuddy')

    def test_unconfigured_launch_does_not_create_draft_preview_still_works(self):
        self.manager.config_path.unlink()
        url = f'/api/accounts/{self.account}/writing-agent'
        self.assertEqual(self.client.post(url, json={'topic':'测试'}).status_code,409)
        self.assertEqual(self.store.list_scripts(self.account), [])
        self.assertEqual(self.client.post(url+'/preview',json={'topic':'测试'}).status_code,200)

    def test_foreign_origin_and_remote_host_cannot_install(self):
        with patch.object(self.manager, 'configure') as configure:
            response = self.client.post('/api/writing-assistants/configure', json={'agent':'codex'}, headers={'Origin':'https://evil.example'})
            self.assertEqual(response.status_code,403)
            response = self.client.post('/api/writing-assistants/configure', json={'agent':'codex'}, headers={'Host':'evil.example'})
            self.assertEqual(response.status_code,403)
            configure.assert_not_called()

    def test_choose_is_local_and_returns_without_configuration(self):
        before = self.manager.config_path.read_bytes()
        with patch.object(self.manager, 'choose_app', return_value={'cancelled': True}) as choose:
            response = self.client.post('/api/writing-assistants/choose', json={'agent': 'codex'})
            self.assertEqual(response.json(), {'cancelled': True})
            choose.assert_called_once_with('codex')
        self.assertEqual(before, self.manager.config_path.read_bytes())
        with patch.object(self.manager, 'choose_app') as choose:
            for headers in [{'Origin': 'https://evil.example'}, {'Host': 'evil.example'}]:
                self.assertEqual(self.client.post('/api/writing-assistants/choose', json={'agent': 'codex'}, headers=headers).status_code, 403)
            choose.assert_not_called()
        with patch.object(self.manager, 'choose_app', side_effect=AssistantError('选错应用', 'assistant_choose_invalid', 400)):
            response = self.client.post('/api/writing-assistants/choose', json={'agent': 'codex'})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()['detail']['code'], 'assistant_choose_invalid')

    def test_failed_launch_retry_preserves_task_context_and_script(self):
        with patch('app.writing_assistants.open_assistant_uri', side_effect=AssistantError('启动失败')):
            response = self.client.post(f'/api/accounts/{self.account}/writing-agent',json={'topic':'原主题'})
        result=response.json();self.assertFalse(result['opened'])
        before=context_from_response(self.store,response)
        with patch('app.writing_assistants.open_assistant_uri') as launch:
            retry=self.client.post(f"/api/scripts/{result['scriptId']}/writing-agent/{result['taskId']}/retry")
        self.assertTrue(retry.json()['opened'],retry.text)
        self.assertEqual(len(self.store.list_scripts(self.account)),1)
        self.assertEqual(before,context_from_response(self.store,retry))
        self.assertEqual(launch.call_count,1)
        other=self.store.create_script_draft(self.account,{'topic':'另一个'})
        self.assertEqual(self.client.post(f"/api/scripts/{other['id']}/writing-agent/{result['taskId']}/retry").status_code,400)

    def test_descriptor_failure_retains_created_script_identity(self):
        with patch.object(self.store, 'create_writing_agent_task', side_effect=PermissionError('permission')):
            response=self.client.post(f'/api/accounts/{self.account}/writing-agent',json={'topic':'冻结主题'})
        result=response.json()
        self.assertEqual(response.status_code,200,response.text)
        self.assertFalse(result['opened'])
        self.assertFalse(result['retryable'])
        with patch('app.writing_assistants.open_assistant_uri'):
            retry=self.client.post(f'/api/accounts/{self.account}/writing-agent',json={'topic':'冻结主题','scriptId':result['scriptId']})
        self.assertTrue(retry.json()['opened'],retry.text)
        self.assertEqual(len(self.store.list_scripts(self.account)),1)

    def test_prepare_failure_can_retry_after_problem_is_fixed(self):
        with patch.object(self.manager, 'prepare', side_effect=OSError('permission')):
            response=self.client.post(f'/api/accounts/{self.account}/writing-agent',json={'topic':'冻结主题'})
        result=response.json()
        self.assertFalse(result['opened'])
        with patch('app.writing_assistants.open_assistant_uri'):
            retry=self.client.post(f"/api/scripts/{result['scriptId']}/writing-agent/{result['taskId']}/retry")
        self.assertEqual(retry.status_code,200,retry.text)
        self.assertTrue(retry.json()['opened'])
        self.assertIn('冻结主题',context_from_response(self.store,retry))
        self.assertEqual(len(self.store.list_scripts(self.account)),1)

    def test_probe_requires_token_and_full_tail_never_writes_script(self):
        with patch('app.writing_assistants.open_assistant_uri'):
            result=self.client.post('/api/writing-assistants/test').json()
        task=result['taskId']
        data=json.loads((self.manager.workspace/'assistant-probes'/f'{task}.json').read_text())
        url='/api/writing-agent-tasks/'+task
        self.assertEqual(self.client.post(url,json={'content':data['marker']}).status_code,403)
        headers={'X-Writing-Agent-Token':data['token']}
        self.assertEqual(self.client.post(url,headers=headers,json={'content':'truncated'}).status_code,400)
        self.assertEqual(self.client.post(url,headers=headers,json={'content':data['marker']}).status_code,200)
        self.assertEqual(self.store.list_scripts(self.account),[])
        self.assertTrue(self.manager.status()['items'][0]['verification']['returnedAt'])
        self.assertGreater(len((self.manager.workspace/'assistant-probes'/task/'context.md').read_text()),8000)

    def test_successful_writing_return_marks_assistant_verified(self):
        with patch('app.writing_assistants.open_assistant_uri'):
            response = self.client.post(f'/api/accounts/{self.account}/writing-agent', json={'topic': '回传验证'})
        result = response.json()
        self.assertTrue(result['opened'], response.text)
        descriptor = json.loads(self.store.writing_agent_descriptor_path(result['taskId']).read_text())
        returned = self.client.post('/api/writing-agent-tasks/' + result['taskId'],
                                    headers={'X-Writing-Agent-Token': descriptor['token']},
                                    json={'content': '定稿正文'})
        self.assertEqual(returned.status_code, 200, returned.text)
        item = next(item for item in self.manager.status()['items'] if item['id'] == 'codex')
        self.assertTrue(item['verification']['returnedAt'])
        self.assertEqual(item['verification']['source'], 'return')

    def test_large_reference_snapshot_retains_tail(self):
        marker='END-LONG-REFERENCE-9284'
        contents=['完整参考文案。'*400+str(i)+marker for i in range(4)]
        references=[self.store.create_memory(self.account,{'title':f'长参考{i}','category':'reference_copy','content':content}) for i,content in enumerate(contents)]
        with patch('app.writing_assistants.open_assistant_uri') as launch:
            response=self.client.post(f'/api/accounts/{self.account}/writing-agent',json={'topic':'长文测试','referenceCopyIds':[r['id'] for r in references]})
        self.assertTrue(response.json()['opened'], response.text)
        context=context_from_response(self.store,response)
        self.assertGreater(len(context),8000)
        for content in contents:
            self.assertIn(json.dumps(content,ensure_ascii=False),context)
        self.assertNotIn(marker,launch.call_args.args[1])
