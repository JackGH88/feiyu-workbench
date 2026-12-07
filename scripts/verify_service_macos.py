#!/usr/bin/env python3
"""Isolated launchd acceptance check. Never imports the real app or paid clients."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid


def verify():
    if sys.platform != 'darwin':
        raise SystemExit('This acceptance check requires macOS.')
    source = Path(__file__).resolve().parent / 'service.py'
    label = 'com.local.workbench-test.' + uuid.uuid4().hex
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix='工作台 smoke ') as directory:
        root = Path(directory).resolve()
        (root / 'scripts').mkdir()
        (root / '.venv/bin').mkdir(parents=True)
        (root / '.venv/bin/python').symlink_to(sys.executable)
        (root / 'app').mkdir()
        (root / 'app/__init__.py').touch()
        (root / 'app/main.py').write_text('''import logging
async def app(scope, receive, send):
    if scope['type'] == 'lifespan':
        while True:
            event = await receive()
            if event['type'] == 'lifespan.startup':
                for _ in range(1100):
                    logging.getLogger('fixture').info('x' * 5000)
                await send({'type': 'lifespan.startup.complete'})
            else:
                await send({'type': 'lifespan.shutdown.complete'})
                return
    elif scope['type'] == 'http':
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': b'isolated fixture'})
''')
        code = source.read_text().replace("LABEL = 'com.feiyu.workbench'", f'LABEL = {label!r}').replace('PORT = 18427', f'PORT = {port}')
        target = root / 'scripts/service.py'
        target.write_text(code)
        spec = importlib.util.spec_from_file_location('fixture_service', target)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        state = module.state_dir(root)
        def call(action, ok=True):
            result = subprocess.run([sys.executable, str(target), action], capture_output=True, text=True)
            if ok and result.returncode:
                log = state / 'logs/service.log'
                tail = log.read_text()[-3000:] if log.exists() else '(no runtime log)'
                launch = subprocess.run(['launchctl', 'print', f'gui/{os.getuid()}/{label}'], capture_output=True, text=True)
                raise AssertionError(result.stdout + result.stderr + tail + launch.stdout)
            if not ok:
                assert result.returncode != 0, result.stdout
            return result
        def pid():
            return json.loads((state / 'runtime.json').read_text())['pid']
        try:
            # An unrelated listener must not be treated as our installed service.
            with socket.socket() as occupied:
                occupied.bind(('127.0.0.1', port))
                occupied.listen()
                assert '已被占用' in call('install', ok=False).stderr
            call('install')
            first = pid()
            call('start')
            assert pid() == first, 'start duplicated the service'
            call('install')
            assert pid() != first, 'reinstall did not replace the old runtime'
            first = pid()
            call('restart')
            assert pid() != first
            assert (state / 'logs/service.log.1').exists(), 'logs did not rotate'
            first = pid()
            os.kill(first, signal.SIGKILL)
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                try:
                    if pid() != first and module.page_accessible(port):
                        break
                except (OSError, ValueError):
                    pass
                time.sleep(.5)
            else:
                raise AssertionError('launchd did not restart the killed process')
            call('stop')
            time.sleep(16)
            assert not module.runtime_locked(state), 'stop was undone by KeepAlive'
            # Simulate the launchd load performed at the next login.
            subprocess.run(['launchctl', 'bootstrap', f'gui/{os.getuid()}',
                            str(Path.home() / 'Library/LaunchAgents' / (label + '.plist'))], check=True)
            module.wait_ready(state, port)
            call('disable')
            assert not json.loads(call('status').stdout)['enabled']
            call('start', ok=False)
            call('enable')
            (root / 'preserved-data').write_text('keep')
            call('uninstall')
            assert (root / 'preserved-data').read_text() == 'keep'
            assert not module.runtime_locked(state)
            print('PASS: conflict, install, idempotence, restart, crash recovery, log rotation, stop, login-load, disable/enable, uninstall')
        finally:
            subprocess.run(['launchctl', 'bootout', f'gui/{os.getuid()}/{label}'], capture_output=True)
            # Remove launchd's disabled-state entry before deleting test registration.
            subprocess.run(['launchctl', 'enable', f'gui/{os.getuid()}/{label}'], capture_output=True)
            (Path.home() / 'Library/LaunchAgents' / (label + '.plist')).unlink(missing_ok=True)
            shutil.rmtree(state, ignore_errors=True)
            (state.parent / f'port-{port}.lock').unlink(missing_ok=True)


if __name__ == '__main__':
    verify()
