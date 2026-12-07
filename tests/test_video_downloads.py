import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.subscription import SubscriptionError
from app.video_downloads import VideoDownloadRequest, VideoDownloadStore, build_router


class DownloadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = VideoDownloadStore(Path(self.tmp.name))
        # Strict interface: any transcription/analysis/cover call fails the test.
        self.client = Mock(spec=['quote', 'video_parse', 'task', 'task_result', 'download_asset'])
        self.client.quote = AsyncMock(return_value={'quoteId': 'q', 'estimatedPoints': '1'})
        self.client.video_parse = AsyncMock(return_value={'id': 'parse-1'})
        self.client.task = AsyncMock(return_value={'status': 'succeeded'})
        self.client.task_result = AsyncMock(return_value={'result': {
            'mediaUrl': '/assets/video', 'title': '../示例/视频', 'mediaType': 'video'}})
        async def download(url, target, **kw):
            target.write_bytes(b'video fixture')
        self.client.download_asset = AsyncMock(side_effect=download)

    def create(self, url='https://v.douyin.com/test/', key='one'):
        return self.store.create('account', 'owner', VideoDownloadRequest(
            shareText=url, requestId=key), {'source': 'breakdown', 'action': 'parse_video'})

    async def test_success_only_parses_and_downloads_and_is_idempotent(self):
        job = self.create()
        duplicate = self.create()
        self.assertEqual(job['id'], duplicate['id'])
        self.store.start(job, self.client)
        self.store.start(duplicate, self.client)
        await self.store.jobs[job['id']]
        self.assertEqual(self.store.read(job['id'])['phase'], 'complete')
        self.client.video_parse.assert_awaited_once()
        self.client.download_asset.assert_awaited_once()
        self.assertNotIn('/', job['filename'])
        self.assertEqual(sorted(p.name for p in self.store.directory(job['id']).iterdir()), ['job.json', 'video.mp4'])
        reopened = VideoDownloadStore(self.store.root)
        reopened.start(reopened.read(job['id']), self.client)
        self.assertFalse(reopened.jobs)

    async def test_download_retry_reuses_parse(self):
        job = self.create()
        original = self.client.download_asset.side_effect
        async def partial(url, target, **kw):
            target.write_bytes(b'partial')
            raise SubscriptionError('unreachable')
        self.client.download_asset.side_effect = partial
        await self.store.run(job, self.client)
        self.assertTrue(job['retryable'])
        self.assertFalse((self.store.directory(job['id']) / 'video.mp4').exists())
        self.client.download_asset.side_effect = original
        self.store.start(job, self.client, retry=True)
        self.assertEqual(job['phase'], 'queued')
        await self.store.jobs[job['id']]
        self.assertEqual(job['phase'], 'complete')
        self.client.video_parse.assert_awaited_once()
        self.client.task_result.assert_awaited_once()

    async def test_interrupted_parse_resumes_same_platform_task(self):
        job = self.create()
        job.update(phase='parsing', parseTaskId='existing')
        self.store.write(job)
        reopened = VideoDownloadStore(self.store.root)
        await reopened.run(reopened.read(job['id']), self.client)
        self.client.video_parse.assert_not_awaited()
        self.client.task.assert_awaited_once_with('existing')

    async def test_unknown_submission_keeps_idempotency_key(self):
        job = self.create()
        key = job['parseIdempotencyKey']
        self.client.video_parse.side_effect = SubscriptionError('status_pending')
        async def once(call):
            return await call()
        with patch('app.video_downloads.workbench._call_with_retry', side_effect=once):
            await self.store.run(job, self.client)
        self.assertTrue(job['retryable'])
        self.client.video_parse.side_effect = None
        await self.store.run(job, self.client)
        self.assertEqual({c.kwargs['idempotency_key'] for c in self.client.video_parse.await_args_list}, {key})

    async def test_failed_parse_and_expired_download_never_reparse_automatically(self):
        job = self.create()
        self.client.task.return_value = {'status': 'failed', 'error': {'message': '解析失败'}}
        await self.store.run(job, self.client)
        self.assertEqual(job['phase'], 'failed')
        self.client.download_asset.assert_not_awaited()
        self.store.start(job, self.client, retry=True)
        self.assertFalse(self.store.jobs)
        job = self.create(key='two')
        self.client.task.return_value = {'status': 'succeeded'}
        self.client.download_asset.side_effect = SubscriptionError('result_expired')
        await self.store.run(job, self.client)
        self.assertFalse(job['retryable'])
        self.assertTrue(job['mediaUrl'])
        self.store.start(job, self.client, retry=True)
        self.assertFalse(self.store.jobs)

    async def test_urls_and_content_validation(self):
        for text in ['', '   ', 'https://example.com/a']:
            with self.assertRaises((HTTPException, ValueError)):
                self.create(text)
        job = self.create('分享 https://weixin.qq.com/sph/abc 更多', 'wechat')
        self.assertEqual(job['url'], 'https://weixin.qq.com/sph/abc')
        self.client.task_result.return_value = {'result': {'mediaType': 'image'}}
        await self.store.run(job, self.client)
        self.client.download_asset.assert_not_awaited()
        with self.assertRaises(HTTPException):
            self.create('https://v.douyin.com/another/', 'wechat')

    async def test_attachment_and_ownership(self):
        job = self.create()
        await self.store.run(job, self.client)
        service = Mock()
        service.payment_owner.return_value = 'owner'
        service.bound_business_client.return_value = self.client
        app = FastAPI()
        app.include_router(build_router(self.store, lambda: service, AsyncMock(return_value={})))
        with TestClient(app) as client:
            base = '/api/accounts/account/video-downloads/' + job['id']
            response = client.get(base + '/file')
            self.assertEqual(response.status_code, 200)
            self.assertIn('attachment;', response.headers['content-disposition'])
            self.assertEqual(response.content, b'video fixture')
            self.assertEqual(client.get(base.replace('/account/', '/other/') + '/file').status_code, 404)
            service.payment_owner.return_value = 'other-owner'
            self.assertEqual(client.get(base).status_code, 404)
            service.business_client.side_effect = SubscriptionError('unauthorized', status_code=401)
            self.assertEqual(client.get(base + '/file').status_code, 401)

    async def test_symlink_escape_is_rejected(self):
        job = self.create()
        await self.store.run(job, self.client)
        target = self.store.directory(job['id']) / 'video.mp4'
        target.unlink()
        target.symlink_to('/etc/hosts')
        service = Mock()
        service.payment_owner.return_value = 'owner'
        app = FastAPI()
        app.include_router(build_router(self.store, lambda: service, AsyncMock()))
        with TestClient(app) as client:
            self.assertEqual(client.get('/api/accounts/account/video-downloads/' + job['id'] + '/file').status_code, 404)


class StandaloneDownloadTests(unittest.IsolatedAsyncioTestCase):
    create = DownloadTests.create

    def setUp(self):
        DownloadTests.setUp(self)
        from app.video_downloads import DirectVideoDownloadClient
        self.providers = Mock(spec=['task_credentials', 'parse', 'download'])
        self.providers.task_credentials = AsyncMock(return_value=('snapany', {}, 'test-key', 'ref'))
        self.providers.parse = AsyncMock(return_value={'url': 'https://media.example/video.mp4', 'title': '独立版视频', 'mediaType': 'video'})
        async def download(url, target):
            target.write_bytes(b'standalone video')
        self.providers.download = AsyncMock(side_effect=download)
        self.direct = DirectVideoDownloadClient(self.providers)

    async def test_standalone_route_never_requests_platform_or_speech(self):
        platform = Mock(side_effect=AssertionError('Must not access platform'))
        app = FastAPI()
        app.include_router(build_router(self.store, platform, AsyncMock(return_value={}), direct_providers=self.providers))
        import httpx
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            response = await client.post('/api/accounts/account/video-downloads', json={'shareText':'https://weixin.qq.com/sph/test', 'requestId':'direct'})
            self.assertEqual(response.status_code, 200)
            job_id = response.json()['id']
            await self.store.jobs[job_id]
            path='/api/accounts/account/video-downloads/' + job_id
            self.assertEqual((await client.get(path)).json()['phase'], 'complete')
            file=await client.get(path+'/file')
            self.assertEqual(file.content, b'standalone video')
            self.assertIn('attachment', file.headers['content-disposition'])
        platform.assert_not_called()
        self.providers.task_credentials.assert_awaited_once_with('parse', self.store.directory(job_id))
        self.providers.parse.assert_awaited_once()
        self.providers.download.assert_awaited_once()

    async def test_direct_retry_only_downloads(self):
        from app.standalone.clients import ProviderError
        job=self.create()
        download=self.providers.download.side_effect
        self.providers.download.side_effect=ProviderError('network')
        await self.store.run(job,self.direct)
        self.assertTrue(job['retryable'])
        self.providers.download.side_effect=download
        await self.store.run(job,self.direct)
        self.assertEqual(job['phase'],'complete')
        self.providers.parse.assert_awaited_once()

    async def test_unknown_parse_never_resubmits_after_restart(self):
        from app.standalone.clients import ProviderError
        job=self.create()
        self.providers.parse.side_effect=ProviderError('network')
        await self.store.run(job,self.direct)
        self.assertFalse(job['retryable'])
        reopened=VideoDownloadStore(self.store.root)
        await reopened.run(reopened.read(job['id']),self.direct)
        self.providers.parse.assert_awaited_once()
        self.providers.download.assert_not_awaited()

    async def test_missing_parse_credentials_is_actionable(self):
        from app.standalone.clients import ProviderError
        job=self.create()
        self.providers.task_credentials.side_effect=ProviderError('credential','请检查模型配置')
        await self.store.run(job,self.direct)
        self.assertEqual(job['message'],'请检查模型配置')
        self.assertTrue(job['retryable'])
        self.providers.parse.assert_not_awaited()
