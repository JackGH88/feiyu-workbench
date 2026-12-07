import json
from pathlib import Path

import pytest


def legacy(root):
    (root / 'workspace/scripts').mkdir(parents=True)
    (root / 'downloads/task-1').mkdir(parents=True)
    script = root / 'workspace/scripts/one.json'
    script.write_text(json.dumps({'selectedRewriteModel': 'gpt56', 'content': '用户原文 deepseek 不应改写'}))
    task = root / 'downloads/task-1/task.json'
    task.write_text(json.dumps({'platform': {'parseTaskId': 'abc', 'mediaUrl': 'https://old.invalid/video'},
                                'kieTaskId': 'img-1', 'transcript': {'text': '用户转写'}}))
    (root / 'downloads/task-1/rewrite-kimi.json').write_text('{"model":"kimi","text":"原文"}')
    (root / 'desktop-data-version.json').write_text('{"version":"0.1.33"}')
    return script, task


def migrator():
    from app import desktop_migration
    return desktop_migration


def test_legacy_upgrade_backs_up_converts_and_preserves_text(tmp_path):
    script, task = legacy(tmp_path)
    original = script.read_bytes()
    migrator().prepare(tmp_path, '0.1.41')
    assert json.loads(script.read_text()) == {'selectedRewriteModel': 'text-option-2', 'content': '用户原文 deepseek 不应改写'}
    assert json.loads(task.read_text())['imageTaskId'] == 'img-1'
    assert json.loads(task.read_text())['platform']['mediaUrl'] == '/workbench/v1/tasks/abc/media/mediaUrl'
    assert not task.with_name('rewrite-kimi.json').exists()
    assert json.loads(task.with_name('rewrite-text-option-3.json').read_text())['text'] == '原文'
    assert any(p.read_bytes() == original for p in (tmp_path / 'migration-backups').rglob('*.bin'))
    for name in ('workspace', 'downloads'):
        assert json.loads((tmp_path / name / '.core-data-schema.json').read_text()) == {'version': 2}
    journals = list((tmp_path / 'migration-backups').rglob('journal.json'))
    migrator().prepare(tmp_path, '0.1.41')
    assert list((tmp_path / 'migration-backups').rglob('journal.json')) == journals


def test_fresh_install_initializes_without_migration_backup(tmp_path):
    migrator().prepare(tmp_path, '0.1.41')
    assert not (tmp_path / 'migration-backups').exists()
    assert json.loads((tmp_path / 'workspace/.core-data-schema.json').read_text()) == {'version': 2}


@pytest.mark.parametrize('marker', ['{"version":3}', '{bad'])
def test_invalid_or_future_schema_does_not_touch_data(tmp_path, marker):
    script, _ = legacy(tmp_path)
    before = script.read_bytes()
    (tmp_path / 'workspace/.core-data-schema.json').write_text(marker)
    with pytest.raises(RuntimeError):
        migrator().prepare(tmp_path, '0.1.41')
    assert script.read_bytes() == before
    assert not (tmp_path / 'migration-backups').exists()


def test_downgrade_refused_before_migration(tmp_path):
    script, _ = legacy(tmp_path)
    (tmp_path / 'desktop-data-version.json').write_text('{"version":"9.0.0"}')
    with pytest.raises(RuntimeError):
        migrator().prepare(tmp_path, '0.1.41')
    assert json.loads(script.read_text())['selectedRewriteModel'] == 'gpt56'
    assert not (tmp_path / 'migration-backups').exists()


def test_write_failure_rolls_back_and_retry_succeeds(tmp_path, monkeypatch):
    script, task = legacy(tmp_path)
    originals = {p: p.read_bytes() for p in tmp_path.rglob('*.json')}
    module = migrator()
    real = module.atomic
    failed = False
    def broken(path, data, mode=0o600):
        nonlocal failed
        if path.name == '.core-data-schema.json' and not failed:
            failed = True
            raise OSError('injected full disk')
        return real(path, data, mode)
    monkeypatch.setattr(module, 'atomic', broken)
    with pytest.raises(RuntimeError, match='已恢复原数据'):
        module.prepare(tmp_path, '0.1.41')
    assert all(p.read_bytes() == content for p, content in originals.items())
    assert not task.with_name('rewrite-text-option-3.json').exists()
    assert not list(tmp_path.glob('*/.core-data-schema.json'))
    monkeypatch.setattr(module, 'atomic', real)
    module.prepare(tmp_path, '0.1.41')
    assert json.loads(script.read_text())['selectedRewriteModel'] == 'text-option-2'


@pytest.mark.parametrize('stop_after', ['rewrite-text-option-3.json', '.core-data-schema.json'])
def test_process_death_recovers_durable_journal(tmp_path, stop_after):
    import subprocess
    import sys
    script, _ = legacy(tmp_path)
    code = '''
import os,sys
from pathlib import Path
from app import desktop_migration as m
real=m.atomic
def interrupted(path,data,mode=0o600):
    real(path,data,mode)
    if path.name==sys.argv[2]: os._exit(87)
m.atomic=interrupted
m.prepare(Path(sys.argv[1]),'0.1.41')
'''
    child = subprocess.run([sys.executable, '-c', code, str(tmp_path), stop_after], cwd=Path(__file__).parents[1])
    assert child.returncode == 87
    migrator().prepare(tmp_path, '0.1.41')
    assert json.loads(script.read_text())['selectedRewriteModel'] == 'text-option-2'
    assert not (tmp_path / 'migration-backups/active.json').exists()
    journals = [json.loads(p.read_text()) for p in (tmp_path / 'migration-backups').rglob('journal.json')]
    assert sorted(j['state'] for j in journals) == ['applied', 'rolled-back']


def test_bad_json_and_key_collision_never_mark_ready(tmp_path):
    script, _ = legacy(tmp_path)
    script.write_text('{"rewrites":{"kimi":{},"text-option-3":{}}}')
    with pytest.raises(RuntimeError):
        migrator().prepare(tmp_path, '0.1.41')
    assert not (tmp_path / 'migration-backups').exists()
    script.write_text('{broken')
    with pytest.raises(RuntimeError):
        migrator().prepare(tmp_path, '0.1.41')
    assert not list(tmp_path.glob('*/.core-data-schema.json'))


def test_symlink_data_is_not_followed(tmp_path):
    outside = tmp_path / 'elsewhere'
    outside.mkdir()
    (tmp_path / 'workspace').symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeError):
        migrator().prepare(tmp_path, '0.1.41')
    assert not list(outside.iterdir())


def test_symlink_data_root_produces_a_startup_error(tmp_path):
    outside = tmp_path / 'elsewhere'
    outside.mkdir()
    root = tmp_path / 'linked-data'
    root.symlink_to(outside, target_is_directory=True)
    with pytest.raises(RuntimeError, match='数据目录'):
        migrator().prepare(root, '0.1.42')
    assert not list(outside.iterdir())


def test_desktop_server_runs_upgrade_before_schema_guard(tmp_path):
    import subprocess
    import sys
    fixture = tmp_path / 'Library/Application Support/FeiyuWorkbench'
    legacy(fixture)
    project = Path(__file__).parents[1]
    # Execute the real startup prelude, with only home and port isolated.
    prelude = (project / 'packaging/macos/server.py').read_text().split('\nimport certifi')[0]
    prelude = prelude.replace("('127.0.0.1', 18427)", "('127.0.0.1', 0)")
    code = "from pathlib import Path\nPath.home=classmethod(lambda cls:Path(" + repr(str(tmp_path)) + "))\n"
    code += "__file__=" + repr(str(project / 'packaging/macos/server.py')) + "\n" + prelude
    result = subprocess.run([sys.executable, '-c', code], cwd=project, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads((fixture / 'workspace/scripts/one.json').read_text())['selectedRewriteModel'] == 'text-option-2'


def test_legacy_directory_with_only_opaque_user_json_is_preserved(tmp_path):
    (tmp_path / 'workspace').mkdir()
    opaque = tmp_path / 'workspace/account-memory.json'
    original = b'{"custom":"keep", "model":"kimi"}'
    opaque.write_bytes(original)
    migrator().prepare(tmp_path, '0.1.41')
    assert opaque.read_bytes() == original
    assert (tmp_path / 'workspace/.core-data-schema.json').exists()


@pytest.mark.parametrize('damage', ['backup', 'external-edit'])
def test_recovery_refuses_damaged_backup_or_concurrent_edit(tmp_path, monkeypatch, damage):
    script, _ = legacy(tmp_path)
    module = migrator()
    real = module.atomic
    class PowerLoss(BaseException):
        pass
    def stopped(path, data, mode=0o600):
        real(path, data, mode)
        if path == script:
            raise PowerLoss()
    monkeypatch.setattr(module, 'atomic', stopped)
    with pytest.raises(PowerLoss):
        module.prepare(tmp_path, '0.1.41')
    monkeypatch.setattr(module, 'atomic', real)
    if damage == 'backup':
        next((tmp_path / 'migration-backups').glob('*/*.bin')).write_bytes(b'corrupted')
    else:
        script.write_text('{"content":"edited externally"}')
    before = script.read_bytes()
    with pytest.raises(RuntimeError):
        module.prepare(tmp_path, '0.1.41')
    assert script.read_bytes() == before
    assert (tmp_path / 'migration-backups/active.json').exists()
    assert not list(tmp_path.glob('*/.core-data-schema.json'))
