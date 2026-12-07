"""Isolated workbench trial guide contract; never contacts a live API."""
import asyncio
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from app.settings import AppSettings
from app.subscription import SubscriptionService, SubscriptionStore, SubscriptionError

QR = '/api/trial-gift/qrcodes/' + 'a' * 32 + '.png'
GUIDE = dict(visible=True, claimed=False, amount='100.000', validityMonths=1,
             qrCodeUrl=QR, guideText='Contact admin', grant=None, userId='U-test')


class TrialGiftTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = SubscriptionStore(Path(self.tmp.name))
        self.store.save({'session': {'accessToken': 'old', 'refreshToken': 'refresh'}})
        self.calls = []
        self.handler = lambda request: httpx.Response(200, json={'ok': True, 'data': GUIDE})
        async def handle(request):
            self.calls.append(request)
            result = self.handler(request)
            return await result if asyncio.iscoroutine(result) else result
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        self.addAsyncCleanup(self.client.aclose)
        self.service = SubscriptionService(self.store, replace(AppSettings(),
            workbench_platform_mode='live', workbench_api_base_url='https://creation.test/prefix'),
            http_client=self.client)

    async def test_local_contract_and_owner_guards(self):
        from app import main
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://local') as local:
            with patch.object(main, '_subscription_service', return_value=self.service):
                owner = self.service.payment_owner()
                response = await local.get('/api/subscription/trial-gift', headers={'X-Payment-Owner': owner})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), dict(GUIDE, paymentOwner=owner))
                self.assertEqual(response.headers['cache-control'], 'no-store')
                for path, headers in [('/api/subscription/trial-gift', {'X-Payment-Owner': 'stale'}),
                    ('/api/subscription/trial-gift/qrcode?owner=stale', {})]:
                    response = await local.get(path, headers=headers)
                    self.assertEqual(response.status_code, 409)
                    self.assertEqual(response.headers['cache-control'], 'no-store')
                self.store.clear()
                response = await local.get('/api/subscription/trial-gift')
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers['cache-control'], 'no-store')

    async def test_concurrent_reads_coalesce_but_do_not_cache(self):
        async def delayed(request):
            await asyncio.sleep(.02)
            return httpx.Response(200, json={'ok': True, 'data': GUIDE})
        self.handler = delayed
        result = await asyncio.gather(*(self.service.trial_gift() for _ in range(5)))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(result[0]['userId'], 'U-test')
        await self.service.trial_gift()
        self.assertEqual(len(self.calls), 2)

    async def test_switch_during_refresh_cannot_overwrite_new_session(self):
        async def change(request):
            if request.url.path.endswith('/auth/refresh'):
                self.store.save({'session': {'accessToken': 'other', 'refreshToken': 'other-refresh'}})
                return httpx.Response(200, json={'ok': True, 'data': {'accessToken': 'renewed', 'refreshToken': 'rotated'}})
            return httpx.Response(401, json={'ok': False, 'error': {'code': 'unauthorized'}})
        self.handler = change
        with self.assertRaises(SubscriptionError):
            await self.service.trial_gift()
        self.assertEqual(self.service.token(), 'other')
        self.assertEqual(len(self.calls), 2)

    async def test_refresh_keeps_owner(self):
        owner = self.service.payment_owner()
        def refresh(request):
            if request.url.path.endswith('/auth/refresh'):
                return httpx.Response(200, json={'ok': True, 'data': {'accessToken': 'renewed', 'refreshToken': 'rotated'}})
            if request.headers['Authorization'] == 'Bearer old':
                return httpx.Response(401, json={'ok': False, 'error': {'code': 'unauthorized'}})
            return httpx.Response(200, json={'ok': True, 'data': GUIDE})
        self.handler = refresh
        result = await self.service.trial_gift()
        self.assertEqual(result['paymentOwner'], owner)
        self.assertEqual(self.service.payment_owner(), owner)

    async def test_switch_during_read_rejects_result(self):
        def change(request):
            self.store.save({'session': {'accessToken': 'other'}})
            return httpx.Response(200, json={'ok': True, 'data': GUIDE})
        self.handler = change
        with self.assertRaises(SubscriptionError) as raised:
            await self.service.trial_gift()
        self.assertEqual(raised.exception.status_code, 409)

    async def test_qr_uses_current_guide_origin_and_ignores_version_target(self):
        from app import main
        def handler(request):
            if request.url.path.endswith('/trial-gift'):
                return httpx.Response(200, json={'ok': True, 'data': GUIDE})
            self.assertEqual(str(request.url), 'https://creation.test' + QR)
            self.assertNotIn('authorization', request.headers)
            return httpx.Response(200, content=b'png image', headers={'Content-Type': 'image/png'})
        self.handler = handler
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://local') as local:
            with patch.object(main, '_subscription_service', return_value=self.service):
                response = await local.get('/api/subscription/trial-gift/qrcode', params={
                    'owner': self.service.payment_owner(), 'version': 'https://evil.test/private'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'png image')
        self.assertEqual(response.headers['content-type'], 'image/png')
        self.assertEqual(response.headers['cache-control'], 'no-store')

    async def test_qr_rejects_hidden_and_untrusted_paths(self):
        for qr in ['https://evil.test/a.png', '//evil.test/a.png', '/api/trial-gift/qrcodes/../secret', QR + '?x=1', None]:
            self.handler = lambda request: httpx.Response(200, json={'ok': True, 'data': dict(GUIDE, qrCodeUrl=qr)})
            with self.assertRaises(SubscriptionError):
                await self.service.trial_gift_qrcode()
        self.assertEqual(len(self.calls), 5)
        self.handler = lambda request: httpx.Response(200, json={'ok': True, 'data': dict(GUIDE, visible=False)})
        with self.assertRaises(SubscriptionError):
            await self.service.trial_gift_qrcode()

    async def test_balance_preserves_trial_batches(self):
        cycles = [{'id': 'trial', 'source': 'trial_gift', 'available': '100.000'}]
        self.handler = lambda request: httpx.Response(200, json={'ok': True, 'data': {
            'available': '100.000', 'trialAvailable': '100.000', 'subscriptionAvailable': '0.000', 'cycles': cycles}})
        result = await self.service.balance()
        self.assertEqual(result['trialAvailable'], '100.000')
        self.assertEqual(result['subscriptionAvailable'], '0.000')
        self.assertEqual(result['cycles'], cycles)

    async def test_different_base_and_identity_do_not_share_inflight(self):
        other_store = SubscriptionStore(Path(self.tmp.name) / 'other')
        other_store.save({'session': {'accessToken': 'another'}})
        peers = [SubscriptionService(self.store, replace(self.service._settings,
                     workbench_api_base_url='https://second.test'), http_client=self.client),
                 SubscriptionService(other_store, self.service._settings, http_client=self.client)]
        async def delayed(request):
            await asyncio.sleep(.02)
            return httpx.Response(200, json={'ok': True, 'data': dict(GUIDE,
                userId=request.url.host + request.headers['authorization'])})
        self.handler = delayed
        results = await asyncio.gather(*(s.trial_gift() for s in [self.service] + peers))
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(len({r['userId'] for r in results}), 3)

    async def test_cancelled_waiter_does_not_break_other_readers(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def delayed(request):
            entered.set()
            await release.wait()
            return httpx.Response(200, json={'ok': True, 'data': GUIDE})
        self.handler = delayed
        first = asyncio.create_task(self.service.trial_gift())
        await entered.wait()
        waiter = asyncio.create_task(self.service.trial_gift())
        await asyncio.sleep(0)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        release.set()
        self.assertEqual((await first)['userId'], 'U-test')
        self.assertEqual(len(self.calls), 1)

    async def test_qr_rejects_redirect_html_and_switch_during_download(self):
        for status, content_type in [(302, 'image/png'), (200, 'text/html'), (404, 'image/png')]:
            def handler(request):
                if request.url.path.endswith('/trial-gift'):
                    return httpx.Response(200, json={'ok': True, 'data': GUIDE})
                return httpx.Response(status, content=b'not image', headers={
                    'Content-Type': content_type, 'Location': 'https://evil.test/a.png'})
            self.handler = handler
            with self.assertRaises(SubscriptionError):
                await self.service.trial_gift_qrcode()
        self.assertEqual(len(self.calls), 6)
        def change(request):
            if request.url.path.endswith('/trial-gift'):
                return httpx.Response(200, json={'ok': True, 'data': GUIDE})
            self.store.save({'session': {'accessToken': 'new-account'}})
            return httpx.Response(200, content=b'old image', headers={'Content-Type': 'image/png'})
        self.handler = change
        with self.assertRaises(SubscriptionError) as raised:
            await self.service.trial_gift_qrcode()
        self.assertEqual(raised.exception.status_code, 409)

    async def test_upstream_failures_are_no_store_and_can_retry(self):
        from app import main
        self.handler = lambda request: httpx.Response(503, json={
            'ok': False, 'error': {'code': 'upstream_unavailable'}})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://local') as local:
            with patch.object(main, '_subscription_service', return_value=self.service):
                response = await local.get('/api/subscription/trial-gift')
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.headers['cache-control'], 'no-store')
                self.handler = lambda request: httpx.Response(200, json={'ok': True, 'data': dict(
                    GUIDE, visible=False, claimed=True, qrCodeUrl=None, grant={'amount': '50.000'})})
                response = await local.get('/api/subscription/trial-gift')
                self.assertEqual(response.json()['grant'], {'amount': '50.000'})
                self.assertIsNone(response.json()['qrCodeUrl'])
                response = await local.get('/api/subscription/trial-gift/qrcode')
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.headers['cache-control'], 'no-store')

    async def test_identity_switch_before_401_never_refreshes_new_login(self):
        def change(request):
            self.store.save({'session': {'accessToken': 'new-account', 'refreshToken': 'new-refresh'}})
            return httpx.Response(401, json={'ok': False, 'error': {'code': 'unauthorized'}})
        self.handler = change
        with self.assertRaises(SubscriptionError) as raised:
            await self.service.trial_gift()
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(self.service.token(), 'new-account')
        self.assertEqual(len(self.calls), 1)

    async def test_base_change_during_read_discards_response(self):
        def change(request):
            self.service._settings = replace(self.service._settings, workbench_api_base_url='https://new.test')
            return httpx.Response(200, json={'ok': True, 'data': GUIDE})
        self.handler = change
        with self.assertRaises(SubscriptionError) as raised:
            await self.service.trial_gift()
        self.assertEqual(raised.exception.status_code, 409)

    async def test_mock_does_not_claim_or_fetch_trial_gift(self):
        self.service._settings = replace(self.service._settings, workbench_platform_mode='mock')
        result = await self.service.trial_gift()
        self.assertFalse(result['visible'])
        self.assertFalse(result['claimed'])
        self.assertIsNone(result['grant'])
        self.assertEqual(self.calls, [])

    async def test_old_api_omits_unknown_point_splits(self):
        from app.subscription import _live_balance_view
        for payload in [{'available': '100.000'}, {'available': '100.000', 'trialAvailable': None,
                                                 'subscriptionAvailable': None}]:
            result = _live_balance_view(payload)
            self.assertNotIn('trialAvailable', result)
            self.assertNotIn('subscriptionAvailable', result)

    async def test_subscription_expiry_excludes_trial_points(self):
        from app.subscription import _live_subscription_view
        view = _live_subscription_view({'status': 'active', 'cycle': {'available': '25.000'}}, {
            'available': '150.000', 'subscriptionAvailable': '50.000', 'trialAvailable': '100.000'})
        self.assertEqual(view['expiringPoints'], '25.000')

    async def test_mock_trial_only_spend_without_paid_subscription(self):
        from app.subscription import MockPlatform
        mock = MockPlatform({'accessToken': 'mock', 'subscription': {'status': 'none'},
            'points': {'available': '100.000', 'trialAvailable': '100.000',
                       'subscriptionAvailable': '0.000', 'frozen': '0.000'}}, [], [])
        result = mock.spend('svc.text_generate', 1, ref_id='trial-task')
        self.assertEqual(result['available'], '99.000')
        self.assertEqual(mock.session['subscription']['status'], 'none')
        self.assertEqual(mock.session['points']['trialAvailable'], '99.000')
        self.assertEqual(mock.subscription_view()['expiringPoints'], '0.000')

    async def test_trial_only_live_quote_and_submission_reach_server(self):
        from app import workbench
        def handler(request):
            path = request.url.path
            data = {}
            if path.endswith('/points'):
                data = {'available': '100.000', 'subscriptionAvailable': '0.000', 'trialAvailable': '100.000'}
            elif path.endswith('/subscription'):
                data = {'status': 'none'}
            elif path.endswith('/quotes'):
                data = {'quoteId': 'Q-trial', 'pointsAmount': '1.000'}
            elif path.endswith('/texts'):
                data = {'id': 'T-trial', 'status': 'queued'}
            elif path.endswith('/result'):
                data = {'result': {'content': 'trial result'}, 'chargedPoints': '1.000'}
            elif path.endswith('/tasks/T-trial'):
                data = {'id': 'T-trial', 'status': 'succeeded', 'chargedPoints': '1.000'}
            else:
                self.fail('unexpected endpoint ' + path)
            return httpx.Response(200, json={'ok': True, 'data': data})
        self.handler = handler
        self.assertEqual((await self.service.subscription())['status'], 'none')
        result = await workbench.generate_text_result(self.service, scene='radar_topics',
                                                      messages=[{'role': 'user', 'content': 'recommend'}])
        self.assertEqual(result['content'], 'trial result')
        self.assertTrue(any(r.url.path.endswith('/quotes') for r in self.calls))
        self.assertTrue(any(r.url.path.endswith('/texts') for r in self.calls))
