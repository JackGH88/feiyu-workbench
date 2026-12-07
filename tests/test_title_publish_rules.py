import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import ValidationError
from app.text_service import TextClient, TextServiceError
from app.main import PublishDraftRequest
from app.publisher import DouyinPublisher, ChannelsPublisher
from app.workspace import WorkspaceStore


class TitlePublishRulesTest(unittest.TestCase):
    def candidates(self):
        return {
            'douyin': [{'id': f'candidate-{i}', 'title': '抖音标题', 'description': '历史长描述', 'topics': ['##AI', '#剪辑']} for i in range(1, 4)],
            'channels': [{'id': f'candidate-{i}', 'shortTitle': '视频号短标题', 'description': '一段简短的视频介绍', 'topics': ['#AI']} for i in range(1, 4)],
        }

    def test_generation_limits_and_optional_douyin_description(self):
        for platform, field, limit in [('douyin', 'title', 30), ('channels', 'shortTitle', 16)]:
            data = self.candidates()
            for item in data['douyin']:
                item.pop('description')
            data[platform][0][field] = '字' * limit
            result = TextClient._validate_title_candidates(data)
            self.assertEqual(result['douyin'][0]['description'], '')
            data[platform][0][field] += '字'
            with self.assertRaises(TextServiceError):
                TextClient._validate_title_candidates(data)

    def test_publish_request_limits_and_blank_description(self):
        for platform, field, limit in [('douyin', 'title', 30), ('channels', 'shortTitle', 16)]:
            data = dict(platform=platform, description='' if platform == 'douyin' else '介绍', topics=['#AI'])
            self.assertIsNotNone(PublishDraftRequest(**data, **{field: '字' * limit}))
            with self.assertRaises(ValidationError):
                PublishDraftRequest(**data, **{field: '字' * (limit + 1)})
        with self.assertRaises(ValidationError):
            PublishDraftRequest(platform='channels', shortTitle='短标题', description=' ')

    def test_manual_drafts_without_generated_titles_persist_and_survive_generation(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            store = WorkspaceStore(root / 'workspace', root / 'downloads')
            account = store.create_account('测试', 'both')
            sid = store.create_blank_script(account['id'], '手填文案')['id']
            for platform in ('douyin', 'channels'):
                state = store.save_publish_draft(
                    sid, platform, title='手填标题', short_title='手填短标题',
                    description='手填写的描述', topics=['#AI'])
                self.assertEqual(state['platforms'][platform]['candidates'], [])
                self.assertIsNone(state['platforms'][platform]['selectedId'])
                self.assertTrue(state['platforms'][platform]['publishDraft']['isCustomized'])
            reloaded = WorkspaceStore(root / 'workspace', root / 'downloads')
            before = {p: reloaded.get_publish_draft(sid, p) for p in ('douyin', 'channels')}
            self.assertEqual(before['douyin']['title'], '手填标题')
            self.assertEqual(before['channels']['shortTitle'], '手填短标题')
            self.assertEqual(before['douyin']['description'], '手填写的描述')
            with self.assertRaisesRegex(ValueError, '当前已选标题不存在'):
                reloaded.restore_selected_title_to_publish_draft(sid, 'douyin')
            reloaded.save_title_candidates(sid, self.candidates())
            for platform in ('douyin', 'channels'):
                self.assertEqual(reloaded.get_publish_draft(sid, platform), before[platform])

    def test_history_custom_drafts_restore_and_fill(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            store = WorkspaceStore(root / 'workspace', root / 'downloads')
            account = store.create_account('测试', 'both')
            script = store.create_blank_script(account['id'], '测试标题')
            sid = script['id']
            store.save_title_candidates(sid, self.candidates())
            # Simulate an existing uncustomized draft on disk.
            path = store._script_path(sid)
            saved = json.loads(path.read_text())
            saved['titleState']['platforms']['douyin']['publishDraft']['description'] = '历史长描述'
            path.write_text(json.dumps(saved))
            self.assertEqual(store.get_title_state(sid)['platforms']['douyin']['publishDraft']['description'], '')
            draft = store.get_publish_draft(sid, 'douyin')
            self.assertEqual(DouyinPublisher._description(draft), '#AI #剪辑')
            self.assertEqual(ChannelsPublisher._description(store.get_publish_draft(sid, 'channels')), '一段简短的视频介绍 #AI')
            store.save_publish_draft(sid, 'douyin', title='标题', short_title=None, description='', topics=['#AI'])
            self.assertEqual(store.get_publish_draft(sid, 'douyin')['description'], '')
            store.save_publish_draft(sid, 'douyin', title='标题', short_title=None, description='手动描述', topics=['#AI'])
            store.save_title_candidates(sid, self.candidates())
            self.assertEqual(store.get_publish_draft(sid, 'douyin')['description'], '手动描述')
            store.restore_selected_title_to_publish_draft(sid, 'douyin')
            self.assertEqual(store.get_publish_draft(sid, 'douyin')['description'], '')
            store.select_title_candidate(sid, 'douyin', 'candidate-2')
            self.assertEqual(store.get_publish_draft(sid, 'douyin')['description'], '')
            for platform, field, limit in [('douyin', 'title', 30), ('channels', 'shortTitle', 16)]:
                saved = json.loads(path.read_text())
                draft = saved['titleState']['platforms'][platform]['publishDraft']
                draft.update({field: '字' * (limit + 1), 'isCustomized': True})
                path.write_text(json.dumps(saved))
                self.assertEqual(len(store.get_title_state(sid)['platforms'][platform]['publishDraft'][field]), limit + 1)
                with self.assertRaisesRegex(ValueError, str(limit)):
                    store.get_publish_draft(sid, platform)
                with self.assertRaisesRegex(ValueError, str(limit)):
                    store.save_publish_draft(sid, platform, title=draft.get('title'), short_title=draft.get('shortTitle'), description='介绍', topics=[])
