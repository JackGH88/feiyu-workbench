"""Single-shot control and bounded readiness, with no real service management."""
import json
from io import BytesIO
from unittest.mock import Mock, patch

import pytest

from app.updates import read_state, write_state
from scripts import restart_workbench as worker


@pytest.fixture
def case(tmp_path):
    path=tmp_path/'workspace/system-restart/job.json'
    write_state(path,dict(id='j',phase='starting',instanceId='old',forced=True))
    return tmp_path,path


def simulate(case, responses, code=0, budget=3, exited=True):
    root,path=case; clock=[100.0]
    process=Mock(); process.poll.return_value=code
    opener=Mock()
    def health(*args,**kwargs):
        value=responses.pop(0) if responses else OSError('offline')
        if isinstance(value,Exception): raise value
        return BytesIO(json.dumps(value).encode())
    opener.open.side_effect=health
    with patch.object(worker,'launch_restart',return_value=process) as launch, \
         patch.object(worker,'owned_pid',return_value=1234), \
         patch.object(worker,'pid_exited',return_value=exited), \
         patch.object(worker,'stop_command') as stop, \
         patch.object(worker,'RECOVERY_SECONDS',budget), \
         patch.object(worker.time,'monotonic',side_effect=lambda:clock[0]), \
         patch.object(worker.time,'sleep',side_effect=lambda delay:clock.__setitem__(0,clock[0]+delay)), \
         patch.object(worker.urllib.request,'build_opener',return_value=opener):
        worker.run(root)
    return read_state(path),launch,stop


def test_new_instance_required_and_target_plugin_health_recorded(case):
    result,launch,_=simulate(case,[{'status':'ok','instanceId':'old'},
                                 {'status':'ok','instanceId':'new','plugins':{'ok':True}}])
    assert result['phase']=='complete' and result['newInstanceId']=='new'
    assert result['stage']=='verifying_plugins'
    assert {'stopRequestedAt','oldProcessExitedAt','startRequestedAt','newInstanceReadyAt',
            'pluginHealthConfirmedAt','completedAt'} <= result['stageTimes'].keys()
    launch.assert_called_once()


def test_command_failure_does_not_mask_late_recovery(case):
    result,launch,_=simulate(case,[OSError('not yet'),{'status':'ok','instanceId':'new'}],code=1)
    assert result['phase']=='complete'
    assert result['diagnostics']['commandExitCode']==1
    assert 'commandError' in result['diagnostics']
    launch.assert_called_once()


def test_recovery_verification_does_not_wait_for_hung_control_command(case):
    result,launch,stop=simulate(case,[{'status':'ok','instanceId':'new'}],code=None)
    assert result['phase']=='complete'
    stop.assert_called_once()
    launch.assert_called_once()


@pytest.mark.parametrize('response', [{'status':'ok','instanceId':'old'},OSError('offline')])
def test_no_new_instance_fails_once_without_retrying_restart(case,response):
    result,launch,_=simulate(case,[response]*12,code=1,exited=False)
    assert result['phase']=='failed' and '超时' in result['error']
    assert 'oldProcessExitedAt' not in result['stageTimes']
    launch.assert_called_once()


def test_plugin_load_failure_is_not_restart_success(case):
    result,_,_=simulate(case,[{'status':'ok','instanceId':'new','plugins':{'ok':False}}])
    assert result['phase']=='failed' and '插件加载失败' in result['error']
    assert result['newInstanceId']=='new'


def test_spawn_error_is_durable_and_old_worker_cannot_overwrite_another_job(case):
    root,path=case
    with patch.object(worker,'launch_restart',side_effect=OSError('missing interpreter')),patch.object(worker.time,'sleep'):
        worker.run(root)
    assert read_state(path)['phase']=='failed'
    write_state(path,dict(id='j',phase='starting',instanceId='old'))
    def replaced(*args):
        write_state(path,dict(id='next',phase='waiting'))
        raise OSError('old worker')
    with patch.object(worker,'launch_restart',side_effect=replaced),patch.object(worker.time,'sleep'):
        worker.run(root)
    assert read_state(path)==dict(id='next',phase='waiting')


def test_launch_passes_force_only_for_forced_jobs(case):
    root,_=case
    for forced in (False,True):
        with patch.object(worker.subprocess,'Popen') as popen:
            worker.launch_restart(root,forced,Mock())
        args=popen.call_args.args[0]
        assert ('--force' in args)==forced
        assert '--no-wait' in args and args[2]=='restart'


def test_hung_command_is_bounded_and_verification_continues(case):
    with patch.object(worker,'CONTROL_SECONDS',0):
        result,launch,stop=simulate(case,[{'status':'ok','instanceId':'new'}],code=None)
    assert result['phase']=='complete' and result['diagnostics']['commandTimedOut']
    assert stop.call_count>=1
    launch.assert_called_once()


@pytest.mark.parametrize('pid', [None, 1234])
def test_pid_exited_windows_never_sends_a_signal(pid):
    with patch.object(worker.os, 'name', 'nt'), patch.object(worker.os, 'kill') as kill:
        assert worker.pid_exited(pid) is False
        kill.assert_not_called()


@pytest.mark.parametrize('error,expected', [(None, False), (ProcessLookupError(), True), (PermissionError(), False)])
def test_pid_exited_posix_preserves_signal_zero_probe(error, expected):
    with patch.object(worker.os, 'name', 'posix'), patch.object(worker.os, 'kill', side_effect=error) as kill:
        assert worker.pid_exited(1234) is expected
        kill.assert_called_once_with(1234, 0)


def test_pid_exited_without_pid_does_not_probe():
    with patch.object(worker.os, 'name', 'posix'), patch.object(worker.os, 'kill') as kill:
        assert worker.pid_exited(None) is False
        kill.assert_not_called()


@pytest.mark.parametrize('code,stage', [(0, 'starting'), (1, 'stopping')])
def test_control_result_sets_stage_when_old_pid_exit_is_unobserved(case, code, stage):
    result, launch, _ = simulate(case, [OSError('not ready')], code=code, budget=1, exited=False)
    assert result['phase'] == 'failed'  # Health never confirms a new instance.
    assert result['stage'] == stage
    assert 'oldProcessExitedAt' not in result['stageTimes']
    launch.assert_called_once()
