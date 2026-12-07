
from text_transport import make_text_client
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from app.workspace import WorkspaceStore
from app.text_service import TextClient, TextServiceError
from app.breakdown_materials import normalize_details

REPORT = {"topic": "AI剪辑实测", "audience": "创作者", "hook": "用痛点与实测承诺吸引注意", "hookQuote": "别再手动剪辑了", "cta": {"present": True, "quote": "先收藏，下次照着试", "type": "收藏引导", "explanation": "提醒保存方法以便实践"}, "sections": [{"name": "痛点开场", "purpose": "吸引注意", "keyPoint": "手动剪辑效率低"}, {"name": "成果演示", "purpose": "建立可信度", "keyPoint": "展示结果"}]}

REPORT["templates"] = {
    "hook": {"name": "痛点切入，实测承诺", "content": "先指出痛点，再承诺实测验证", "note": "先指出痛点，再承诺实测验证", "example": REPORT["hookQuote"]},
    "structure": {"name": "痛点引入，成果演示", "content": "痛点开场 → 成果演示", "note": "先建立共鸣，再展示成果", "example": ""},
    "ending": {"name": "收藏备用", "content": "邀请收藏以便实践", "note": "邀请收藏以便实践", "example": REPORT["cta"]["quote"]},
}

class BreakdownMaterialsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = WorkspaceStore(Path(self.tmp.name) / 'workspace', Path(self.tmp.name) / 'downloads')
        self.account = self.store.create_account('测试', 'both')['id']
        self.other = self.store.create_account('其他', 'both')['id']
        self.record = self.store.create_breakdown(self.account, 'sample')['id']
        self.store.save_breakdown_analysis(self.record, REPORT)

    def test_preserves_details_and_quotes_are_grounded(self):
        self.assertEqual(self.store.get_breakdown(self.record)['analysis']['cta'], REPORT['cta'])
        normalize_details(REPORT, '别再手动剪辑了。先收藏，下次照着试。')
        with self.assertRaises(ValueError):
            normalize_details(REPORT, '这段没有这些话')
        self.assertEqual(normalize_details({}), {})

    def test_library_is_scoped_persistent_and_idempotent(self):
        for kind, key in [('hook', 'hooks'), ('structure', 'structures'), ('ending', 'endings')]:
            with ThreadPoolExecutor(max_workers=4) as pool:
                assets = list(pool.map(lambda _: self.store.collect_breakdown_asset(self.account, self.record, kind), range(4)))
            self.assertEqual(len({a['id'] for a in assets}), 1)
            library = self.store.list_writing_assets(self.account)[key]
            self.assertEqual(len([a for a in library if a.get('sourceBreakdownId') == self.record]), 1)
            self.assertFalse(any(a.get('sourceBreakdownId') == self.record for a in self.store.list_writing_assets(self.other)[key]))
            with self.assertRaises(KeyError):
                self.store.collect_breakdown_asset(self.other, self.record, kind)
        reopened = WorkspaceStore(Path(self.tmp.name) / 'workspace', Path(self.tmp.name) / 'downloads')
        self.assertEqual(reopened.collect_breakdown_asset(self.account, self.record, 'hook')['example'], REPORT['hookQuote'])

    def test_absent_and_historical_cta_cannot_be_saved(self):
        for report in ({k: v for k, v in REPORT.items() if k not in ('hookQuote', 'cta', 'templates')}, {**REPORT, 'templates': {**REPORT['templates'], 'ending': None}, 'cta': {'present': False, 'quote': '', 'type': '', 'explanation': '未发现明确行动引导'}}):
            self.store.save_breakdown_analysis(self.record, report)
            with self.assertRaises(ValueError):
                self.store.collect_breakdown_asset(self.account, self.record, 'ending')

    def test_edited_fields_and_template_names(self):
        fields = {"name": "我的反差钩子", "content": "先对比再给结果", "note": "先对比再给结果", "example": "用户调整后的示例"}
        saved = self.store.collect_breakdown_asset(self.account, self.record, 'hook', fields)
        self.assertEqual(saved['name'], fields['name'])
        self.assertEqual(saved['example'], fields['example'])
        structure = self.store.collect_breakdown_asset(self.account, self.record, 'structure')
        self.assertEqual(structure['content'], REPORT['templates']['structure']['content'])
        self.assertEqual(structure['name'], REPORT['templates']['structure']['name'])

    def test_historical_requires_supplement_and_invalid_drafts_rejected(self):
        old = {k: v for k, v in REPORT.items() if k != 'templates'}
        self.store.save_breakdown_analysis(self.record, old)
        with self.assertRaises(ValueError):
            self.store.collect_breakdown_asset(self.account, self.record, 'hook')
        from copy import deepcopy
        bad = deepcopy(REPORT)
        bad['templates']['hook']['example'] = '不在原文的句子'
        with self.assertRaises(ValueError):
            normalize_details(bad, '别再手动剪辑了。先收藏，下次照着试。')
        bad = deepcopy(REPORT)
        bad['templates']['hook']['name'] = '长' * 21
        with self.assertRaises(ValueError):
            normalize_details(bad)

    def test_deleted_material_can_be_added_again(self):
        first = self.store.collect_breakdown_asset(self.account, self.record, 'hook')
        self.store.delete_account_writing_asset(self.account, first['id'])
        second = self.store.collect_breakdown_asset(self.account, self.record, 'hook')
        self.assertNotEqual(first['id'], second['id'])

    def test_validator_rejects_malformed_cta(self):
        valid = TextClient._validate_breakdown_analysis(REPORT)
        self.assertEqual(valid['cta']['present'], True)
        with self.assertRaises(TextServiceError):
            TextClient._validate_breakdown_analysis({**REPORT, 'cta': {'present': 'yes'}})

class BreakdownMaterialApiTest(unittest.IsolatedAsyncioTestCase):
    async def test_save_read_delete_roundtrip_and_cross_account_rejection(self):
        import httpx
        from unittest.mock import patch
        import app.main as main
        with TemporaryDirectory() as directory:
            store = WorkspaceStore(Path(directory) / 'workspace', Path(directory) / 'downloads')
            account = store.create_account('A', 'both')['id']
            other = store.create_account('B', 'both')['id']
            record = store.create_breakdown(account, 'fixture')['id']
            store.save_breakdown_analysis(record, REPORT)
            transport = httpx.ASGITransport(app=main.app)
            with patch.object(main, 'workspace_store', store):
                async with httpx.AsyncClient(transport=transport, base_url='http://testserver') as client:
                    endpoint = f'/api/accounts/{account}/breakdowns/{record}/writing-assets/hook'
                    first = await client.post(endpoint, json={**REPORT["templates"]["hook"], "name": "用户确认的钩子名称"})
                    self.assertEqual(first.status_code, 200, first.text)
                    self.assertEqual(first.json()["name"], "用户确认的钩子名称")
                    duplicate = await client.post(endpoint)
                    self.assertEqual(first.json()['id'], duplicate.json()['id'])
                    rejected = await client.post(f'/api/accounts/{other}/breakdowns/{record}/writing-assets/hook')
                    self.assertEqual(rejected.status_code, 404)
                    library = (await client.get(f'/api/accounts/{account}/writing-assets')).json()
                    saved = next(a for a in library['hooks'] if a['id'] == first.json()['id'])
                    selection = store._asset_selection(saved, 'hook')
                    self.assertEqual(selection['example'], REPORT['hookQuote'])
                    deleted = await client.delete(f'/api/accounts/{account}/writing-assets/{saved["id"]}')
                    self.assertEqual(deleted.status_code, 204)
                    readded = await client.post(endpoint)
                    self.assertNotEqual(readded.json()['id'], saved['id'])

class BreakdownModelTest(unittest.IsolatedAsyncioTestCase):
    async def test_new_analysis_requires_grounded_quotes_and_cta(self):
        import json
        from unittest.mock import AsyncMock, Mock
        client = make_text_client()
        for report, valid in ((REPORT, True), ({**REPORT, 'hookQuote': '虚构的开头'}, False), ({k:v for k,v in REPORT.items() if k not in ('hookQuote','cta')}, False)):
            response = Mock()
            response.json.return_value = {'choices':[{'message':{'content':json.dumps(report)}}]}
            client._post = AsyncMock(return_value=response)
            if valid:
                result = await client.analyze_breakdown('别再手动剪辑了。先收藏，下次照着试。')
                self.assertEqual(result['cta']['quote'], REPORT['cta']['quote'])
            else:
                with self.assertRaises(TextServiceError):
                    await client.analyze_breakdown('别再手动剪辑了。先收藏，下次照着试。')


def compact_report():
    from copy import deepcopy
    report = deepcopy(REPORT)
    report['sections'] = [{'name': section['name']} for section in report['sections']]
    for kind, draft in report['templates'].items():
        draft.pop('example')
        if kind != 'structure':
            draft.pop('note')
    return report


class CompactBreakdownTest(unittest.TestCase):
    setUp = BreakdownMaterialsTest.setUp

    def test_compact_roundtrip_topic_and_all_templates(self):
        report = TextClient._validate_breakdown_analysis(compact_report())
        self.store.save_breakdown_analysis(self.record, report)
        reopened = WorkspaceStore(Path(self.tmp.name) / 'workspace', Path(self.tmp.name) / 'downloads')
        record = reopened.get_breakdown(self.record)
        self.assertEqual(record['analysis']['sections'], compact_report()['sections'])
        self.assertEqual(record['analysis']['templates'], REPORT['templates'])
        self.assertEqual(reopened.breakdown_topic_draft(record), self.store.breakdown_topic_draft({'analysis': REPORT}))
        for kind in ('hook', 'structure', 'ending'):
            asset = reopened.collect_breakdown_asset(self.account, self.record, kind)
            for field in ('name', 'content', 'example'):
                self.assertEqual(asset[field], REPORT['templates'][kind][field])

    def test_compact_absent_cta(self):
        report = compact_report()
        report['cta'] = {'present': False, 'quote': '', 'type': '', 'explanation': '没有行动引导'}
        report['templates']['ending'] = None
        normalized = TextClient._validate_breakdown_analysis(report)
        self.store.save_breakdown_analysis(self.record, normalized)
        with self.assertRaises(ValueError):
            self.store.collect_breakdown_asset(self.account, self.record, 'ending')

    def test_compact_invalid_required_fields_and_quotes(self):
        from copy import deepcopy
        for path in [('sections', 0, 'name'), ('templates', 'hook', 'content'), ('templates', 'structure', 'note')]:
            report = compact_report()
            node = report
            for key in path[:-1]:
                node = node[key]
            del node[path[-1]]
            with self.subTest(path=path), self.assertRaises(TextServiceError):
                TextClient._validate_breakdown_analysis(report)
        report = compact_report()
        report['hookQuote'] = '虚构原文'
        with self.assertRaises(ValueError):
            normalize_details(report, '别再手动剪辑了。先收藏，下次照着试。')
        report = deepcopy(REPORT)
        report['templates']['hook']['note'] = '不一致的说明'
        with self.assertRaises(ValueError):
            normalize_details(report)


class CompactBreakdownModelTest(unittest.IsolatedAsyncioTestCase):
    async def test_compact_model_output_uses_one_request_and_expands_locally(self):
        import json
        from unittest.mock import AsyncMock, Mock
        from app.text_service import BREAKDOWN_ANALYSIS_JSON_REQUIREMENT
        response = Mock()
        response.json.return_value = {'choices': [{'message': {'content': json.dumps(compact_report())}}]}
        client = make_text_client()
        client._post = AsyncMock(return_value=response)
        result = await client.analyze_breakdown('别再手动剪辑了。先收藏，下次照着试。')
        client._post.assert_awaited_once()
        self.assertEqual(result['templates'], REPORT['templates'])
        prompt = client._post.call_args.kwargs['json']['messages'][0]['content']
        self.assertEqual(prompt, BREAKDOWN_ANALYSIS_JSON_REQUIREMENT)
        self.assertIn('不返回 purpose 或 keyPoint', prompt)
        self.assertIn('不返回重复的 note 和 example', prompt)
        size = lambda value: len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode())
        self.assertLess(size(compact_report()), size(REPORT))
