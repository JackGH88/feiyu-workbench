import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from scripts import service


def test_windows_registration_error_keeps_code_and_recovery_command():
    response=SimpleNamespace(returncode=1,stdout=json.dumps({'errorCode':'0x800706BE'}),stderr='unreadable')
    with patch.object(service,'command',return_value=response):
        with pytest.raises(RuntimeError,match='RegisterOnly') as caught:
            service.WindowsService(Path('/project')).invoke('install')
    assert '0X800706BE' in str(caught.value)
    assert '可能' in str(caught.value)
    assert '无需重新安装依赖' in str(caught.value)


def test_current_failure_stops_waiting_without_full_timeout(tmp_path):
    service.write_json(tmp_path/'last-exit.json', {'time':100,'code':1})
    with patch.object(service.time,'time',return_value=100), patch.object(service.time,'monotonic',side_effect=[0,1]), patch.object(service,'runtime_locked',return_value=False), patch.object(service.time,'sleep') as sleep:
        with pytest.raises(RuntimeError,match='已退出'):
            service.wait_ready(tmp_path)
    sleep.assert_not_called()


def test_stale_failure_does_not_abort_new_start(tmp_path):
    service.write_json(tmp_path/'last-exit.json', {'time':1,'code':1})
    with patch.object(service.time,'time',return_value=100), patch.object(service.time,'monotonic',side_effect=[0,1,2]), patch.object(service,'runtime_locked',side_effect=[False,True]), patch.object(service,'page_accessible',return_value=True), patch.object(service.time,'sleep') as sleep:
        service.wait_ready(tmp_path)
    sleep.assert_called_once()
