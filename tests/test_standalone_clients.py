import asyncio
import base64
import json
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from app.plugins.credentials import InMemoryCredentialStore
from app.standalone.config import ProviderConfigStore
from app.standalone.clients import DirectProviders, ProviderError
from app.standalone.transcription import run_pipeline


@pytest.fixture
def store(tmp_path):
    result = ProviderConfigStore(tmp_path / 'config', InMemoryCredentialStore())
    for provider in ('deepseek', 'qwen', 'snapany'):
        result.save(provider, {}, 'test-only-secret')
    return result


def client(store, handler):
    return DirectProviders(store, httpx.MockTransport(handler))


def test_text_uses_selected_model_and_no_platform(store):
    store.save('deepseek', {'model': 'my-custom-model'})
    def respond(request):
        assert str(request.url) == 'https://api.deepseek.com/chat/completions'
        assert json.loads(request.content)['model'] == 'my-custom-model'
        return httpx.Response(200, json={'choices': [{'message': {'content': '测试文案'}, 'finish_reason': 'stop'}]})
    assert asyncio.run(client(store, respond).text(messages=[], model='legacy-model'))['content'] == '测试文案'


@pytest.mark.parametrize('status,kind', [(401,'credential'), (402,'quota'), (429,'rate'), (503,'upstream')])
def test_vendor_errors_redacted(store, status, kind):
    service = client(store, lambda _: httpx.Response(status, json={'error': {'message': 'test-only-secret'}}))
    with pytest.raises(ProviderError) as result:
        asyncio.run(service.text(messages=[]))
    assert result.value.kind == kind
    assert 'test-only-secret' not in str(result.value)


def test_models_are_deduplicated_and_invalid_shape_rejected(store):
    service = client(store, lambda _: httpx.Response(200, json={'data': [{'id':'a'}, {'id':'a'}, {'id':'b'}]}))
    assert asyncio.run(service.models()) == ['a','b']
    service = client(store, lambda _: httpx.Response(200, json={'data': None}))
    with pytest.raises(ProviderError):
        asyncio.run(service.models())


def test_qwen_direct_base64_without_public_audio_url(store, tmp_path):
    audio = tmp_path / 'sample.mp3'
    audio.write_bytes(b'test-mp3-data')
    def respond(request):
        assert request.url.host == 'dashscope.aliyuncs.com'
        body = json.loads(request.content)
        assert body['model'] == 'qwen3-asr-flash'
        data = body['messages'][0]['content'][0]['input_audio']['data']
        assert base64.b64decode(data.split(',')[1]) == audio.read_bytes()
        assert 'url' not in body
        return httpx.Response(200, json={'choices': [{'message': {'content':'音频文案'}}]})
    assert asyncio.run(client(store, respond).transcribe_chunk(audio)) == '音频文案'


def test_snapany_parse_contract(store):
    def respond(request):
        assert request.url.path == '/openapi/v1/extract/post'
        assert json.loads(request.content) == {'url':'https://example.com/video'}
        return httpx.Response(200, json={'title':'视频', 'medias':[{'media_type':'video','resource_url':'https://media.example.com/video.mp4'}]})
    assert asyncio.run(client(store, respond).parse('https://example.com/video'))['title'] == '视频'


def test_bad_success_does_not_mark_verified(store):
    service = client(store, lambda _: httpx.Response(200, json={}))
    with pytest.raises(ProviderError):
        asyncio.run(service.verify('text'))
    assert store.view()['providers']['deepseek']['status'] == 'error'


def test_plugin_connection_only_checks_credentials(store):
    store.save('heygen', {}, 'test-key')
    store.select('digital','heygen')
    service = client(store, lambda _: httpx.Response(200, json={'data': {'id':'user'}}))
    result = asyncio.run(service.verify('digital'))
    assert result['providers']['heygen']['verifications']['digital']['level'] == 'credential'
    assert 'voice' not in result['providers']['heygen']['verifications']


def test_download_blocks_private_destination_without_request(store,tmp_path):
    def unexpected(_):
        pytest.fail('Private download must be blocked before request')
    with patch('app.standalone.clients.socket.getaddrinfo', return_value=[(2,1,6,'',('127.0.0.1',443))]):
        with pytest.raises(ProviderError):
            asyncio.run(client(store,unexpected).download('https://example.com/a',tmp_path/'a.mp4'))
    assert not (tmp_path/'a.part').exists()


def test_pipeline_reuses_successful_chunks_and_does_not_invent_timings(store,tmp_path):
    media=tmp_path/'original.mp4';media.write_bytes(b'media')
    (tmp_path/'audio.mp3').write_bytes(b'audio')
    chunk=tmp_path/'chunk.mp3';chunk.write_bytes(b'chunk')
    task=SimpleNamespace(source='upload',media_path=str(media),media_name='video',platform={})
    task_store=SimpleNamespace(_task_directory=lambda _:tmp_path,_keep_local_video=lambda *_:None,_set_phase=lambda *_:None,_write_task=lambda *_:None)
    calls=[]
    def respond(request):
        calls.append(request)
        return httpx.Response(200,json={'choices':[{'message':{'content':'测试转写'}}]})
    service=client(store,respond)
    with patch('app.standalone.transcription.prepare_chunks',return_value=(30,[chunk])):
        asyncio.run(run_pipeline(task_store,task,service))
        store.save('qwen', {}, 'changed-after-success')
        asyncio.run(run_pipeline(task_store,task,service))
    assert len(calls)==1
    transcript=json.loads((tmp_path/'transcript.json').read_text())
    assert transcript['text']=='测试转写'
    assert transcript['segments']==[]
    assert transcript['timestampsAvailable'] is False


def test_legacy_platform_client_blocked_in_standalone():
    from app.creation_service import CreationServiceClient, CreationServiceError
    with patch('app.runtime.STANDALONE',True):
        service=CreationServiceClient(api_key='test-key')
        with pytest.raises(CreationServiceError,match='独立版'):
            asyncio.run(service.me())

@pytest.mark.parametrize('public_ip,allowed',[('1.1.1.1',True),('127.0.0.1',False)])
def test_fake_ip_requires_independent_public_dns(store,tmp_path,public_ip,allowed):
    calls=[]
    def respond(request):
        calls.append(request.url.host)
        assert 'authorization' not in request.headers
        if request.url.host=='cloudflare-dns.com':
            assert request.url.params['name']=='media.example.com'
            return httpx.Response(200,json={'Status':0,'Answer':[{'type':1,'data':public_ip}]})
        return httpx.Response(200,content=b'media')
    service=client(store,respond)
    with patch('socket.getaddrinfo',return_value=[(2,1,6,'',('198.18.0.5',443))]):
        if allowed:
            asyncio.run(service.download('https://media.example.com/video',tmp_path/'video.mp4'))
            assert (tmp_path/'video.mp4').read_bytes()==b'media'
        else:
            with pytest.raises(ProviderError):asyncio.run(service.download('https://media.example.com/video',tmp_path/'video.mp4'))
            assert calls==['cloudflare-dns.com']


def test_transcription_pins_config_and_unknown_segment_is_not_replayed(store,tmp_path):
    media=tmp_path/'video.mp4';media.write_bytes(b'video');(tmp_path/'audio.mp3').write_bytes(b'audio')
    chunk=tmp_path/'chunk.mp3';chunk.write_bytes(b'chunk')
    task=SimpleNamespace(source='upload',media_path=str(media),media_name='video',platform={})
    task_store=SimpleNamespace(_task_directory=lambda _:tmp_path,_keep_local_video=lambda *_:None,_set_phase=lambda *_:None,_write_task=lambda *_:None)
    calls=[]
    def respond(request):
        calls.append(request)
        raise httpx.ReadTimeout('unknown result',request=request)
    service=client(store,respond)
    with patch('app.standalone.transcription.prepare_chunks',return_value=(30,[chunk])):
        with pytest.raises(ProviderError):asyncio.run(run_pipeline(task_store,task,service))
        store.save('qwen',{},'replacement-key')
        with pytest.raises(ProviderError):asyncio.run(run_pipeline(task_store,task,service))
    assert len(calls)==1


def test_parse_unknown_submission_not_repeated(store,tmp_path):
    task=SimpleNamespace(source='link',share_text='分享 https://www.douyin.com/video/123',platform={})
    task_store=SimpleNamespace(_task_directory=lambda _:tmp_path,_set_phase=lambda *_:None,_write_task=lambda *_:None)
    calls=[]
    def respond(request):
        calls.append(request)
        raise httpx.ReadTimeout('unknown',request=request)
    service=client(store,respond)
    for _ in range(2):
        with pytest.raises(ProviderError):asyncio.run(run_pipeline(task_store,task,service))
    assert len(calls)==1


@pytest.mark.parametrize("provider", ["deepseek", "openai-compatible"])
def test_text_probe_avoids_deepseek_thinking_budget_exhaustion(store, provider):
    if provider == "openai-compatible":
        store.save(provider, {"baseUrl": "https://example.com/v1", "model": "custom"}, "test-key")
        store.select("text", provider)
    def respond(request):
        body = json.loads(request.content)
        assert body["max_tokens"] == 64
        if provider == "deepseek":
            assert body["thinking"] == {"type": "disabled"}
        else:
            assert "thinking" not in body
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
    asyncio.run(client(store, respond).verify("text"))


@pytest.mark.parametrize('provider,payload,expected', [
    ('deepseek', {'balance_infos': [{'total_balance': '0.00', 'currency': 'CNY'},
                                    {'total_balance': '12.34', 'currency': 'USD'}]},
     [('0.00', 'CNY'), ('12.34', 'USD')]),
    ('snapany', {'balance': 0}, [('0', '积分')]),
    ('tikhub', {'code': 200, 'user_data': {'balance': 1.23, 'free_credit': 50}}, [('1.23', 'USD')]),
])
def test_balance_preserves_account_units(store, provider, payload, expected):
    def respond(request):
        assert request.method == 'GET'
        assert request.headers['authorization'] == 'Bearer draft-key'
        return httpx.Response(200, json=payload)
    service = client(store, respond)
    result = asyncio.run(service.balance(provider, {'baseUrl': 'https://api.deepseek.com'}, 'draft-key'))
    assert [(item['amount'], item['unit']) for item in result['balances']] == expected


def test_balance_missing_amount_and_unsupported(store):
    service = client(store, lambda _: httpx.Response(200, json={'balance': None}))
    assert '未返回' in asyncio.run(service.balance('snapany', {}, 'key'))['message']
    service = client(store, lambda _: pytest.fail('unexpected upstream call'))
    assert '不支持' in asyncio.run(service.balance('qwen', {}, 'key'))['message']


@pytest.mark.parametrize('status,payload,message', [
    (200, {'ok': True, 'data': {'availablePoints': 0}}, None),
    (401, {'ok': False, 'error': {'message': '无效 Key'}}, '无效 Key'),
    (403, {'ok': False, 'error': {'message': '渠道已停用'}}, '渠道已停用'),
    (200, {}, '请检查平台地址'),
    (None, None, '请检查平台地址'),
])
def test_digital_platform_read_only_verification(store, status, payload, message):
    provider = 'digital-human-platform'
    key = 'test-personal-key'
    store.select('digital', provider)
    store.save(provider, {}, key)
    calls = []

    def respond(request):
        calls.append((request.method, str(request.url), request.headers['Authorization']))
        if status is None:
            raise httpx.ConnectError('offline')
        return httpx.Response(status, json=payload)

    check = client(store, respond).verify('digital')
    if message:
        with pytest.raises(ProviderError, match=message):
            asyncio.run(check)
    else:
        result = asyncio.run(check)
        assert result['providers'][provider]['verifications']['digital']['level'] == 'credential'
    assert calls == [('GET', 'http://127.0.0.1:18327/v1/digital-human/config', 'Bearer ' + key)]
