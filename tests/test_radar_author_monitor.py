"""Author monitoring from collected works: billing boundary, caching and isolation."""
import asyncio
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch
import unittest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from app import main as m
from app.radar import RadarStore
from app.monitor import MonitorStore
from app.creation_data import PlatformDataError

SEC = 'MS4wLjABAAAAexampleAuthorIdentity'

class AuthorMonitorTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.radar = RadarStore(Path(self.temp.name))
        self.monitor = MonitorStore(Path(self.temp.name))
        k = self.radar.add_keyword('a', 'test')
        self.radar.upsert_works(k['id'], [{'id':'123', 'title':'test', 'authorName':'作者', 'authorId':SEC}], source='search', collected_at='2026-10-31T00:00:00+00:00')
        self.calls = []
        self.fail_profile = False
        self.video = {'id':'123','author':{'secUid':SEC,'nickname':'作者'}}
        owner = self
        class Client:
            business_context = {}
            async def query(self, capability, params):
                owner.calls.append((capability, params, dict(self.business_context)))
                await asyncio.sleep(0.01)
                if capability == 'profile' and owner.fail_profile:
                    raise PlatformDataError('insufficient_points', '积分不足', status_code=402)
                return {'page': {'video':owner.video} if capability == 'video' else {'profile':{'secUid':SEC,'nickname':'作者'}}, 'chargedPoints':'0.525'}
        self.start = Mock()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name,value in [('radar_store',self.radar),('monitor_store',self.monitor),('_require_account',AsyncMock(side_effect=lambda x:x)),('_require_workbench',Mock()),('_data_client',Client),('_start_monitor_collection',self.start),('_business_context',AsyncMock(side_effect=lambda source, **kw: {'source':source,'accountId':kw.get('account_id','')}))]:
            self.stack.enter_context(patch.object(m,name,value))

    def missing(self, value=''):
        data=self.radar._read();data['works']['123']['authorId']=value;self.radar._write(data)

    async def test_detail_is_free_and_account_scoped(self):
        detail=await m.get_radar_work('123','a')
        self.assertEqual(detail['authorId'],SEC)
        self.assertEqual(detail['authorProfileUrl'],'https://www.douyin.com/user/'+SEC)
        self.assertFalse(detail['authorFollowing'])
        await m.monitor_radar_author('123','a')
        self.assertTrue((await m.get_radar_work('123','a'))['authorFollowing'])
        self.assertFalse((await m.get_radar_work('123','b'))['authorFollowing'])
        self.assertEqual([x[0] for x in self.calls],['profile'])

    async def test_missing_identity_cached_and_concurrent_add_is_once(self):
        self.missing('123456')
        await asyncio.gather(*(m.monitor_radar_author('123','a') for _ in range(4)))
        self.assertEqual([x[0] for x in self.calls],['video','profile'])
        self.assertEqual(self.calls[0][2]['source'],'radar')
        self.assertEqual(self.calls[0][2]['accountId'],'a')
        self.assertEqual(self.calls[0][2]['targetId'],'123')
        self.assertEqual(self.radar.get_work('123')['authorId'],SEC)
        self.assertEqual(self.start.call_count,1)
        await m.monitor_radar_author('123','a')
        self.assertEqual(self.start.call_count,1)
        await m.monitor_radar_author('123','b')
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.start.call_count,2)

    async def test_profile_failure_retains_identity_for_retry(self):
        self.missing();self.fail_profile=True
        with self.assertRaises(HTTPException): await m.monitor_radar_author('123','a')
        self.assertEqual(self.radar.get_work('123')['authorId'],SEC)
        self.assertFalse((await m.get_radar_work('123','a'))['authorFollowing'])
        self.fail_profile=False
        await m.monitor_radar_author('123','a')
        self.assertEqual([x[0] for x in self.calls],['video','profile','profile'])

    async def test_wrong_video_or_invalid_identity_not_saved(self):
        self.missing()
        for video in [{'id':'999','author':{'secUid':SEC}}, {'id':'123','author':{'uid':'1234'}}, None]:
            self.video=video
            with self.assertRaises(HTTPException): await m.monitor_radar_author('123','a')
            self.assertFalse(self.radar.get_work('123')['authorId'])
        self.start.assert_not_called()

    async def test_long_title_respects_billing_context_limit(self):
        self.missing()
        data=self.radar._read();data['works']['123']['title']='长' * 229;self.radar._write(data)
        await m.monitor_radar_author('123','a')
        self.assertEqual(len(self.calls[0][2]['targetName']),200)
        self.assertEqual(len(self.radar.get_work('123')['title']),229)

    async def test_failed_concurrent_lookup_is_charged_only_once_and_can_retry(self):
        self.missing()
        query = AsyncMock(side_effect=PlatformDataError('insufficient_points', '积分不足', status_code=402))
        async def delayed(*args):
            await asyncio.sleep(0.02)
            return await query(*args)
        client = Mock(query=delayed)
        with patch.object(m, '_data_client', return_value=client):
            results = await asyncio.gather(*(m.monitor_radar_author('123','a') for _ in range(3)), return_exceptions=True)
        self.assertTrue(all(isinstance(r, HTTPException) for r in results))
        self.assertEqual(query.await_count, 1)
        self.assertFalse(self.radar.get_work('123')['authorId'])
        self.start.assert_not_called()
        await m.monitor_radar_author('123','a')
        self.assertTrue((await m.get_radar_work('123','a'))['authorFollowing'])

    async def test_closed_request_does_not_cancel_paid_lookup(self):
        self.missing()
        first=asyncio.create_task(m.monitor_radar_author('123','a'))
        while not self.calls:
            await asyncio.sleep(0.001)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError): await first
        await m.monitor_radar_author('123','a')
        self.assertEqual([x[0] for x in self.calls], ['video','profile'])

    def test_http_route_and_missing_work(self):
        client=TestClient(m.app)
        response=client.post('/api/radar/works/does-not-exist/monitor?accountId=a')
        self.assertEqual(response.status_code,404)
        response=client.post('/api/radar/works/123/monitor?accountId=a')
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.json()['authorFollowing'])
