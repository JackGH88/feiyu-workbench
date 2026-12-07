"""Portable package lifecycle, hostile archives and restart rollback (no network)."""
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from app.plugins.packages import PackageError, validate_package
from app.plugins.workspace_packages import LegacyPackageManager as PackageManager
from app.plugins.registry import PluginRegistry
from app.plugins.state import PluginStateStore
from app.plugins.credentials import InMemoryCredentialStore


def package(version='1.0.0', code=None, extra=None, **manifest):
    files = {'backend/plugin.py': (code or 'def register(context):\n    pass\ndef upgrade_safe(context):\n    return True\n').encode(), 'frontend/main.js': b'window.demoLoaded = true;'}
    files.update(extra or {})
    data = dict(id='demo', name='Demo', version=version, hostApiVersion='1', hostApiMin=1, hostApiMax=1,
                packageFormat=1, dataVersion=1, backend='backend/plugin.py', scripts=['frontend/main.js'], styles=[],
                releaseNotes='Test release', needsCredential=True)
    data.update(manifest)
    data['files'] = {name: hashlib.sha256(content).hexdigest() for name, content in files.items()}
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as archive:
        archive.writestr('manifest.json', json.dumps(data))
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


class PackageFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.credentials = InMemoryCredentialStore()
        self.registry = self.new_registry()
        self.manager = PackageManager(self.root / 'packages', self.registry)

    def new_registry(self):
        return PluginRegistry(PluginStateStore(self.root / 'state.json'), self.credentials,
                              media_root=self.root / 'data')

    @property
    def owner(self):
        return self.manager.for_account("a")

    def stage(self, raw=None):
        preview = self.manager.inspect(raw or package(), 'a')
        return self.manager.confirm(preview['token'], 'a', trusted=True)

    def restart(self):
        self.registry = self.new_registry()
        self.manager = PackageManager(self.root / 'packages', self.registry)
        self.manager.activate()


class PackagesTest(PackageFixture):
    def test_fresh_install_is_pending_until_restart_and_scoped(self):
        result = self.stage()
        self.assertIsNone(result['activeVersion'])
        self.assertEqual(result['pendingVersion'], '1.0.0')
        self.assertEqual(self.registry.iter_routers(), [])
        self.restart()
        with self.registry.account_scope('a'):
            view = self.manager.views()[0]
            self.assertEqual(view['activeVersion'], '1.0.0')
            self.assertTrue(view['installed'])
            self.assertFalse(view['enabled'])
        with self.registry.account_scope('b'):
            self.assertEqual(self.manager.views(), [])

    def test_numeric_upgrade_preserves_credentials_and_state(self):
        self.stage(package('1.2.0')); self.restart()
        with self.registry.account_scope('a'):
            self.registry.set_credential('demo', 'test-secret')
            self.registry.enable('demo')
        self.stage(package('1.10.0')); self.restart()
        with self.registry.account_scope('a'):
            self.assertEqual(self.manager.views()[0]['activeVersion'], '1.10.0')
            self.assertTrue(self.registry.get_view('demo')['enabled'])
            self.assertEqual(self.registry.credential_value('demo'), 'test-secret')
        self.assertNotIn('test-secret', (self.owner.root / 'installed.json').read_text())

    def test_same_version_changed_content_and_downgrade_rejected(self):
        self.stage(); self.restart()
        same = self.manager.inspect(package(), 'a')
        self.assertEqual(same['action'], 'unchanged')
        for raw in (package('0.9.0'), package(extra={'frontend/other.js': b'changed'})):
            with self.assertRaises(PackageError): self.manager.inspect(raw, 'a')

    def test_failure_at_restart_restores_old_code(self):
        self.stage(); self.restart()
        self.stage(package('1.1.0', code='raise RuntimeError("broken")'))
        self.restart()
        with self.registry.account_scope('a'):
            view = self.manager.views()[0]
            self.assertEqual(view['activeVersion'], '1.0.0')
            self.assertTrue(view['installError'])
            self.assertIsNone(view['pendingVersion'])

    def test_inspection_never_executes_code_and_requires_trust(self):
        preview = self.manager.inspect(package(code='raise RuntimeError("must not execute")'), 'a')
        with self.assertRaises(PackageError): self.manager.confirm(preview['token'], 'a', trusted=False)
        with self.assertRaises(PackageError): self.manager.confirm(preview['token'], 'b', trusted=True)

    def test_bad_archives_and_manifest_rejected(self):
        for raw in (b'broken', package(version='v1'), package(hostApiMax=0),
                    package(extra={'../escape.py': b'bad'}), package(extra={'frontend/../escape': b'bad'}),
                    package(extra={'/absolute': b'bad'}), package(extra={'backend/link\\evil': b'bad'})):
            with self.subTest(raw=raw[:15]):
                with self.assertRaises(PackageError): validate_package(raw)

    def test_busy_or_unknown_blocks_upgrade(self):
        for code in ('def upgrade_safe(context):\n    return False\n',
                     'def upgrade_safe(context):\n    raise ValueError("unknown")\n'):
            with self.subTest(code=code):
                # Independent state for each case.
                self.setUp()
                self.stage(package(code=code)); self.restart()
                with self.assertRaises(PackageError): self.stage(package('1.1.0'))

    def test_tampered_staging_revalidated(self):
        preview = self.manager.inspect(package(), 'a')
        (self.owner.root / 'staging' / (preview['token'] + '.zip')).write_bytes(package('9.0.0'))
        with self.assertRaises(PackageError): self.manager.confirm(preview['token'], 'a', trusted=True)

    def test_busy_requests_block_commit(self):
        self.stage(); self.restart()
        with self.owner.request_lease('demo'):
            with self.assertRaises(PackageError): self.stage(package('1.1.0'))


if __name__ == '__main__': unittest.main()

class PackageEdgeTest(PackageFixture):
    def test_first_activation_failure_stays_visible(self):
        self.stage(package(code='raise RuntimeError("broken")')); self.restart()
        with self.registry.account_scope('a'):
            view = self.manager.views()[0]
            self.assertIsNone(view['activeVersion'])
            self.assertTrue(view['installError'])
            self.assertTrue(view['loadError'])

    def test_pending_newer_prevents_reimport_older_active(self):
        self.stage(); self.restart(); self.stage(package('2.0.0'))
        with self.assertRaises(PackageError): self.manager.inspect(package(), 'a')

    def test_confirm_rechecks_other_import_and_concurrent_confirm(self):
        from concurrent.futures import ThreadPoolExecutor
        previews = [self.manager.inspect(package(), 'a') for _ in range(2)]
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda p: self.manager.confirm(p['token'], 'a', trusted=True), previews))
        self.assertTrue(all(v['pendingVersion'] == '1.0.0' for v in results))
        preview = self.manager.inspect(package('1.1.0'), 'a')
        self.stage(package('1.2.0'))
        with self.assertRaises(PackageError): self.manager.confirm(preview['token'], 'a', trusted=True)

    def test_file_integrity_duplicate_and_symlink_rejected(self):
        good = package()
        for name, payload in [('backend/plugin.py', b'changed'), ('frontend/main.js', b'duplicate')]:
            with self.subTest(name=name):
                buffer = io.BytesIO(good)
                with zipfile.ZipFile(buffer, 'a') as z:
                    z.writestr(name, payload)
                with self.assertRaises(PackageError): validate_package(buffer.getvalue())
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as z:
            entry = zipfile.ZipInfo('frontend/main.js'); entry.external_attr = 0o120777 << 16
            z.writestr(entry, '/tmp/escape')
        with self.assertRaises(PackageError): validate_package(buffer.getvalue())

    def test_limits_and_windows_paths(self):
        from unittest.mock import patch
        with patch('app.plugins.packages.MAX_ARCHIVE', 10):
            with self.assertRaises(PackageError): validate_package(package())
        with patch('app.plugins.packages.MAX_EXPANDED', 10):
            with self.assertRaises(PackageError): validate_package(package())
        for name in ['frontend/CON.js', 'frontend/name .js', 'frontend/thing./x.js']:
            with self.subTest(name=name):
                with self.assertRaises(PackageError): validate_package(package(extra={name:b''}))

    def test_disk_tamper_at_startup_does_not_execute(self):
        self.stage()
        target = self.owner.root / 'versions/demo/1.0.0/backend/plugin.py'
        target.write_text('raise RuntimeError("tamper")')
        self.restart()
        self.assertEqual(self.registry.iter_routers(), [])
        with self.registry.account_scope('a'): self.assertTrue(self.manager.views()[0]['installError'])

    def test_migration_only_existing_and_keeps_history(self):
        distribution = self.root / 'dist'; distribution.mkdir()
        (distribution / 'demo.zip').write_bytes(package())
        self.manager.migrate_existing(distribution)
        self.assertEqual(self.owner.state.read_all(), {})
        (self.root/'packages/workspace-migration.json').unlink()
        self.registry._state.update('["a","demo"]', {'installed': True, 'enabled': True})
        media = self.root / 'data/demo'; media.mkdir(parents=True)
        (media / 'history.txt').write_text('keep')
        self.manager.migrate_existing(distribution); self.manager.activate()
        with self.registry.account_scope('a'):
            self.assertTrue(self.registry.get_view('demo')['enabled'])
        self.assertEqual((media / 'history.txt').read_text(), 'keep')

    def test_restart_rechecks_tasks_and_keeps_old_active(self):
        code = 'def upgrade_safe(context):\n    return not (context.media_dir() / "busy").exists()\n'
        self.stage(package(code=code)); self.restart()
        self.stage(package('1.1.0'))
        (self.owner.registry.plugin_media_dir('demo') / 'busy').touch()
        self.restart()
        self.assertEqual(self.owner.metadata('demo')['activeVersion'], '1.0.0')
        self.assertEqual(self.owner.metadata('demo')['pendingVersion'], '1.1.0')
        (self.owner.registry.plugin_media_dir('demo') / 'busy').unlink(); self.restart()
        self.assertEqual(self.owner.metadata('demo')['activeVersion'], '1.1.0')

    def test_assets_only_active_frontend(self):
        self.stage()
        with self.assertRaises(PackageError): self.owner.asset('demo','1.0.0','frontend/main.js')
        self.restart()
        self.assertTrue(self.owner.asset('demo','1.0.0','frontend/main.js').is_file())
        for name in ('backend/plugin.py', '../installed.json'):
            with self.assertRaises(PackageError): self.owner.asset('demo','1.0.0',name)

    def test_failed_registration_routes_do_not_leak(self):
        self.stage(); self.restart()
        self.stage(package('1.1.0', code='def register(context):\n    @context.router.get("/oops")\n    def oops(): return {}\n    raise RuntimeError("bad register")\n'))
        self.restart()
        self.assertEqual(self.owner.metadata('demo')['activeVersion'], '1.0.0')
        self.assertFalse(any(r.path == '/oops' for _, router in self.registry.iter_routers() for r in router.routes))

class PackageApiTest(PackageFixture):
    def client(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.plugins.router import build_router
        from app.plugins.package_routes import build_package_router, build_asset_router, PluginRequestGuard
        app = FastAPI()
        app.add_middleware(PluginRequestGuard, manager=self.manager)
        app.include_router(build_package_router(self.manager))
        app.include_router(build_router(self.registry))
        app.include_router(build_asset_router(self.manager))
        for pid, router in self.registry.iter_routers(): app.include_router(router, prefix='/api/plugins/'+pid)
        return TestClient(app)

    def test_upload_confirmation_restart_and_asset_http(self):
        client = self.client()
        self.assertEqual(client.post('/api/plugins/packages/check', files={'file': ('x.zip',package())}).status_code, 422)
        response = client.post('/api/plugins/packages/check?accountId=a', files={'file': ('x.zip',package())})
        self.assertEqual(response.status_code,200)
        response = client.post('/api/plugins/packages/confirm?accountId=a', json={'token':response.json()['token'],'trusted':True})
        self.assertEqual(response.status_code,200)
        view = client.get('/api/plugins?accountId=a').json()['plugins'][0]
        self.assertTrue(view['restartRequired']); self.assertIsNone(view['resources'])
        self.restart(); client = self.client()
        view = client.get('/api/plugins?accountId=a').json()['plugins'][0]
        self.assertFalse(view['restartRequired'])
        asset = client.get(view['resources']['scripts'][0])
        self.assertEqual(asset.status_code,200)
        self.assertIn('immutable',asset.headers['cache-control'])
        self.assertEqual(client.get('/api/plugin-assets/a/demo/1.0.0/backend/plugin.py?accountId=a').status_code,404)

    def test_pending_blocks_new_mutation_but_allows_reads(self):
        code = 'def register(c):\n    @c.router.post("/start")\n    def start(): return {"ok":True}\n    @c.router.get("/history")\n    def history(): return {"ok":True}\ndef upgrade_safe(c): return True\n'
        self.stage(package(code=code)); self.restart()
        client = self.client()
        self.assertEqual(client.post('/api/plugins/demo/start?accountId=a').status_code,200)
        self.stage(package('1.1.0'))
        self.assertEqual(client.post('/api/plugins/demo/start?accountId=a').status_code,409)
        self.assertEqual(client.get('/api/plugins/demo/history?accountId=a').status_code,200)

class PendingIntentTest(PackageFixture):
    def test_uninstall_after_staging_upgrade_stays_uninstalled(self):
        self.stage(); self.restart()
        self.stage(package('1.1.0'))
        with self.registry.account_scope('a'): self.registry.uninstall('demo')
        self.restart()
        with self.registry.account_scope('a'): self.assertEqual(self.manager.views(), [])

    def test_deleted_account_does_not_break_startup(self):
        self.stage()
        self.registry = self.new_registry()
        self.registry._account_exists = lambda account: False
        self.manager = PackageManager(self.root/'packages',self.registry)
        self.manager.activate()
        self.assertEqual(self.manager.health_snapshot()['loaded'],[])

class PackageCorruptionTest(PackageFixture):
    def test_corrupt_install_state_never_becomes_empty_install(self):
        self.stage(); self.restart()
        (self.owner.root/'installed.json').write_text('broken')
        with self.assertRaises(PackageError): self.manager.inspect(package('2.0.0'), 'a')
        self.assertEqual((self.owner.root/'installed.json').read_text(), 'broken')
        self.restart()  # Host remains available, plugin fault is reported.
        self.assertFalse(self.registry.health_snapshot()['ok'])
        with self.registry.account_scope('a'): self.assertEqual(self.manager.views(), [])

class FailedVersionTest(PackageFixture):
    def test_failed_higher_release_does_not_prevent_valid_upgrade(self):
        self.stage(); self.restart()
        self.stage(package('2.0.0',code='raise RuntimeError("bad")')); self.restart()
        self.stage(package('1.1.0')); self.restart()
        self.assertEqual(self.owner.metadata('demo')['activeVersion'],'1.1.0')
