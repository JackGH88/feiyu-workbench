import json
from pathlib import Path

import pytest


def test_workbuddy_wrapped_user_query_is_confirmed_not_context_mention(tmp_path):
    from app.native_send import transcript_confirms
    file = tmp_path / 'wrapped.jsonl'
    def conversation(text):
        file.write_text('\n'.join(json.dumps(row) for row in [
            {'role': 'user', 'content': [{'type': 'input_text', 'text': text}]},
            {'role': 'assistant', 'content': [{'type': 'output_text', 'text': 'OK'}]},
        ]))
    conversation('<system-reminder>context</system-reminder>\n<user_query>unique prompt</user_query>')
    assert transcript_confirms(file, 'unique prompt', 'OK')
    conversation('<system-reminder>unique prompt</system-reminder>\n<user_query>other</user_query>')
    assert not transcript_confirms(file, 'unique prompt', 'OK')


def test_native_receipt_does_not_confirm_execution():
    from app.native_send import validate_receipt, NativeSendError
    with pytest.raises(NativeSendError) as error:
        validate_receipt({'state': 'key_posted', 'taskID': 'wrong'}, 'request', 'task', 'hash')
    assert error.value.code == 'send_uncertain'


def test_user_text_alone_is_not_model_execution(tmp_path):
    from app.native_send import transcript_confirms
    file = tmp_path / 'conversation.jsonl'
    file.write_text(json.dumps({'role': 'user', 'content': [{'type': 'input_text', 'text': 'unique prompt'}]}) + '\n')
    assert not transcript_confirms(file, 'unique prompt')
    with file.open('a') as out:
        out.write(json.dumps({'role': 'assistant', 'content': [{'type': 'output_text', 'text': 'OK'}]}) + '\n')
    assert transcript_confirms(file, 'unique prompt', 'OK')
    assert not transcript_confirms(file, 'another prompt', 'OK')
    assert not transcript_confirms(file, 'unique prompt', 'WRONG')


def test_receipt_acceptance_does_not_wait_for_model_reply(tmp_path):
    from app.native_send import transcript_confirms
    file = tmp_path / 'conversation.jsonl'
    file.write_text(json.dumps({'role': 'user', 'content': [{'type': 'input_text', 'text': 'unique prompt'}]}) + '\n')
    assert transcript_confirms(file, 'unique prompt', accepted_only=True)
    assert not transcript_confirms(file, 'wrong prompt', accepted_only=True)


def test_legacy_key_receipt_is_never_action_confirmation():
    from app.native_send import validate_receipt, NativeSendError
    with pytest.raises(NativeSendError):
        validate_receipt(dict(state='key_posted', requestID='r', taskID='t', promptHash='h'), 'r', 't', 'h')
    validate_receipt(dict(state='action_posted', protocolVersion=2, requestID='r', taskID='t', promptHash='h'), 'r', 't', 'h')


def test_unreadable_session_index_is_not_no_sessions(tmp_path):
    from app.native_send import NativeSendClient, NativeSendError
    c = NativeSendClient()
    c.home = tmp_path
    with pytest.raises(NativeSendError):
        c.sessions(tmp_path)


def test_insecure_transport_directory_is_rejected(tmp_path):
    from app.native_send import private_directory, NativeSendError
    target = tmp_path / 'target'
    target.mkdir(mode=0o700)
    link = tmp_path / 'link'
    link.symlink_to(target)
    with pytest.raises(NativeSendError):
        private_directory(link)


def test_old_guidance_is_not_used_for_current_errors():
    from app.native_send import guidance
    assert 'osascript' not in guidance('permission_required', False)
    assert '工作台助手' in guidance('permission_required', False)
    assert '飞鱼工作台' in guidance('permission_required', True)
    assert '确认' in guidance('send_uncertain', False)


def test_fullaccess_alone_does_not_enable_scheduling(monkeypatch):
    from app.plugin_assistant import PluginAssistantService
    from app.native_send import NativeSendClient
    class Manager:
        def ready(self, agent): return {'id': agent, 'path': '/Applications/WorkBuddy.app'}
    service = PluginAssistantService(Manager())
    monkeypatch.setattr(service, '_workbuddy_permission_mode', lambda: 'fullAccess')
    monkeypatch.setattr(NativeSendClient, 'status', lambda self: {'ok': False, 'code': 'permission_required'})
    assert service.unattended_status('workbuddy')['ok'] is False


def test_missing_native_receipt_reconciles_without_resending(tmp_path, monkeypatch):
    from app.native_send import NativeSendClient, NativeSendError
    import uuid
    c = NativeSendClient()
    c.root = tmp_path
    c.prepare()
    monkeypatch.setattr(c, 'status', lambda: {'ok': True})
    launches = []
    monkeypatch.setattr(c, 'launch', lambda *args: launches.append(args))
    def timeout(*args): raise NativeSendError('send_uncertain')
    monkeypatch.setattr(c, '_wait', timeout)
    monkeypatch.setattr(c, 'confirm', lambda *args, **kwargs: 'actual-session')
    assert c.submit(str(uuid.uuid4()), 'prompt', tmp_path) == 'actual-session'
    assert len(launches) == 1


def test_desktop_native_launch_bypasses_single_instance_launchservices(monkeypatch):
    from app.native_send import NativeSendClient
    calls = []
    client = NativeSendClient(desktop=True)
    monkeypatch.setattr(client, 'app_path', lambda: Path('/Applications/飞鱼工作台.app'))
    monkeypatch.setattr('app.native_send.subprocess.run', lambda args, **kw: calls.append((args, kw)))
    client.launch('status')
    client.launch('probe')
    assert calls[0][0] == ['/Applications/飞鱼工作台.app/Contents/MacOS/FeiyuWorkbench', '--native-send', '--status']
    assert calls[0][1]['timeout'] == 10
    assert calls[1][1]['timeout'] == 90


def permission_client(tmp_path, monkeypatch, trusted=False):
    from app.native_send import NativeSendClient
    c = NativeSendClient(desktop=True)
    c.root = tmp_path
    c.prepare()
    monkeypatch.setattr('app.native_send.sys.platform', 'darwin')
    monkeypatch.setattr(c, 'fingerprint', lambda: 'new')
    monkeypatch.setattr(c, 'launch', lambda *args: None)
    monkeypatch.setattr(c, '_wait', lambda *args: {'protocolVersion': 2, 'accessibilityTrusted': trusted})
    return c


def test_changed_permission_has_explicit_repair_and_reset_is_targeted(tmp_path, monkeypatch):
    from app.native_send import write_private
    c = permission_client(tmp_path, monkeypatch)
    write_private(tmp_path/'verification.json', {'fingerprint': 'old'})
    assert c.status()['code'] == 'permission_changed'
    calls = []
    monkeypatch.setattr('app.native_send.subprocess.run', lambda args, **kw: calls.append(args))
    assert c.action('repair_authorization')['ok']
    assert calls == [['/usr/bin/tccutil', 'reset', 'Accessibility', 'cc.qqtoken.feiyu.workbench']]
    state = c.status()
    assert state['authorizationRefreshed'] and state['code'] == 'permission_required'
    assert not state['ok']  # Reset never grants permission.


def test_repair_does_not_revoke_an_already_valid_grant(tmp_path, monkeypatch):
    c = permission_client(tmp_path, monkeypatch, trusted=True)
    monkeypatch.setattr('app.native_send.subprocess.run', lambda *args, **kw: pytest.fail('must not reset'))
    assert c.action('repair_authorization')['ok']


def test_failed_reset_never_opens_settings_or_marks_repaired(tmp_path, monkeypatch):
    import subprocess
    c = permission_client(tmp_path, monkeypatch)
    launches = []
    monkeypatch.setattr(c, 'launch', lambda action: launches.append(action))
    def fail(*args, **kw): raise subprocess.CalledProcessError(1, args[0])
    monkeypatch.setattr('app.native_send.subprocess.run', fail)
    with pytest.raises(ValueError, match='系统未能更新'): c.action('repair_authorization')
    assert launches == ['status']
    assert not (tmp_path/'permission-repair.json').exists()


def test_readiness_never_resets_permission_and_remembers_trusted_binary(tmp_path, monkeypatch):
    c = permission_client(tmp_path, monkeypatch, trusted=True)
    monkeypatch.setattr('app.native_send.subprocess.run', lambda *args, **kw: pytest.fail('no reset from status'))
    assert c.status()['code'] == 'verification_required'
    assert json.loads((tmp_path/'permission.json').read_text())['fingerprint'] == 'new'


def test_explicit_retry_releases_only_verified_pre_action_claim(tmp_path, monkeypatch):
    import hashlib
    import uuid
    from app.native_send import NativeSendClient, NativeSendError, write_private
    c = NativeSendClient(); c.root = tmp_path; c.prepare()
    tid = str(uuid.uuid4()); claim = tmp_path/'claims'/(tid+'.claim')
    monkeypatch.setattr(c, 'status', lambda: {'ok': True})
    launches = []
    def launch(action, rid):
        # Simulate the native O_EXCL claim and final response, including restart.
        launches.append(rid)
        request = json.loads((tmp_path/'requests'/(rid+'.json')).read_text())
        result = dict(requestID=rid,taskID=tid,promptHash=request['promptHash'],protocolVersion=2)
        if claim.exists():
            result.update(state='blocked',code='send_uncertain')
        else:
            claim.touch(mode=0o600)
            if len(launches) == 1:
                result.update(state='blocked',code='accessibility_init_failed',stages=[{'stage':'launch'}])
            else:
                result.update(state='action_posted',actionResult=0)
        write_private(tmp_path/'receipts'/(rid+'.json'), result)
    monkeypatch.setattr(c, 'launch', launch)
    monkeypatch.setattr(c, 'confirm', lambda *a, **k: 'session')
    with pytest.raises(NativeSendError) as failure:
        c.submit(tid, 'prompt', tmp_path)
    assert failure.value.code == 'accessibility_init_failed'
    assert not claim.exists()
    assert c.submit(tid, 'prompt', tmp_path) == 'session'
    assert claim.exists()
    c.release_unsent_claim(dict(protocolVersion=2,requestID='r',taskID=tid,
        promptHash=hashlib.sha256(b'prompt').hexdigest(),state='send_uncertain',code='send_uncertain'),
        'r',tid,hashlib.sha256(b'prompt').hexdigest())
    assert claim.exists()


@pytest.mark.parametrize('change', [dict(requestID='wrong'),dict(taskID='wrong'),dict(promptHash='wrong'),dict(protocolVersion=1)])
def test_mismatched_blocked_receipt_cannot_release_claim(tmp_path, change):
    import uuid
    from app.native_send import NativeSendClient, NativeSendError
    c=NativeSendClient();c.root=tmp_path;c.prepare()
    tid=str(uuid.uuid4()); claim=tmp_path/'claims'/(tid+'.claim');claim.touch(mode=0o600)
    receipt=dict(protocolVersion=2,requestID='r',taskID=tid,promptHash='hash',state='blocked',code='target_changed')
    receipt.update(change)
    with pytest.raises(NativeSendError):c.release_unsent_claim(receipt,'r',tid,'hash')
    assert claim.exists()


def test_action_result_never_releases_claim(tmp_path):
    import uuid
    from app.native_send import NativeSendClient, NativeSendError
    c=NativeSendClient();c.root=tmp_path;c.prepare()
    tid=str(uuid.uuid4()); claim=tmp_path/'claims'/(tid+'.claim');claim.touch(mode=0o600)
    with pytest.raises(NativeSendError):
        c.release_unsent_claim(dict(protocolVersion=2,requestID='r',taskID=tid,promptHash='hash',state='blocked',code='target_changed',actionResult=-25204),'r',tid,'hash')
    assert claim.exists()


@pytest.mark.parametrize('code', ['permission_required','session_inactive','assistant_unavailable'])
def test_preclaim_failure_cannot_clear_previous_attempt(tmp_path, code):
    import uuid
    from app.native_send import NativeSendClient, NativeSendError
    c=NativeSendClient();c.root=tmp_path;c.prepare()
    tid=str(uuid.uuid4());claim=tmp_path/'claims'/(tid+'.claim');claim.touch(mode=0o600)
    receipt=dict(protocolVersion=2,requestID='new-request',taskID=tid,promptHash='hash',state='blocked',code=code)
    with pytest.raises(NativeSendError) as failure:
        c.release_unsent_claim(receipt,'new-request',tid,'hash')
    assert failure.value.code=='send_uncertain'
    assert claim.exists()


def test_claim_acquired_receipt_can_recover_before_application_launch(tmp_path):
    import uuid
    from app.native_send import NativeSendClient
    c=NativeSendClient();c.root=tmp_path;c.prepare()
    tid=str(uuid.uuid4());claim=tmp_path/'claims'/(tid+'.claim');claim.touch(mode=0o600)
    c.release_unsent_claim(dict(protocolVersion=2,requestID='r',taskID=tid,promptHash='hash',state='blocked',code='assistant_unavailable',stages=[{'stage':'claim_acquired'}]),'r',tid,'hash')
    assert not claim.exists()
