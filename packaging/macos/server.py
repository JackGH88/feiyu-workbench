"""Desktop-only server: owns its socket and never starts the source LaunchAgent."""
import errno
import fcntl
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import signal
import socket
import sys
import threading
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ['FEIYU_DESKTOP'] = '1'
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
sys.dont_write_bytecode = True
try:
    os.setsid()
except PermissionError:
    # Foundation.Process may already make the child a process-group leader.
    # In that case setsid is forbidden, but this group is already exclusively ours.
    if os.getpgrp() != os.getpid():
        raise
from app.runtime import DATA_ROOT, LOG_ROOT, release_info
DATA_ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
LOG_ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
os.umask(0o077)
lock = (DATA_ROOT / 'desktop.lock').open('a')
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit('飞鱼工作台已在运行，请关闭已有实例后重试。')

# Bind before initializing stores or background schedulers.
sock = socket.socket()
# Rebind after our closed connections enter TIME_WAIT. SO_REUSEADDR does
# not share a listening socket; never enable SO_REUSEPORT or kill its owner.
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    sock.bind(('127.0.0.1', 18427))
except OSError as exc:
    if exc.errno == errno.EADDRINUSE:
        print('18427 端口已被其他程序占用，请先退出对应程序，再重启应用。', file=sys.stderr)
        sys.exit(72)
    raise
sock.listen(128)
from app.runtime import prepare_data_version, require_core_data_schema
from app.desktop_migration import prepare as prepare_desktop_data


def migration_progress(message):
    instance = os.environ.get('FEIYU_INSTANCE', '')
    import uuid
    try:
        uuid.UUID(instance)
        path = LOG_ROOT / ('startup-progress-' + instance + '.json')
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'desktopInstance': instance, 'message': message}, ensure_ascii=False))
        temporary.replace(path)
    except (ValueError, OSError):
        pass  # UI progress is optional; durable recovery lives in the data directory.


try:
    prepare_desktop_data(DATA_ROOT, release_info()['version'], migration_progress)
    require_core_data_schema(DATA_ROOT)
    prepare_data_version(DATA_ROOT, release_info()['version'])
except RuntimeError as exc:
    # A per-launch diagnostic prevents the shell from displaying old log errors.
    import uuid
    instance = os.environ.get('FEIYU_INSTANCE', '')
    try:
        uuid.UUID(instance)
        diagnostic = {'code': 'data_version_incompatible' if hasattr(exc, 'required_version') else 'data_version_invalid',
                      'message': str(exc), 'currentVersion': release_info()['version'],
                      'requiredVersion': getattr(exc, 'required_version', ''),
                      'appPath': str(ROOT.parents[2]), 'desktopInstance': instance}
        (LOG_ROOT / ('startup-' + instance + '.json')).write_text(json.dumps(diagnostic, ensure_ascii=False))
    except (ValueError, OSError):
        pass
    sys.exit(str(exc))
import certifi
os.environ['SSL_CERT_FILE'] = certifi.where()
os.environ['REQUESTS_CA_BUNDLE'] = certifi.where()
handler = RotatingFileHandler(LOG_ROOT/'service.log', maxBytes=5*1024*1024, backupCount=3)
logging.basicConfig(level=logging.INFO, handlers=[handler])
parent = int(os.environ['FEIYU_PARENT_PID'])
import uvicorn
server = uvicorn.Server(uvicorn.Config('app.main:app', host='127.0.0.1', port=18427,
    timeout_graceful_shutdown=12, log_config=None))

def parent_watch():
    while True:
        time.sleep(1)
        if os.getppid() != parent:
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(15)
            os.killpg(os.getpid(), signal.SIGKILL)
threading.Thread(target=parent_watch, daemon=True).start()
try:
    server.run(sockets=[sock])
finally:
    # Stop only children in this desktop server's dedicated process group.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    os.killpg(os.getpid(), signal.SIGTERM)
    sock.close()
