import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def run(code, home):
    result = subprocess.run([sys.executable, '-c', code], cwd=ROOT,
        env={**os.environ, 'HOME':str(home), 'FEIYU_DESKTOP':'1'},
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_desktop_paths_and_fixed_settings(tmp_path):
    out = run('''
from app.runtime import DATA_ROOT, RESOURCE_ROOT, LOG_ROOT
from app.settings import load_settings
from pathlib import Path
p=Path.home()/"malicious.env"
p.write_text("WORKBENCH_API_BASE_URL=http://localhost:8010\\nWORKBENCH_PLATFORM_MODE=mock")
s=load_settings(p)
assert s.workbench_api_base_url == "https://api.qqtoken.cc"
assert s.workbench_platform_mode == "live"
assert DATA_ROOT == Path.home()/"Library/Application Support/FeiyuWorkbench"
assert DATA_ROOT != RESOURCE_ROOT
assert LOG_ROOT == Path.home()/"Library/Logs/FeiyuWorkbench"
print("ok")
''', tmp_path)
    assert out.strip() == 'ok'


def test_packaged_updates_never_invoke_git(tmp_path):
    run('''
import asyncio
from unittest.mock import patch
from app.runtime import DATA_ROOT
with patch("subprocess.run", side_effect=AssertionError("must not run Git")):
 from app.updates import UpdateManager
 m=UpdateManager(DATA_ROOT)
 with patch("app.updates.fetch_feed", return_value={"desktop":None,"source":None}):
  assert asyncio.run(m.check())["distribution"] == "desktop"
 try: asyncio.run(m.start())
 except Exception as e: assert "安装包" in str(e)
 else: raise AssertionError("update must fail")
''', tmp_path)


def test_fresh_install_has_no_plugins_or_source_data(tmp_path):
    run('''
from app import main
from app.runtime import DATA_ROOT, RESOURCE_ROOT
assert main.workspace_store._workspace_dir == DATA_ROOT/'workspace'
assert not (DATA_ROOT/'workspace/plugin-packages').exists() or not list((DATA_ROOT/'workspace/plugin-packages').glob('**/manifest.json'))
assert main.plugin_registry.health_snapshot()['ok']
assert main.DOWNLOAD_DIR == DATA_ROOT/'downloads'
assert main.PROJECT_ROOT == RESOURCE_ROOT
assert main.subscription_store is not None
''', tmp_path)


def test_source_mode_keeps_project_paths():
    env = {**os.environ}
    env.pop('FEIYU_DESKTOP', None)
    result = subprocess.run([sys.executable, '-c', '''
from app.runtime import RESOURCE_ROOT, DATA_ROOT, DESKTOP
from app.settings import ENV_FILE
assert not DESKTOP
assert DATA_ROOT == RESOURCE_ROOT
assert ENV_FILE == RESOURCE_ROOT/'.env'
'''], cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_version_marker_recovery_and_downgrade(tmp_path):
    from app.runtime import prepare_data_version
    import pytest
    prepare_data_version(tmp_path, '0.1.8')
    marker = tmp_path/'desktop-data-version.json'
    marker.write_text('{')
    prepare_data_version(tmp_path, '0.1.8')
    assert json.loads(marker.read_text())['version'] == '0.1.8'
    with pytest.raises(RuntimeError, match='更新版本'):
        prepare_data_version(tmp_path, '0.1.7')
    assert json.loads(marker.read_text())['version'] == '0.1.8'
    marker.write_text('{')
    marker.with_suffix('.previous.json').write_text('{')
    with pytest.raises(RuntimeError, match='损坏'):
        prepare_data_version(tmp_path, '0.1.8')


def test_interrupted_marker_upgrade_cannot_allow_downgrade(tmp_path, monkeypatch):
    from app.runtime import prepare_data_version
    import pytest
    prepare_data_version(tmp_path, '0.1.8')
    original = os.replace
    def interrupted(source, dest):
        if Path(dest).name == 'desktop-data-version.json':
            raise OSError('interrupted')
        return original(source, dest)
    with monkeypatch.context() as patch:
        patch.setattr(os, 'replace', interrupted)
        with pytest.raises(OSError):
            prepare_data_version(tmp_path, '0.1.9')
    with pytest.raises(RuntimeError, match='更新版本'):
        prepare_data_version(tmp_path, '0.1.8')
    prepare_data_version(tmp_path, '0.1.9')


def test_platform_request_has_exact_prefix(tmp_path):
    run('''
import asyncio
import httpx
from app.settings import load_settings
from app.subscription import PlatformWorkbenchClient
async def check():
 seen=[]
 def transport(request):
  seen.append(str(request.url))
  return httpx.Response(200, json={'ok':True, 'data':{}})
 async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
  client=PlatformWorkbenchClient('',base_url=load_settings().workbench_api_base_url,client=http)
  await client.request('GET','/plans')
 assert seen==['https://api.qqtoken.cc/workbench/v1/plans']
asyncio.run(check())
''', tmp_path)


def test_downgrade_error_identifies_versions_without_touching_data(tmp_path):
    from app.runtime import prepare_data_version
    import pytest
    prepare_data_version(tmp_path, '0.1.13')
    before = (tmp_path/'desktop-data-version.json').read_bytes()
    with pytest.raises(RuntimeError) as caught:
        prepare_data_version(tmp_path, '0.1.12')
    assert caught.value.current_version == '0.1.12'
    assert caught.value.required_version == '0.1.13'
    assert '0.1.12' in str(caught.value) and '0.1.13' in str(caught.value)
    assert (tmp_path/'desktop-data-version.json').read_bytes() == before
