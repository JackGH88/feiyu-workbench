from test_writing_endings import library, api


def test_global_snapshot_includes_all_accounts_without_script_content(api):
    client, store, a, b = api
    scripts = [store.create_blank_script(a, '第一篇'), store.create_blank_script(b, '第二篇')]
    for index, script in enumerate(scripts):
        store.create_writing_agent_task(script['id'], task_id=f'global-{index}', endpoint='http://localhost/return', token='secret')
    response = client.get('/api/writing-return-notifications')
    assert response.status_code == 200
    assert len(response.json()['items']) == 2
    store.submit_writing_agent_return('global-1', {'submissionId': 'new', 'content': '私有正文'})
    items = client.get('/api/writing-return-notifications').json()['items']
    result = next(item for item in items if item['scriptId'] == scripts[1]['id'])
    assert result['title'] == '第二篇'
    assert result['submissionIds'] == ['new']
    assert result['status'] == 'applied'
    assert '私有正文' not in str(items) and 'secret' not in str(items)


def test_bound_return_pushes_shared_invalidation_only_after_success(api):
    from unittest.mock import patch
    from app import main
    client, store, account, _ = api
    script = store.create_blank_script(account, '仿写回传')
    store.create_writing_agent_task(script['id'], task_id='push-return', endpoint='http://localhost/return', token='secret')
    with patch.object(main.script_import_event_hub, 'publish') as publish:
        assert client.post('/api/writing-agent-tasks/push-return', json={'content':'定稿'}).status_code == 403
        publish.assert_not_called()
        result = client.post('/api/writing-agent-tasks/push-return',
            headers={'X-Writing-Agent-Token':'secret'}, json={'content':'最新定稿','submissionId':'one'})
        assert result.status_code == 200, result.text
        publish.assert_called_once()
        assert store.get_script(script['id'])['content'] == '最新定稿'
