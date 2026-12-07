import subprocess
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

import app.main as main
from assistant_fixture import configured_manager, context_from_response
import test_writing as fixtures


@pytest.fixture
def agent_context(tmp_path):
    store, account, script, tasks = fixtures.WritingWorkspaceTest()._linked_fixture(tmp_path)
    store.save_writing_structure(script['id'], fixtures._structure())
    with patch.object(main, 'workspace_store', store), patch.object(main, 'task_store', tasks), patch.object(main, '_assistant_manager', return_value=configured_manager(store)):
        yield store, account, script


def test_agent_opens_complete_account_scoped_context_without_changing_content(agent_context):
    store, account, script = agent_context
    content = '中文多行\n"引号" & # + $(touch nope) `echo nope`'
    store.save_writing_content(script['id'], content)
    store.record_writing_prompt(account['id'], 'content', '用大白话讲解', False)
    store.append_writing_memory(account['id'], 'content', '少用专业词')
    other = store.create_account('其他账号', 'douyin')
    store.record_writing_prompt(other['id'], 'content', '不该出现的提示词')
    with patch('app.codex_agent.subprocess.run') as run:
        response = TestClient(main.app).post(f"/api/scripts/{script['id']}/writing-agent")
    assert response.status_code == 200, response.text
    args = run.call_args.args[0]
    assert args[:3] == ['/usr/bin/open', '-a', '/test/codex.app']
    query = parse_qs(urlparse(args[3]).query)
    assert Path(query['path'][0]).is_dir()
    prompt = context_from_response(store, response)
    for expected in ['通勤穿搭选题', '制造悬念', '用大白话讲解', '少用专业词', '原文参考', '目标受众']:
        assert expected in prompt
    assert '不该出现的提示词' not in prompt
    assert '关闭' in prompt
    assert content in prompt
    assert '手动' in response.json()['message']
    assert store.get_writing_state(script['id'])['content'] == content
    assert store.get_writing_generation(script['id']) is None


def test_agent_missing_structure_and_foreign_origin_do_not_launch(agent_context):
    store, account, script = agent_context
    empty = store.create_link_script(account['id'], 'empty-task')
    with patch('app.codex_agent.subprocess.run') as run:
        client = TestClient(main.app)
        assert client.post(f"/api/scripts/{empty['id']}/writing-agent").status_code == 409
        assert client.post(f"/api/scripts/{script['id']}/writing-agent", headers={'Origin': 'https://example.com'}).status_code == 403
        run.assert_not_called()


def test_agent_launch_failure_is_reported_without_prompt_leak(agent_context):
    _, _, script = agent_context
    with patch('app.codex_agent.subprocess.run', side_effect=subprocess.CalledProcessError(1, ['private prompt'])):
        response = TestClient(main.app).post(f"/api/scripts/{script['id']}/writing-agent")
    assert response.status_code == 200
    assert response.json()["opened"] is False
    assert response.json()["taskId"]
    assert 'private prompt' not in response.text


def test_agent_does_not_launch_during_generation(agent_context):
    store, _, script = agent_context
    store.start_writing_generation(script['id'], 'active-job', 'content')
    with patch('app.codex_agent.subprocess.run') as run:
        response = TestClient(main.app).post(f"/api/scripts/{script['id']}/writing-agent")
    assert response.status_code == 409
    run.assert_not_called()


def test_agent_rejects_oversized_prompt_without_truncation():
    from app.codex_agent import CodexAgentError, open_codex_prompt
    with patch('app.codex_agent.subprocess.run') as run:
        with pytest.raises(CodexAgentError, match='过长'):
            open_codex_prompt('中' * 100_000, Path('/tmp'))
        run.assert_not_called()
