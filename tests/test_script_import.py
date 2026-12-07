import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi.testclient import TestClient
import uvicorn
import app.main as main
from app.script_import import ScriptImporter, ImportFailure
from app.workspace import WorkspaceStore

CLIENT_PATH = Path(os.environ.get('FEIYU_TEST_SKILL_CLIENT') or Path(__file__).resolve().parents[1] / 'resources/feiyu-save-script/scripts/save_script.py')
spec = importlib.util.spec_from_file_location('save_script_client', CLIENT_PATH)
client_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client_module)


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = WorkspaceStore(self.root / 'workspace', self.root / 'downloads')
        self.a = self.store.create_account('同名账号', 'douyin')['id']
        self.b = self.store.create_account('同名账号', 'channels')['id']
        self.importer = ScriptImporter(self.store)
        self.body = {'workbenchId': self.importer.identity(), 'accountId': self.a,
                     'submissionId': 'request-1', 'title': '对话脚本',
                     'content': '中文首段🎬\n\n第二段。', 'forceNew': False}
        self.patcher = patch.object(main, 'workspace_store', self.store)
        self.patcher.start(); self.addCleanup(self.patcher.stop)
        self.client = TestClient(main.app)

    def save(self, **kw):
        return self.importer.save({**self.body, **kw})

    def test_api_and_persistence(self):
        info = self.client.get('/api/script-import/info').json()
        self.assertEqual(info['workbenchId'], self.body['workbenchId'])
        response = self.client.post('/api/script-import', json=self.body)
        self.assertEqual(response.status_code, 200, response.text)
        sid = response.json()['scriptId']
        fresh = WorkspaceStore(self.root / 'workspace', self.root / 'downloads')
        self.assertEqual(fresh.get_script(sid)['content'], self.body['content'])
        self.assertEqual(len(self.client.get(f'/api/accounts/{self.a}/scripts').json()['items']), 1)
        self.assertEqual(self.store.list_scripts(self.b), [])
        self.assertEqual(ScriptImporter(fresh).identity(), self.body['workbenchId'])

    def test_duplicate_retry_and_cross_agent(self):
        first = self.save()
        self.assertEqual(self.save()['scriptId'], first['scriptId'])
        again = self.save(submissionId='request-2', title='不同标题', content='  中文首段🎬\r\n\r\n第二段。\n')
        self.assertEqual(again['scriptId'], first['scriptId'])
        self.assertEqual(again['result'], 'reused')
        self.assertEqual(again['title'], self.body['title'])

    def test_existing_manual_script_is_reused(self):
        existing = self.store.create_blank_script(self.a, '手工标题')
        self.store.save_blank_content(existing['id'], self.body['content'])
        result = self.save()
        self.assertEqual(result['scriptId'], existing['id'])
        self.assertEqual(result['result'], 'reused')

    def test_force_copy_still_idempotent(self):
        first = self.save()
        second = self.save(submissionId='copy', forceNew=True)
        self.assertNotEqual(first['scriptId'], second['scriptId'])
        self.assertEqual(self.save(submissionId='copy', forceNew=True)['scriptId'], second['scriptId'])

    def test_account_isolation_and_current_content(self):
        first = self.save()
        other = self.save(accountId=self.b, submissionId='b')
        self.assertNotEqual(first['scriptId'], other['scriptId'])
        self.store.save_blank_content(first['scriptId'], '已经修改')
        self.assertNotEqual(self.save(submissionId='after-edit')['scriptId'], first['scriptId'])

    def test_deleted_does_not_recreate_on_retry(self):
        result = self.save()
        self.store.delete_script(result['scriptId'])
        with self.assertRaises(ImportFailure) as error:
            self.save()
        self.assertEqual(error.exception.code, 'script_deleted')
        self.assertEqual(self.store.list_scripts(self.a), [])
        self.assertNotEqual(self.save(submissionId='new-intent')['scriptId'], result['scriptId'])

    def test_conflicts_and_identity_guard(self):
        self.save()
        for changed in ({'content': '新正文'}, {'accountId': self.b}, {'forceNew': True}):
            with self.assertRaises(ImportFailure) as error:
                self.save(**changed)
            self.assertEqual(error.exception.code, 'submission_conflict')
        with self.assertRaises(ImportFailure) as error:
            self.save(workbenchId='different')
        self.assertEqual(error.exception.code, 'workbench_changed')

    def test_concurrent_submissions(self):
        def send(i):
            fresh = WorkspaceStore(self.root / 'workspace', self.root / 'downloads')
            return ScriptImporter(fresh).save({**self.body, 'submissionId': str(i)})
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(send, range(12)))
        self.assertEqual(len({r['scriptId'] for r in results}), 1)
        self.store._invalidate_script_cache()
        self.assertEqual(len(self.store.list_scripts(self.a)), 1)

    def test_crash_before_script_write_recovers_before_new_request(self):
        import app.script_import as module
        original = module.atomic_json
        def failing(path, value):
            if path.parent == self.store._scripts_dir:
                raise OSError('injected crash')
            original(path, value)
        with patch.object(module, 'atomic_json', side_effect=failing):
            with self.assertRaises(OSError):
                self.save()
        fresh = ScriptImporter(WorkspaceStore(self.root/'workspace', self.root/'downloads'))
        second = fresh.save({**self.body, 'submissionId': 'another-agent'})
        first = fresh.save(self.body)
        self.assertEqual(first['scriptId'], second['scriptId'])

    def test_crash_after_script_write_recovers_without_overwrite(self):
        import app.script_import as module
        original = module.atomic_json
        def failing(path, value):
            if path.parent.name == 'receipts' and value['state'] == 'done':
                raise OSError('injected crash')
            original(path, value)
        with patch.object(module, 'atomic_json', side_effect=failing):
            with self.assertRaises(OSError):
                self.save()
        self.store._invalidate_script_cache()
        existing = self.store.list_scripts(self.a)[0]
        self.store.save_blank_content(existing['id'], '用户随后修改')
        result = self.save()
        self.assertEqual(result['scriptId'], existing['id'])
        self.assertEqual(self.store.get_script(existing['id'])['content'], '用户随后修改')

    def test_api_validation_and_local_guards(self):
        for value in ('', '  ', 'a'*100001):
            response = self.client.post('/api/script-import', json={**self.body, 'content': value})
            self.assertEqual(response.status_code, 422)
        for headers in ({'Origin':'https://evil.example'}, {'Host':'evil.example'}):
            self.assertEqual(self.client.post('/api/script-import', json=self.body, headers=headers).status_code, 403)
            self.assertEqual(self.client.get('/api/script-import/info', headers=headers).status_code, 403)
        with patch.object(main, '_require_loopback_client', side_effect=main.HTTPException(status_code=403)):
            self.assertEqual(self.client.post('/api/script-import', json=self.body).status_code, 403)
        self.assertEqual(self.client.post('/api/script-import', json={**self.body, 'accountId':'missing'}).status_code, 404)
        self.assertEqual(self.store.list_scripts(self.a), [])

    def test_other_workbench_identity(self):
        other = ScriptImporter(WorkspaceStore(self.root/'other', self.root/'other-downloads'))
        self.assertNotEqual(other.identity(), self.body['workbenchId'])
        with self.assertRaises(ImportFailure):
            other.save(self.body)

    def test_client_url_guard(self):
        for url in ('https://example.com', 'http://evil.example', 'http://localhost@evil.example',
                    'http://127.0.0.1/path', 'http://127.0.0.1#frag'):
            with self.assertRaises(client_module.ClientError):
                client_module.endpoint(url)

    def test_lost_response_reuses_pending_submission(self):
        from argparse import Namespace
        state = self.root / 'shared-client'
        state.mkdir()
        selected = {'url': 'http://127.0.0.1:18427', 'workbenchId': self.body['workbenchId'], 'accountId': self.a}
        client_module.write_json(state/'config.json', {'targets':[selected], 'selected':selected})
        payload = self.root/'payload.json'
        payload.write_text(json.dumps({'title':self.body['title'], 'content':self.body['content']}))
        args = Namespace(state_dir=str(state), command='save', payload=str(payload), new_copy=False, submission_id=None)
        dropped = []
        def transport(base, path, body=None):
            response = self.client.get(path) if body is None else self.client.post(path, json=body)
            self.assertEqual(response.status_code, 200, response.text)
            if body is not None and not dropped:
                dropped.append(body['submissionId'])
                raise client_module.ClientError('injected lost response')
            return response.json()
        with patch.object(client_module, 'request', side_effect=transport):
            with self.assertRaises(client_module.ClientError):
                client_module.run(args)
            self.assertEqual(len(self.store.list_scripts(self.a)), 1)
            result = client_module.run(args)
        self.assertTrue(result['verified'])
        self.assertEqual(result['submissionId'], dropped[0])
        self.assertEqual(len(list((state/'outbox').glob('*.json'))), 1)

    def test_missing_account_and_unsupported_service(self):
        self.store.delete_account(self.a)
        response = self.client.post('/api/script-import', json=self.body)
        self.assertEqual(response.status_code, 404)
        with patch.object(client_module, 'request', return_value={'status':'ok'}):
            with self.assertRaises(client_module.ClientError):
                client_module.info('http://127.0.0.1:18427')
        with patch.object(client_module, 'info', return_value={'workbenchId':self.body['workbenchId'], 'accounts':[]}):
            with self.assertRaises(client_module.ClientError):
                client_module.check_target('http://127.0.0.1:18427', self.body['workbenchId'], self.a)

    def test_client_real_http_and_shared_outbox(self):
        sock = socket.socket(); sock.bind(('127.0.0.1', 0)); sock.listen(128)
        port = sock.getsockname()[1]
        config = uvicorn.Config(main.app, log_level='error', lifespan='off')
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={'sockets':[sock]}, daemon=True)
        thread.start()
        def shutdown():
            server.should_exit = True; thread.join(timeout=5); sock.close()
        self.addCleanup(shutdown)
        for _ in range(100):
            if server.started: break
            time.sleep(.02)
        self.assertTrue(server.started)
        base = f'http://127.0.0.1:{port}'
        state = self.root/'client'
        payload = self.root/'payload.json'
        payload.write_text(json.dumps({'title':self.body['title'],'content':self.body['content']}))
        def cli(*args, success=True):
            result = subprocess.run([sys.executable, str(CLIENT_PATH), '--state-dir', str(state), *args], capture_output=True, text=True)
            self.assertEqual(result.returncode == 0, success, result.stderr)
            return json.loads(result.stdout if success else result.stderr)
        listing = cli('list', '--url', base)
        self.assertTrue(any(x.get('workbenchId') == self.body['workbenchId'] for x in listing['workbenches']))
        cli('select','--url',base,success=False) # two same-name accounts require ID
        cli('select','--url',base,'--account',self.a)
        first = cli('save','--payload',str(payload))
        second = cli('save','--payload',str(payload))
        self.assertTrue(first['verified']); self.assertEqual(second['result'], 'reused')
        self.assertEqual(first['scriptId'], second['scriptId'])
        cli('save','--payload',str(payload),'--new-copy',success=False)
        copy = cli('save','--payload',str(payload),'--new-copy','--submission-id','explicit-copy')
        self.assertNotEqual(copy['scriptId'], first['scriptId'])
        self.assertEqual(cli('retry','--outbox',copy['outbox'])['scriptId'], copy['scriptId'])
        self.store.save_blank_content(first['scriptId'], 'changed')
        cli('retry','--outbox',first['outbox'],success=False)
        # Port has switched to another workbench identity: no submission is allowed.
        identity = self.importer.root/'identity.json'
        identity.write_text(json.dumps({'workbenchId':'replacement'}))
        cli('save','--payload',str(payload),success=False)
        self.assertEqual(len(self.store.list_scripts(self.a)), 2)


if __name__ == '__main__':
    unittest.main()
