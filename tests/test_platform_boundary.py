"""Core clients use only the platform contract, never a supplier transport."""
import asyncio
import ast
import json
from pathlib import Path
import pytest
from app import main


def test_text_client_requires_platform_transport():
    from app.text_service import TextClient
    with pytest.raises(TypeError):
        TextClient(api_key='unused')


def test_text_request_uses_public_model_alias():
    from app.text_service import TextClient
    calls = []
    async def transport(**kwargs):
        calls.append(kwargs)
        return {'content': '第一句话。第二句话。', 'finishReason': 'stop'}
    result = asyncio.run(TextClient(platform=transport).rewrite('原文', '提示词', model='text-option-2'))
    assert result
    assert calls[0]['model'] == 'text-option-2'
    assert calls[0]['scene'] == 'script_rewrite'


def test_error_details_allowlist_drops_nested_diagnostics():
    from app.subscription import SubscriptionError
    payload = SubscriptionError('insufficient_points', details={
        'requiredPoints': '2.000', 'availablePoints': '1.000',
        'orderId': 'order-123', 'retryAfterSeconds': 3,
        'diagnostic': {'endpoint': 'https://supplier.example/v1', 'key': 'private'},
    }).public_payload()
    assert payload['details'] == {'requiredPoints': '2.000', 'availablePoints': '1.000',
                                   'orderId': 'order-123', 'retryAfterSeconds': 3}


def test_error_details_reject_malicious_scalar_values():
    from app.subscription import SubscriptionError
    payload = SubscriptionError('upstream_unavailable', details={
        'orderId': 'https://supplier.example/key', 'requiredPoints': 'secret',
        'retryAfterSeconds': {'raw': 'private'},
    }).public_payload()
    assert not payload.get('details')


def test_upload_rejects_foreign_origin_before_sending_credentials():
    from app.subscription import PlatformWorkbenchClient, SubscriptionError
    client = PlatformWorkbenchClient('private-session', base_url='https://platform.example')
    with pytest.raises(SubscriptionError):
        asyncio.run(client.put_audio('https://supplier.example/upload', data=b'audio'))


def test_upload_and_download_use_platform_auth_without_redirects(tmp_path):
    import httpx
    from app.subscription import PlatformWorkbenchClient, SubscriptionError
    seen = []
    def handler(request):
        seen.append(request)
        assert request.headers['authorization'] == 'Bearer test-session'
        assert request.headers['X-Workbench-Contract'] == '2'
        if request.method == 'PUT':
            assert request.headers['content-type'] == 'audio/mpeg'
            return httpx.Response(200)
        if request.url.path.endswith('/redirect'):
            return httpx.Response(302, headers={'location': 'https://supplier.example/private'})
        return httpx.Response(200, content=b'media')
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = PlatformWorkbenchClient('test-session', base_url='https://platform.example', client=http)
            assert await client.put_audio('/workbench/v1/audio-uploads/x/content', data=b'audio') == 200
            target = tmp_path / 'video.mp4'
            await client.download_asset('/workbench/v1/tasks/x/media/mediaUrl', target)
            assert target.read_bytes() == b'media'
            with pytest.raises(SubscriptionError):
                await client.download_asset('/workbench/v1/tasks/x/redirect', target)
            assert target.read_bytes() == b'media'
            assert not list(tmp_path.glob('*.part'))
    asyncio.run(run())
    assert len(seen) == 3


def test_monitor_image_fetches_platform_media_with_authenticated_client(tmp_path, monkeypatch):
    from app import main
    from unittest.mock import Mock, AsyncMock
    payload = b'\x89PNG\r\n\x1a\n' + b'fake-image'
    async def download(url, target, **kwargs):
        assert url == '/workbench/v1/tasks/a/media/profile.avatar'
        target.write_bytes(payload)
        return target
    client = Mock(download_asset=AsyncMock(side_effect=download))
    service = Mock()
    service.business_client.return_value = client
    monkeypatch.setattr(main, '_workbench_service', lambda: service)
    result = asyncio.run(main._cache_monitor_image('/workbench/v1/tasks/a/media/profile.avatar', directory=tmp_path, name='avatar'))
    assert result and result.read_bytes() == payload
    assert client.download_asset.await_count == 1


def test_json_and_multipart_requests_always_select_current_contract():
    import httpx
    from app.subscription import PlatformWorkbenchClient
    seen = []
    def handler(request):
        seen.append(request)
        assert request.headers['X-Workbench-Contract'] == '2'
        return httpx.Response(200, json={'ok': True, 'data': {}})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = PlatformWorkbenchClient('session', base_url='https://platform.example', client=http)
            await client.request('GET', '/tasks')
            await client._multipart_send('/assets', files={'file': ('audio.mp3', b'audio')})
    asyncio.run(run())
    assert len(seen) == 2
