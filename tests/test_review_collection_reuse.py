"""采集优化：缓存只省页面操作，不能省略指标或失败回退。"""
import unittest
import json
from urllib.parse import parse_qs, urlsplit
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import Mock, MagicMock, patch

from app import main
from app import review_reports as reports
from app.review import ReviewStore, ReviewCollectionError, normalize_douyin_work


class CollectionReuseTest(unittest.TestCase):
    def test_all_collection_stages_use_background_entrypoint(self):
        page = Mock()
        with patch.object(main.publisher_service, 'run_on_account_background_page',
                          side_effect=lambda a, p, cb: cb(page)) as background, \
             patch.object(main.publisher_service, 'run_on_account_page') as visible, \
             patch.object(main.publisher_service, 'capture_account_identity'), \
             patch.object(main, 'collect_douyin_works', return_value={'works': []}), \
             patch.object(main, 'fetch_account_rows', return_value={'account': {}}):
            main._review_collect_blocking('acc', 'douyin', 'all')
            main._review_account_report_blocking('acc', 'douyin')
            main._review_work_reports_blocking('acc', 'douyin', [])
        self.assertEqual(background.call_count, 3)
        self.assertTrue(all(call.args[:2] == ('acc', 'douyin') for call in background.call_args_list))
        visible.assert_not_called()

    def collect(self, targets, responses):
        page = MagicMock()
        page.is_closed.return_value = False
        page.url = reports.DOUYIN_CONTENT_MANAGE_URL
        detail = Mock()
        detail.is_closed.return_value = False
        detail.url = 'https://creator.douyin.com/work-management/work-detail/456'
        with patch.object(main.publisher_service, 'run_on_account_background_page', side_effect=lambda a, p, cb: cb(page)), \
             patch.object(main, 'open_work_detail', return_value=detail) as opened, \
             patch.object(main, 'fetch_work_rows', side_effect=responses) as fetched:
            result = main._review_work_reports_blocking('acc', 'douyin', targets)
        return result, opened, fetched, detail

    def test_cached_id_reads_all_metrics_without_detail(self):
        daily = {'2026-09-27': {'views': 12, 'fansGained': 0}}
        result, opened, fetched, _ = self.collect(
            [{'workId': 'w1', 'title': '标题', 'itemId': '123'}], [daily])
        self.assertEqual(result['rows']['w1']['work-views'], daily)
        opened.assert_not_called()
        self.assertEqual(fetched.call_args.args[1], '123')

    def test_failed_or_incomplete_cache_falls_back_and_keeps_both_metrics(self):
        daily = {'2026-09-27': {'views': 12, 'fansGained': 2}}
        for response in [ReviewCollectionError('api_failed', '失败'), {}, {'2026-09-27': {'views': 12}}]:
            with self.subTest(response=response):
                result, opened, fetched, detail = self.collect(
                    [{'workId': 'w1', 'title': '标题', 'itemId': '123'}], [response, daily])
                self.assertEqual(result['rows']['w1']['work-views'], daily)
                self.assertEqual(result['reports'][0]['itemId'], '456')
                self.assertEqual(fetched.call_count, 2)
                opened.assert_called_once()
                detail.close.assert_called_once()

    def test_one_work_failure_does_not_skip_next_work(self):
        daily = {'2026-09-27': {'views': 12, 'fansGained': 2}}
        result, _, _, _ = self.collect(
            [{'workId': 'w1', 'title': '一'}, {'workId': 'w2', 'title': '二'}],
            [ReviewCollectionError('api_failed', '失败'), daily])
        self.assertEqual(result['errors'][0]['workId'], 'w1')
        self.assertEqual(result['rows']['w2']['work-views'], daily)

    def test_partial_cached_values_survive_empty_detail_response(self):
        daily = {'2026-09-27': {'views': 12}}
        result, _, _, _ = self.collect(
            [{'workId': 'w1', 'title': '标题', 'itemId': '456'}], [daily, {}])
        self.assertEqual(result['rows']['w1']['work-views'], daily)
        self.assertEqual(result['errors'][0]['code'], 'work_daily_incomplete')

    def test_detail_partial_data_is_saved_but_reported_for_retry(self):
        daily = {'2026-09-27': {'views': 12}}
        result, _, _, _ = self.collect([{'workId': 'w1', 'title': '标题'}], [daily])
        self.assertEqual(result['rows']['w1']['work-views'], daily)
        self.assertEqual(result['errors'][0]['code'], 'work_daily_incomplete')

    def test_item_id_survives_list_refresh_and_is_account_scoped(self):
        with TemporaryDirectory() as directory:
            store = ReviewStore(Path(directory))
            record = normalize_douyin_work({'title': '标题', 'publishedText': '2026年09月27日 10:00',
                                           'metrics': {'播放': '12'}}, account_id='acc', collected_at='2026-09-28')
            for account in ['acc', 'other']:
                store.upsert_works(account, [record], collected_at='2026-09-28')
            work_id = store.list_works('acc')[0]['id']
            store.record_daily_reports('acc', reports=[{'workId': work_id, 'itemId': '456', 'kind': 'work-views'}])
            store.upsert_works('acc', [record], collected_at='2026-09-28')
            now = datetime(2026, 9, 28, tzinfo=timezone.utc)
            self.assertEqual(store.work_report_targets('acc', now=now)[0]['itemId'], '456')
            self.assertFalse(store.work_report_targets('other', now=now)[0].get('itemId'))

    def test_existing_day_without_fans_is_still_a_gap(self):
        with TemporaryDirectory() as directory:
            store = ReviewStore(Path(directory))
            record = normalize_douyin_work({'title': '标题', 'publishedText': '2026年09月27日 10:00',
                                           'metrics': {'播放': '12'}}, account_id='acc', collected_at='2026-09-28')
            store.upsert_works('acc', [record], collected_at='2026-09-28')
            work_id = store.list_works('acc')[0]['id']
            store.record_daily_reports('acc', work_rows={work_id: {'work-views': {
                '2026-09-27': {'views': 12}}}}, collected_at='2026-09-28T00:00:00+00:00')
            targets = store.work_report_targets('acc', now=datetime(2026, 9, 28, tzinfo=timezone.utc))
            self.assertEqual(targets[0]['missingDays'], 1)

    def test_list_page_is_reused_and_reload_is_fallback(self):
        page = MagicMock()
        page.url = reports.DOUYIN_CONTENT_MANAGE_URL
        detail = Mock()
        detail.is_closed.return_value = False
        detail.url = 'https://creator.douyin.com/work-management/work-detail/456'
        page.context.expect_page.return_value.__enter__.return_value.value = detail
        with patch.object(reports, '_find_work_card', return_value='ok'):
            reports.open_work_detail(page, title='标题')
        page.goto.assert_not_called()
        with patch.object(reports, '_find_work_card', side_effect=['missing', 'ok']):
            reports.open_work_detail(page, title='标题')
        page.goto.assert_called_once_with(reports.DOUYIN_CONTENT_MANAGE_URL)


class WorkMetricsIntegrationTest(unittest.TestCase):
    def test_cached_path_requests_both_endpoints_and_preserves_daily_values(self):
        class Page:
            url = "about:blank"
            def __init__(self):
                self.urls = []
                self.navigations = []
            def is_closed(self):
                return False
            def goto(self, url):
                self.url = url
                self.navigations.append(url)
            def evaluate(self, script, args):
                self.urls.append(args["url"])
                query = parse_qs(urlsplit(args["url"]).query)
                assert query["item_id"] == ["123"]
                metric = query["metrics"][0]
                values = [12, 18] if metric == "view_count" else [0, 2]
                return {"ok": True, "body": json.dumps({"trend_map": {metric: {"0": [
                    {"date_time": "20260926", "value": values[0]},
                    {"date_time": "20260927", "value": values[1]},
                ]}}})}
        page = Page()
        with patch.object(main.publisher_service, 'run_on_account_background_page', side_effect=lambda a, p, cb: cb(page)), \
             patch.object(main, 'open_work_detail', side_effect=AssertionError('缓存正常不应打开详情')):
            result = main._review_work_reports_blocking('acc', 'douyin', [
                {'workId': 'w1', 'title': '标题', 'itemId': '123'}])
        self.assertEqual(result['rows']['w1']['work-views'], {
            '2026-09-26': {'views': 12, 'fansGained': 0},
            '2026-09-27': {'views': 18, 'fansGained': 2},
        })
        self.assertEqual(len(page.urls), 2)
        self.assertEqual(len(page.navigations), 1)
