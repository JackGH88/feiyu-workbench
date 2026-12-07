from copy import deepcopy
from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path

import pytest


def module():
    assert find_spec('app.home_advice') is not None, 'Account advice backend is not implemented'
    from app import home_advice
    return home_advice


def works():
    return [{'id': str(i), 'title': '实操', 'publishedAtIso': '2026-09-20T10:00:00+08:00',
             'collectedAt': '2026-09-28T10:00:00+08:00', 'metrics': {'saves': i if i < 5 else None},
             'factors': {}, 'note': ''} for i in range(6)]


def prepare(items=None, profile=None):
    return module().prepare_context(profile or {'businessPositioning': 'AI办公', 'targetAudience': '职场人'},
                                    works() if items is None else items, {}, now=datetime(2026,9,28,tzinfo=timezone.utc))


def test_five_valid_samples_missing_values_are_not_zero():
    ctx = prepare()
    assert ctx['ready']
    metric = next(x for x in ctx['metrics'] if x['key'] == 'saves')
    assert metric['count'] == 5
    assert metric['value'] == 2
    assert not prepare(works()[:4])['ready']


def test_fingerprint_ignores_collection_time_but_tracks_content():
    items = works()
    initial = prepare(items)
    for item in items:
        item['collectedAt'] = '2026-09-29T00:00:00Z'
    assert prepare(items)['fingerprint'] == initial['fingerprint']
    items[0]['note'] = '开头先展示结果'
    assert prepare(items)['fingerprint'] != initial['fingerprint']


def test_window_and_profile_gate():
    assert not prepare(profile={'businessPositioning': '【待完善】', 'targetAudience': '职场人'})['ready']
    items = works()
    items[0]['publishedAtIso'] = '2020-01-01T00:00:00Z'
    assert not prepare(items)['ready']


def test_invalid_references_and_group_rejected():
    m = module(); ctx = prepare()
    answer = {'title': '尝试先展示结果', 'reason': '有待验证', 'hypothesis': '演示或许更清楚',
              'topicTitle': 'AI会议纪要', 'angle': '先展示结果', 'references': ['foreign'], 'metricKey': 'saves', 'groupKey': ''}
    with pytest.raises(ValueError):
        m.validate_answer(answer, ctx)
    answer['references'] = ['0']; answer['groupKey'] = 'imaginary'
    with pytest.raises(ValueError):
        m.validate_answer(answer, ctx)


def test_daily_auto_attempt_survives_failure_restart_and_isolation(tmp_path):
    m = module(); store = m.AdviceStore(tmp_path)
    store.configure('a', True, '1.000', '2026-09-27T00:00:00Z')
    assert store.due('a', 'new', '2026-09-28T00:00:00Z', day='2026-09-28')
    store.begin('a', 'schedule', '2026-09-28', 'new')
    store.fail('a', '生成失败')
    reopened = m.AdviceStore(tmp_path)
    assert not reopened.due('a', 'new', '2026-09-28T00:00:00Z', day='2026-09-28')
    assert not reopened.get('b')['enabled']
    assert reopened.get('a')['status'] == 'failed'


def test_old_advice_preserved_and_manual_success_counts_for_today(tmp_path):
    m=module(); store=m.AdviceStore(tmp_path)
    store.configure('a', True, '1', '')
    store.begin('a', 'manual', '2026-09-28', 'one')
    store.succeed('a', {'id':'old','title':'旧建议'}, 'one', '2026-09-28')
    store.begin('a', 'manual', '2026-09-28', 'two')
    store.fail('a', '余额不足')
    assert store.get('a')['advice']['id'] == 'old'
    assert not store.due('a', 'two', '2026-09-28T00:00:00Z', day='2026-09-28')


def test_topic_creation_idempotency_is_persisted_with_topic(tmp_path):
    from app.workspace import WorkspaceStore
    store = WorkspaceStore(tmp_path / 'workspace', tmp_path / 'downloads')
    account = store.create_account('test', 'douyin')['id']
    fields = {'title': 'AI实操', 'category': 'test', 'format': 'video', 'sourceAdviceId': 'advice-1', 'sourceWorkIds': ['w1']}
    first = store.create_topic(account, fields)
    second = store.create_topic(account, fields)
    assert first['id'] == second['id']
    assert second['sourceWorkIds'] == ['w1']
    assert len(store.list_topics(account)['items']) == 1


def test_single_model_call_and_reject_malformed_preserves_old(tmp_path, monkeypatch):
    import types
    m = module()
    store = m.AdviceStore(tmp_path)
    store.succeed('a', {'id': 'old'}, 'old', 'yesterday')
    class Service:
        async def balance(self): return {'available': '10'}
    async def run_io(fn, *args, **kwargs): return fn(*args, **kwargs)
    async def business(*args, **kwargs): return {'source': 'review', 'accountId': 'a'}
    deps = types.SimpleNamespace(run_io=run_io, _workbench_service=Service, _business_context=business)
    runtime = m.AdviceRuntime(store, deps)
    async def price(): return '1'
    runtime.price = price
    calls=[]
    async def generate(*args, **kwargs):
        calls.append(kwargs)
        return {'content': 'bad json'}
    monkeypatch.setattr(m.workbench, 'generate_text_result', generate)
    import asyncio
    asyncio.run(runtime.run('a', prepare(), 'manual', '1'))
    assert len(calls) == 1
    assert calls[0]['business_context']['action'] == 'home_advice'
    assert store.get('a')['status'] == 'failed'
    assert store.get('a')['advice']['id'] == 'old'


def runtime_fixture(tmp_path):
    import types, logging
    m=module()
    from app.workspace import WorkspaceStore
    from app.review import ReviewStore
    workspace=WorkspaceStore(tmp_path/'workspace', tmp_path/'downloads')
    account=workspace.create_account('test', 'douyin')['id']
    other=workspace.create_account('other', 'douyin')['id']
    review=ReviewStore(tmp_path/'workspace')
    async def io(fn,*args,**kwargs): return fn(*args,**kwargs)
    async def business(*args, **kwargs): return {'source':'review', 'accountId':kwargs.get('account_id')}
    deps=types.SimpleNamespace(run_io=io, workspace_store=workspace, review_store=review,
                              _business_context=business, logger=logging.getLogger('test'))
    runtime=m.AdviceRuntime(m.AdviceStore(tmp_path/'workspace'), deps)
    return runtime,account,other


def test_read_endpoints_never_generate_or_quote_and_unknown_account_404(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    runtime,aid,other=runtime_fixture(tmp_path)
    app=FastAPI();app.include_router(module().router(runtime))
    client=TestClient(app)
    result=client.get(f'/api/accounts/{aid}/home/advice')
    assert result.status_code == 200
    assert result.json()['enabled'] is False
    assert result.json()['ready'] is False
    assert not runtime.jobs
    assert client.get('/api/accounts/missing/home/advice').status_code == 404
    response=client.post(f'/api/accounts/{aid}/home/advice/refresh',json={'expectedPoints':'1'})
    assert response.status_code == 200
    assert not runtime.jobs


def test_topic_route_cannot_use_other_accounts_advice(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    runtime,aid,other=runtime_fixture(tmp_path)
    runtime.store.succeed(aid,{'id':'advice','references':[{'id':'work'}]},'x','today')
    app=FastAPI();app.include_router(module().router(runtime));client=TestClient(app)
    fields={'title':'meeting','category':'test','format':'video'}
    assert client.post(f'/api/accounts/{other}/home/advice/advice/topic',json=fields).status_code == 409
    first=client.post(f'/api/accounts/{aid}/home/advice/advice/topic',json=fields)
    assert first.status_code == 200
    second=client.post(f'/api/accounts/{aid}/home/advice/advice/topic',json=fields)
    assert first.json()['id']==second.json()['id']


def test_schedule_consumes_sync_once_and_deduplicates_manual(tmp_path):
    import asyncio
    async def scenario():
        runtime,aid,_=runtime_fixture(tmp_path)
        ctx=prepare()
        async def context(account): return ctx
        runtime.context=context
        runtime.store.configure(aid,True,'1','')
        runtime.deps.review_store.record_status(aid,'success','done')
        gate=asyncio.Event();calls=[]
        async def run(*args):
            calls.append(args)
            await gate.wait()
            runtime.store.fail(aid,'test failed')
        runtime.run=run
        await asyncio.gather(runtime.start(aid,trigger='schedule'),runtime.start(aid,ceiling='1'))
        await asyncio.sleep(0)
        assert len(calls)==1
        gate.set()
        await asyncio.gather(*list(runtime.jobs.values()))
        await runtime.start(aid,trigger='schedule')
        assert len(calls)==1
        state=runtime.store.get(aid)
        assert not runtime.store.due(aid,'new',state['processedSync'],day='2099-01-01')
    asyncio.run(scenario())


def test_valid_group_computes_evidence_and_includes_all_members():
    items=works()
    for item in items[:3]: item['factors']={'topic':{'id':'test','name':'实操'}}
    ctx=prepare(items)
    answer={'title':'尝试延伸实操','reason':'参考已保存的分类','hypothesis':'可能适合延伸',
            'topicTitle':'会议纪要','angle':'演示操作','references':['0'],'metricKey':'saves','groupKey':'topic:实操'}
    result=module().validate_answer(answer,ctx)
    assert result['evidence'][0]['value']==1
    assert result['evidence'][1]['value']==2
    assert [r['id'] for r in result['references']]==['0','1','2']


def test_generation_success_and_price_or_balance_block_before_submit(tmp_path, monkeypatch):
    import asyncio,json
    async def scenario():
        runtime,aid,_=runtime_fixture(tmp_path)
        ctx=prepare(); calls=[]
        class Service:
            available='10'
            async def balance(self): return {'available':self.available}
        service=Service();runtime.deps._workbench_service=lambda:service
        async def price():return '1'
        runtime.price=price
        async def generate(*args,**kwargs):
            calls.append(kwargs)
            return {'content':json.dumps({'title':'尝试做实操','reason':'参考近期作品','hypothesis':'具体演示或许更好',
              'topicTitle':'AI会议纪要','angle':'演示流程','references':['0'],'metricKey':'saves','groupKey':''})}
        monkeypatch.setattr(module().workbench,'generate_text_result',generate)
        service.available='0'
        await runtime.run(aid,ctx,'manual','1')
        assert not calls
        service.available='10'
        await runtime.run(aid,ctx,'manual','0.5')  # Old stored price must not block the current backend price.
        assert len(calls)==1
        stored=runtime.store.get(aid)
        assert stored['status']=='ready'
        assert stored['advice']['evidence'][0]['value']==2
        assert stored['advice']['references'][0]['id']=='0'
        assert calls[0]['max_charge_points']=='1'
    asyncio.run(scenario())


def test_platform_final_requote_does_not_submit_above_confirmed_price(monkeypatch):
    import asyncio
    m=module()
    class Client:
        async def quote(self,**kwargs): return {'pointsAmount':'2.000','quoteId':'q'}
        async def text(self,**kwargs): raise AssertionError('Must not submit above price ceiling')
    class Service:
        def business_client(self):return Client()
    with pytest.raises(m.SubscriptionError,match='价格已变化'):
        asyncio.run(m.workbench.generate_text_result(Service(),scene='review_factors',messages=[],max_charge_points='1'))


def test_restart_blocks_automatic_resubmit_of_uncertain_input(tmp_path):
    m=module();store=m.AdviceStore(tmp_path)
    store.configure('a',True,'1','')
    store.begin('a','manual','2026-09-27','same')
    store.reset_running()
    assert not store.due('a','same','2026-09-28T00:00:00Z',day='2026-09-28')


def test_readiness_reason_distinguishes_saved_profile_from_insufficient_data():
    assert prepare(works()[:4])['reasonCode'] == 'insufficient_data'
    assert prepare(profile={'businessPositioning':'【待完善】','targetAudience':'职场人'})['reasonCode'] == 'profile_incomplete'
    assert prepare()['reasonCode'] == ''


def test_enable_auto_needs_no_frontend_price_confirmation(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    runtime,aid,_=runtime_fixture(tmp_path)
    app=FastAPI();app.include_router(module().router(runtime))
    response=TestClient(app).put(f'/api/accounts/{aid}/home/advice/config',json={'enabled':True})
    assert response.status_code==200
    assert response.json()['enabled'] is True
