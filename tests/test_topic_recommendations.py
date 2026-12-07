
from text_transport import make_text_client
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from collections import Counter
from zoneinfo import ZoneInfo

import pytest

from app.topic_recommendations import (TopicRecommendationStore, input_fingerprint,
                                       merge_candidates, validate_recommendations, work_key)

NOW = datetime(2026, 10, 20, tzinfo=timezone.utc)


def context():
    return {'account': {'id': 'a', 'name': 'Account'},
            'hooks': [{'id': 'h', 'name': 'Question', 'content': 'Ask why'}],
            'works': merge_candidates([{'id': '1', 'title': 'Original', 'publishedAt': '2026-10-18T00:00:00Z', 'discoveredAt': '2026-10-18T00:00:00Z',
                                       'statsUpdatedAt': '2026-10-20T00:00:00Z',
                                       'metrics': {'likes': 10, 'comments': 1, 'collects': 1, 'shares': 1}}], [], now=NOW),
            'review': {'works': [{'id': 'r', 'title': 'My previous video'}]}}


def output():
    return [{'sourceWorkId': 'douyin:1', 'generatedTitle': 'A fresh direction', 'hookId': 'h', 'section': 'today',
             'reason': 'Reason', 'angle': 'Angle', 'evidence': 'Evidence', 'category': 'hot',
             'references': ['douyin:1'], 'reviewReferences': [], 'priority': 'primary', 'relevance': 'direct'}]


def test_source_identity_and_quotas():
    a = context()['works'][0]
    merged = merge_candidates([a], [{**a, 'sources': {'foreign-keyword': {}}}], account_id='a', now=NOW)
    assert len(merged) == 1
    assert merged[0]['sources'] == ['monitor', 'radar']
    assert work_key({'id': '1', 'platform': 'channels'}) != work_key({'id': '1'})
    rows = [{**a, 'id': str(i), 'sourceWorkId': str(i)} for i in range(300)]
    assert len(merge_candidates(rows, [], now=NOW)) == 100
    assert merge_candidates([{**a, 'accountId': 'b'}], [], account_id='a', now=NOW) == []


def test_titles_and_authoritative_snapshots():
    c = context()
    raw = output()
    raw[0]['sourceWork'] = {'title': 'Forged'}
    raw[0]['hook'] = {'content': 'Forged'}
    result = validate_recommendations(raw, c)
    assert result[0]['title'] == 'A fresh direction'
    assert result[0]['sourceWork']['title'] == 'Original'
    assert result[0]['hook']['content'] == 'Ask why'
    c['hooks'][0]['content'] = 'Changed'
    assert result[0]['hook']['content'] == 'Ask why'
    assert validate_recommendations(result, context()) == result


@pytest.mark.parametrize('field,value', [('hookId', 'invented'), ('sourceWorkId', 'foreign'),
                                        ('references', ['foreign']), ('reviewReferences', ['foreign']),
                                        ('category', 'continuation')])
def test_reject_unsubmitted_evidence(field, value):
    raw = output()
    raw[0][field] = value
    with pytest.raises(ValueError):
        validate_recommendations(raw, context())


def test_reject_foreign_account_and_empty_hooks():
    c = context()
    c['review']['works'][0]['accountId'] = 'b'
    with pytest.raises(ValueError):
        validate_recommendations(output(), c)
    c = context()
    c['hooks'] = []
    with pytest.raises(ValueError):
        validate_recommendations(output(), c)


def test_continuation_requires_real_review():
    raw = output()
    raw[0].update(category='continuation', reviewReferences=['r'])
    assert validate_recommendations(raw, context())[0]['reviewReferences'][0]['title'] == 'My previous video'


def test_fingerprint_stable_clock_and_sensitive_edits():
    c = context()
    other = deepcopy(c)
    other.update(today='tomorrow', preparedAt='later')
    other['review'].update(to='later', **{'from': 'earlier'})
    assert input_fingerprint(c) == input_fingerprint(other)
    other['hooks'][0]['content'] = 'Different hook'
    assert input_fingerprint(c) != input_fingerprint(other)


def test_migration_retention_and_invalid_save(tmp_path):
    store = TopicRecommendationStore(tmp_path)
    old = {'key': 'old-key', 'sourceWorkId': '1', 'title': 'Original', 'topicId': 'adopted'}
    view = store.ensure_account('a', {'items': [old], 'dismissed': ['old-key'], 'generatedAt': '2026-01-01'},
                                {'items': [{**old, 'reason': 'new reason', 'topicId': ''}], 'generatedAt': '2026-02-01'},
                                {'enabled': True, 'time': '09:00'})
    assert not view['items']
    assert len(view['history']) == 1
    assert view['history'][0]['topicId'] == 'adopted'
    assert view['history'][0]['reason'] == 'new reason'
    assert view['history'][0]['dismissed']
    assert view['history'][0]['sources'] == ['monitor', 'radar']
    assert store.ensure_account('a', settings={'enabled': False})['settings']['enabled']
    prepared = {'context': context()}
    store.save('a', output(), prepared)
    assert store.item('a', 'douyin:1')['topicId'] == 'adopted'
    assert store.item('a', 'douyin:1')['dismissed']
    before = store.get('a')
    invalid = output()
    invalid[0]['hookId'] = 'invented'
    with pytest.raises(ValueError):
        store.save('a', invalid, prepared)
    assert store.get('a') == before
    store.dismiss('a', 'douyin:1', False)
    assert not store.item('a', 'douyin:1')['dismissed']
    store.ensure_account('b')
    with pytest.raises(ValueError):
        store.save('b', output(), prepared)
    store.set_job('a', 'running', taskId='recover-me', prepared=prepared)
    assert TopicRecommendationStore(tmp_path).get('a')['job']['taskId'] == 'recover-me'


def test_max_three_today_and_history_never_promoted(tmp_path):
    c = context()
    c['works'] = [{**c['works'][0], 'id': f'douyin:{i}', 'sourceWorkId': f'douyin:{i}'} for i in range(6)]
    raw = [{**output()[0], 'sourceWorkId': f'douyin:{i}', 'references': []} for i in range(6)]
    result = validate_recommendations(raw, c)
    assert sum(r['today'] for r in result) == 3
    store = TopicRecommendationStore(tmp_path)
    store.ensure_account('a')
    store.save('a', result, {'context': c})
    store.save('a', [], {'context': c})
    assert len(store.get('a')['history']) == 6
    assert all(not r['today'] for r in store.get('a')['history'])


def test_more_never_promoted_or_rewritten_without_hook():
    c = context()
    c['hooks'] = []
    raw = output()
    raw[0].update(section='more', hookId='', title='Model rewrite')
    result = validate_recommendations(raw, c)
    assert result[0]['section'] == 'more'
    assert not result[0]['today']
    assert result[0]['title'] == 'Original'
    assert result[0]['generatedTitle'] == ''
    assert result[0]['hook'] is None
    assert validate_recommendations(result, c) == result


def test_discovery_window_baseline_and_quota_fill():
    work = context()['works'][0]
    old_published = {**work, 'publishedAt': '2025-01-01T00:00:00Z'}
    assert len(merge_candidates([old_published], [], now=NOW)) == 1
    recently_published_old_discovery = {**work, 'discoveredAt': '2025-01-01T00:00:00Z'}
    assert merge_candidates([recently_published_old_discovery], [], now=NOW) == []
    baseline = merge_candidates([{**work, 'baseline': True}], [], now=NOW)
    c = context()
    c['works'] = baseline
    row = validate_recommendations(output(), c)[0]
    assert row['category'] == 'evergreen'
    assert row['section'] == 'more'
    monitor = [{**work, 'id': str(i), 'sourceWorkId': str(i)} for i in range(250)]
    radar = [{**work, 'id': str(i), 'sourceWorkId': str(i)} for i in range(300, 310)]
    result = merge_candidates(monitor, radar, now=NOW)
    assert len(result) == 100
    assert all(any(r['id'] == f'douyin:{i}' for r in result) for i in range(300, 310))


def test_timestamps_retained_in_history_and_first_seen(tmp_path):
    store = TopicRecommendationStore(tmp_path)
    store.ensure_account('a')
    store.save('a', output(), {'context': context()})
    old = store.item('a', 'douyin:1')
    store.save('a', [], {'context': context()})
    history = store.item('a', 'douyin:1')
    assert history['generatedAt'] == old['generatedAt']
    assert history['firstSeenAt'] == old['firstSeenAt']
    assert history['section'] == 'more'
    assert history['title'] == 'Original'
    store.save('a', output(), {'context': context()})
    assert store.item('a', 'douyin:1')['firstSeenAt'] == old['firstSeenAt']


def test_dismissed_items_implicit_and_source_records(tmp_path):
    store = TopicRecommendationStore(tmp_path)
    a = {'sourceWorkId': 'monitor:1', 'key': 'monitor:1', 'title': 'Original', 'evidence': 'Monitor evidence', 'references': ['m']}
    b = {'sourceWorkId': 'radar:1', 'key': 'radar:1', 'title': 'Original', 'evidence': 'Radar evidence', 'references': ['r']}
    store.ensure_account('a', {'dismissedItems': [a], 'generatedAt': '2026-01-01'},
                         {'items': [b], 'generatedAt': '2026-02-01'})
    row = store.item('a', 'douyin:1')
    assert row['dismissed']
    assert row['evidence'] == 'Radar evidence'
    assert row['references'] == ['m', 'r']
    assert {r['item']['evidence'] for r in row['sourceRecords']} == {'Monitor evidence', 'Radar evidence'}
    assert work_key({'sourceWorkId': 'monitor:channels:123'}) == 'channels:123'


def test_late_legacy_archive_preserves_generated_settings_states(tmp_path):
    store = TopicRecommendationStore(tmp_path)
    store.ensure_account('a', settings={'enabled': True})
    store.save('a', output(), {'context': context()})
    generated = store.get('a')['items']
    late = {'items': [{'sourceWorkId': '2', 'title': 'Old', 'topicId': 'adopted', 'dismissed': True}]}
    store.archive_legacy('a', late, {})
    store.archive_legacy('a', {'items': [{'sourceWorkId': '2', 'title': 'New explanation', 'topicId': ''},
                                         {'sourceWorkId': '1', 'title': 'Do not overwrite generated'}]}, {})
    view = store.get('a')
    assert view['items'] == generated
    assert view['settings'] == {'enabled': True}
    assert store.item('a', 'douyin:2')['topicId'] == 'adopted'
    assert store.item('a', 'douyin:2')['dismissed']
    assert len(view['history']) == 1
    before = deepcopy(view)
    store.archive_legacy('a', {'items': [{'sourceWorkId': '2', 'title': 'New explanation', 'topicId': ''},
                                         {'sourceWorkId': '1', 'title': 'Do not overwrite generated'}]}, {})
    assert store.get('a') == before


def test_restore_survives_repeated_and_changed_legacy_archive(tmp_path):
    store = TopicRecommendationStore(tmp_path)
    old = {'sourceWorkId': '1', 'title': 'Original', 'dismissed': True, 'evidence': 'Old evidence'}
    legacy = {'dismissedItems': [old], 'generatedAt': '2026-01-01'}
    store.ensure_account('a', legacy)
    assert store.item('a', 'douyin:1')['dismissed']
    store.dismiss('a', 'douyin:1', False)
    store.archive_legacy('a', legacy)
    assert not store.item('a', 'douyin:1')['dismissed']
    changed = {'dismissedItems': [{**old, 'evidence': 'Settled explanation'},
                                  {'sourceWorkId': '2', 'title': 'New legacy result'}],
               'generatedAt': '2026-02-01'}
    store.archive_legacy('a', changed)
    assert not store.item('a', 'douyin:1')['dismissed']
    assert store.item('a', 'douyin:1')['evidence'] == 'Settled explanation'
    assert store.item('a', 'douyin:2')['dismissed']
    store.dismiss('a', 'douyin:1', True)
    store.archive_legacy('a', {'items': [{**old, 'dismissed': False}]})
    assert store.item('a', 'douyin:1')['dismissed']


def test_new_recommendation_flag_uses_persisted_identity(tmp_path):
    store = TopicRecommendationStore(tmp_path)
    store.ensure_account('a')
    store.save('a', output(), {'context': context()})
    assert store.item('a', 'douyin:1')['isNewRecommendation'] is True
    store.save('a', output(), {'context': context()})
    assert store.item('a', 'douyin:1')['isNewRecommendation'] is False
    store.save('a', [], {'context': context()})
    store.save('a', output(), {'context': context()})
    assert store.item('a', 'douyin:1')['isNewRecommendation'] is False
    store.ensure_account('b', {'items': [{'sourceWorkId': '1', 'title': 'Legacy'}]})
    c = context()
    c['account']['id'] = 'b'
    store.save('b', output(), {'context': c})
    assert store.item('b', 'douyin:1')['isNewRecommendation'] is False


@pytest.mark.parametrize('returned_hook', [None, 'invented'])
def test_content_topics_need_no_hook_and_discard_model_hook(returned_hook):
    c = context()
    c.update(recommendationMode='content-topic-v1', hooks=[])
    raw = output()
    raw[0]['hookId'] = returned_hook
    raw[0]['hookReason'] = 'Model tried to select a hook'
    item = validate_recommendations(raw, c)[0]
    assert item['section'] == 'today'
    assert item['generatedTitle'] == 'A fresh direction'
    assert not item.get('hookId') and not item.get('hook') and not item.get('hookReason')
    assert validate_recommendations([item], c) == [item]


def test_seven_beijing_days_each_have_independent_quota():
    work = context()['works'][0]
    rows = []
    for day in range(8):
        for index in range(120):
            ident = f'{day}-{index}'
            rows.append({**work, 'id': ident, 'sourceWorkId': ident,
                         'discoveredAt': (NOW - timedelta(days=day)).isoformat()})
    stats = {}
    result = merge_candidates(rows, rows, now=NOW, selection_stats=stats)
    assert stats["available"] == 840
    assert stats["submitted"] == 700
    assert stats["truncated"] is True
    assert all(day == {"available": 120, "submitted": 100} for day in stats["days"].values())
    counts = Counter(datetime.fromisoformat(w['discoveredAt']).astimezone(ZoneInfo('Asia/Shanghai')).date() for w in result)
    assert len(result) == 700
    assert len(counts) == 7
    assert set(counts.values()) == {100}
    assert len({w['id'] for w in result}) == 700


def test_window_uses_beijing_midnight_and_rejects_future():
    work = context()['works'][0]
    stamps = ['2026-10-13T15:59:59Z', '2026-10-13T16:00:00Z',
              '2026-10-20T00:00:01Z']
    rows = [{**work, 'id': str(i), 'sourceWorkId': str(i), 'discoveredAt': stamp}
            for i, stamp in enumerate(stamps)]
    assert [w['id'] for w in merge_candidates(rows, [], now=NOW)] == ['douyin:1']


def test_daily_limit_counts_cross_source_duplicates_once():
    work = context()['works'][0]
    def row(i):
        return {**work, 'id': str(i), 'sourceWorkId': str(i)}
    result = merge_candidates([row(i) for i in range(80)], [row(i) for i in range(40, 120)], now=NOW)
    assert len(result) == 100
    assert len({w['id'] for w in result}) == 100


def test_no_evidence_mode_accepts_compact_output_and_keeps_ranking_and_validation():
    c = context()
    c.update(recommendationMode='content-topic-v1', generateEvidence=False)
    raw = output()
    del raw[0]['evidence']
    raw[0].update(category='continuation', reviewReferences=['r'])
    result = validate_recommendations(raw, c)
    assert result[0]['evidence'] == result[0]['rawEvidence'] == result[0]['reviewEvidence'] == ''
    assert result[0]['reviewReferences'][0]['id'] == 'r'
    assert result[0]['performance']
    assert validate_recommendations(result, c) == result
    raw[0]['reviewReferences'] = ['foreign']
    with pytest.raises(ValueError):
        validate_recommendations(raw, c)
    assert input_fingerprint(c) != input_fingerprint({**c, 'generateEvidence': True})


def test_compact_prompt_does_not_request_evidence_generation():
    import asyncio
    import json
    from unittest.mock import AsyncMock
    from app.text_service import TextClient
    from types import SimpleNamespace
    c = context()
    c.update(recommendationMode='content-topic-v1', generateEvidence=False)
    raw = output()
    del raw[0]['evidence']
    client = make_text_client()
    client._post = AsyncMock(return_value=SimpleNamespace(json=lambda: {
        'choices': [{'message': {'content': json.dumps({'items': raw})}}]}))
    result = asyncio.run(client.suggest_topic_recommendations(c))
    prompt = client._post.call_args.kwargs['json']['messages'][0]['content']
    assert '不生成推荐依据长说明' in prompt
    assert 'evidence写出' not in prompt
    assert 'evidence不可为空' not in prompt
    assert result[0]['evidence'] == ''
