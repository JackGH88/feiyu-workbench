"""Offline schedule contracts: persistent phases, recovery and daily-time provenance."""
import json
import os
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from app.monitor import MonitorStore
from app.radar import RadarStore, _next_daily_at

NOW = datetime(2026, 11, 5, 4, 15, 30, tzinfo=timezone.utc)


def blogger(store, uid='one', interval=60):
    key = store.upsert_blogger({'secUserId': uid})['id']
    store.follow('a', key, interval_minutes=interval)
    return key


def finish(store, key, moment=NOW, status='success', **kw):
    with patch('app.monitor.now_iso', return_value=moment.isoformat()):
        return store.record_collection(key, status=status, **kw)


def due_at(store, key):
    return datetime.fromisoformat(store.get_blogger(key)['collection']['nextCheckAt'])


def test_baseline_phase_restart_manual_and_no_overlap(tmp_path):
    store = MonitorStore(tmp_path)
    key = blogger(store)
    assert store.due_bloggers() == [key]
    store.mark_collect_started(key)
    assert store.due_bloggers() == []
    finish(store, key)
    due = due_at(store, key)
    assert NOW < due <= NOW + timedelta(hours=1)
    assert due.second == due.microsecond == 0
    assert due.utcoffset() == timedelta(0)
    seed = store._read()['scheduleSeed']
    other = MonitorStore(tmp_path)
    assert other._read()['scheduleSeed'] == seed
    assert due_at(other, key) == due
    # A manual run between phase slots retains the same next phase.
    finish(other, key, due - timedelta(seconds=1))
    assert due_at(other, key) == due
    finish(other, key, due)
    assert due_at(other, key) == due + timedelta(hours=1)
    other.mark_collect_started(key)
    assert other.due_bloggers(now=due + timedelta(days=2)) == []


def test_shortest_enabled_interval_and_disabled_follow(tmp_path):
    store = MonitorStore(tmp_path)
    key = blogger(store, interval=360)
    store.follow('b', key, interval_minutes=60)
    finish(store, key)
    assert due_at(store, key) <= NOW + timedelta(hours=1)
    store.update_follow('b', key, {'enabled': False})
    finish(store, key)
    assert store.get_blogger(key)['collection']['phaseIntervalMinutes'] == 360
    assert NOW < due_at(store, key) <= NOW + timedelta(hours=6)
    store.update_follow('a', key, {'enabled': False})
    assert store.due_bloggers(now=due_at(store, key)) == []


def test_historical_migration_once_excludes_blocked_and_running(tmp_path):
    old = '2000-01-01T00:00:00+00:00'
    records = {status: {'id': status, 'baselineAt': old,
               'follows': {'a': {'enabled': True, 'intervalMinutes': 60}},
               'collection': {'status': status, 'nextCheckAt': old}}
               for status in ('success', 'failed', 'running', 'queued', 'auth_required', 'insufficient_balance')}
    (tmp_path / 'monitor-data.json').write_text(json.dumps({'bloggers': records}))
    store = MonitorStore(tmp_path)
    before = datetime.now(timezone.utc)
    data = store._read()
    for status in ('success', 'failed'):
        assert before < due_at(store, status) <= before + timedelta(hours=1)
    for status in ('running', 'queued', 'auth_required', 'insufficient_balance'):
        assert data['bloggers'][status]['collection']['nextCheckAt'] == old
        assert 'phaseIntervalMinutes' not in data['bloggers'][status]['collection']
    persisted = (tmp_path / 'monitor-data.json').read_bytes()
    MonitorStore(tmp_path)._read()
    assert (tmp_path / 'monitor-data.json').read_bytes() == persisted


def test_recovery_spreads_and_overdue_skips_without_catchup(tmp_path):
    store = MonitorStore(tmp_path)
    keys = [blogger(store, str(i)) for i in range(30)]
    for key in keys:
        finish(store, key, status='insufficient_balance', error_code='insufficient_points')
    assert store.release_subscription_blocks('100', now=NOW) == len(keys)
    dates = [due_at(store, key) for key in keys]
    assert all(NOW < date <= NOW + timedelta(hours=1) for date in dates)
    assert len(set(dates)) > 10
    assert store.due_bloggers(now=NOW) == []
    wake = NOW + timedelta(days=2)
    assert store.due_bloggers(now=wake) == []
    future = [due_at(store, key) for key in keys]
    assert all(wake < date <= wake + timedelta(hours=1) for date in future)
    assert store.due_bloggers(now=wake) == []
    assert [due_at(store, key) for key in keys] == future


def test_startup_spreads_interrupted_and_overdue(tmp_path):
    store = MonitorStore(tmp_path)
    first, second = blogger(store), blogger(store, 'two')
    finish(store, first)
    store.mark_collect_started(second)
    before = datetime.now(timezone.utc)
    assert store.reset_running() == [second]
    assert store.due_bloggers() == []
    for key in (first, second):
        assert before < due_at(store, key) <= before + timedelta(hours=1)


def test_rollback_preserves_seed_and_legacy_completion_interval(tmp_path, monkeypatch):
    store = MonitorStore(tmp_path)
    key = blogger(store)
    seed = store._read()['scheduleSeed']
    monkeypatch.setenv('FEIYU_MONITOR_PHASE_ENABLED', '0')
    finish(store, key)
    assert due_at(store, key) == NOW + timedelta(hours=1)
    finish(store, key, status='insufficient_balance', error_code='insufficient_points')
    store.release_subscription_blocks('100', now=NOW)
    assert store.due_bloggers(now=NOW) == [key]
    monkeypatch.delenv('FEIYU_MONITOR_PHASE_ENABLED')
    finish(store, key)
    assert store._read()['scheduleSeed'] == seed
    assert NOW < due_at(store, key) <= NOW + timedelta(hours=1)


@pytest.mark.parametrize('random_minute,expected', [(0, '07:00'), (299, '11:59'), (120, '09:00')])
def test_radar_new_install_random_once_and_manual_source(tmp_path, random_minute, expected):
    with patch('app.radar.secrets.randbelow', return_value=random_minute) as random:
        store = RadarStore(tmp_path)
        assert store.get_settings()['collectDailyTime'] == expected
        assert store.get_settings()['collectDailyTimeSource'] == 'auto'
        assert RadarStore(tmp_path).get_settings()['collectDailyTime'] == expected
        random.assert_called_once_with(300)
    store.save_settings({'collectEnabled': False})
    assert store.get_settings()['collectDailyTimeSource'] == 'auto'
    store.save_settings({'collectDailyTime': expected})
    assert RadarStore(tmp_path).get_settings()['collectDailyTimeSource'] == 'manual'


@pytest.mark.parametrize('clock', ['09:00', '00:00', '23:59', '12:45'])
def test_radar_legacy_preserves_every_existing_time(tmp_path, clock):
    (tmp_path / 'radar-data.json').write_text(json.dumps({'settings': {'collectDailyTime': clock, 'aiDailyTime': '18:22'}}))
    with patch('app.radar.secrets.randbelow', side_effect=AssertionError('must not randomize legacy')):
        settings = RadarStore(tmp_path).get_settings()
        assert settings['collectDailyTime'] == clock
        assert settings['collectDailyTimeSource'] == 'legacy'
        assert settings['aiDailyTime'] == '18:22'
        assert RadarStore(tmp_path).get_settings() == settings


def test_daily_time_local_calendar_and_utc_storage(monkeypatch):
    original = os.environ.get('TZ')
    try:
        monkeypatch.setenv('TZ', 'Asia/Shanghai')
        time.tzset()
        moment = datetime(2026, 11, 5, 0, 0, tzinfo=timezone.utc)
        assert _next_daily_at('09:00', moment) == '2026-11-05T01:00:00+00:00'
        assert _next_daily_at('07:00', moment) == '2026-11-05T23:00:00+00:00'
    finally:
        if original is None:
            os.environ.pop('TZ', None)
        else:
            os.environ['TZ'] = original
        time.tzset()


@pytest.mark.parametrize('interval', [60, 120, 360, 1440])
def test_phase_is_seed_blogger_interval_deterministic(tmp_path, interval):
    import hashlib
    store = MonitorStore(tmp_path)
    record = {'id': 'stable-blogger', 'follows': {'a': {'intervalMinutes': interval}}}
    phase = int(hashlib.sha256(f'install-one:stable-blogger:{interval}'.encode()).hexdigest(), 16) % interval
    first = datetime.fromisoformat(store._next_check({'scheduleSeed': 'install-one'}, record, NOW))
    assert int(first.timestamp() // 60) % interval == phase
    assert NOW < first <= NOW + timedelta(minutes=interval)
    after_long_run = NOW + timedelta(minutes=interval * 5 + 9)
    future = datetime.fromisoformat(store._next_check({'scheduleSeed': 'install-one'}, record, after_long_run))
    assert future > after_long_run
    assert int(future.timestamp() // 60) % interval == phase


def test_future_phase_survives_actual_startup_reset(tmp_path):
    store = MonitorStore(tmp_path)
    key = blogger(store)
    finish(store, key, datetime.now(timezone.utc))
    expected = due_at(store, key)
    reloaded = MonitorStore(tmp_path)
    reloaded.reset_running()
    assert due_at(reloaded, key) == expected


def test_radar_missing_time_legacy_does_not_randomize(tmp_path):
    (tmp_path / 'radar-data.json').write_text(json.dumps({'settings': {'aiDailyTime': '18:22'}}))
    with patch('app.radar.secrets.randbelow', side_effect=AssertionError('legacy')):
        settings = RadarStore(tmp_path).get_settings()
        assert settings['collectDailyTime'] == '09:00'
        assert settings['collectDailyTimeSource'] == 'legacy'


def test_unstarted_baseline_stays_immediate_after_interval_change_and_restart(tmp_path):
    store = MonitorStore(tmp_path)
    key = blogger(store, interval=360)
    store.update_follow('a', key, {'intervalMinutes': 60})
    reloaded = MonitorStore(tmp_path)
    reloaded.reset_running()
    assert reloaded.due_bloggers() == [key]
