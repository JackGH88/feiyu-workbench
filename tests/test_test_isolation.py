"""Run in a fresh interpreter: isolation must precede all app imports."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


class TestIsolationTest(unittest.TestCase):
    def run_child(self, code):
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).parent.resolve()))
        result = subprocess.run([sys.executable, '-c', code], env=env,
                                cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_lifespan_uses_only_fresh_private_state(self):
        self.run_child('''
from isolated_runtime import install_isolation
from network_guard import offline_network
root = install_isolation()
assert install_isolation() == root
from app.runtime import DATA_ROOT, LOG_ROOT, RESOURCE_ROOT
assert DATA_ROOT == root and root != RESOURCE_ROOT
assert LOG_ROOT == root / 'logs'
from app import main
from app.settings import ENV_FILE
from app.plugins.credentials import InMemoryCredentialStore
assert ENV_FILE == root / '.env'
assert main.workspace_store._workspace_dir == root / 'workspace'
assert isinstance(main.plugin_credential_store, InMemoryCredentialStore)
from fastapi.testclient import TestClient
from unittest.mock import patch
# Fresh interpreters do not inherit pytest's offline_update_feed fixture.
# Exercise startup/shutdown with a deterministic offline feed, keeping the
# network guard active for every other dependency.
with offline_network(), patch('app.updates.fetch_feed', return_value={'desktop': None, 'source': None}):
 for _ in range(2):
  with TestClient(main.app) as client:
   assert client.get('/').status_code == 200
assert not list(root.glob('workspace/plugins/**/schedules.json'))
print('isolated lifespan verified')
''')

    def test_refuses_late_isolation(self):
        self.run_child('''
import sys, types
sys.modules['app.main'] = types.ModuleType('app.main')
from isolated_runtime import install_isolation
try:
 install_isolation()
except RuntimeError:
 pass
else:
 raise AssertionError('late isolation must fail closed')
''')
