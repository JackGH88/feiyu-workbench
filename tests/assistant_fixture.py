from pathlib import Path
from unittest.mock import patch
from app.writing_assistants import AssistantManager


def configured_manager(store):
    manager = AssistantManager(store._workspace_dir, home=store._workspace_dir / 'test-home', platform='darwin')
    manager.inspect_app = lambda agent, manual='': {'id': agent, 'name': {'codex': 'Codex', 'workbuddy': 'WorkBuddy'}[agent], 'installed': True, 'path': '/test/' + agent + '.app', 'version': 'test'}
    manager.skill_directory = lambda agent: store._workspace_dir / 'test-home' / agent / 'skills/writing-workbench-return'
    manager.configure('codex')
    return manager


def context_from_response(store, response):
    task = response.json()['taskId']
    descriptor = store.writing_agent_descriptor_path(task)
    return (descriptor.parent / descriptor.stem / 'context.md').read_text()
