"""爆款文案：本地快照收藏、账号隔离和按篇上下文；不调用供应商。"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient
import app.main as main
from assistant_fixture import configured_manager, context_from_response
from app.workspace import WorkspaceStore
from app.memory_store import format_memory_file
from app.tasks import LocalTaskStore, TaskRecord
from app.settings import AppSettings

class ReferenceCopyTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = WorkspaceStore(self.root/'workspace', self.root/'downloads')
        self.account = self.store.create_account('测试账号', 'douyin')['id']
        self.other = self.store.create_account('其他账号', 'douyin')['id']
        self.directory = self.root/'downloads'/'test-copy'
        self.directory.mkdir(parents=True)
        self.text = '这是原作者的真实经历。\n开头先讲具体场景。'
        (self.directory/'transcript.txt').write_text(self.text)
        self.tasks = LocalTaskStore(lambda: AppSettings())
        self.tasks._records['test-copy'] = TaskRecord(task_id='test-copy', share_text='https://v.douyin.com/example', phase='complete', directory=self.directory)
        self.record = self.store.create_breakdown(self.account, 'test-copy', 'https://v.douyin.com/example')
        self.store.rename_breakdown(self.record['id'], '参考标题')
        self.client = TestClient(main.app)
        manager_patch = patch.object(main, "_assistant_manager", return_value=configured_manager(self.store))
        manager_patch.start()
        self.addCleanup(manager_patch.stop)
        self.patches = [patch.object(main,'workspace_store',self.store),patch.object(main,'task_store',self.tasks)]
        for p in self.patches:p.start()
    def tearDown(self):
        for p in self.patches:p.stop()
        self.temp.cleanup()
    def collect(self, account=None):
        return self.client.post(f'/api/accounts/{account or self.account}/breakdowns/{self.record["id"]}/reference-copy')
    def test_collect_idempotent_snapshot_and_ownership(self):
        response=self.collect();self.assertEqual(response.status_code,200,response.text)
        item=response.json();self.assertEqual(item['category'],'reference_copy');self.assertEqual(item['content'],self.text)
        self.assertEqual(item['sourceBreakdownId'],self.record['id'])
        self.assertEqual(item['title'],'参考标题')
        folder = self.store._memory_library.account_directory(self.account)
        index = json.loads((folder / '.memory-index.json').read_text())
        self.assertTrue(all(value['title'] == '参考标题' for value in index['files'].values()))
        self.assertEqual(self.collect().json()['id'],item['id'])
        self.assertEqual(self.collect(self.other).status_code,404)
        self.store.delete_breakdown(self.record['id'])
        self.assertEqual(self.store.list_memories(self.account)['items'][0]['content'],self.text)
    def test_legacy_title_backfill_preserves_snapshot_and_edits(self):
        item = self.collect().json()
        self.store.set_memory_enabled(self.account, item['id'], False)
        folder = self.store._memory_library.account_directory(self.account)
        for name in ('.memory-index.json', '.memory-index.backup.json'):
            path = folder / name
            index = json.loads(path.read_text())
            for value in index['files'].values():
                value.pop('title', None)
            path.write_text(json.dumps(index))
        restored = self.store.list_memories(self.account)['items'][0]
        self.assertEqual(restored['title'], '参考标题')
        self.assertEqual(restored['id'], item['id'])
        self.assertEqual(restored['content'], self.text)
        self.assertFalse(restored['enabled'])
        self.store.update_memory(self.account, item['id'], {'title': '手动标题', 'content': '修改正文'})
        self.store.rename_breakdown(self.record['id'], '后来改名')
        current = self.store.list_memories(self.account)['items'][0]
        self.assertEqual(current['title'], '手动标题')
        self.assertEqual(current['content'], '修改正文')
        self.assertEqual(self.collect().json()['id'], item['id'])

    def test_backfill_does_not_read_another_accounts_source(self):
        item = self.store.create_memory(self.other, dict(category='reference_copy',
            content='另一个账号正文', source='breakdown', sourceBreakdownId=self.record['id']))
        folder = self.store._memory_library.account_directory(self.other)
        for name in ('.memory-index.json', '.memory-index.backup.json'):
            path = folder / name
            index = json.loads(path.read_text())
            for value in index['files'].values():
                value.pop('title', None)
            path.write_text(json.dumps(index))
        current = self.store.list_memories(self.other)['items'][0]
        self.assertEqual(current['title'], '另一个账号正文')
        self.assertEqual(current['id'], item['id'])

    def test_long_source_title_is_bounded_and_body_edit_keeps_title(self):
        self.store.rename_breakdown(self.record['id'], '长标题' * 40)
        item = self.collect().json()
        self.assertEqual(item['title'], ('长标题' * 40)[:80])
        response = self.client.put(f'/api/accounts/{self.account}/memories/{item["id"]}',
                                   json={'content': '新的正文'})
        self.assertEqual(response.status_code, 200)
        current = self.store.list_memories(self.account)['items'][0]
        self.assertEqual(current['title'], item['title'])
        self.assertEqual(current['content'], '新的正文')

    def test_missing_source_legacy_title_falls_back(self):
        item = self.collect().json()
        self.store.delete_breakdown(self.record['id'])
        folder = self.store._memory_library.account_directory(self.account)
        for name in ('.memory-index.json', '.memory-index.backup.json'):
            path = folder / name
            index = json.loads(path.read_text())
            for value in index['files'].values():
                value.pop('title', None)
            path.write_text(json.dumps(index))
        current = self.store.list_memories(self.account)['items'][0]
        self.assertEqual(current['id'], item['id'])
        self.assertTrue(current['title'])
        self.assertEqual(current['content'], self.text)

    def test_pending_and_long_content_rejected_without_truncation(self):
        self.tasks._records['test-copy'].phase='transcribing'
        self.assertEqual(self.collect().status_code,409)
        self.tasks._records['test-copy'].phase='complete'
        (self.directory/'transcript.txt').write_text('长'*4001)
        self.assertEqual(self.collect().status_code,400)
        self.assertEqual(self.store.list_memories(self.account)['items'],[])
    def test_selection_prompt_lifecycle_and_legacy_preserved(self):
        response=self.collect();self.assertEqual(response.status_code,200,response.text)
        item=response.json();mid=item['id']
        legacy=self.store.create_memory(self.account,dict(title='真实经历',category='experience',content='我的个人经历'))
        script=self.store.create_script_draft(self.account,{'topic':'AI工具'})
        self.store.save_memory_selections(script['id'],[legacy['id']])
        url=f'/api/scripts/{script["id"]}/memory-selections'
        saved=self.client.put(url,json={'referenceCopyIds':[mid]}).json()
        self.assertEqual(saved['experienceIds'],[legacy['id']]);self.assertEqual(saved['referenceCopyIds'],[mid])
        payload={'topic':'AI工具','referenceCopyIds':[mid]}
        preview=f'/api/accounts/{self.account}/writing-agent/preview'
        result=self.client.post(preview,json=payload)
        self.assertEqual(result.status_code,200,result.text)
        self.assertIn(json.dumps(self.text,ensure_ascii=False),result.json()['prompt']);self.assertIn('参考爆款文案',result.json()['prompt'])
        self.assertNotIn('本篇使用的个人经历',result.json()['prompt'])
        self.assertEqual(result.json()['applied']['referenceCopies'][0]['id'],mid)
        memurl=f'/api/accounts/{self.account}/memories/{mid}'
        self.assertEqual(self.client.put(memurl,json={'content':'编辑后的参考文案'}).status_code,200)
        self.assertEqual(self.collect().json()['id'],mid)
        self.client.patch(memurl,json={'enabled':False})
        self.assertEqual(self.client.post(preview,json=payload).status_code,409)
        self.assertEqual(self.client.delete(memurl).status_code,200)
        self.assertEqual(self.client.post(preview,json=payload).status_code,409)
        self.assertEqual(self.store.list_memories(self.account)['items'][0]['category'],'experience')
    def test_agent_entrypoints_share_selected_reference_context(self):
        item = self.collect().json()
        with patch('app.writing_assistants.open_assistant_uri') as opener:
            response = self.client.post(f'/api/accounts/{self.account}/writing-agent', json={'topic': 'AI工具', 'referenceCopyIds': [item['id']]})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn('参考爆款文案', context_from_response(self.store, response))
            script_id = response.json()['scriptId']
            self.assertEqual(self.store.get_memory_selections(script_id)['referenceCopyIds'], [item['id']])
            response = self.client.post(f'/api/scripts/{script_id}/writing-agent')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn(json.dumps(self.text, ensure_ascii=False), context_from_response(self.store, response))
        linked = self.store.create_link_script(self.account, 'test-copy')
        self.store.mark_link_script(linked['id'], 'ready')
        self.store.save_writing_structure(linked['id'], {'topic': 'AI工具', 'sections': [{'name': '开场', 'purpose': '抓注意', 'keyPoint': '具体场景'}]})
        self.store.save_memory_selections(linked['id'], [], [item['id']])
        with patch('app.writing_assistants.open_assistant_uri') as opener:
            response = self.client.post(f'/api/scripts/{linked["id"]}/writing-agent')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn('参考爆款文案', context_from_response(self.store, response))
        with patch.object(main, 'run_writing_generation_job', new_callable=AsyncMock) as worker:
            response = self.client.post(f'/api/scripts/{linked["id"]}/writing-generate', json={'node': 'content', 'prompt': '写口播稿'})
            self.assertEqual(response.status_code, 202, response.text)
            self.assertIn('参考爆款文案', '\n'.join(worker.call_args.kwargs['memory_preferences']))
        main._writing_generation_jobs.clear()

    def test_creation_update_preserves_omitted_selections(self):
        item = self.collect().json()
        script = self.store.create_script_draft(self.account, {'topic': '旧主题', 'referenceCopyIds': [item['id']], 'experienceIds': ['old-experience']})
        result = self.client.put(f'/api/scripts/{script["id"]}/creation', json={'topic': '新主题'})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.store.get_memory_selections(script['id']), {'referenceCopyIds': [item['id']], 'experienceIds': ['old-experience']})
        self.client.put(f'/api/scripts/{script["id"]}/creation', json={'topic': '新主题', 'referenceCopyIds': []})
        self.assertEqual(self.store.get_memory_selections(script['id'])['referenceCopyIds'], [])

    def test_missing_directory_and_oversized_external_edit_block(self):
        item = self.collect().json()
        path = self.root/'workspace'/'memories'/item['path']
        path.write_text(path.read_text().replace(self.text, '长'*4001))
        preview = self.client.post(f'/api/accounts/{self.account}/writing-agent/preview', json={'referenceCopyIds': [item['id']]})
        self.assertEqual(preview.status_code, 409)
        vault = self.root/'vault'; vault.mkdir()
        self.store.save_memory_settings(str(vault))
        vault.rename(self.root/'moved-vault')
        response = self.collect()
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["detail"]["code"], "memory_directory_unavailable")

    def test_foreign_selection_and_broken_file_block_generation(self):
        response=self.collect();self.assertEqual(response.status_code,200,response.text)
        item=response.json()
        payload={'referenceCopyIds':[item['id']]}
        self.assertEqual(self.client.post(f'/api/accounts/{self.other}/writing-agent/preview',json=payload).status_code,409)
        path=self.root/'workspace'/'memories'/item['path']
        path.write_text(format_memory_file(item).replace('category: reference_copy','category: invalid'))
        self.assertEqual(self.client.post(f'/api/accounts/{self.account}/writing-agent/preview',json=payload).status_code,409)

if __name__=='__main__':unittest.main()
