"""Redemption forwarding contract; no suppliers or real payments."""
import asyncio
from dataclasses import replace
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from app.main import app
from app.settings import AppSettings
from app.subscription import SubscriptionStore, SubscriptionService


def test_redemption_forwarding_and_safe_errors():
    with TemporaryDirectory() as folder:
        store = SubscriptionStore(Path(folder))
        store.save({'session': {'accessToken': 'test-user-token'}})
        calls = []
        def upstream(request):
            import json
            calls.append((request.url.path, json.loads(request.content), request.headers))
            assert request.headers['authorization'] == 'Bearer test-user-token'
            if request.url.path.endswith('/preview'):
                return httpx.Response(200, json={'ok': True, 'data': {'plan': {'code': 'basic', 'name': '基础版', 'version': 7, 'points': '700.000', 'amountFen': 6990}, 'notice': {'message': '未到期的剩余积分继续保留，并按原有效期到期。', 'oldCyclePointsWillExpire': '0.000', 'oldCyclePointsPreserved': True}}})
            if request.headers['idempotency-key'] == 'limited':
                return httpx.Response(429, headers={'Retry-After': '3'}, json={'ok': False, 'error': {'code': 'rate_limited', 'details': {'code': 'SECRET-CODE'}}})
            if request.headers['idempotency-key'] == 'conflict':
                return httpx.Response(409, json={'ok': False, 'error': {'code': 'unfinished_order', 'details': {'orderId': 'SUB-old', 'code': 'SECRET-CODE'}}})
            return httpx.Response(200, json={'ok': True, 'data': {'order': {'orderId': 'SUB1', 'status': 'granted', 'payChannel': 'redeem_code', 'amountFen': 0, 'points': '700.000'}, 'reused': False}})
        service = SubscriptionService(store, replace(AppSettings(), workbench_platform_mode='live', workbench_api_base_url='http://test'), http_client=httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
        with patch('app.main._subscription_service', return_value=service), TestClient(app) as client:
            preview = client.post('/api/subscription/redemptions/preview', json={'code': ' Ab-C ', 'planCode': 'basic'})
            assert preview.status_code == 200
            assert preview.json()['plan']['version'] == 7
            assert preview.json()['notice']['oldCyclePointsPreserved'] is True
            assert preview.json()['notice']['oldCyclePointsWillExpire'] == '0.000'
            body = {'code': ' Ab-C ', 'planCode': 'basic', 'planVersion': 7}
            for _ in range(2):
                result = client.post('/api/subscription/redemptions', json=body, headers={'Idempotency-Key': 'same-key'})
                assert result.status_code == 200
                assert result.headers['cache-control'] == 'no-store'
                assert result.json()['order']['priceText'] == '0.00'
            assert calls[1][1] == calls[2][1] == body
            assert calls[1][2]['idempotency-key'] == calls[2][2]['idempotency-key'] == 'same-key'
            assert [c[0] for c in calls] == ['/workbench/v1/redemptions/preview', '/workbench/v1/redemptions', '/workbench/v1/redemptions']
            limited = client.post('/api/subscription/redemptions', json=body, headers={'Idempotency-Key': 'limited'})
            assert limited.status_code == 429
            assert limited.headers['retry-after'] == '3'
            assert 'SECRET-CODE' not in limited.text
            conflict = client.post('/api/subscription/redemptions', json=body, headers={'Idempotency-Key': 'conflict'})
            assert conflict.json()['detail']['code'] == 'unfinished_order'
            assert conflict.json()['detail']['details'] == {'orderId': 'SUB-old'}
            missing = client.post('/api/subscription/redemptions', json=body)
            assert missing.status_code == 422
            invalid = client.post('/api/subscription/redemptions', json={**body, 'planVersion': 'SECRET-CODE'}, headers={'Idempotency-Key': 'x'})
            assert invalid.status_code == 422
            assert 'SECRET-CODE' not in invalid.text


def test_unfinished_order_requires_explicit_close():
    from unittest.mock import AsyncMock
    service = AsyncMock()
    service.close_order.return_value = {'orderId': 'SUB-old', 'status': 'closed'}
    with patch('app.main._subscription_service', return_value=service), TestClient(app) as client:
        result = client.post('/api/subscription/orders/SUB-old/close')
        assert result.status_code == 200
        assert result.json()['status'] == 'closed'


import pytest
@pytest.mark.parametrize('code,status,word', [
    ('redemption_invalid',404,'无效'),('redemption_used',409,'已使用'),
    ('redemption_expired',409,'过期'),('redemption_revoked',409,'作废'),
    ('redemption_plan_mismatch',409,'不匹配'),('plan_unavailable',409,'下架'),
    ('plan_changed',409,'重新预览'),('redemption_unavailable',409,'状态已变化'),
    ('unauthorized',401,'登录'),('rate_limited',429,'频繁'),
    ('idempotency_conflict',409,'请求标识'),
])
def test_error_codes_keep_actionable_safe_messages(code,status,word):
    from app.subscription import PlatformWorkbenchClient, SubscriptionError
    def upstream(request):
        return httpx.Response(status, json={'ok':False,'error':{'code':code,'message':'SECRET-CODE'}})
    client=PlatformWorkbenchClient('user-token',base_url='http://test',client=httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
    with pytest.raises(SubscriptionError) as error:
        asyncio.run(client.request('POST','/redemptions',json_body={'code':'SECRET-CODE'}))
    assert error.value.code == code and error.value.status_code == status
    assert word in error.value.message and 'SECRET-CODE' not in error.value.message


def test_expired_access_token_refresh_keeps_original_redemption_request():
    from app.subscription import PlatformWorkbenchClient
    seen=[]
    def upstream(request):
        seen.append(request)
        if request.headers['Authorization']=='Bearer expired-test-token':
            return httpx.Response(401,json={'ok':False,'error':{'code':'unauthorized'}})
        return httpx.Response(200,json={'ok':True,'data':{'reused':True}})
    async def refresh(old):
        assert old=='expired-test-token'
        return 'renewed-test-token'
    client=PlatformWorkbenchClient('expired-test-token',base_url='http://test',refresh=refresh,
        client=httpx.AsyncClient(transport=httpx.MockTransport(upstream)))
    result=asyncio.run(client.request('POST','/redemptions',json_body={'code':'fake-fixture','planCode':'basic','planVersion':8},idempotency_key='original-key'))
    assert result['reused'] is True
    assert len(seen)==2 and seen[0].content==seen[1].content
    assert [r.headers['Idempotency-Key'] for r in seen]==['original-key','original-key']
