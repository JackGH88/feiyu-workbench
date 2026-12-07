"""Process-local test bootstrap. Never load production state or keychain secrets.

Keep the temporary directory alive until process exit, including background teardown.
No environment override is exported to production subprocesses.
"""
from pathlib import Path
import sys
import tempfile

_directory = None


def install_isolation():
    global _directory
    if _directory is not None:
        return Path(_directory.name)
    allowed = {'app', 'app.runtime'}
    loaded = [name for name in sys.modules if name.startswith('app.') and name not in allowed]
    if loaded:
        raise RuntimeError('Test isolation must run before app imports: ' + ', '.join(loaded[:5]))
    from app import runtime
    _directory = tempfile.TemporaryDirectory(prefix='feiyu-tests-')
    root = Path(_directory.name)
    # Existing suites exercise the platform edition; standalone suites opt in explicitly.
    runtime.STANDALONE = False
    runtime.DATA_ROOT = root
    runtime.LOG_ROOT = root / 'logs'
    from app.plugins import credentials
    credentials.default_credential_store = credentials.InMemoryCredentialStore
    return root
