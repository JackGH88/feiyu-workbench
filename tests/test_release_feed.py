import asyncio
from http.client import IncompleteRead
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.updates import UpdateManager, attach_update_routes
from app.release_feed import validate_feed


def feed():
    common = dict(version='0.2.0', publishedAt='2026-10-31T00:00:00Z', notes='新版本')
    return dict(schemaVersion=1,
                desktop=dict(common, architecture='arm64', platform='macos',
                             downloadUrl='https://github.com/JackGH88/feiyu-workbench/releases/download/v0.2.0/FeiyuWorkbench-0.2.0-arm64.dmg', sha256='a'*64),
                source=dict(common, tag='v0.2.0', commit='b'*40))


class FeedTests(unittest.TestCase):
    def test_valid_and_missing_channel(self):
        self.assertEqual(validate_feed(feed())['source']['tag'], 'v0.2.0')
        value = feed(); value['source'] = None
        self.assertIsNone(validate_feed(value)['source'])

    def test_rejects_bad_release(self):
        for channel, field, value in [('desktop','architecture','x86_64'), ('desktop','downloadUrl','https://evil.test/a.dmg'),
                                      ('desktop','sha256','bad'), ('source','tag','v0.2.0-beta'),
                                      ('source','commit','abc'), ('source','version','0.3.0'), ('source','publishedAt','yesterday')]:
            with self.subTest(field=field):
                data = feed(); data[channel][field] = value
                with self.assertRaises(ValueError): validate_feed(data)


class UpdateFeedTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.manager = UpdateManager(Path(self.tmp.name))
        self.manager.current = dict(version='0.1.0', development=False, commit='c'*40)
        self.mock = patch('app.updates.fetch_feed', return_value=feed()).start()
        self.addCleanup(patch.stopall)

    async def test_channels_comparison_and_offline_cache(self):
        await self.manager.check()
        self.assertTrue(self.manager.view()['available'])
        self.assertIn('v0.2.0', self.manager.view()['upgradePrompt'])
        good = self.manager.view()['lastSuccessfulCheckAt']
        self.mock.side_effect = OSError('/secret/path')
        await self.manager.check()
        result = self.manager.view()
        self.assertEqual(result['lastSuccessfulCheckAt'], good)
        self.assertEqual(result['latest']['version'], '0.2.0')
        self.assertNotIn('/secret', result['checkError'])
        self.assertFalse(result['available'])
        self.mock.side_effect = None
        for version in ['0.2.0', '0.10.0']:
            self.manager.current.update(version=version, development=True)
            await self.manager.check()
            self.assertFalse(self.manager.view()['available'])

    async def test_truncated_response_keeps_checker_alive(self):
        self.mock.side_effect = IncompleteRead(b'partial')
        await self.manager.startup()
        await asyncio.sleep(.05)
        self.assertFalse(self.manager.checker.done())
        self.assertIn('暂时无法检查', self.manager.view()['checkError'])
        await self.manager.shutdown()
        self.mock.side_effect = None
        await self.manager.check()
        self.assertTrue(self.manager.view()['available'])

    async def test_desktop_checks_without_git_and_independent_source(self):
        data = feed(); data['source'] = None
        self.mock.return_value = data
        with patch('app.updates.DESKTOP', True), patch.object(self.manager.repo, 'latest', side_effect=AssertionError('git')):
            await self.manager.check()
            self.assertEqual(self.manager.view()['updateMethod'], 'download')
            self.assertTrue(self.manager.view()['available'])
        await self.manager.check()
        self.assertIsNone(self.manager.view()['latest'])

    async def test_disabled_start(self):
        await self.manager.check()
        with self.assertRaisesRegex(Exception, '升级指引'):
            await self.manager.start()
        self.assertFalse(self.manager.state_path.exists())

    async def test_startup_checks(self):
        await self.manager.startup()
        await asyncio.sleep(.05)
        await self.manager.shutdown()
        self.mock.assert_called_once()


class PublicStatusTests(unittest.TestCase):
    def test_remote_status_check_and_disabled_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = UpdateManager(Path(tmp))
            app = FastAPI(); attach_update_routes(app, manager)
            client = TestClient(app, base_url='https://workbench.example')
            data = client.get('/api/system/update/status').json()
            self.assertNotIn('operationToken', data)
            self.assertNotIn('job', data)
            for operation in ('start', 'cancel'):
                self.assertEqual(client.post('/api/system/update/'+operation).status_code, 410)
            with patch('app.updates.fetch_feed', return_value=feed()):
                self.assertEqual(client.post('/api/system/update/check').status_code, 200)
            self.assertEqual(client.post('/api/system/update/check', headers={'Origin':'https://evil.test'}).status_code, 403)
