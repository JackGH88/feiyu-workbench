from pathlib import Path
import pytest
from app.workspace import WorkspaceStore
from app.writing_agent_task import build_draft_agent_prompt

@pytest.fixture
def library(tmp_path):
    store = WorkspaceStore(tmp_path / 'workspace', tmp_path / 'downloads')
    a = store.create_account('A', 'both')['id']
    b = store.create_account('B', 'both')['id']
    return store, a, b

@pytest.mark.parametrize('key', ['hooks', 'structures', 'endings'])
def test_presets_are_editable_isolated_and_deletions_persist(library, key):
    store, a, b = library
    original = store.list_writing_assets(a)[key][0]
    updated = store.update_account_writing_asset(a, original['id'], {'name': '修改后', 'note': '新说明'})
    assert updated['id'] == original['id'] and updated['description'] == '新说明'
    assert store.list_writing_assets(b)[key][0] == original
    store.delete_account_writing_asset(a, original['id'])
    reopened = WorkspaceStore(store._writing_assets_path.parent, store._writing_assets_path.parent.parent / 'downloads')
    assert original['id'] not in {x['id'] for x in reopened.list_writing_assets(a)[key]}
    assert reopened.list_writing_assets(b)[key][0] == original


def test_legacy_missing_kinds_and_custom_ownership(library):
    store, a, b = library
    store._write_writing_assets({'accounts': {a: {'hook': []}}})
    assert len(store.list_writing_assets(a)['endings']) == 6
    asset = store.create_writing_asset(a, {'kind': 'ending', 'name': '行动', 'content': '试一次'})
    with pytest.raises(KeyError):
        store.update_account_writing_asset(b, asset['id'], {'name': '越界'})
    with pytest.raises(KeyError):
        store.delete_account_writing_asset(b, asset['id'])
    assert store.update_writing_asset(asset['id'], {'name': '新行动'})['name'] == '新行动'


def test_ending_snapshot_and_prompt(library):
    store, a, _ = library
    ending = store.list_writing_assets(a)['endings'][0]
    script = store.create_script_draft(a, {'topic': '整理资料', 'ending': ending})
    snapshot = script['creation']['ending']
    store.update_account_writing_asset(a, ending['id'], {'content': '改变后的结尾'})
    assert snapshot['content'] == ending['content']
    assert store.get_script(script['id'])['creation']['ending'] == snapshot
    prompt = build_draft_agent_prompt(creation=script['creation'], profile={}, memory={}, descriptor_path='')
    assert '结尾引导' in prompt and ending['content'] in prompt
    assert prompt.count(ending['example'].removeprefix('例：')) == 1

@pytest.fixture
def api(library, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    store, a, b = library
    monkeypatch.setattr(main, 'workspace_store', store)
    return TestClient(main.app), store, a, b


def test_scoped_api_and_ending_preview(api):
    client, store, a, b = api
    base = f'/api/accounts/{a}/writing-assets'
    for key in ['hooks', 'structures', 'endings']:
        item = client.get(base).json()[key][0]
        url = base + '/' + item['id']
        assert client.patch(url, json={'name': '更新', 'note': '更新说明'}).status_code == 200
        assert client.patch(url, json={'name': ' '}).status_code == 400
        assert client.patch(url, json={'kind': 'ending'}).status_code == 422
        assert client.delete(url).status_code == 204
        assert client.patch(url, json={'name': '再次更新'}).status_code == 404
        assert client.get(f'/api/accounts/{b}/writing-assets').json()[key][0] == item
    created = client.post(base, json={'kind': 'ending', 'name': '定制结尾', 'content': '邀请观众实践一次'}).json()
    assert client.delete(f'/api/accounts/{b}/writing-assets/{created["id"]}').status_code == 404
    selection = {k: created[k] for k in ('id', 'name', 'content', 'note', 'example', 'steps', 'format')}
    payload = {'topic': '整理资料', 'ending': selection}
    preview = client.post(f'/api/accounts/{a}/writing-agent/preview', json=payload)
    assert preview.status_code == 200, preview.text
    assert '邀请观众实践一次' in preview.text
    draft = client.post(f'/api/accounts/{a}/scripts/draft', json=payload)
    assert draft.status_code == 200, draft.text
    assert draft.json()['creation']['ending']['content'] == created['content']
    assert client.patch('/api/writing-assets/' + created['id'], json={'name': '旧接口兼容'}).status_code == 200


def test_recommendation_review_inputs_do_not_require_hook_templates(library):
    from unittest.mock import Mock
    from datetime import datetime, timezone
    from app.radar_ai import build_account_inputs
    store, account, _ = library
    review = Mock()
    review.recommendation_works.return_value = []
    now = datetime(2026, 10, 22, tzinfo=timezone.utc)
    before = build_account_inputs(account, store, review, now=now)
    for item in store.list_writing_assets(account)['hooks']:
        store.delete_account_writing_asset(account, item['id'])
    after = build_account_inputs(account, store, review, now=now)
    assert after == before
    assert after['review']['total'] == 0
    assert after['review']['gaps']

@pytest.mark.parametrize('source', ['monitor', 'radar'])
def test_recommendation_context_accepts_empty_hook_library(library, monkeypatch, source):
    import asyncio
    from unittest.mock import Mock
    from app import main
    store, account, _ = library
    for item in store.list_writing_assets(account)['hooks']:
        store.delete_account_writing_asset(account, item['id'])
    service = Mock()
    service.list_follows.return_value = {'items': [{'id': 'f'}]}
    service.account_keyword_ids.return_value = ['k']
    service.recommendation_works.return_value = [{'id': str(i)} for i in range(3)]
    service.dismissed_recommendations.return_value = []
    service.trend_rows.return_value = []
    review = Mock()
    review.recommendation_works.return_value = []
    monkeypatch.setattr(main, 'review_store', review)
    monkeypatch.setattr(main, source + '_store', service)
    monkeypatch.setattr(main, 'workspace_store', store)
    result = asyncio.run(getattr(main, '_' + source + '_recommendation_context')(account))
    assert not result.get('skip')
    assert len(result['works']) == 3
    assert result['context']['review']['total'] == 0
