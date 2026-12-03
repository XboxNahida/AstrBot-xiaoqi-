"""旧云端只接收已有观察正文；测试使用临时账本，不联网或截图。"""
import sqlite3
import time
from types import SimpleNamespace

import pytest

from event_policy import EventPolicy
from original_bridge import OriginalCloudBridge
from smart_config import SmartSettingsStore
from smart_runtime import SmartCompanion
from tests.test_cloud_records import records
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414 -- 临时配置fixture
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414 -- 原装配离屏fixture


@pytest.fixture
def client(tmp_path):
    now = time.time()
    cfg = SmartSettingsStore.defaults()
    policy = EventPolicy(cfg, tmp_path / 'smart_state.json')
    policy.record_interaction('click', now)
    policy.record_interaction('click', now)
    policy.record_interaction('fling', now)
    sent = []
    link = SimpleNamespace(capabilities={'records'}, journal=SimpleNamespace(scope='paired-pc'),
                           report=lambda facts: sent.append(facts))
    bridge = SimpleNamespace(closed=False, config={'cloud': {'token': 'test-only'}}, link=link,
                             original=SimpleNamespace(smart=SimpleNamespace(cfg=cfg, policy=policy)),
                             _interaction_notes={})
    return bridge, sent, now


def observe(bridge, now, text='[confident] 继续加油'):
    OriginalCloudBridge.record_observation(bridge, {'title': '编辑器', 'text': text, 'observed_at': now})


def test_old_server_receives_date_version_and_cumulative_counts(client):
    bridge, sent, now = client
    observe(bridge, now)
    assert len(sent) == 1 and sent[0]['_record_type'] == 'observation'
    text = sent[0]['text']
    assert text.startswith('编辑器：继续加油')
    assert time.strftime('%Y-%m-%d') in text and '累计v3' in text
    assert all(part in text for part in ('点击2', '拖放0', '甩飞1', '弹射0', '同日取最新版本', '勿相加'))
    assert sent[0]['observed_at'] == now


def test_long_observation_preserves_tail_and_old_character_limit(client):
    bridge, sent, now = client
    observe(bridge, now, '正文' * 1000)
    assert len(sent[0]['text']) == 1000
    assert '勿相加' in sent[0]['text'] and '甩飞1' in sent[0]['text']


def test_unchanged_totals_are_not_repeated_and_changed_totals_return(client):
    bridge, sent, now = client
    observe(bridge, now)
    observe(bridge, now, '第二条')
    assert sent[1]['text'] == '编辑器：第二条'
    bridge.original.smart.policy.record_interaction('sling', now)
    observe(bridge, now, '第三条')
    assert '累计v4' in sent[2]['text'] and '弹射1' in sent[2]['text']


def test_queue_failure_does_not_lose_note_and_new_pairing_gets_snapshot(client):
    bridge, sent, now = client
    working_report = bridge.link.report
    def reject(_facts):
        raise OSError('模拟持久队列写入失败')
    bridge.link.report = reject
    with pytest.raises(OSError):
        observe(bridge, now)
    assert bridge._interaction_notes == {}
    bridge.link.report = working_report
    observe(bridge, now)
    bridge.link.journal.scope = 'new-pairing'
    observe(bridge, now)
    assert len(sent) == 2 and all('累计v3' in row['text'] for row in sent)


def test_late_previous_day_counts_are_piggybacked_on_next_log(client):
    bridge, sent, now = client
    observe(bridge, now)
    bridge.original.smart.policy.record_interaction('drag', now - 86400)
    observe(bridge, now, '次日的已有锐评')
    text = sent[1]['text']
    assert time.strftime('%Y-%m-%d', time.localtime(now - 86400)) in text
    assert '拖放1' in text and '点击2' not in text


@pytest.mark.parametrize('native', [False, True])
def test_switch_and_native_capability_keep_original_observation(client, native):
    bridge, sent, now = client
    if native:
        bridge.link.capabilities.add('interaction_daily')
    else:
        bridge.original.smart.cfg['event_settings']['sync_interactions'] = False
    observe(bridge, now)
    assert sent[0]['text'] == '编辑器：继续加油'


@pytest.mark.parametrize('blocked', ['closed', 'unpaired', 'scope', 'empty'])
def test_no_valid_original_log_means_no_statistics_only_upload(client, blocked):
    bridge, sent, now = client
    data = {'text': '正文', 'observed_at': now}
    if blocked == 'closed':
        bridge.closed = True
    elif blocked == 'unpaired':
        bridge.config['cloud']['token'] = ''
    elif blocked == 'scope':
        data['_scope'] = 'other-device'
    else:
        data['text'] = '  '
    OriginalCloudBridge.record_observation(bridge, data)
    assert sent == []


def test_legacy_server_never_gets_independent_daily_upload(client):
    bridge, sent, now = client
    runtime = SimpleNamespace(cfg=bridge.original.smart.cfg, original=SimpleNamespace(bridge=bridge),
                             policy=bridge.original.smart.policy, _last_prune=now, _last_sync=0,
                             _synced_interactions={})
    SmartCompanion._sync_interactions(runtime, now)
    assert sent == []
    bridge.link.capabilities.add('interaction_daily')
    SmartCompanion._sync_interactions(runtime, now + 16)
    assert len(sent) == 1 and sent[0]['_record_type'] == 'interaction_daily'


def test_same_text_protocol_retains_cloud_ttl_and_original_summary_threshold(client):
    bridge, sent, now = client
    observe(bridge, now)
    clock = [now]
    store = records(sqlite3.connect(':memory:'), lambda: clock[0])
    store.observation('pc', 'existing-log', now, sent[0]['text'])
    assert '点击2' in store.read('pc')['observations'][0]['text']
    assert store.summary_batch('pc') == []
    store.observation('pc', 'more-text', now, '字' * 1000)
    assert store.summary_batch('pc')
    clock[0] += 172801
    assert store.read('pc')['observations'] == []


def test_original_runtime_persists_legacy_note_in_existing_outbox(smart_runtime):
    bridge = smart_runtime.bridge
    bridge.config['cloud']['token'] = 'test-only-not-connected'
    bridge.link.capabilities = {'records'}
    smart_runtime.controller.smart.policy.record_interaction('sling', time.time())
    bridge.record_observation({'text': '离屏原装配测试', 'observed_at': time.time()})
    rows = bridge.link.journal.reports()
    assert len(rows) == 1 and rows[0]['facts']['_record_type'] == 'observation'
    assert '弹射1' in rows[0]['facts']['text'] and '勿相加' in rows[0]['facts']['text']
    assert not bridge.link.connected
