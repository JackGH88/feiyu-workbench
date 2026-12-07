"""Offline contracts for installer records, diagnostics, and explicit verification."""
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from app import dependency_diagnostics as diagnostics
from app import ffmpeg, tool_paths
from app.versioning import Repository


def record(root, value):
    (root / 'workspace/install').mkdir(parents=True, exist_ok=True)
    (root / 'workspace/install/state.json').write_text(json.dumps(value), encoding='utf-8')


def test_record_resolution_and_repository(tmp_path):
    executable = tmp_path / 'tools with spaces/git'
    executable.parent.mkdir()
    executable.write_text('#!/bin/sh\nexit 0\n')
    executable.chmod(0o755)
    record(tmp_path, {'tools': {'git': str(executable)}})
    with patch.object(tool_paths.shutil, 'which', return_value='/fallback/git'):
        assert tool_paths.resolve_tool('git', root=tmp_path) == str(executable)
    with patch('app.versioning.subprocess.run', return_value=Mock(returncode=0, stdout='ok')) as run:
        assert Repository(tmp_path).git('--version') == 'ok'
        assert run.call_args.args[0][:3] == [str(executable), '-C', str(tmp_path)]
        assert run.call_args.kwargs['timeout'] == 60


@pytest.mark.parametrize('value', [None, [], {'tools': []}, {'tools': {'git': 12}},
                                     {'tools': {'git': 'relative/git'}},
                                     {'tools': {'git': '/missing/git'}},
                                     {'tools': {'git': '\x00'}}])
def test_invalid_records_fall_back(tmp_path, value):
    record(tmp_path, value)
    with patch.object(tool_paths.shutil, 'which', return_value='/fallback/git'):
        assert tool_paths.resolve_tool('git', root=tmp_path) == '/fallback/git'


def test_corrupt_and_nonexecutable_records(tmp_path):
    record(tmp_path, {})
    (tmp_path / 'workspace/install/state.json').write_text('{')
    with patch.object(tool_paths.shutil, 'which', return_value=None):
        assert tool_paths.resolve_tool('git', tmp_path) is None
        record(tmp_path, {'tools': {'git': str(tmp_path)}})
        assert tool_paths.resolve_tool('git', tmp_path) is None
        binary = tmp_path / 'git'
        binary.write_text('not executable')
        binary.chmod(0o644)
        record(tmp_path, {'tools': {'git': str(binary)}})
        assert tool_paths.resolve_tool('git', tmp_path) is None
        assert tool_paths.resolve_tool('../git', tmp_path) is None


def test_desktop_media_keeps_bundle_precedence(tmp_path):
    resources = tmp_path / 'resources'
    binary = tmp_path / 'tools/ffmpeg'
    binary.parent.mkdir()
    binary.touch()
    with patch.object(ffmpeg, 'DESKTOP', True), patch.object(ffmpeg, 'RESOURCE_ROOT', resources), patch.object(ffmpeg, 'resolve_tool') as resolve:
        assert ffmpeg.ffmpeg_path() == str(binary)
        resolve.assert_not_called()
        with pytest.raises(FileNotFoundError):
            ffmpeg.ffprobe_path()


def test_source_media_record_precedes_homebrew():
    with patch.object(ffmpeg, 'DESKTOP', False), patch.object(ffmpeg, 'resolve_tool', return_value='/installed/ffmpeg'):
        assert ffmpeg.ffmpeg_path() == '/installed/ffmpeg'


@pytest.mark.parametrize('system,env,expected', [
    ('Darwin', {}, '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
    ('Darwin', {}, '/home/test/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
    ('Windows', {'LOCALAPPDATA': '/user'}, '/user/Google/Chrome/Application/chrome.exe'),
    ('Windows', {'PROGRAMFILES': '/system'}, '/system/Google/Chrome/Application/chrome.exe'),
    ('Windows', {'PROGRAMFILES(X86)': '/system32'}, '/system32/Google/Chrome/Application/chrome.exe'),
])
def test_chrome_platform_locations(system, env, expected):
    with patch.object(diagnostics.platform, 'system', return_value=system), patch.object(diagnostics, 'resolve_tool', return_value=None), patch.object(Path, 'home', return_value=Path('/home/test')), patch.dict(diagnostics.os.environ, env, clear=True), patch.object(Path, 'is_file', lambda path: str(path) == expected), patch.object(diagnostics.os, 'access', return_value=True):
        assert diagnostics._chrome_path() == expected


def test_versions_never_echo_secrets():
    with patch.object(diagnostics, '_run', return_value=(0, 'git version 2.45.1 secret-token https://u:password@example.org')):
        result = diagnostics._version('git', '/git')
        assert result['version'] == '2.45.1'
        assert 'password' not in json.dumps(result)
    with patch.object(diagnostics, '_run', side_effect=subprocess.TimeoutExpired('SECRET', 5)):
        assert diagnostics._version('git', '/git')['errors'] == ['version_timeout']
    with patch.object(diagnostics, '_run', return_value=(1, 'secret')):
        assert diagnostics._version('git', '/git')['status'] == 'error'


def test_subprocess_is_bounded_and_stderr_private():
    with patch.object(diagnostics.subprocess, 'run', return_value=Mock(returncode=0)) as run:
        assert diagnostics._run(['/tool', '--version']) == (0, '')
        assert run.call_args.kwargs['timeout'] == 5
        assert run.call_args.kwargs['stderr'] == subprocess.DEVNULL
        assert run.call_args.kwargs['stdin'] == subprocess.DEVNULL


def test_collect_ready_and_missing_chrome(tmp_path):
    with patch.object(diagnostics, '_mp3_encoder', return_value=diagnostics._entry()), patch.object(diagnostics.sys, 'version_info', (3, 11, 0)), patch.object(diagnostics, '_version', return_value=diagnostics._entry(version='1.2')), patch.object(diagnostics, '_chrome_path', return_value=None), patch.object(diagnostics, '_chrome_version', return_value=diagnostics._entry(version='120.0')), patch.object(diagnostics, '_verify_browser') as browser, patch.object(diagnostics, '_verify_media') as media:
        report = diagnostics.collect(tmp_path)
        assert report['overall'] == 'ready'
        assert report['ok'] is True and report['status'] == 'ready'
        assert report['dependencies']['chrome']['ok'] is True
        assert set(report['dependencies']) == {'git', 'python', 'tzdata', 'ffmpeg', 'ffprobe', 'chrome'}
        browser.assert_not_called()
        media.assert_not_called()
    with patch.object(diagnostics, '_chrome_path', return_value=None):
        report = diagnostics.collect(tmp_path)
        assert report['overall'] == 'degraded'
        assert report['dependencies']['chrome']['status'] == 'missing'
        assert diagnostics.CHROME_URL in report['dependencies']['chrome']['nextAction']


def test_timezone_missing_is_actionable():
    with patch.object(diagnostics, 'ZoneInfo', side_effect=diagnostics.ZoneInfoNotFoundError), patch.object(diagnostics, '_version', return_value=diagnostics._entry()), patch.object(diagnostics, '_chrome_version', return_value=diagnostics._entry()):
        report = diagnostics.collect()
        assert report['overall'] == 'degraded'
        assert 'pip install tzdata' in report['dependencies']['tzdata']['nextAction']


def test_browser_verification_local_page_and_timeout():
    seen = []
    def run(args, timeout):
        seen.append(args[-1])
        assert timeout == 35
        assert args[0] == sys.executable
        assert args[-1].startswith('file://')
        assert 'playwright.sync_api' in args[2]
        assert "channel='chrome'" in args[2]
        assert 'executable_path=' not in args[2]
        assert '/chrome' not in args
        return 0, ''
    with patch.object(diagnostics, '_chrome_path', return_value='/chrome'), patch.object(diagnostics, '_run', side_effect=run):
        assert diagnostics._verify_browser()['status'] == 'ready'
    assert not Path(seen[0].removeprefix('file://')).exists()
    with patch.object(diagnostics, '_chrome_path', return_value='/chrome'), patch.object(diagnostics, '_run', side_effect=subprocess.TimeoutExpired('secret', 35)):
        assert diagnostics._verify_browser()['errors'] == ['browser_verification_failed']


def test_media_requires_actual_probe_result():
    with patch.object(diagnostics, '_binary_path', side_effect=lambda name, root=None: name), patch.object(diagnostics, '_run', side_effect=[(0, ''), (0, '{"streams":[{"codec_name":"mp3"}],"format":{"duration":"0.1"}}')]) as run:
        assert diagnostics._verify_media()['status'] == 'ready'
        assert 'lavfi' in run.call_args_list[0].args[0]
        assert 'libmp3lame' in run.call_args_list[0].args[0]
        assert run.call_args_list[0].args[0][-1].endswith('.mp3')
        assert run.call_args_list[1].args[0][0] == 'ffprobe'
    with patch.object(diagnostics, '_run', side_effect=[(0, ''), (0, '{}')]):
        assert diagnostics._verify_media()['status'] == 'error'


def test_cli_explicit_verification_and_exit_code(capsys):
    def report(*args):
        return {'schemaVersion': 1, 'overall': 'ready', 'dependencies': {
            'chrome': diagnostics._entry(), 'ffmpeg': diagnostics._entry()}}
    with patch.object(diagnostics, 'collect', side_effect=report), patch.object(diagnostics, '_verify_browser', return_value=diagnostics._entry('error', error='failed', next_action='retry')) as browser, patch.object(diagnostics, '_verify_media', return_value=diagnostics._entry()) as media:
        assert diagnostics.main([]) == 0
        browser.assert_not_called()
        media.assert_not_called()
        capsys.readouterr()
        assert diagnostics.main(['--verify-browser', '--verify-media']) == 1
        result = json.loads(capsys.readouterr().out)
        assert result['overall'] == 'degraded'
        assert result['dependencies']['chrome']['verification']['errors'] == ['failed']
        browser.assert_called_once()
        media.assert_called_once()


def test_plain_cli_degraded_is_successful_report(capsys):
    report = diagnostics._overall({'dependencies': {'chrome': diagnostics._entry('missing')}})
    with patch.object(diagnostics, 'collect', return_value=report):
        assert diagnostics.main([]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['ok'] is False
    assert result['status'] == 'degraded'
    assert result['dependencies']['chrome']['ok'] is False


@pytest.mark.parametrize('version,desktop,ready', [((3, 9, 6), False, False), ((3, 13, 0), False, False), ((3, 11, 0), False, True), ((3, 12, 0), False, True), ((3, 9, 6), True, True)])
def test_python_source_policy_preserves_environment(version, desktop, ready):
    with patch.object(diagnostics.sys, 'version_info', version), patch.object(diagnostics, 'DESKTOP', desktop), patch.object(diagnostics, '_version', return_value=diagnostics._entry()), patch.object(diagnostics, '_chrome_version', return_value=diagnostics._entry()):
        result = diagnostics.collect()['dependencies']['python']
    assert result['ok'] is ready
    if not ready:
        assert '保留现有 .venv' in result['nextAction']
        assert result['errors'] == ['unsupported_python']


@pytest.mark.parametrize('code,output,ready', [
    (0, 'Encoder libmp3lame [libmp3lame MP3]:\n', True),
    (0, "Codec 'libmp3lame' is not recognized by FFmpeg.\n", False),
    (0, 'Encoder pcm_s16le [PCM]:\n', False),
    (1, 'Encoder libmp3lame [libmp3lame MP3]:\n', False),
])
def test_mp3_encoder_checks_capability_not_exit_alone(code, output, ready):
    with patch.object(diagnostics, '_run', return_value=(code, output)) as run:
        result = diagnostics._mp3_encoder('/ffmpeg')
    assert result['ok'] is ready
    assert run.call_args.args[0] == ['/ffmpeg', '-hide_banner', '-h', 'encoder=libmp3lame']


def test_missing_mp3_encoder_degrades_collect():
    with patch.object(diagnostics, '_version', side_effect=lambda *args: diagnostics._entry(version='8.0')), patch.object(diagnostics, '_mp3_encoder', return_value=diagnostics._entry('error', error='libmp3lame_unavailable', next_action='Install libmp3lame')):
        report = diagnostics.collect()
    assert report['status'] == 'degraded'
    assert report['dependencies']['ffmpeg']['ok'] is False
    assert report['dependencies']['ffmpeg']['version'] == '8.0'
    assert report['dependencies']['ffmpeg']['encoders']['libmp3lame']['ok'] is False


def test_encoder_timeout_private():
    with patch.object(diagnostics, '_run', side_effect=subprocess.TimeoutExpired('secret', 5)):
        result = diagnostics._mp3_encoder('/ffmpeg')
    assert result['errors'] == ['encoder_check_timeout']
    assert 'secret' not in json.dumps(result)


def test_nonchannel_chrome_failure_has_location_guidance():
    with patch.object(diagnostics.platform, 'system', return_value='Darwin'), patch.object(diagnostics, '_chrome_path', return_value='/home/test/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'), patch.object(diagnostics, '_run', return_value=(1, 'secret')):
        result = diagnostics._verify_browser()
    assert result['ok'] is False
    assert '/Applications' in result['nextAction']
    assert "channel='chrome'" in result['nextAction']
    assert diagnostics.CHROME_URL in result['nextAction']
    assert 'secret' not in json.dumps(result)


def test_media_rejects_pcm_even_when_probe_succeeds():
    with patch.object(diagnostics, '_run', side_effect=[(0, ''), (0, '{"streams":[{"codec_name":"pcm_s16le"}],"format":{"duration":"0.1"}}')]):
        assert diagnostics._verify_media()['ok'] is False


def test_collect_nonchannel_chrome_has_guidance_without_launch():
    with patch.object(diagnostics.platform, 'system', return_value='Darwin'), patch.object(diagnostics, '_chrome_path', return_value='/home/test/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'), patch.object(diagnostics, '_chrome_version', return_value=diagnostics._entry(version='156.0')), patch.object(diagnostics, '_version', side_effect=lambda *args: diagnostics._entry()), patch.object(diagnostics, '_mp3_encoder', return_value=diagnostics._entry()), patch.object(diagnostics, '_verify_browser') as verify:
        report = diagnostics.collect()
    assert '~/Applications' in report['dependencies']['chrome']['nextAction']
    verify.assert_not_called()



def test_nested_install_record_does_not_block_fresh_core_schema(tmp_path):
    from app.runtime import CORE_DATA_MARKER, CORE_DATA_SCHEMA, require_core_data_schema

    installation = {'tools': {'git': sys.executable}}
    record(tmp_path, installation)
    assert not list((tmp_path / 'workspace').glob('*.json'))

    require_core_data_schema(tmp_path)
    require_core_data_schema(tmp_path)  # Subsequent startup remains valid.

    for directory in ('workspace', 'downloads'):
        marker = tmp_path / directory / CORE_DATA_MARKER
        assert json.loads(marker.read_text()) == {'version': CORE_DATA_SCHEMA}
    assert json.loads((tmp_path / 'workspace/install/state.json').read_text()) == installation
    assert tool_paths.resolve_tool('git', root=tmp_path) == sys.executable
    assert not (tmp_path / 'workspace/install-state.json').exists()
