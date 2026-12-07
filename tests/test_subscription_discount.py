"""Display-only list price mapping; no clients or payment requests."""
import unittest
from app.subscription import _live_plan_view


class SubscriptionDiscountTests(unittest.TestCase):
    def test_optional_list_price_never_changes_payable_amount_or_points(self):
        for original in (None, 0, -1, 7900, 7920, '9900', True, 9900.5, [], {}, 9900):
            with self.subTest(original=original):
                view = _live_plan_view({'code': 'professional', 'amountFen': 7920,
                                        'originalAmountFen': original, 'points': '990'})
                self.assertEqual(view['priceCents'], 7920)
                self.assertEqual(view['priceText'], '79.20')
                self.assertEqual(view['points'], '990.000')
                self.assertEqual(view['originalPriceCents'], 9900 if type(original) is int and original == 9900 else None)
                self.assertEqual(view['originalPriceText'], '99.00' if type(original) is int and original == 9900 else None)


class SubscriptionDiscountContractTests(unittest.TestCase):
    def test_refresh_reads_changed_and_cancelled_list_price(self):
        import asyncio
        from dataclasses import replace
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from app.settings import AppSettings
        from app.subscription import SubscriptionStore, SubscriptionService, invalidate_subscription_cache

        class Response:
            status_code = 200
            def __init__(self, data): self.data = data
            def json(self): return {'ok': True, 'data': self.data}

        class Client:
            def __init__(self): self.original = 9900; self.calls = []
            async def request(self, method, url, **kwargs):
                self.calls.append((method, url, kwargs))
                return Response({'items': [{'code': 'professional', 'amountFen': 7920,
                    'amountText': '9999.99', 'originalAmountFen': self.original,
                    'points': '990', 'benefits': ['原权益'], 'periodType': 'natural_month'}]})

        with TemporaryDirectory() as directory:
            store = SubscriptionStore(Path(directory))
            store.save({'session': {'accessToken': 'discount-test'}})
            client = Client()
            service = SubscriptionService(store, replace(AppSettings(), workbench_platform_mode='live'), http_client=client)
            try:
                for original in (9900, 10000, None):
                    client.original = original
                    view = asyncio.run(service.plans(refresh=True))['items'][0]
                    self.assertEqual(view['originalPriceCents'], original)
                    self.assertEqual(view['priceText'], '79.20')
                    self.assertEqual(view['points'], '990.000')
                    self.assertEqual(view['entitlements'], ['原权益'])
                    self.assertEqual(view['periodType'], 'natural_month')
                self.assertEqual(len(client.calls), 3)
            finally:
                invalidate_subscription_cache('discount-test')

    def test_order_amount_and_idempotency_are_server_owned(self):
        import asyncio
        from dataclasses import replace
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from app.settings import AppSettings
        from app.subscription import SubscriptionStore, SubscriptionService, _live_order_view

        class Response:
            status_code = 200
            def json(self):
                return {'ok': True, 'data': {'orderId': 'WB-existing', 'planCode': 'professional',
                    'amountFen': 7000, 'amountText': '9999.99', 'points': '990',
                    'status': 'created', 'payment': {'mock': False}}}
        class Client:
            calls = None
            async def request(self, method, url, **kwargs):
                self.calls = (method, url, kwargs)
                return Response()
        with TemporaryDirectory() as directory:
            store = SubscriptionStore(Path(directory)); store.save({'session': {'accessToken': 'order-test'}})
            client = Client()
            service = SubscriptionService(store, replace(AppSettings(), workbench_platform_mode='live'), http_client=client)
            order = asyncio.run(service.purchase('professional', method='微信支付', idempotency_key='wb-order-test'))
            self.assertEqual(order['priceText'], '70.00')
            self.assertEqual(order['status'], 'created')
            method, url, kwargs = client.calls
            self.assertEqual(method, 'POST'); self.assertTrue(url.endswith('/workbench/v1/orders'))
            self.assertEqual(kwargs['json'], {'planCode': 'professional', 'payChannel': 'wechat'})
            self.assertTrue(kwargs['headers']['Idempotency-Key'].startswith('wb-order-'))
            self.assertIn('Authorization', kwargs['headers'])
            old = _live_order_view({'amountFen': 9900, 'status': 'granted'})
            self.assertEqual(old['priceText'], '99.00')

    def test_missing_field_remains_compatible(self):
        view = _live_plan_view({'code': 'old', 'amountFen': 1000})
        self.assertIsNone(view['originalPriceCents'])
        self.assertEqual(view['priceText'], '10.00')
