import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

import app.main as main
from app.settings import AppSettings
from test_writing import WritingWorkspaceTest, _structure


class AutoStructureTest(unittest.IsolatedAsyncioTestCase):
    async def test_completed_extraction_generates_once_with_saved_context(self):
        with TemporaryDirectory() as temp:
            store, account, script, tasks = WritingWorkspaceTest()._linked_fixture(Path(temp))
            store.record_writing_prompt(account['id'], 'structure', '使用账号保存的结构提示词')
            analyze = AsyncMock(return_value=_structure())
            with patch.object(main, 'workspace_store', store), patch.object(main, 'task_store', tasks), patch.object(tasks, 'run', AsyncMock()), patch.object(main, 'load_settings', return_value=AppSettings()), patch('app.main.TextClient.analyze_structure', analyze):
                await main.run_task_for_script('writing-task', script['id'])
                jobs = list(main._writing_generation_jobs.values())
                if jobs:
                    await asyncio.gather(*jobs)
                self.assertEqual(store.get_writing_state(script['id'])['structure']['topic'], _structure()['topic'])
                await main.run_task_for_script('writing-task', script['id'])
                self.assertEqual(analyze.await_count, 1)
                self.assertEqual(analyze.call_args.kwargs['system_prompt'], '使用账号保存的结构提示词')
                self.assertEqual(store.get_script(script['id'])['processingStatus'], 'ready')

    async def test_missing_session_is_actionable_without_losing_transcript(self):
        with TemporaryDirectory() as temp:
            store, account, script, tasks = WritingWorkspaceTest()._linked_fixture(Path(temp))
            with patch.object(main, 'workspace_store', store), patch.object(main, 'task_store', tasks), patch.object(tasks, 'run', AsyncMock()), patch.object(main, 'load_settings', return_value=AppSettings()):
                await main.run_task_for_script('writing-task', script['id'])
                jobs = list(main._writing_generation_jobs.values())
                if jobs:
                    await asyncio.gather(*jobs)
                status = store.get_writing_status(script['id'])
                # 文本能力已改走创作服务平台：未登录 / 模拟通路时给出平台化的可执行提示。
                self.assertEqual(status['generation']['error']['code'], 'unauthorized')
                self.assertIn('登录', status['generation']['error']['message'])
                self.assertEqual(store.get_script(script['id'])['processingStatus'], 'ready')
                self.assertTrue(tasks.workspace('writing-task')['transcript'])

    async def test_automatic_reservation_does_not_replace_existing_or_running_work(self):
        with TemporaryDirectory() as temp:
            store, account, script, tasks = WritingWorkspaceTest()._linked_fixture(Path(temp))
            store.start_writing_generation(script['id'], 'manual', 'structure')
            self.assertIsNone(store.start_writing_generation(script['id'], 'auto', 'structure', only_if_empty=True))
            store.complete_writing_generation(script['id'], 'manual', node='structure', structure=_structure())
            self.assertIsNone(store.start_writing_generation(script['id'], 'auto', 'structure', only_if_empty=True))
            self.assertEqual(store.get_writing_state(script['id'])['structure']['topic'], _structure()['topic'])

    async def test_failed_extraction_does_not_call_model(self):
        with TemporaryDirectory() as temp:
            store, account, script, tasks = WritingWorkspaceTest()._linked_fixture(Path(temp), with_transcript=False)
            tasks.get('writing-task').phase = 'failed'
            with patch.object(main, 'workspace_store', store), patch.object(main, 'task_store', tasks), patch.object(tasks, 'run', AsyncMock()), patch('app.main.TextClient.analyze_structure', AsyncMock()) as analyze:
                await main.run_task_for_script('writing-task', script['id'])
                analyze.assert_not_called()
                self.assertIsNone(store.get_writing_generation(script['id']))
