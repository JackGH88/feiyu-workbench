"""Timeout recovery must retain successful covers and fence late workers."""
from app.workspace import WorkspaceStore


def test_unconfirmed_cover_survives_restart_and_retains_original_task(tmp_path):
    store = WorkspaceStore(tmp_path / 'workspace', tmp_path / 'downloads')
    account = store.create_account('测试', 'both')['id']
    sid = store.create_blank_script(account, '封面')['id']
    store.start_cover_generation(sid, 'job', ['4:3'])
    store.record_cover_task(sid, 'job', '4:3', 'original')
    store.mark_cover_status_unconfirmed(sid, 'job', '4:3')
    reloaded = WorkspaceStore(tmp_path / 'workspace', tmp_path / 'downloads')
    item = reloaded.get_cover_generation(sid)['aspects'][0]
    assert item['status'] == 'submitted' and item['imageTaskId'] == 'original'
    assert '状态暂无法确认' in item['message'] and '已释放' not in item['message']
    reloaded.mark_cover_status_unconfirmed(sid, 'stale-job', '4:3')
    assert reloaded.get_cover_generation(sid)['aspects'][0] == item


def test_timeout_rejects_late_results_and_retry_keeps_successful_sibling(tmp_path):
    store = WorkspaceStore(tmp_path / 'workspace', tmp_path / 'downloads')
    account = store.create_account('测试', 'both')['id']
    sid = store.create_blank_script(account, '封面')['id']
    store.start_cover_generation(sid, 'job', ['3:4', '4:3'])
    for aspect in ['3:4', '4:3']:
        store.record_cover_task(sid, 'job', aspect, aspect)
    store.fail_cover_aspect(sid, 'job', '4:3', code='image_generation_timeout',
                           message='生成超过 30 分钟，冻结积分已释放，可重新生成。')
    assert store.complete_cover_aspect(sid, 'job', '4:3', '/late.png') is None
    store.complete_cover_aspect(sid, 'job', '3:4', '/portrait.png')
    assert store.get_cover_generation(sid)['status'] != 'running'
    store.start_cover_generation(sid, 'retry', ['4:3'])
    assert store.complete_cover_aspect(sid, 'job', '4:3', '/late.png') is None
    assert store.fail_cover_aspect(sid, 'job', '4:3', code='old', message='迟到') is None
    assert next(item for item in store.get_cover_state(sid)['results'] if item['aspect'] == '3:4')['imageUrl'] == '/portrait.png'
    assert [(i['aspect'], i['jobId']) for i in store.get_cover_generation(sid)['aspects']] == [('4:3', 'retry')]
