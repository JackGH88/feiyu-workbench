import asyncio
import json
import stat
from unittest.mock import patch

import httpx
import pytest
from fastapi import FastAPI

from app.plugins.credentials import InMemoryCredentialStore, UnavailableCredentialStore, CredentialStoreUnavailable
from app.standalone.config import CAPABILITIES, DEFAULTS, ConfigError, ProviderConfigStore
from app.standalone.routes import build_router


@pytest.fixture
def store(tmp_path):
    return ProviderConfigStore(tmp_path / 'standalone', InMemoryCredentialStore())


def test_initial_seven_capabilities_no_files(store):
    assert len(store.view()['selections']) == 7
    assert store.view()['selections']['voice'] == 'minimax'
    assert not store.path.exists()


@pytest.mark.parametrize('provider', DEFAULTS)
def test_each_provider_persisted_without_secret(store, provider):
    fields = dict(DEFAULTS[provider])
    fields.update({key: 'custom-model' if key == 'model' else 'https://example.com/v1' if key == 'baseUrl' else 'app-1' for key, value in fields.items() if not value})
    secret = 'test-secret-' + provider
    result = store.save(provider, fields, secret)
    assert result['providers'][provider]['status'] == 'saved'
    assert secret not in json.dumps(result)
    assert secret not in store.path.read_text()
    assert 'secretRef' not in json.dumps(result)
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    reopened = ProviderConfigStore(store.path.parent, store.credentials)
    assert reopened.view() == result


def test_shared_credentials_independent_selections(store):
    store.save('heygen', {}, 'test-key')
    store.select('digital', 'heygen')
    assert store.resolve('digital')[2] == 'test-key'
    assert store.view()['selections']['voice'] == 'minimax'
    store.select('voice', 'heygen')
    assert store.resolve('voice')[2:] == store.resolve('digital')[2:]
    store.clear('heygen')
    for capability in ('digital', 'voice'):
        with pytest.raises(ConfigError):
            store.resolve(capability)


def test_stale_verification_does_not_overwrite_edit_or_clear(store):
    store.save('qwen', {}, 'key-one')
    old_revision = store.resolve('speech')[3]
    assert store.record_verification('qwen', old_revision)
    assert store.view()['providers']['qwen']['status'] == 'ok'
    store.save('qwen', {}, 'key-two')
    assert not store.record_verification('qwen', old_revision)
    assert store.view()['providers']['qwen']['status'] == 'saved'
    revision = store.resolve('speech')[3]
    assert store.record_verification('qwen', revision, 'quota')
    assert store.view()['providers']['snapany']['status'] == 'empty'
    store.clear('qwen')
    assert not store.record_verification('qwen', revision)
    assert not store.credentials._values


def test_edit_keeps_secret_when_omitted(store):
    store.save('deepseek', {}, 'test-key')
    store.save('deepseek', {'model': 'custom-model'})
    assert store.resolve('text')[1]['model'] == 'custom-model'
    assert store.resolve('text')[2] == 'test-key'


def test_write_failure_retains_original_credentials(store):
    store.save('snapany', {}, 'old-key')
    before = store.path.read_text()
    with patch('app.standalone.config.os.replace', side_effect=OSError):
        with pytest.raises(OSError):
            store.save('snapany', {}, 'new-key')
    assert store.path.read_text() == before
    assert store.resolve('parse')[2] == 'old-key'
    assert list(store.credentials._values.values()) == ['old-key']
    assert not list(store.path.parent.glob('*.tmp'))


def test_unavailable_keychain_has_no_plaintext_fallback(tmp_path):
    store = ProviderConfigStore(tmp_path, UnavailableCredentialStore())
    with pytest.raises(CredentialStoreUnavailable):
        store.save('snapany', {}, 'test-key')
    assert not store.path.exists()


@pytest.mark.parametrize('url', ['http://example.com', 'https://api.qqtoken.cc', 'https://API.QQTOKEN.CC./x', 'https://user:secret@example.com', 'https://example.com?key=secret'])
def test_invalid_and_platform_urls_rejected(store, url):
    with pytest.raises(ConfigError):
        store.save('openai-compatible', {'baseUrl': url, 'model': 'model'}, 'test-key')
    assert not store.path.exists()


def test_corruption_not_overwritten(tmp_path):
    path = tmp_path / 'providers.json'
    path.write_text('{broken')
    with pytest.raises(ConfigError):
        ProviderConfigStore(tmp_path, InMemoryCredentialStore())
    assert path.read_text() == '{broken'


def test_invalid_provider_selection(store):
    with pytest.raises(ConfigError):
        store.select('speech', 'snapany')
    with pytest.raises(ConfigError):
        store.save('qwen', {'appId': 'old-doubao-field'}, 'test-key')


def test_local_api_guards_and_secret_redaction(store):
    asyncio.run(check_local_api(store))


async def check_local_api(store):
    app = FastAPI()
    app.include_router(build_router(store))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8015') as client:
        result = await client.put('/api/providers/snapany', json={'fields': {}, 'secret': 'never-echo-this'})
        assert result.status_code == 200
        assert 'never-echo-this' not in result.text
        assert (await client.get('/api/providers')).json()['providers']['snapany']['configured']
        malformed = await client.put('/api/providers/snapany', json={'fields': {}, 'secret': ['never-echo-this']})
        assert malformed.status_code == 422
        assert 'never-echo-this' not in malformed.text
        assert (await client.delete('/api/providers/snapany', headers={'Origin': 'https://evil.example'})).status_code == 403
        assert (await client.get('/api/providers', headers={'Host': 'evil.example'})).status_code == 403
        assert (await client.put('/api/providers/selections/speech', json={'provider': 'snapany'})).status_code == 400
        assert (await client.delete('/api/providers/snapany')).status_code == 200
        assert (await client.get('/api/providers')).json()['providers']['snapany']['status'] == 'empty'


def test_reveal_is_explicit_local_and_uncached(store):
    async def run():
        app = FastAPI()
        app.include_router(build_router(store))
        store.save('qwen', {}, 'test-reveal-secret')
        before = store.view()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1:8015') as client:
            path = '/api/providers/qwen/reveal'
            assert (await client.get(path)).status_code == 405
            assert (await client.post(path)).status_code == 415
            assert (await client.post(path, json={}, headers={'Origin': 'https://evil.example'})).status_code == 403
            assert (await client.post(path, json={}, headers={'Host': 'evil.example'})).status_code == 403
            response = await client.post(path, json={})
            assert response.json() == {'secret': 'test-reveal-secret'}
            assert response.headers['cache-control'] == 'no-store'
            assert 'test-reveal-secret' not in (await client.get('/api/providers')).text
            assert store.view() == before
            store.clear('qwen')
            assert (await client.post(path, json={})).status_code == 400
    asyncio.run(run())


def test_balance_draft_and_saved_credentials_are_read_only(store):
    from app.standalone.clients import DirectProviders
    def respond(request):
        if request.headers['authorization'] == 'Bearer expired-key':
            return httpx.Response(401)
        assert request.headers['authorization'] == 'Bearer saved-key'
        return httpx.Response(200, json={'balance': 10})
    store.save('snapany', {}, 'saved-key')
    before = store.view()
    app = FastAPI()
    app.include_router(build_router(store, DirectProviders(store, httpx.MockTransport(respond))))
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as client:
            path = '/api/providers/snapany/balance'
            response = await client.post(path, json={'fields': {}, 'secret': 'expired-key'})
            assert response.status_code == 502 and '凭据无效' in response.text
            assert 'expired-key' not in response.text
            response = await client.post(path, json={'fields': {}})
            assert response.json() == {'balances': [{'amount': '10', 'unit': '积分'}]}
            with patch('app.standalone.routes.asyncio.wait_for', new=timeout_query):
                response = await client.post(path, json={'fields': {}})
                assert response.status_code == 504 and '超时' in response.text
    asyncio.run(run())
    assert store.view() == before


async def timeout_query(coro, timeout):
    coro.close()
    raise asyncio.TimeoutError()
