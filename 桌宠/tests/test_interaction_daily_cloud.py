"""互动日累计协议、隔离与离线合并回归。"""
import asyncio
import importlib.util
import sqlite3
import time
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from companion_link import CommandJournal, DeviceLink


def module(name):
    path = Path(__file__).parents[1] / 'cloud_plugin/astrbot_plugin_desktop_link' / (name + '.py')
    spec = importlib.util.spec_from_file_location('daily_' + name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def report(revision=1, count=1, at=None, identity=None):
    at = time.time() if at is None else at
    return {'type': 'report', 'id': identity or str(revision), 'observed_at': at,
            'facts': {'_record_type': 'interaction_daily',
                      'date': datetime.fromtimestamp(at, timezone(timedelta(hours=8))).date().isoformat(),
                      'revision': revision,
                      'counts': dict.fromkeys(('click', 'drag', 'fling', 'sling', 'candidate', 'hit', 'success', 'failure'), count)}}


def test_daily_revisions_monotonic_isolated_and_ttl():
    now = [time.time()]
    store = module('records').Records(sqlite3.connect(':memory:'), clock=lambda: now[0])
    for version, count in [(1, 2), (1, 2), (2, 4), (1, 2), (3, 3)]:
        data = report(version, count, now[0])
        store.interaction_daily('pc', data['observed_at'], data['facts'])
    rows = store.read('pc')['interaction_daily']
    assert len(rows) == 1 and rows[0]['counts']['click'] == 4 and rows[0]['revision'] == 2
    assert store.read('other')['interaction_daily'] == []
    now[0] += 172801
    assert store.read('pc')['interaction_daily'] == []


@pytest.mark.parametrize('change', [
    {'counts': []}, {'counts': {'click': -1}}, {'counts': {'click': True}},
    {'counts': {'click': float('inf')}}, {'revision': True}, {'revision': 0},
    {'date': '2026-02-30'}, {'date': '2000-01-01'},
])
def test_invalid_daily_rejected(change):
    data = report()
    store = module('records').Records(sqlite3.connect(':memory:'))
    data['facts'].update(change)
    with pytest.raises(ValueError):
        store.interaction_daily('pc', data['observed_at'], data['facts'])


def test_extension_ack_without_summary():
    server = SimpleNamespace(db=sqlite3.connect(':memory:'), chat_tasks=set())
    extension = module('extension').Extension(server)
    sent = []
    async def send(data):
        sent.append(data)
    extension.schedule_summary = lambda device: pytest.fail('日累计不得触发模型总结')
    assert asyncio.run(extension.report('authenticated-device', SimpleNamespace(send_json=send), report()))
    assert sent == [{'type': 'report_ack', 'id': '1'}]
    assert len(extension.records.read('authenticated-device')['interaction_daily']) == 1


def test_outbox_coalesces_keeps_latest_and_late_ack_safe(tmp_path):
    journal = CommandJournal(tmp_path / 'daily.sqlite')
    journal.scope = 'a'
    for version, count in [(1, 2), (2, 4), (1, 2), (3, 3)]:
        journal.queue_report(report(version, count))
    assert [r['facts']['revision'] for r in journal.reports()] == [2]
    journal.acknowledge_report('1')
    assert len(journal.reports()) == 1
    journal.scope = 'b'
    journal.queue_report(report())
    assert len(journal.reports()) == 1
    journal.scope = 'a'
    assert journal.reports()[0]['facts']['counts']['click'] == 4
    journal.close()


def test_outbox_prunes_without_new_reports(tmp_path, monkeypatch):
    now = time.time()
    journal = CommandJournal(tmp_path / 'daily.sqlite')
    journal.queue_report(report(at=now))
    monkeypatch.setattr('companion_link.time.time', lambda: now + 172801)
    assert journal.reports() == []
    journal.close()


def test_daily_requires_distinct_capability():
    link = SimpleNamespace(capabilities={'records'})
    assert not DeviceLink._supports_report(link, report())
    link.capabilities.add('interaction_daily')
    assert DeviceLink._supports_report(link, report())


@pytest.mark.parametrize('value', [True, -1, 0.5, float('nan'), float('inf')])
def test_count_values_rejected_with_all_required_keys(value, tmp_path):
    data = report()
    data['facts']['counts']['click'] = value
    store = module('records').Records(sqlite3.connect(':memory:'))
    journal = CommandJournal(tmp_path / 'invalid.sqlite')
    with pytest.raises(ValueError):
        store.interaction_daily('pc', data['observed_at'], data['facts'])
    with pytest.raises(ValueError):
        journal.queue_report(data)
    journal.close()


def test_beijing_date_and_stale_payload_not_retained(tmp_path):
    at = datetime(2026, 11, 21, 16, 1, tzinfo=UTC).timestamp()
    data = report(at=at)
    assert data['facts']['date'] == '2026-11-22'
    store = module('records').Records(sqlite3.connect(':memory:'), clock=lambda: at)
    assert store.interaction_daily('pc', at, data['facts'])
    stale = report(at=time.time() - 172801)
    journal = CommandJournal(tmp_path / 'stale.sqlite')
    journal.queue_report(stale)
    assert journal.reports() == []
    journal.close()


def test_outbox_survives_restart_and_previous_day(tmp_path):
    path = tmp_path / 'restart.sqlite'
    journal = CommandJournal(path)
    yesterday = report(at=time.time() - 86400, identity='yesterday')
    journal.queue_report(yesterday)
    journal.queue_report(report(identity='today'))
    journal.close()
    again = CommandJournal(path)
    assert len(again.reports()) == 2
    again.close()


@pytest.mark.parametrize('offset,day', [(0, '2026-11-21'), (-480, '2026-11-20')])
def test_explicit_client_offset_controls_date(offset, day, tmp_path, monkeypatch):
    at = datetime(2026, 11, 21, 1, 0, tzinfo=UTC).timestamp()
    monkeypatch.setattr('companion_link.time.time', lambda: at)
    data = report(at=at)
    data['facts'].update(date=day, utc_offset_minutes=offset)
    store = module('records').Records(sqlite3.connect(':memory:'), clock=lambda: at)
    assert store.interaction_daily('pc', at, data['facts'])
    assert store.read('pc')['interaction_daily'][0]['utc_offset_minutes'] == offset
    journal = CommandJournal(tmp_path / 'offset.sqlite')
    journal.queue_report(data)
    assert journal.reports()[0]['facts']['date'] == day
    journal.close()


@pytest.mark.parametrize('offset', [True, -841, 841, 1.5, '0'])
def test_invalid_offset_rejected(offset, tmp_path):
    data = report()
    data['facts']['utc_offset_minutes'] = offset
    store = module('records').Records(sqlite3.connect(':memory:'))
    journal = CommandJournal(tmp_path / 'offset-invalid.sqlite')
    with pytest.raises(ValueError):
        store.interaction_daily('pc', data['observed_at'], data['facts'])
    with pytest.raises(ValueError):
        journal.queue_report(data)
    journal.close()


def test_offset_change_cannot_reset_same_day_counts(tmp_path, monkeypatch):
    at = datetime(2026, 11, 21, 12, 0, tzinfo=UTC).timestamp()
    monkeypatch.setattr('companion_link.time.time', lambda: at)
    store = module('records').Records(sqlite3.connect(':memory:'), clock=lambda: at)
    journal = CommandJournal(tmp_path / 'offset-monotonic.sqlite')
    for revision, count, offset in [(1, 4, 0), (2, 3, -480)]:
        data = report(revision, count, at)
        data['facts'].update(date='2026-11-21', utc_offset_minutes=offset)
        store.interaction_daily('pc', at, data['facts'])
        journal.queue_report(data)
    assert store.read('pc')['interaction_daily'][0]['counts']['click'] == 4
    assert journal.reports()[0]['facts']['counts']['click'] == 4
    journal.close()


def test_offset_schema_migration_defaults_existing_rows():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE interaction_daily(device TEXT,date TEXT,revision INTEGER,at REAL,counts TEXT,PRIMARY KEY(device,date))')
    data = report()
    import json
    db.execute('INSERT INTO interaction_daily VALUES(?,?,?,?,?)',
               ('pc', data['facts']['date'], 1, data['observed_at'], json.dumps(data['facts']['counts'])))
    store = module('records').Records(db)
    assert store.read('pc')['interaction_daily'][0]['utc_offset_minutes'] == 480
