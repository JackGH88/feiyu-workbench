from pathlib import Path
from tempfile import TemporaryDirectory
from app.author_identity import read_author_identity
from app.monitor import MonitorStore


def test_history_identity():
    assert read_author_identity({'mediaMetadata': {'site': 'douyin', 'author': {'id': '123', 'username': 'abc'}}}) == {'platform': 'douyin', 'uid': '123', 'uniqueId': 'abc'}
    assert read_author_identity({'authorIdentity': {'platform': 'douyin', 'uid': '456'}, 'mediaMetadata': {'site': 'douyin', 'author': {'id': '123'}}})['uid'] == '456'


def test_local_matching_and_idempotent_follow():
    with TemporaryDirectory() as directory:
        store = MonitorStore(Path(directory))
        blogger = store.upsert_blogger({'secUserId': 'MS4wLjABAAAAexample', 'uid': '123', 'uniqueId': 'abc', 'nickname': '作者'})
        identity = {'platform': 'douyin', 'uid': '123', 'uniqueId': 'abc'}
        assert store.author_status('a', identity)['bloggerId'] == blogger['id']
        assert store.author_status('a', identity)['following'] is False
        assert store.author_status('a', {'platform':'douyin','uid':'999','uniqueId':'abc'})['bloggerId'] == ''
        store.follow_local_author('a', identity)
        store.update_follow('a', blogger['id'], {'enabled': False, 'note': '保留'})
        store.follow_local_author('a', identity)
        assert store.get_blogger(blogger['id'])['follows']['a']['enabled'] is False
        assert store.get_blogger(blogger['id'])['follows']['a']['note'] == '保留'
        assert store.author_status('b', identity)['following'] is False
        assert store.author_status('a', {'platform':'weixin','uid':'123'})['bloggerId'] == ''


def test_ambiguous_handle_and_invalid_profile():
    with TemporaryDirectory() as directory:
        store = MonitorStore(Path(directory))
        for uid in ('1', '2'):
            store.upsert_blogger({'secUserId': 'MS4wLjABAAAA' + uid, 'uid': uid, 'uniqueId': 'same'})
        assert not store.author_status('a', {'platform': 'douyin', 'uniqueId': 'same'})['bloggerId']
        assert store.author_status('a', {'platform': 'douyin', 'uid': '1', 'uniqueId': 'same'})['bloggerId']
        store.upsert_blogger({'secUserId': 'https://invalid.example', 'uid': '3'})
        assert not store.author_status('a', {'platform': 'douyin', 'uid': '3'})['profileUrl']


def test_author_endpoints_are_local_and_account_scoped():
    from unittest.mock import patch, MagicMock
    from fastapi.testclient import TestClient
    from app.workspace import WorkspaceStore
    import app.main as main
    with TemporaryDirectory() as directory:
        root = Path(directory)
        workspace = WorkspaceStore(root / 'workspace', root / 'downloads')
        account = workspace.create_account('测试账号', 'both')
        other = workspace.create_account('其他账号', 'both')
        record = workspace.create_breakdown(account['id'], 'test-task')
        monitor = MonitorStore(root / 'workspace')
        blogger = monitor.upsert_blogger({'secUserId': 'MS4wLjABAAAAexample', 'uid': '123', 'uniqueId': 'abc'})
        task_store = MagicMock()
        task_store.workspace.return_value = {'authorIdentity': {'platform':'douyin','uid':'123','uniqueId':'abc'}}
        with patch.object(main, 'workspace_store', workspace), patch.object(main, 'monitor_store', monitor), patch.object(main, 'task_store', task_store), patch.object(main, '_data_client', side_effect=AssertionError('no paid query')), patch.object(main, '_start_monitor_collection', side_effect=AssertionError('no immediate collection')):
            client = TestClient(main.app)
            url = f"/api/accounts/{account['id']}/breakdowns/{record['id']}/author"
            assert client.get(url).json()['following'] is False
            assert client.post(url + '/monitor').json()['following'] is True
            monitor.update_follow(account['id'], blogger['id'], {'enabled': False})
            assert client.post(url + '/monitor').json()['following'] is True
            assert monitor.get_blogger(blogger['id'])['follows'][account['id']]['enabled'] is False
            assert client.get(url.replace(account['id'], other['id'])).status_code >= 400
            assert client.post(url.replace(account['id'], other['id']) + '/monitor').status_code >= 400
            assert not monitor.author_status(other['id'], task_store.workspace.return_value['authorIdentity'])['following']


def test_saved_identity_without_site_keeps_ids_and_infers_platform():
    assert read_author_identity({'authorIdentity': {'platform': '', 'uid': '123', 'uniqueId': 'abc'}}, '文案 https://v.douyin.com/example/') == {'platform':'douyin','uid':'123','uniqueId':'abc'}
