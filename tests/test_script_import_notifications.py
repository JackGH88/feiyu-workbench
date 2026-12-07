import asyncio
import json
from unittest.mock import patch

from app.script_import import ScriptImporter
from app.script_import_events import ImportEventHub
from test_writing_endings import library, api


def body(store, account, **changes):
    return {'workbenchId': ScriptImporter(store).identity(), 'accountId': account,
            'submissionId': 'one', 'title': '通知验证', 'content': '私密正文', 'forceNew': False, **changes}


def test_durable_notices_are_minimal_idempotent_and_scoped(api):
    client, store, a, b = api
    assert client.get('/api/script-import/notifications').json()['items'] == []
    request = body(store, a)
    first = client.post('/api/script-import', json=request).json()
    client.post('/api/script-import', json=request)
    snapshot = client.get('/api/script-import/notifications').json()
    assert len(snapshot['items']) == 1
    notice = snapshot['items'][0]
    assert notice['accountName'] == 'A' and notice['result'] == 'created'
    assert '私密正文' not in json.dumps(snapshot, ensure_ascii=False)
    assert 'content' not in notice and 'submissionId' not in notice
    reused = client.post('/api/script-import', json={**request, 'submissionId': 'two'}).json()
    assert reused['scriptId'] == first['scriptId']
    assert {n['result'] for n in ScriptImporter(store).notifications()['items']} == {'created', 'reused'}
    fresh = type(store)(store._workspace_dir, store._download_dir)
    assert ScriptImporter(fresh).notifications() == ScriptImporter(store).notifications()
    store.move_script(first['scriptId'], b)
    assert ScriptImporter(store).notifications()['items'] == []


def test_pending_failures_and_legacy_receipts_are_silent(api):
    client, store, a, _ = api
    importer = ScriptImporter(store)
    with patch.object(importer, '_finish', side_effect=OSError('interrupted')):
        try:
            importer.save(body(store, a))
        except OSError:
            pass
    assert importer.notifications()['items'] == []
    result = importer.save(body(store, a))
    assert len(importer.notifications()['items']) == 1
    store.delete_script(result['scriptId'])
    assert importer.notifications()['items'] == []
    # Legacy v1 receipts do not acquire fresh notifications just by being read.
    receipt = next((importer.root/'receipts').glob('*.json'))
    data = json.loads(receipt.read_text()); data.pop('notice')
    receipt.write_text(json.dumps(data))
    assert importer.notifications()['items'] == []


def test_only_success_publishes_and_endpoints_are_local(api):
    from app import main
    client, store, a, _ = api
    with patch.object(main.script_import_event_hub, 'publish') as publish:
        assert client.post('/api/script-import', json=body(store, a, content='')).status_code == 422
        publish.assert_not_called()
        assert client.post('/api/script-import', json=body(store, a)).status_code == 200
        publish.assert_called_once()
    for url in ('/api/script-import/notifications', '/api/script-import/events'):
        assert client.get(url, headers={'Origin':'https://evil.example'}).status_code == 403


def test_stream_connect_coalesce_disconnect_and_restart():
    async def exercise():
        hub = ImportEventHub()
        stream = hub.stream()
        assert 'event: ready' in await stream.__anext__()
        hub.publish(); hub.publish()
        assert 'event: change' in await stream.__anext__()
        assert len(hub.queues) == 1
        hub.pause()
        try:
            await stream.__anext__()
            assert False
        except StopAsyncIteration:
            pass
        assert not hub.queues
        hub.resume()
        again = hub.stream()
        assert 'event: ready' in await again.__anext__()
        await again.aclose()
        assert not hub.queues
    asyncio.run(exercise())
