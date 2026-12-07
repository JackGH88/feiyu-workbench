import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest
from app.script_import import ScriptImporter, content_revision, ImportFailure
from test_writing_endings import library, api
from test_script_import_notifications_browser import live

CLIENT = Path(os.environ.get('FEIYU_TEST_SKILL_CLIENT') or Path(__file__).resolve().parents[1]/'resources/feiyu-save-script/scripts/save_script.py')


def create(store, account):
    importer = ScriptImporter(store)
    body = {'workbenchId': importer.identity(), 'accountId': account, 'submissionId': 'create',
            'title': '原标题', 'content': '原始正文', 'forceNew': False}
    result = importer.save(body)
    return importer, {'workbenchId': body['workbenchId'], 'accountId': account, 'submissionId':'update',
                      'scriptId':result['scriptId'], 'expectedRevision':result['contentRevision'], 'content':'修改正文'}


def test_update_preserves_identity_and_all_unrelated_metadata(api):
    client, store, a, _ = api
    importer, body = create(store, a)
    script = store.get_script(body['scriptId'])
    script.update(coverState={'image':'preserved'}, publishDraft={'title':'发布标题'}, customVideo='video.mp4')
    store._write_json(store._script_path(script['id']), script)
    result = client.post('/api/script-import/update', json=body)
    assert result.status_code == 200, result.text
    assert result.json()['result'] == 'updated'
    updated = store.get_script(script['id'])
    assert updated['content'] == '修改正文'
    for key in script:
        if key not in {'content', 'updatedAt'}:
            assert updated[key] == script[key]
    assert len(store.list_scripts(a)) == 1
    assert client.post('/api/script-import/update', json=body).json() == result.json()
    assert len([n for n in importer.notifications()['items'] if n['result']=='updated']) == 1


def test_conflicts_missing_moved_and_wrong_identity_never_create(api):
    client, store, a, b = api
    importer, body = create(store, a)
    store.save_blank_content(body['scriptId'], '外部修改')
    response = client.post('/api/script-import/update', json=body)
    assert response.status_code == 409 and response.json()['detail']['code'] == 'content_conflict'
    assert store.get_script(body['scriptId'])['content'] == '外部修改'
    assert len(importer.notifications()['items']) == 1
    assert client.post('/api/script-import/update', json={**body,'workbenchId':'wrong'}).status_code == 409
    store.move_script(body['scriptId'], b)
    assert client.post('/api/script-import/update', json=body).status_code == 409
    store.delete_script(body['scriptId'])
    assert client.post('/api/script-import/update', json=body).status_code == 410
    assert not store.list_scripts(a) and not store.list_scripts(b)


def test_two_dialogues_with_same_revision_do_not_overwrite_each_other(api):
    client, store, a, _ = api
    _, body = create(store, a)
    assert client.post('/api/script-import/update', json=body).status_code == 200
    response = client.post('/api/script-import/update', json={**body,'submissionId':'other-chat','content':'其他对话'})
    assert response.status_code == 409
    assert store.get_script(body['scriptId'])['content'] == '修改正文'
    assert client.post('/api/script-import/update', json={**body,'content':'改动重试'}).status_code == 409


@pytest.mark.parametrize('crash_after_write', [False, True])
def test_update_crash_recovery_does_not_overwrite_later_manual_edits(api, crash_after_write):
    import app.script_import as module
    _, store, a, _ = api
    importer, body = create(store, a)
    original = module.atomic_json
    def fail(path, value):
        if (crash_after_write and path.parent.name == 'receipts' and value.get('operation') == 'update' and value['state'] == 'done') or (not crash_after_write and path.parent == store._scripts_dir):
            raise OSError('injected')
        original(path, value)
    with patch.object(module, 'atomic_json', side_effect=fail):
        with pytest.raises(OSError): importer.update(body)
    if crash_after_write:
        store.save_blank_content(body['scriptId'], '用户之后修改')
    importer = ScriptImporter(type(store)(store._workspace_dir, store._download_dir))
    importer.update(body)
    assert store.get_script(body['scriptId'])['content'] == ('用户之后修改' if crash_after_write else '修改正文')
    assert len(importer.store.list_scripts(a)) == 1


def test_link_content_uses_owning_field(api):
    _, store, a, _ = api
    importer, body = create(store, a)
    script = store.get_script(body['scriptId']); script.update(source='link', writingState={'content':'链接稿','structure':'结构'})
    store._write_json(store._script_path(script['id']), script)
    body['expectedRevision'] = content_revision(script)
    importer.update(body)
    result = store.get_script(script['id'])
    assert result['writingState'] == {'content':'修改正文','structure':'结构'}
    assert result['content'] == '原始正文'


def test_client_conversation_binding_updates_and_copy_preserves_original(live, tmp_path):
    base, store, a, b = live
    state = tmp_path/'client'; payload = tmp_path/'payload.json'
    def write(content): payload.write_text(json.dumps({'title':'对话标题','content':content}))
    def cli(*args, ok=True):
        completed = subprocess.run([sys.executable,str(CLIENT),'--state-dir',str(state),*args],text=True,capture_output=True)
        assert (completed.returncode==0) == ok, completed.stderr
        return json.loads(completed.stdout if ok else completed.stderr)
    chat = cli('new-conversation')['conversationId']
    cli('select','--url',base,'--account',a)
    write('第一稿')
    first=cli('save','--payload',str(payload),'--conversation-id',chat)
    cli('select','--url',base,'--account',b)  # Shared defaults must not redirect this conversation.
    write('修改第二稿')
    second=cli('save','--payload',str(payload),'--conversation-id',chat)
    assert second['scriptId']==first['scriptId'] and second['accountId']==a and second['result']=='updated'
    assert store.get_script(first['scriptId'])['content']=='修改第二稿'
    copy=cli('save','--payload',str(payload),'--conversation-id',chat,'--new-copy','--submission-id','copy')
    assert copy['scriptId']!=first['scriptId']
    assert cli('binding','--conversation-id',chat)['scriptId']==first['scriptId']
    write('第三稿')
    third=cli('save','--payload',str(payload),'--conversation-id',chat)
    assert third['scriptId']==first['scriptId']
    write('不同对话')
    other=cli('save','--payload',str(payload),'--conversation-id','chat-b')
    assert other['accountId']==b and other['scriptId']!=first['scriptId']
    store.save_blank_content(first['scriptId'],'工作台手工修改')
    write('想要覆盖')
    cli('save','--payload',str(payload),'--conversation-id',chat,ok=False)
    assert store.get_script(first['scriptId'])['content']=='工作台手工修改'
    assert len(store.list_scripts(a))==2 and len(store.list_scripts(b))==1


def test_client_old_server_never_falls_back_to_create(api, tmp_path):
    spec=importlib.util.spec_from_file_location('client',CLIENT); client=importlib.util.module_from_spec(spec);spec.loader.exec_module(client)
    package={'url':'http://127.0.0.1:18427','operation':'update','body':{'workbenchId':'w','accountId':'a','scriptId':'s','submissionId':'u'}}
    with patch.object(client,'check_target',return_value=({'kind':'desktop'}, {'name':'A'})), patch.object(client,'request') as request:
        with pytest.raises(client.ClientError,match='不支持原稿更新'):
            client.deliver(tmp_path/'outbox'/'x.json',package)
        request.assert_not_called()


def test_update_response_loss_repairs_binding_and_retry_does_not_duplicate(api, tmp_path):
    from argparse import Namespace
    client, store, a, _ = api
    spec=importlib.util.spec_from_file_location('update_client',CLIENT); module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    state=tmp_path/'state'; state.mkdir()
    selected={'url':'http://127.0.0.1:18427','workbenchId':ScriptImporter(store).identity(),'accountId':a}
    module.write_json(state/'config.json',{'selected':selected,'targets':[selected]})
    payload=tmp_path/'payload.json';payload.write_text(json.dumps({'title':'标题','content':'第一稿'}))
    args=Namespace(state_dir=str(state),command='save',payload=str(payload),conversation_id='chat',new_copy=False,submission_id=None)
    lose=[False]
    def transport(base,path,body=None):
        response=client.get(path) if body is None else client.post(path,json=body)
        if response.status_code!=200: raise module.ClientError(str(response.json()))
        if path.endswith('/update') and lose[0]:
            lose[0]=False
            raise module.ClientError('lost response')
        return response.json()
    with patch.object(module,'request',side_effect=transport):
        first=module.run(args)
        payload.write_text(json.dumps({'title':'标题','content':'第二稿'}));lose[0]=True
        with pytest.raises(module.ClientError): module.run(args)
        binding=module.read_json(module.binding_path(state,'chat'))
        assert binding['pending']
        result=module.run(args)
        assert result['scriptId']==first['scriptId']
        binding=module.read_json(module.binding_path(state,'chat'))
        assert binding['pending'] is None
        assert binding['contentRevision']==content_revision(store.get_script(first['scriptId']))
        assert len(store.list_scripts(a))==1
        assert len([n for n in ScriptImporter(store).notifications()['items'] if n['result']=='updated'])==1


def test_bind_original_legacy_receipt_requires_matching_content(live, tmp_path):
    base, store, a, _ = live
    state=tmp_path/'client';payload=tmp_path/'payload.json';payload.write_text(json.dumps({'title':'旧稿','content':'旧稿正文'}))
    def cli(*args,ok=True):
        result=subprocess.run([sys.executable,str(CLIENT),'--state-dir',str(state),*args],text=True,capture_output=True)
        assert (result.returncode==0)==ok,result.stderr
        return json.loads(result.stdout if ok else result.stderr)
    cli('select','--url',base,'--account',a)
    old=cli('save','--payload',str(payload))
    bound=cli('bind','--conversation-id','old-chat','--outbox',old['outbox'])
    assert bound['scriptId']==old['scriptId']
    store.save_blank_content(old['scriptId'],'外部编辑')
    cli('bind','--conversation-id','another-chat','--outbox',old['outbox'],ok=False)
