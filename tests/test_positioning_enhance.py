"""Positioning generation is billed as copy and never saves a profile implicitly."""
import asyncio
import json
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app, enhance_account_positioning, AccountPositioningRequest
from app.subscription import SubscriptionError
from app.workspace import WorkspaceStore


@pytest.fixture
def setup():
    with TemporaryDirectory() as directory:
        from pathlib import Path
        store = WorkspaceStore(Path(directory) / 'workspace', Path(directory) / 'downloads')
        account = store.create_account('定位测试', 'douyin')
        store.save_account_positioning(account['id'], '原定位', '原人群')
        model = AsyncMock(return_value={'content': json.dumps({
            'businessPositioning': '完善的商业定位', 'targetAudience': '完善的人群'}), 'finishReason': 'stop'})
        with patch('app.main.workspace_store', store), patch('app.main._require_workbench'), \
             patch('app.main._workbench_service', return_value=object()), \
             patch('app.main.workbench.generate_text_result', model):
            yield store, account['id'], model, TestClient(app)


def test_current_draft_generation_then_explicit_save(setup):
    store, account, model, http = setup
    url = f'/api/accounts/{account}/positioning'
    result = http.post(url + '/enhance', json={'businessPositioning': '最新未保存定位', 'targetAudience': ''})
    assert result.status_code == 200
    call = model.call_args.kwargs
    assert call['scene'] == 'title_copy'
    assert call['business_context'] == {'source': 'settings', 'action': 'enhance_positioning',
                                       'trigger': 'manual', 'accountId': account, 'accountName': '定位测试'}
    assert json.loads(call['messages'][1]['content'])['businessPositioning'] == '最新未保存定位'
    assert store.read_account_positioning(account)['businessPositioning'] == '原定位'
    assert http.put(url, json=result.json()).status_code == 200
    assert http.get(url).json()['profile'] == result.json()
    model.assert_awaited_once()


@pytest.mark.parametrize('body', [{}, {'businessPositioning': '  ', 'targetAudience': '\n'},
                                 {'businessPositioning': '字' * 2001}, {'targetAudience': 12}])
def test_invalid_input_never_calls_model(setup, body):
    store, account, model, http = setup
    assert http.post(f'/api/accounts/{account}/positioning/enhance', json=body).status_code in (400, 422)
    model.assert_not_awaited()


def test_missing_account_never_calls_model(setup):
    _, _, model, http = setup
    assert http.post('/api/accounts/unknown/positioning/enhance', json={'targetAudience': '新手'}).status_code == 400
    model.assert_not_awaited()


@pytest.mark.parametrize('content,finish', [('not json', 'stop'), ('[]', 'stop'),
    ('{"businessPositioning":"a"}', 'stop'),
    (json.dumps({'businessPositioning': '', 'targetAudience': 'b'}), 'stop'),
    (json.dumps({'businessPositioning': 123, 'targetAudience': 'b'}), 'stop'),
    (json.dumps({'businessPositioning': '字' * 2001, 'targetAudience': 'b'}), 'stop'),
    (json.dumps({'businessPositioning': 'a', 'targetAudience': 'b'}), 'length')])
def test_invalid_result_keeps_saved_profile_without_retry(setup, content, finish):
    store, account, model, http = setup
    model.return_value = {'content': content, 'finishReason': finish}
    result = http.post(f'/api/accounts/{account}/positioning/enhance', json={'targetAudience': '新手'})
    assert result.status_code == 502
    assert store.read_account_positioning(account)['businessPositioning'] == '原定位'
    model.assert_awaited_once()


@pytest.mark.parametrize('code,status', [('insufficient_points', 402), ('unauthorized', 401), ('service_unavailable', 503)])
def test_platform_errors_are_preserved_and_lock_released(setup, code, status):
    store, account, model, http = setup
    model.side_effect = SubscriptionError(code, '服务暂不可用', status_code=status)
    url = f'/api/accounts/{account}/positioning/enhance'
    result = http.post(url, json={'targetAudience': '新手'})
    assert result.status_code == status
    assert result.json()['detail']['code'] == code
    model.side_effect = None
    assert http.post(url, json={'targetAudience': '新手'}).status_code == 200
    assert store.read_account_positioning(account)['businessPositioning'] == '原定位'


def test_concurrent_requests_make_only_one_paid_call(setup):
    _, account, model, _ = setup
    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()
        result = model.return_value
        async def pending(*args, **kwargs):
            started.set()
            await release.wait()
            return result
        model.side_effect = pending
        payload = AccountPositioningRequest(targetAudience='新手')
        first = asyncio.create_task(enhance_account_positioning(account, payload))
        await started.wait()
        try:
            with pytest.raises(HTTPException) as exc:
                await enhance_account_positioning(account, payload)
            assert exc.value.status_code == 409
        finally:
            release.set()
            await first
        model.assert_awaited_once()
    asyncio.run(scenario())
