"""Global package ownership must not merge account credentials or task data."""
import json
import asyncio
from test_plugin_packages import PackageFixture, package
from app.plugins.packages import PackageError


class GlobalPackagesTest(PackageFixture):
    def setUp(self):
        super().setUp()
        from app.plugins.packages import PackageManager
        self.manager = PackageManager(self.root / 'packages', self.registry)

    def restart(self):
        from app.plugins.packages import PackageManager
        self.registry = self.new_registry()
        self.manager = PackageManager(self.root / 'packages', self.registry)
        self.manager.activate()

    def test_install_once_and_independent_configuration(self):
        self.stage(); self.restart()
        with self.registry.account_scope('a'):
            self.registry.set_credential('demo', 'a-secret')
            self.registry.enable('demo')
            installation = self.registry._state.read(self.registry._state_key('demo'))['installationId']
        with self.registry.account_scope('b'):
            self.assertEqual(self.manager.views()[0]['activeVersion'], '1.0.0')
            self.assertFalse(self.registry.get_view('demo')['enabled'])
            self.assertIsNone(self.registry.credential_value('demo'))
        self.stage(package('1.1.0')); self.restart()
        for account in ['a', 'b']:
            with self.registry.account_scope(account):
                self.assertEqual(self.manager.views()[0]['activeVersion'], '1.1.0')
        with self.registry.account_scope('a'):
            self.assertTrue(self.registry.get_view('demo')['enabled'])
            self.assertEqual(self.registry._state.read(self.registry._state_key('demo'))['installationId'], installation)
            self.assertEqual(self.registry.credential_value('demo'), 'a-secret')

    def test_created_account_snapshots_each_plugin_from_existing_accounts(self):
        from app.workspace import WorkspaceStore

        workspace = WorkspaceStore(self.root / 'workspace', self.root / 'downloads')
        def create(name):
            return workspace.create_account(name, 'both',
                initialize_plugins=self.manager.initialize_account_plugins)['id']

        def flags(account):
            with self.registry.account_scope(account):
                return {view['id']: view['enabled'] for view in self.manager.views()}

        for pid in ['alpha', 'beta', 'gamma']:
            self.stage(package(id=pid))
        self.restart()
        first, second = create('First'), create('Second')
        disabled = dict(alpha=False, beta=False, gamma=False)
        self.assertEqual(flags(first), disabled)
        with self.registry.account_scope(first):
            self.registry.enable('alpha')
        with self.registry.account_scope(second):
            self.registry.enable('beta')
        third = create('Third')
        workspace.delete_account(second)
        # Source changes before the first view must not change the snapshot.
        self.assertEqual(flags(third), dict(alpha=True, beta=True, gamma=False))
        with self.registry.account_scope(third):
            self.registry.disable('alpha')
            self.registry.disable('beta')
        self.restart()
        self.assertEqual(flags(third), disabled)
        self.assertEqual(flags(first), dict(alpha=True, beta=False, gamma=False))
        self.assertEqual(flags(create('Fourth')), flags(first))

    def test_new_account_ignores_previous_installation_generation(self):
        self.stage(); self.restart()
        with self.registry.account_scope('a'):
            self.registry.enable('demo')
            old_key = self.registry._state_key('demo')
            stale = self.registry._state.read(old_key)
            asyncio.run(self.manager.uninstall_global('demo', confirmed=True))
        self.stage(); self.restart()
        self.registry._state.replace(old_key, stale)
        self.manager.initialize_account_plugins('b', ['a'])
        with self.registry.account_scope('b'):
            self.assertFalse(self.manager.views()[0]['enabled'])

    def test_global_uninstall_retains_data_and_requires_explicit_api(self):
        self.stage(); self.restart()
        with self.registry.account_scope('a'):
            self.registry.set_credential('demo', 'secret')
            self.registry.enable('demo')
            folder = self.manager.for_account('a').registry.plugin_media_dir('demo')
            (folder / 'task.json').write_text('{"id":"existing"}')
            with self.assertRaises(PackageError): self.manager.uninstall('demo')
            asyncio.run(self.manager.uninstall_global('demo', confirmed=True))
            self.assertEqual(self.manager.views(), [])
        self.stage(); self.restart()
        with self.registry.account_scope('a'):
            self.assertFalse(self.registry.get_view('demo')['enabled'])
            self.assertEqual(self.registry.credential_value('demo'), 'secret')
        self.assertEqual(json.loads((folder / 'task.json').read_text())['id'], 'existing')

    def test_upgrade_waits_for_every_account_and_rolls_back_together(self):
        code = 'def register(c): pass\ndef upgrade_safe(c): return not (c.media_dir()/"busy").exists()\n'
        self.stage(package(code=code)); self.restart()
        b = self.manager.for_account('b')
        busy = b.registry.plugin_media_dir('demo') / 'busy'; busy.touch()
        self.stage(package('1.1.0', code=code))
        self.restart()
        for account in ['a','b']:
            with self.registry.account_scope(account):
                self.assertEqual(self.manager.views()[0]['activeVersion'], '1.0.0')
                self.assertEqual(self.manager.views()[0]['pendingVersion'], '1.1.0')
        busy.unlink(); self.restart()
        self.stage(package('1.2.0', code='def register(c):\n    if c.account_id == "b": raise ValueError("bad")\ndef upgrade_safe(c): return True\n'))
        self.restart()
        for account in ['a', 'b']:
            with self.registry.account_scope(account):
                self.assertEqual(self.manager.views()[0]['activeVersion'], '1.1.0')
                self.assertIsNotNone(self.manager.views()[0]['installError'])

    def seed_legacy(self, busy=False, conflict=False):
        from app.plugins.workspace_packages import LegacyPackageManager
        legacy = LegacyPackageManager(self.root / 'packages', self.registry)
        code = 'def register(c): pass\ndef upgrade_safe(c): return not (c.media_dir()/"busy").exists()\n'
        for account, version in [('a', '1.0.0'), ('b', '1.1.0' if not conflict else '1.0.0')]:
            raw = package(version, code=code + ('\n# different' if conflict and account=='b' else ''))
            preview = legacy.inspect(raw, account)
            legacy.confirm(preview['token'], account, trusted=True)
        legacy.activate()
        for account in ['a', 'b']:
            with self.registry.account_scope(account):
                self.registry.set_credential('demo', account + '-key')
                if account == 'a': self.registry.enable('demo')
            folder = legacy.for_account(account).registry.plugin_media_dir('demo')
            (folder / 'tasks.json').write_text(json.dumps([{'id': account, 'status': 'completed'}]))
            (folder / 'final.mp4').write_bytes(account.encode())
        if busy: (legacy.for_account('b').registry.plugin_media_dir('demo') / 'busy').touch()
        return legacy

    def test_migrate_highest_preserves_all_state_and_retries_idempotently(self):
        legacy = self.seed_legacy()
        old = self.registry._state.read_all()
        paths = {a: legacy.for_account(a).registry.plugin_media_dir('demo') for a in ['a','b']}
        self.restart()
        self.assertTrue(self.manager.marker.exists())
        self.assertEqual(self.registry._state.read_all(), old)
        for a in ['a','b']:
            with self.registry.account_scope(a):
                self.assertEqual(self.manager.views()[0]['activeVersion'], '1.1.0')
                self.assertEqual(self.registry.credential_value('demo'), a+'-key')
            self.assertEqual(self.manager.for_account(a).registry.plugin_media_dir('demo'), paths[a])
            self.assertEqual((paths[a]/'final.mp4').read_bytes(), a.encode())
            self.assertEqual(json.loads((paths[a]/'tasks.json').read_text())[0]['id'], a)
        self.restart()
        self.assertEqual(self.registry._state.read_all(), old)
        self.assertTrue((self.root/'packages/global-migration-backup/accounts').exists())

    def test_migration_waits_and_keeps_old_runtimes_for_returns(self):
        legacy = self.seed_legacy(busy=True)
        self.restart()
        self.assertFalse(self.manager.marker.exists())
        self.assertTrue(self.manager.migration_pending)
        for a, v in [('a','1.0.0'),('b','1.1.0')]:
            with self.registry.account_scope(a):
                self.assertEqual(self.manager.views()[0]['activeVersion'], v)
        self.assertFalse(self.manager.mutation_allowed('demo','POST','/api/plugins/demo/scripts/s/tasks'))
        self.assertTrue(self.manager.mutation_allowed('demo','POST','/api/plugins/demo/tasks/t/return'))
        (legacy.for_account('b').registry.plugin_media_dir('demo')/'busy').unlink()
        self.restart()
        self.assertTrue(self.manager.marker.exists())

    def test_migration_conflict_preserves_records_and_reports_error(self):
        self.seed_legacy(conflict=True)
        original = self.registry._state.read_all()
        self.restart()
        self.assertFalse(self.manager.marker.exists())
        self.assertTrue(self.manager.migration_errors)
        self.assertEqual(self.registry._state.read_all(), original)
        with self.registry.account_scope('a'):
            self.assertEqual(self.manager.views()[0]['activeVersion'], '1.0.0')

    def test_pending_migration_version_is_preserved_and_failed_activation_rolls_back(self):
        legacy = self.seed_legacy()
        preview = legacy.inspect(package('1.2.0', code='raise ValueError("bad")'), 'a')
        legacy.confirm(preview['token'], 'a', trusted=True)
        self.restart()
        for account in ['a','b']:
            with self.registry.account_scope(account):
                self.assertEqual(self.manager.views()[0]['activeVersion'], '1.1.0')
                self.assertTrue(self.manager.views()[0]['installError'])
        self.assertEqual(self.manager.shared.state.read('demo')['failed']['manifest']['version'], '1.2.0')

    def test_api_confirmation_and_draining_existing_tasks(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.plugins.router import build_router
        from app.plugins.package_routes import build_package_router, PluginRequestGuard
        code = '''def register(c):
    @c.router.post('/scripts/{sid}/tasks')
    def create(sid): return {'new': True}
    @c.router.post('/tasks/{tid}/return')
    def complete(tid): return {'returned': tid}
def upgrade_safe(c): return True
'''
        self.stage(package(code=code)); self.restart()
        self.stage(package('1.1.0', code=code))
        app=FastAPI(); app.add_middleware(PluginRequestGuard, manager=self.manager)
        app.include_router(build_package_router(self.manager)); app.include_router(build_router(self.registry))
        with TestClient(app) as client:
            self.assertEqual(client.post('/api/plugins/demo/scripts/s/tasks?accountId=b').status_code,409)
            self.assertEqual(client.post('/api/plugins/demo/tasks/t/return?accountId=b').json(),{'returned':'t'})
            self.assertEqual(client.post('/api/plugins/demo/uninstall?accountId=a').status_code,409)
            self.assertEqual(client.post('/api/plugins/packages/demo/uninstall?accountId=a',json={}).status_code,409)
            self.assertEqual(client.post('/api/plugins/packages/demo/uninstall?accountId=a',json={'confirmed':True}).status_code,200)
            self.assertEqual(client.get('/api/plugins?accountId=b').json()['plugins'],[])

    def test_move_recovery_or_request_in_other_account_blocks_uninstall(self):
        from app.plugins.move_guard import move_guard
        self.stage(); self.restart(); self.manager.for_account('b')
        with self.manager.for_account('b').request_lease('demo'):
            with self.assertRaises(PackageError): asyncio.run(self.manager.uninstall_global('demo',confirmed=True))
        move_guard.set_blocked('b',True)
        try:
            with self.assertRaises(Exception): asyncio.run(self.manager.uninstall_global('demo',confirmed=True))
        finally: move_guard.set_blocked('b',False)
        with move_guard.exclusive(['b']):
            with self.assertRaises(Exception): asyncio.run(self.manager.uninstall_global('demo',confirmed=True))

    def test_new_accounts_have_distinct_module_globals(self):
        code='counter = []\ndef register(c): counter.append(c.account_id)\ndef upgrade_safe(c): return True\n'
        self.stage(package(code=code)); self.restart()
        a=self.manager.for_account('a'); b=self.manager.for_account('b')
        self.assertIsNot(a.modules['demo'],b.modules['demo'])
        self.assertEqual(a.modules['demo'].counter,['a'])
        self.assertEqual(b.modules['demo'].counter,['b'])

    def test_registration_failure_restores_every_accounts_files(self):
        self.stage(); self.restart(); self.manager.for_account('b')
        for account in ['a','b']:
            path=self.manager.for_account(account).registry.plugin_media_dir('demo')/'important.json'
            path.write_text(account)
        code='''def register(c):
    (c.media_dir()/'important.json').write_text('changed')
    (c.media_dir()/'candidate-only.json').write_text('new')
    if c.account_id == 'b': raise ValueError('failed second account')
def upgrade_safe(c): return True
'''
        self.stage(package('1.1.0',code=code)); self.restart()
        for account in ['a','b']:
            folder=self.manager.for_account(account).registry.plugin_media_dir('demo')
            self.assertEqual((folder/'important.json').read_text(),account)
            self.assertFalse((folder/'candidate-only.json').exists())
            with self.registry.account_scope(account): self.assertEqual(self.manager.views()[0]['activeVersion'],'1.0.0')

    def test_crash_recovery_restores_data_and_package_version_together(self):
        from app.plugins.registration_backup import RegistrationBackup
        self.stage(); self.restart()
        folder=self.manager.for_account('a').registry.plugin_media_dir('demo')
        (folder/'important.json').write_text('original')
        backup=RegistrationBackup(self.manager,['demo']);backup.__enter__()
        (folder/'important.json').write_text('candidate')
        self.manager.shared.state.replace('demo',{'uninstalled':True})
        self.restart()
        self.assertEqual((folder/'important.json').read_text(),'original')
        with self.registry.account_scope('a'): self.assertEqual(self.manager.views()[0]['activeVersion'],'1.0.0')

    def test_lazy_runtimes_start_once_and_uninstall_awaits_stop(self):
        code='''started = 0
stopped = 0
def register(c): pass
def upgrade_safe(c): return True
async def start_runtime(c):
    global started
    started += 1
async def stop_runtime(c):
    import asyncio
    global stopped
    await asyncio.sleep(0)
    stopped += 1
'''
        self.stage(package(code=code));self.restart()
        async def scenario():
            await self.manager.start_runtimes()
            await self.manager.ensure_account_runtimes('b')
            await self.manager.ensure_account_runtimes('b')
            modules=[self.manager.for_account(a).modules['demo'] for a in ['a','b']]
            self.assertEqual([m.started for m in modules],[1,1])
            await self.manager.uninstall_global('demo',confirmed=True)
            self.assertEqual([m.stopped for m in modules],[1,1])
        asyncio.run(scenario())

    def test_reinstall_cannot_downgrade_retained_data(self):
        self.stage(package('2.0.0'));self.restart()
        asyncio.run(self.manager.uninstall_global('demo',confirmed=True))
        with self.assertRaises(PackageError): self.stage(package('1.0.0'))

    def test_uninstall_crash_still_reinstalls_disabled(self):
        self.stage();self.restart()
        with self.registry.account_scope('a'):
            self.registry.enable('demo')
            old = self.registry._state.read(self.registry._state_key('demo'))
        asyncio.run(self.manager.uninstall_global('demo',confirmed=True))
        self.registry._state.replace('["a","demo"]',old) # crash before scoped cleanup
        self.stage();self.restart()
        with self.registry.account_scope('a'): self.assertFalse(self.registry.get_view('demo')['enabled'])

    def test_legacy_unscoped_credential_migrates_before_default_state(self):
        from app.plugins.packages import WorkspacePackageManager
        legacy=WorkspacePackageManager(self.root/'packages',self.new_registry())
        self.registry._state.replace('demo',{'installed':True,'enabled':True,'installationId':'old-install'})
        self.registry._state.replace('$workspaceMigration',{'accountId':'a'})
        self.credentials.set('demo','legacy-secret')
        distribution=self.root/'dist';distribution.mkdir();(distribution/'demo.zip').write_bytes(package())
        self.manager.migrate_existing(distribution)
        self.manager.activate()
        with self.registry.account_scope('a'):
            self.assertEqual(self.registry.credential_value('demo'),'legacy-secret')
            self.assertTrue(self.registry.get_view('demo')['enabled'])
            self.assertEqual(self.registry._state.read(self.registry._state_key('demo'))['installationId'],'old-install')

    def test_concurrent_uninstall_and_inspection_do_not_block_event_loop(self):
        code='''import asyncio
entered = None
release = None
def register(c): pass
def upgrade_safe(c): return True
async def stop_runtime(c):
    entered.set()
    await release.wait()
'''
        self.stage(package(code=code));self.restart()
        async def scenario():
            module=self.manager.for_account('a').modules['demo']
            module.entered=asyncio.Event();module.release=asyncio.Event()
            first=asyncio.create_task(self.manager.uninstall_global('demo',confirmed=True))
            await asyncio.wait_for(module.entered.wait(),1)
            with self.assertRaises(PackageError): self.manager.inspect(package('1.1.0'),'a')
            with self.assertRaises(PackageError):
                await asyncio.wait_for(self.manager.uninstall_global('demo',confirmed=True),1)
            module.release.set();await asyncio.wait_for(first,1)
        asyncio.run(scenario())

    def test_failed_tombstone_write_restarts_workers(self):
        from unittest.mock import patch
        code='''started = 0
stopped = 0
def register(c): pass
def upgrade_safe(c): return True
async def start_runtime(c):
    global started
    started += 1
async def stop_runtime(c):
    global stopped
    stopped += 1
'''
        self.stage(package(code=code));self.restart()
        async def scenario():
            await self.manager.ensure_account_runtimes('a')
            module=self.manager.for_account('a').modules['demo']
            with patch.object(self.manager.shared.state,'replace',side_effect=OSError('disk full')):
                with self.assertRaises(OSError): await self.manager.uninstall_global('demo',confirmed=True)
            self.assertEqual(module.started,2)
            self.assertEqual(module.stopped,1)
            self.assertFalse(self.manager._changing)
            self.assertFalse(self.manager.shared.state.read('demo').get('uninstalled'))
            await self.manager.ensure_account_runtimes('a')
            self.assertEqual(module.started,2)
        asyncio.run(scenario())

    def test_disconnected_uninstall_finishes_stopping_workers(self):
        code='''import asyncio
entered = None
release = None
stopped = False
def register(c): pass
def upgrade_safe(c): return True
async def stop_runtime(c):
    global stopped
    entered.set()
    await release.wait()
    stopped = True
'''
        self.stage(package(code=code));self.restart()
        async def scenario():
            module=self.manager.for_account('a').modules['demo']
            module.entered=asyncio.Event();module.release=asyncio.Event()
            caller=asyncio.create_task(self.manager.uninstall_global('demo',confirmed=True))
            await module.entered.wait();caller.cancel()
            with self.assertRaises(asyncio.CancelledError): await caller
            self.assertTrue(self.manager._lifecycle_tasks)
            module.release.set()
            await asyncio.gather(*list(self.manager._lifecycle_tasks))
            self.assertTrue(module.stopped)
            self.assertTrue(self.manager.shared.state.read('demo')['uninstalled'])
            self.assertFalse(self.manager._changing)
        asyncio.run(scenario())

    def test_recovery_cleanup_interruption_cannot_delete_restored_files(self):
        from app.plugins.registration_backup import RegistrationBackup
        from unittest.mock import patch
        self.stage();self.restart()
        folder=self.manager.for_account('a').registry.plugin_media_dir('demo')
        (folder/'important').write_text('original')
        backup=RegistrationBackup(self.manager,['demo']);backup.__enter__()
        (folder/'important').write_text('candidate')
        import shutil
        original=shutil.rmtree
        def interrupt(path,*args,**kwargs):
            if Path(path).name.startswith('registration-recovered-'): raise SystemExit('crash during cleanup')
            return original(path,*args,**kwargs)
        from pathlib import Path
        with patch('app.plugins.registration_backup.shutil.rmtree',side_effect=interrupt):
            with self.assertRaises(SystemExit): RegistrationBackup.recover(self.manager)
        self.assertFalse(backup.path.exists())
        self.restart()
        self.assertEqual((folder/'important').read_text(),'original')

    def test_desktop_data_version_prevents_older_app_reopening_global_state(self):
        from app.runtime import prepare_data_version, DataVersionError
        # Package manager convention is DATA_ROOT/workspace/plugin-packages.
        from app.plugins.packages import PackageManager
        data_root=self.root/'desktop'
        data_root.mkdir()
        prepare_data_version(data_root,'0.1.21')
        manager=PackageManager(data_root/'workspace/plugin-packages',self.registry)
        preview=manager.inspect(package(),'a')
        manager.confirm(preview['token'],'a',trusted=True)
        with self.assertRaises(DataVersionError): prepare_data_version(data_root,'0.1.21')
        self.assertEqual(json.loads((data_root/'desktop-data-version.json').read_text())['version'],'0.1.22')
