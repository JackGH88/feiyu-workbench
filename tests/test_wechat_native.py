"""Offline Native forwarding: no payment provider or production requests."""
import asyncio
import base64
import json
from dataclasses import replace
from unittest.mock import patch
import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.settings import AppSettings
from app.subscription import SubscriptionService, SubscriptionStore, _live_order_view


@pytest.mark.parametrize('status', ['created', 'paid', 'granted', 'closed', 'failed'])
def test_status_and_payment_preserved(status):
    payment = {'channel': 'wechat', 'mode': 'native', 'mock': False, 'status': 'ready',
               'codeUrl': 'weixin://wxpay/bizpayurl?pr=OFFLINE', 'expiresAt': '2026-10-16T12:30:00+08:00'}
    result = _live_order_view({'status': status, 'payment': payment, 'amountFen': 1234, 'points': '777', 'expiresAt': payment['expiresAt']})
    assert result['status'] == status and result['payment'] == payment
    assert result['priceText'] == '12.34' and result['points'] == '777.000'
    assert result['expiresAt'] == payment['expiresAt']
    if status == 'created':
        assert b'<svg' in base64.b64decode(result['qrImage'].split(',')[1])
    else:
        assert result['qrImage'] is None


def test_forward_retry_query_close_and_account_guard(tmp_path):
    store = SubscriptionStore(tmp_path)
    store.save({'session': {'accessToken': 'offline-a'}})
    calls = []
    def upstream(request):
        calls.append(request)
        assert request.url.host == 'offline.invalid'
        assert 'mock-pay' not in request.url.path
        return httpx.Response(200, json={'ok': True, 'data': {'orderId': 'SUB1', 'status': 'paid', 'payment': {'mock': True}}})
    service = SubscriptionService(store, replace(AppSettings(), workbench_platform_mode='live', workbench_api_base_url='http://offline.invalid'),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
    with patch('app.main._subscription_service', return_value=service):
        client = TestClient(app)  # No startup jobs.
        headers = {'Idempotency-Key': 'stable-key', 'X-Payment-Owner': service.payment_owner()}
        for _ in range(2):
            response = client.post('/api/subscription/purchase', json={'planId': 'basic', 'method': '微信支付'}, headers=headers)
            assert response.status_code == 200 and response.json()['status'] == 'paid'
            assert response.headers['cache-control'] == 'no-store'
        assert [r.headers['idempotency-key'] for r in calls] == ['stable-key'] * 2
        assert all(json.loads(r.content) == {'planCode': 'basic', 'payChannel': 'wechat'} for r in calls)
        for action in ('query', 'close'):
            response = client.post('/api/subscription/orders/SUB1/' + action, headers=headers)
            assert response.json()['status'] == 'paid'
            assert calls[-1].url.path.endswith('/SUB1/' + action)
        assert client.post('/api/subscription/purchase', json={'planId': 'basic'}).status_code == 422
        assert client.post('/api/subscription/purchase', json={'planId': 'basic', 'method': '支付宝'}, headers=headers).status_code == 422
        store.save({'session': {'accessToken': 'offline-b'}})
        for endpoint in ('purchase', 'orders/SUB1/query', 'orders/SUB1/close'):
            assert client.post('/api/subscription/' + endpoint, json={'planId': 'basic'} if endpoint == 'purchase' else {}, headers=headers).status_code == 401
        assert len(calls) == 4


def test_inflight_unauthorized_never_refreshes_as_another_account(tmp_path):
    store = SubscriptionStore(tmp_path); store.save({'session': {'accessToken': 'a'}})
    calls = []
    def upstream(request):
        calls.append(request)
        store.save({'session': {'accessToken': 'b'}})
        return httpx.Response(401, json={'ok': False, 'error': {'code': 'unauthorized'}})
    service = SubscriptionService(store, replace(AppSettings(), workbench_platform_mode='live', workbench_api_base_url='http://offline.invalid'),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
    from app.subscription import SubscriptionError
    with pytest.raises(SubscriptionError):
        asyncio.run(service.purchase('basic', idempotency_key='stable-key'))
    assert len(calls) == 1


@pytest.mark.parametrize("refresh_status", [200, 401])
def test_account_switch_during_refresh_cannot_overwrite_new_session(tmp_path, refresh_status):
    store = SubscriptionStore(tmp_path)
    store.save({'session': {'accessToken': 'a', 'refreshToken': 'refresh-a', 'paymentIdentity': 'account-a'}})
    async def upstream(request):
        if request.url.path.endswith('/auth/refresh'):
            store.save({'session': {'accessToken': 'b', 'paymentIdentity': 'account-b'}})
            if refresh_status == 401:
                return httpx.Response(401, json={'ok': False, 'error': {'code': 'unauthorized'}})
            return httpx.Response(200, json={'ok': True, 'data': {'accessToken': 'rotated-a', 'refreshToken': 'rotated-refresh-a'}})
        return httpx.Response(401, json={'ok': False, 'error': {'code': 'unauthorized'}})
    service = SubscriptionService(store, replace(AppSettings(), workbench_platform_mode='live', workbench_api_base_url='http://offline.invalid'),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
    from app.subscription import SubscriptionError
    with pytest.raises(SubscriptionError):
        asyncio.run(service.query_order('SUB1'))
    assert store.load()['session']['accessToken'] == 'b'


def test_legacy_owner_survives_access_rotation(tmp_path):
    store = SubscriptionStore(tmp_path)
    store.save({'session': {'accessToken': 'old-token', 'refreshToken': 'refresh'}})
    def upstream(request):
        if request.url.path.endswith('/auth/refresh'):
            return httpx.Response(200, json={'ok': True, 'data': {'accessToken': 'new-token', 'refreshToken': 'new-refresh'}})
        if request.headers['authorization'] == 'Bearer old-token':
            return httpx.Response(401, json={'ok': False, 'error': {'code': 'unauthorized'}})
        return httpx.Response(200, json={'ok': True, 'data': {'orderId': 'SUB1', 'status': 'created'}})
    service = SubscriptionService(store, replace(AppSettings(), workbench_platform_mode='live', workbench_api_base_url='http://offline.invalid'),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
    owner = service.payment_owner()
    asyncio.run(service.query_order('SUB1'))
    assert service.payment_owner() == owner and service.token() == 'new-token'
