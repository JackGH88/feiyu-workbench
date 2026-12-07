import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import app.main as main
from app.workspace import WorkspaceStore
from app.post_edit_automation import PostEditAutomation


def candidates():
    return {'douyin': [{'id': str(i), 'title': '新标题', 'description': '', 'topics': ['AI']} for i in range(3)],
            'channels': [{'id': str(i), 'shortTitle': '新短标题', 'description': '介绍', 'topics': ['AI']} for i in range(3)]}


@pytest.fixture
def setup(tmp_path):
    store = WorkspaceStore(tmp_path / 'workspace', tmp_path / 'downloads')
    account = store.create_account('测试', 'both')['id']
    sid = store.create_blank_script(account, '视频')['id']
    video = store._workspace_dir / f'scripts/{sid}/publish-assets/video.mp4'
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b'video')
    store.save_publish_assets(sid, {'video': {'name': 'result.mp4', 'path': f'scripts/{sid}/publish-assets/video.mp4'}, 'covers': {}})
    calls = []
    async def title(sid, job, **kwargs):
        calls.append('title')
        store.complete_title_generation(sid, job, candidates())
    async def frame(sid):
        calls.append('frame')
        return {'reference': {'id': 'ref', 'name': '视频封面参考图', 'url': '/api/files/covers-refs/frame.jpg',
                              'source': 'publish-video', 'sourceVideoPath': store.get_publish_assets(sid)['video']['path']}}
    async def prompt(job, title, **kwargs):
        calls.append('prompt')
        store.complete_cover_title_generation(sid, job, {'mainTitle': title, 'subtitle': '副标题'})
    async def covers(sid, job, prompt, paths, settings, **kwargs):
        calls.append('covers')
        for aspect in ['3:4', '4:3']:
            store.record_cover_task(sid, job, aspect, aspect)
            store.complete_cover_aspect(sid, job, aspect, '/api/files/new-' + aspect + '.png')
    host = SimpleNamespace(workspace_store=store, _title_generation_input=lambda s: ('文案', ['AI']),
        load_settings=lambda: SimpleNamespace(title_rewrite_system_prompt='system'),
        _script_business_context=AsyncMock(return_value={}), run_title_generation_job=title,
        cover_reference_from_video=frame, run_cover_title_job=prompt,
        _cover_title_source=lambda s: s['titleState']['platforms']['douyin']['publishDraft']['title'],
        _cover_reference_paths=lambda urls: urls, run_persisted_cover_generation=covers,
        resume_cover_generation=AsyncMock(), _cover_generation_tasks={},
        _register_cover_title_job=lambda job: None, CoverTitleJobRecord=lambda **kw: SimpleNamespace(**kw))
    return store, account, sid, host, calls


def run(setup):
    store, account, sid, host, calls = setup
    async def execute():
        service = PostEditAutomation(host)
        await service.ensure(account, sid, 'schedule', 'result')
        await asyncio.gather(*service.tasks.values())
        return await service.ensure(account, sid, 'schedule', 'result')
    return asyncio.run(execute())


def test_pipeline_orders_and_replaces_custom_title(setup):
    store, account, sid, host, calls = setup
    store.save_publish_draft(sid, 'douyin', title='旧手填标题', short_title='', description='', topics=['AI'])
    result = run(setup)
    assert result['stage'] == 'completed'
    assert calls == ['title', 'frame', 'prompt', 'covers']
    assert store.get_publish_draft(sid, 'douyin')['title'] == '新标题'
    assert '新标题' in store.get_cover_state(sid)['prompt']
    assert len(store.get_cover_state(sid)['results']) == 2
    assert run(setup)['stage'] == 'completed'
    assert len(calls) == 4


def test_no_frame_stops_before_prompt_or_paid_cover(setup):
    store, account, sid, host, calls = setup
    host.cover_reference_from_video = AsyncMock(return_value={'reference': None})
    result = run(setup)
    assert result['stage'] == 'failed'
    assert result['failedStage'] == 'prompt'
    assert calls == ['title']


def test_user_title_edit_during_generation_is_preserved(setup):
    store, account, sid, host, calls = setup
    async def title(sid, job, **kwargs):
        store.save_publish_draft(sid, 'douyin', title='用户刚改', short_title='', description='', topics=['AI'])
        store.complete_title_generation(sid, job, candidates())
    host.run_title_generation_job = title
    assert run(setup)['stage'] == 'paused'
    assert store.get_publish_draft(sid, 'douyin')['title'] == '用户刚改'
    assert calls == []


def test_failed_cover_preserves_old_success(setup):
    store, account, sid, host, calls = setup
    store.save_cover_state(sid, {'results': [{'aspect': '4:3', 'imageUrl': '/old.png', 'status': 'success'}]})
    async def covers(sid, job, *args, **kw):
        store.record_cover_task(sid, job, '3:4', 'paid-portrait')
        store.complete_cover_aspect(sid, job, '3:4', '/new.png')
        store.fail_cover_aspect(sid, job, '4:3', code='failed', message='失败')
    host.run_persisted_cover_generation = covers
    result = run(setup)
    assert result['stage'] == 'failed'
    assert result['failedStage'] == 'covers'
    assert '4:3' in result['error']
    assert '失败' in result['error']
    results = {item['aspect']: item['imageUrl'] for item in store.get_cover_state(sid)['results']}
    assert results == {'3:4': '/new.png', '4:3': '/old.png'}
    store.save_cover_state(sid, store.get_cover_state(sid))
    assert {i['aspect']: i['imageUrl'] for i in store.get_cover_state(sid)['results']} == results


def test_prompt_edit_during_generation_pauses_without_overwrite(setup):
    store, account, sid, host, calls = setup
    async def prompt(job, title, **kw):
        cover = store.get_cover_state(sid)
        cover['prompt'] = '人工提示词'
        store.save_cover_state(sid, cover)
        store.complete_cover_title_generation(sid, job, {'mainTitle': '自动', 'subtitle': '自动'})
    host.run_cover_title_job = prompt
    assert run(setup)['stage'] == 'paused'
    assert store.get_cover_state(sid)['prompt'] == '人工提示词'
    assert calls == ['title', 'frame']


def test_same_path_video_replaced_before_title_result(setup):
    store, account, sid, host, calls = setup
    async def title(sid, job, **kw):
        path = store.resolve_publish_asset_path(sid, store.get_publish_assets(sid)['video']['path'])
        path.write_bytes(b'replacement-video')
        store.complete_title_generation(sid, job, candidates())
    host.run_title_generation_job = title
    assert run(setup)['stage'] == 'paused'
    assert store.get_title_state(sid) is None
    assert calls == []


def test_restart_with_submitted_covers_queries_original_ids_only(setup):
    store, account, sid, host, calls = setup
    async def submit(sid, job, *args, **kw):
        calls.append('submit')
        for aspect in ['3:4', '4:3']:
            store.record_cover_task(sid, job, aspect, 'paid-' + aspect)
    host.run_persisted_cover_generation = submit
    assert run(setup)['stage'] == 'covers'
    async def recover(sid, job):
        generation = store.get_cover_generation(sid, job)
        for item in generation['aspects']:
            assert item['imageTaskId'] == 'paid-' + item['aspect']
            store.complete_cover_aspect(sid, job, item['aspect'], '/recovered.png')
    host.resume_cover_generation = AsyncMock(side_effect=recover)
    assert run(setup)['stage'] == 'completed'
    assert calls.count('submit') == 1
    host.resume_cover_generation.assert_awaited_once()


def test_restart_after_text_success_before_stage_change_does_not_regenerate(setup):
    store, account, sid, host, calls = setup
    async def title(sid, job, **kwargs):
        calls.append('title')
        store.complete_title_generation(sid, job, candidates())
        raise asyncio.CancelledError()
    host.run_title_generation_job = title
    with pytest.raises(asyncio.CancelledError):
        run(setup)
    assert run(setup)['stage'] == 'completed'
    assert calls == ['title', 'frame', 'prompt', 'covers']


def test_restart_after_text_submission_without_result_does_not_resubmit(setup):
    store, account, sid, host, calls = setup
    async def title(sid, job, **kwargs):
        calls.append('title')
        raise asyncio.CancelledError()
    host.run_title_generation_job = title
    with pytest.raises(asyncio.CancelledError):
        run(setup)
    assert run(setup)['stage'] == 'failed'
    assert calls == ['title']


def test_manual_publish_assets_change_while_covers_inflight_preserved(setup):
    store, account, sid, host, calls = setup
    async def covers(sid, job, *args, **kw):
        assets = store.get_publish_assets(sid)
        assets['covers']['3:4'] = {'name': 'manual.png', 'path': f'scripts/{sid}/publish-assets/manual.png'}
        assets['coverSources'] = {'3:4': {'type': 'manual'}}
        store.save_publish_assets(sid, assets)
        store.complete_cover_aspect(sid, job, '3:4', '/automatic.png')
        store.complete_cover_aspect(sid, job, '4:3', '/automatic2.png')
    host.run_persisted_cover_generation = covers
    assert run(setup)['stage'] == 'paused'
    assert store.get_cover_state(sid).get('results', []) == []
    assert store.get_publish_assets(sid)['covers']['3:4']['name'] == 'manual.png'


@pytest.mark.parametrize('recover_failed_output', [False, True])
def test_real_host_workers_end_to_end_without_network(setup, monkeypatch, recover_failed_output):
    """Use real workers, durable stores, uploads/downloads and publish copying.
    Only external model responses and ffmpeg are stubbed; no paid calls.
    """
    from app.publisher import PublishAssetsStore
    store, account, sid, _, calls = setup
    monkeypatch.setattr(main, 'workspace_store', store)
    monkeypatch.setattr(main, 'DOWNLOAD_DIR', store._download_dir)
    monkeypatch.setattr(main, 'publish_assets_store', PublishAssetsStore(store._workspace_dir, store._download_dir))
    monkeypatch.setattr(main, '_script_business_context', AsyncMock(return_value={}))
    original_refresh = main._refresh_publish_assets_after_cover_completion
    if recover_failed_output:
        # Existing manual cover may be replaced by this opted-in run, but a later
        # manual change must still win. Simulate copy failure after success lands.
        assets = store.get_publish_assets(sid)
        manual = store._workspace_dir / f'scripts/{sid}/publish-assets/manual.png'
        manual.write_bytes(b'old-manual-cover')
        assets['covers']['3:4'] = {'name': manual.name, 'path': str(manual.relative_to(store._workspace_dir))}
        assets['coverSources'] = {'3:4': {'type': 'manual'}}
        store.save_publish_assets(sid, assets)
        monkeypatch.setattr(main, '_refresh_publish_assets_after_cover_completion', lambda *args: None)
    text_client = SimpleNamespace(generate_titles=AsyncMock(return_value=candidates()),
                                  generate_cover_titles=AsyncMock(return_value={'mainTitle': '新主标题', 'subtitle': '新副标题'}))
    monkeypatch.setattr(main, '_text_service_client', lambda: text_client)
    def extract(source, destination):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b'jpeg-reference')
        return 1
    monkeypatch.setattr('app.cover_frames.extract_cover_frame', extract)
    class ImageClient:
        async def upload_reference(self, path):
            assert path.is_file()
            return 'upload-ref'
        async def submit(self, prompt, ratios, reference_upload_ids=None):
            assert '新主标题' in prompt
            assert '@视频封面参考图' not in prompt
            assert reference_upload_ids == ['upload-ref']
            calls.append(ratios[0])
            # Reading the cover tab while submission runs must not interrupt it.
            await main.get_script_cover_state(sid)
            return {ratio: 'task-' + ratio for ratio in ratios}
        async def await_task(self, task_id, ratio):
            if recover_failed_output and ratio == '4:3':
                return {'images': [{'ok': False, 'errorCode': 'failed'}]}
            return {'images': [{'index': 0, 'url': '/remote-image', 'ok': True}]}
        async def download(self, task_id, index, target):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'png-result')
    image_client = ImageClient()
    monkeypatch.setattr(main, '_creation_image_client', lambda *args: image_client)
    async def execute():
        runtime = PostEditAutomation(main)
        await runtime.ensure(account, sid, 'schedule', 'result')
        await asyncio.gather(*runtime.tasks.values())
        return await runtime.ensure(account, sid, 'schedule', 'result')
    result = asyncio.run(execute())
    assert result['stage'] == ('failed' if recover_failed_output else 'completed'), result
    if recover_failed_output:
        assert store.get_publish_assets(sid)['covers']['3:4']['name'] == 'manual.png'
        monkeypatch.setattr(main, '_refresh_publish_assets_after_cover_completion', original_refresh)
        main._reconcile_generated_publish_covers(sid)
    assert calls == ['3:4', '4:3']
    assets = store.get_publish_assets(sid)
    assert set(assets['covers']) == ({'3:4'} if recover_failed_output else {'3:4', '4:3'})
    for cover in assets['covers'].values():
        assert store.resolve_publish_asset_path(sid, cover['path']).read_bytes() == b'png-result'
    assert not main._cover_generation_tasks


def test_title_failure_keeps_existing_draft_and_stops(setup):
    store, account, sid, host, calls = setup
    store.save_publish_draft(sid, 'douyin', title='原标题', short_title='', description='', topics=[])
    async def fail(sid, job, **kw):
        store.fail_title_generation(sid, job, code='text_failed', message='生成失败')
    host.run_title_generation_job = fail
    assert run(setup)['stage'] == 'failed'
    assert calls == []
    assert store.get_publish_draft(sid, 'douyin')['title'] == '原标题'


def test_prompt_failure_keeps_old_prompt_and_stops(setup):
    store, account, sid, host, calls = setup
    store.save_cover_state(sid, {'prompt': '原提示词'})
    async def fail(job, title, **kw):
        store.fail_cover_title_generation(sid, job, code='text_failed', message='生成失败')
    host.run_cover_title_job = fail
    assert run(setup)['stage'] == 'failed'
    assert store.get_cover_state(sid)['prompt'] == '原提示词'
    assert calls == ['title', 'frame']


def test_parallel_notifications_use_one_worker_and_account_isolation(setup):
    store, account, sid, host, calls = setup
    async def execute():
        service = PostEditAutomation(host)
        with pytest.raises(ValueError, match='当前账号'):
            await service.ensure('other', sid, 'schedule', 'result')
        await asyncio.gather(*(service.ensure(account, sid, 'schedule', 'result') for _ in range(5)))
        await asyncio.gather(*service.tasks.values())
        assert (await service.ensure(account, sid, 'schedule', 'different-result'))['resultId'] == 'result'
    asyncio.run(execute())
    assert calls == ['title', 'frame', 'prompt', 'covers']


def test_host_callback_rejects_mismatched_returned_video(setup, monkeypatch, tmp_path):
    import shutil
    store, account, sid, host, calls = setup
    monkeypatch.setattr(main, 'workspace_store', store)
    runtime = SimpleNamespace(store=store, ensure=AsyncMock(return_value={'stage': 'title'}))
    monkeypatch.setattr(main, '_post_edit_runtime', runtime)
    returned = tmp_path / 'result.mp4'
    returned.write_bytes(b'another-video')
    monkeypatch.setattr(main, '_resolve_plugin_media_reference', lambda media: returned)
    assert asyncio.run(main._plugin_post_edit_automation(account, sid, 'schedule', 'result', 'media'))['stage'] == 'paused'
    runtime.ensure.assert_not_awaited()
    linked = store.resolve_publish_asset_path(sid, store.get_publish_assets(sid)['video']['path'])
    shutil.copy2(linked, returned)
    assert asyncio.run(main._plugin_post_edit_automation(account, sid, 'schedule', 'result', 'media'))['stage'] == 'title'
    runtime.ensure.assert_awaited_once_with(account, sid, 'schedule', 'result')


def test_moving_script_to_another_account_stops_original_worker(setup):
    store, account, sid, host, calls = setup
    target = store.create_account('另一个账号', 'both')['id']
    async def title(sid, job, **kwargs):
        script = store.get_script(sid)
        script['accountId'] = target
        store._write_json(store._script_path(sid), script)
        store.complete_title_generation(sid, job, candidates())
    host.run_title_generation_job = title
    async def execute():
        runtime = PostEditAutomation(host)
        await runtime.ensure(account, sid, 'schedule', 'result')
        await asyncio.gather(*runtime.tasks.values())
    asyncio.run(execute())
    assert store.get_script(sid)['postEditAutomations']['schedule']['stage'] == 'paused'
    assert store.get_title_state(sid) is None
    assert calls == []


def test_host_callback_returns_terminal_progress_after_account_move(setup, monkeypatch):
    store, account, sid, host, calls = setup
    monkeypatch.setattr(main, 'workspace_store', store)
    other = store.create_account('另一个账号', 'both')['id']
    result = asyncio.run(main._plugin_post_edit_automation(other, sid, 'schedule', 'result', 'media'))
    assert result['stage'] == 'paused'
    assert calls == []


def test_changed_inputs_with_frame_failure_are_reported_as_paused(setup):
    store, account, sid, host, calls = setup
    async def frame(sid):
        store.save_cover_state(sid, {'prompt': '人工修改'})
        raise ValueError('关联视频或提示词已变更')
    host.cover_reference_from_video = frame
    assert run(setup)['stage'] == 'paused'
    assert calls == ['title']


def test_timeout_finishes_pipeline_preserves_video_and_retries_only_failed_aspect(setup):
    store, account, sid, host, calls = setup
    video = store.get_publish_assets(sid)['video'].copy()
    async def partial(sid, job, *args, **kwargs):
        for ratio in ['3:4', '4:3']:
            store.record_cover_task(sid, job, ratio, 'original-' + ratio)
        store.complete_cover_aspect(sid, job, '3:4', '/api/files/portrait.png')
        store.fail_cover_aspect(sid, job, '4:3', code='image_generation_timeout',
                               message='生成超过 30 分钟，冻结积分已释放，可重新生成。')
    host.run_persisted_cover_generation = partial
    result = run(setup)
    assert result['stage'] == 'failed' and result['failedAspects'] == ['4:3']
    assert '30 分钟' in result['error']
    assert store.get_publish_assets(sid)['video'] == video
    assert store.get_cover_state(sid)['results'][0]['imageUrl'] == '/api/files/portrait.png'
    assert run(setup)['stage'] == 'failed'
    old_job = result['coverJobId']
    store.start_cover_generation(sid, 'retry', ['4:3'])
    assert store.complete_cover_aspect(sid, old_job, '4:3', '/late.png') is None
    assert store.fail_cover_aspect(sid, old_job, '4:3', code='old', message='迟到') is None
    assert store.get_cover_state(sid)['results'][0]['imageUrl'] == '/api/files/portrait.png'
    assert [(item['aspect'], item['jobId']) for item in store.get_cover_generation(sid)['aspects']] == [('4:3', 'retry')]


def test_unconfirmed_status_survives_reload_without_becoming_failure(setup):
    store, account, sid, host, calls = setup
    store.start_cover_generation(sid, 'job', ['4:3'])
    store.record_cover_task(sid, 'job', '4:3', 'original')
    store.mark_cover_status_unconfirmed(sid, 'job', '4:3')
    reloaded = WorkspaceStore(store._workspace_dir, store._download_dir)
    item = reloaded.get_cover_generation(sid)['aspects'][0]
    assert item['status'] == 'submitted' and item['imageTaskId'] == 'original'
    assert '状态暂无法确认' in item['message'] and '已释放' not in item['message']
    store.mark_cover_status_unconfirmed(sid, 'stale-job', '4:3')
    assert store.get_cover_generation(sid)['aspects'][0] == item


def test_failed_aspect_rejects_late_success_while_sibling_still_running(setup):
    store, account, sid, host, calls = setup
    store.start_cover_generation(sid, 'job', ['3:4', '4:3'])
    for aspect in ['3:4', '4:3']:
        store.record_cover_task(sid, 'job', aspect, aspect)
    store.fail_cover_aspect(sid, 'job', '4:3', code='image_generation_timeout', message='生成超时')
    assert store.complete_cover_aspect(sid, 'job', '4:3', '/late.png') is None
    assert store.get_cover_generation(sid)['aspects'][1]['status'] == 'error'
    store.complete_cover_aspect(sid, 'job', '3:4', '/portrait.png')
    assert store.get_cover_generation(sid)['status'] != 'running'
    assert all(item.get('imageUrl') != '/late.png' for item in store.get_cover_state(sid)['results'])


@pytest.mark.parametrize('phase', ['title', 'prompt', 'covers'])
def test_generation_failure_preserves_stage_reason_and_never_restarts(setup, phase):
    store, account, sid, host, calls = setup
    async def fail(*args, **kwargs):
        raise ValueError('测试上游失败原因')
    setattr(host, {'title':'run_title_generation_job','prompt':'run_cover_title_job','covers':'run_persisted_cover_generation'}[phase], fail)
    result=run(setup)
    assert result['stage']=='failed'
    assert result['failedStage']==phase
    assert result['error']=='测试上游失败原因'
    before=list(calls)
    assert run(setup)['failedStage']==phase
    assert calls==before
    assert store.get_publish_assets(sid)['video']
