"""新版在真实原版装配中接通，全部离屏及模拟模型。"""
import copy
import time

import pytest
from PyQt6.QtWidgets import QApplication

from tests.test_original_extension import original_config as original_config  # noqa: PLC0414 -- pytest复用隔离配置fixture
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414 -- pytest复用离屏装配fixture

APP = QApplication.instance() or QApplication([])


def enable(runtime, monkeypatch):
    smart = runtime.controller.smart
    monkeypatch.setattr(smart.watcher, 'start', lambda: False)
    cfg = copy.deepcopy(smart.cfg)
    cfg.update(enabled=True, strategy='events', meeting_enabled=False)
    smart.apply(cfg)
    runtime.controller.auto_mode = True
    runtime.controller.monitor_timer.stop()
    smart.timer.stop()
    return smart


def test_mouse_gesture_reaches_daily_counter_and_never_uses_local_text(smart_runtime, monkeypatch):
    smart = enable(smart_runtime, monkeypatch)
    physics = smart_runtime.controller.features.interaction
    assert hasattr(physics, 'interacted'), '物理手势尚未接到智能计数'
    physics.interacted.emit('fling')
    report = smart.policy.interaction_reports(time.time())[-1]
    assert report['counts']['fling'] == 1


def test_failure_releases_budget_and_empty_success_is_not_counted(smart_runtime, monkeypatch):
    smart = enable(smart_runtime, monkeypatch)
    monkeypatch.setattr('smart_runtime.capture_screen_jpeg', lambda **kwargs: (b'jpeg', 'YWJj'))
    monkeypatch.setattr('smart_models.SmartModelClient.validate_configuration', lambda *args: None)
    monkeypatch.setattr(smart, 'generate', lambda *args: {'text': '   ', 'usage_known': True, 'total_tokens': 8})
    smart.cfg['event_settings']['daily_limit'] = 1
    assert smart.request({'title': '测试', 'process': 'editor.exe'}, 'manual')
    smart.worker.join(timeout=3)
    APP.processEvents()
    assert smart.policy.ledger(time.time())['success'] == 0
    assert smart.policy.ledger(time.time())['failed'] == 1
    assert smart.policy.budget(time.time())[0]


def test_event_poll_idle_once_and_no_fixed_icebreaker(smart_runtime, monkeypatch):
    smart = enable(smart_runtime, monkeypatch)
    smart.cfg['icebreaker_enabled'] = True
    smart.last_interaction = 0
    info = {'title': '桌面', 'process': 'explorer.exe', 'scene': 'desktop', 'is_idle': True,
            'idle_seconds': 400, 'idle_known': True, 'desktop_available': True}
    monkeypatch.setattr(smart, '_perceive', lambda now: info)
    calls = []
    monkeypatch.setattr(smart, 'request', lambda info, kind: calls.append(kind) or True)
    smart.poll()
    smart.poll()
    assert calls == ['idle']
    smart.policy.note_user_activity(time.time())
    info.update(is_idle=False, idle_seconds=0)
    smart.poll()
    assert calls == ['idle']


def test_same_event_probability_is_not_repeated(smart_runtime, monkeypatch):
    smart = enable(smart_runtime, monkeypatch)
    info = {'title': '新任务', 'process': 'editor.exe', 'scene': 'work', 'is_idle': False,
            'idle_seconds': 0, 'event_id': 'same-task', 'event_level': 'ordinary', 'desktop_available': True}
    monkeypatch.setattr(smart, '_perceive', lambda now: info)
    draws = []
    monkeypatch.setattr('smart_runtime.random.random', lambda: draws.append(1) or .99)
    smart.poll()
    smart.poll()
    assert draws == [1]


def test_critique_has_required_programs_and_duration_even_if_optional_context_off(monkeypatch):
    from tests.test_smart_models import setup_client
    client, calls, _response, _memory = setup_client(monkeypatch, context_enabled=False)
    client.generate({'scene': 'work', 'title': '项目', 'process': 'editor.exe',
                     'foreground_programs': [{'process': 'editor.exe', 'title': '项目'},
                                             {'process': 'terminal.exe', 'title': '测试结果'}],
                     'window_observed_seconds': 600, 'foreground_seconds': 120}, 'YWJj', 'manual')
    prompt = calls[0][1]['json']['messages'][1]['content'][0]['text']
    assert 'terminal.exe' in prompt and '至少600秒' in prompt and '连续前台120秒' in prompt


def test_interaction_request_cannot_double_with_five_click_manual(smart_runtime, monkeypatch):
    smart = enable(smart_runtime, monkeypatch)
    monkeypatch.setattr(smart, 'request', lambda *args: True)
    now = time.time()
    for i in range(4):
        smart.policy.record_interaction('click', now + i * .01)
    smart.request_manual()
    smart.handle_interaction('click')
    assert smart.policy.take_interaction(now + 2) is None


def test_disabled_smart_legacy_auto_cannot_bypass_success_budget(smart_runtime, monkeypatch):
    smart = smart_runtime.controller.smart
    smart.cfg['enabled'] = False
    smart.cfg['event_settings']['daily_limit'] = 1
    now = time.time()
    identity = smart.policy.reserve({}, now, kind='manual')
    smart.policy.complete({'text': '完成', 'usage_known': True}, True, now, reservation=identity)
    calls = []
    monkeypatch.setattr(smart_runtime.controller.engine, 'request_handler', lambda *args: calls.append(1) or '回复')
    import pytest
    with pytest.raises(ValueError, match='额度'):
        smart_runtime.controller.engine.generate_critique('work', '任务', 'editor.exe', 'YWJj')
    assert calls == []


def test_gamepad_returns_from_idle_lock(tmp_path):
    from event_perception import EventPerception
    from event_policy import EventPolicy
    from smart_config import SmartSettingsStore
    p = EventPolicy(SmartSettingsStore.defaults(), tmp_path / 'state.json')
    perception = EventPerception(window_identity=lambda hwnd: (True, 1))
    raw = {'hwnd': 1, 'title': '桌面', 'process': 'explorer.exe', 'scene': 'desktop'}
    info = perception.observe(raw, 1000, idle_seconds=400)
    info['idle_seconds'] = 400
    assert p.idle_candidate(info, 1000)
    info = perception.observe(raw, 1001, idle_seconds=401, gamepad_active=True)
    info['idle_seconds'] = 401
    p.idle_candidate(info, 1001)
    assert not p.idle_active


def test_request_context_enriches_known_window_in_old_mode(smart_runtime, monkeypatch):
    smart = smart_runtime.controller.smart
    smart.cfg.update(enabled=True, strategy='legacy')
    raw = {'hwnd': 1, 'title': '任务', 'process': 'editor.exe', 'scene': 'work'}
    smart.perception._identity = lambda hwnd: (True, 1)
    monkeypatch.setattr('smart_runtime.get_foreground_window_info', lambda: raw)
    monkeypatch.setattr('smart_runtime.capture_screen_jpeg', lambda **kwargs: (b'jpeg', 'YWJj'))
    monkeypatch.setattr('smart_models.SmartModelClient.validate_configuration', lambda *args: None)
    snapshots = []
    monkeypatch.setattr(smart, 'generate', lambda info, *args: snapshots.append(info) or {'text': '回复'})
    assert smart.request(raw, 'passive')
    smart.worker.join(timeout=3)
    APP.processEvents()
    assert snapshots[0]['window_observed_seconds'] is not None
    assert snapshots[0]['foreground_programs'][0]['process'] == 'editor.exe'


@pytest.mark.parametrize('strategy', ['legacy', 'events'])
def test_disabled_manual_keeps_original_channel_and_records_once(smart_runtime, monkeypatch, strategy):
    smart = smart_runtime.controller.smart
    smart.cfg.update(enabled=False, strategy=strategy)
    engine = smart_runtime.controller.engine
    engine.request_handler = lambda *args: '原通道成功'
    def reject_new_transport(*args, **kwargs):
        raise ValueError('关闭智能时必须沿用原通道，测试禁止外部请求')
    monkeypatch.setattr('smart_models.SmartModelClient.generate', reject_new_transport)
    memory, observations = [], []
    monkeypatch.setattr(engine.context_memory, 'record_critique', lambda *args, **kwargs: memory.append(1))
    engine.observation_callback = observations.append
    monkeypatch.setattr(smart_runtime.bridge, 'record_observation', observations.append)
    monkeypatch.setattr('smart_runtime.capture_screen_jpeg', lambda **kwargs: (b'jpeg', 'YWJj'))
    assert smart.request({'scene': 'work', 'title': '任务', 'process': 'editor.exe'}, 'manual')
    smart.worker.join(timeout=3)
    APP.processEvents()
    assert len(memory) == 1 and len(observations) == 1


def test_busy_and_cooldown_keep_only_latest_valid_event(smart_runtime, monkeypatch):
    smart = enable(smart_runtime, monkeypatch)
    now = time.time()
    current = {'title': '甲', 'process': 'editor.exe', 'scene': 'work', 'event_id': 'A',
               'desktop_available': True, 'idle_seconds': 0}
    monkeypatch.setattr(smart, '_perceive', lambda now: dict(current))
    monkeypatch.setattr('smart_runtime.random.random', lambda: 0)
    calls = []
    monkeypatch.setattr(smart, 'request', lambda info, kind: calls.append(info['title']) or True)
    token = smart.policy.reserve({}, now, kind='manual')
    smart._poll_events(now + 1)
    current.update(title='乙', event_id='B')
    smart._poll_events(now + 2)
    smart.policy.complete({'usage_known': True}, False, now + 3, reservation=token)
    current['event_id'] = None
    smart._poll_events(now + 7)
    assert calls == []
    smart._poll_events(now + 8)
    smart._poll_events(now + 9)
    assert calls == ['乙']


def test_failed_backoff_and_old_limits_do_not_block_new_candidates(smart_runtime, monkeypatch):
    smart = enable(smart_runtime, monkeypatch)
    now = time.time()
    smart.policy.failed_at = now
    smart.policy.last_call = now
    smart.cfg.update(backoff_enabled=True, backoff_minutes=15,
                     cooldown_enabled=True, cooldown_seconds=900, debounce_seconds=600)
    current = {'title': '任务', 'process': 'editor.exe', 'scene': 'work', 'event_id': 'new',
               'desktop_available': True, 'idle_seconds': 0}
    monkeypatch.setattr(smart, '_perceive', lambda now: current)
    monkeypatch.setattr('smart_runtime.random.random', lambda: 0)
    calls = []
    monkeypatch.setattr(smart, 'request', lambda info, kind: calls.append(kind) or True)
    smart._poll_events(now + 1)
    assert calls == ['passive']


def test_manual_cooldown_rejects_before_screenshot(smart_runtime, monkeypatch):
    smart = enable(smart_runtime, monkeypatch)
    now = time.time()
    token = smart.policy.reserve({}, now, kind='passive')
    smart.policy.complete({'usage_known': True}, True, now, reservation=token)
    captures, shown = [], []
    monkeypatch.setattr('smart_runtime.capture_screen_jpeg', lambda **kw: captures.append(1))
    monkeypatch.setattr(smart.original.pet, 'show_critique', shown.append)
    assert not smart.request_manual()
    assert captures == []
    assert any('冷却' in msg for msg in shown)


def test_same_window_activity_reaches_request(smart_runtime, monkeypatch):
    smart = enable(smart_runtime, monkeypatch)
    smart.cfg['event_settings'].update(activity_samples=2, activity_probability=100)
    current = {'title': '任务', 'process': 'editor.exe', 'scene': 'work',
               'input_changed': True, 'desktop_available': True, 'idle_seconds': 0}
    monkeypatch.setattr(smart, '_perceive', lambda now: dict(current))
    monkeypatch.setattr('smart_runtime.random.random', lambda: 0)
    calls = []
    monkeypatch.setattr(smart, 'request', lambda info, kind: calls.append(info['event_reason']) or True)
    now = time.time()
    smart._poll_events(now)
    smart._poll_events(now + 1)
    assert len(calls) == 1 and '活动' in calls[0]


def test_dnd_does_not_replay_pending_event_after_unblock(smart_runtime, monkeypatch):
    smart = enable(smart_runtime, monkeypatch)
    current = {'title': '任务', 'process': 'editor.exe', 'scene': 'work', 'event_id': 'new',
               'desktop_available': True, 'idle_seconds': 0}
    monkeypatch.setattr(smart, '_perceive', lambda now: dict(current))
    smart.original._is_analyzing = True
    smart._poll_events(time.time())
    smart.cfg['dnd_enabled'] = True
    current['event_id'] = None
    smart._poll_events(time.time())
    smart.cfg['dnd_enabled'] = False
    smart.original._is_analyzing = False
    calls = []
    monkeypatch.setattr(smart, 'request', lambda *args: calls.append(1))
    smart._poll_events(time.time())
    assert calls == []


def test_pending_passive_is_discarded_if_window_no_longer_valid(smart_runtime, monkeypatch):
    smart = enable(smart_runtime, monkeypatch)
    current = {'title': '任务', 'process': 'editor.exe', 'scene': 'work', 'event_id': 'new',
               'desktop_available': True, 'window_valid': True, 'idle_seconds': 0}
    monkeypatch.setattr(smart, '_perceive', lambda now: dict(current))
    monkeypatch.setattr('smart_runtime.random.random', lambda: 0)
    smart.original._is_analyzing = True
    smart._poll_events(time.time())
    current.update(event_id=None, window_valid=False)
    smart.original._is_analyzing = False
    calls = []
    monkeypatch.setattr(smart, 'request', lambda *args: calls.append(1))
    smart._poll_events(time.time())
    assert calls == []


def test_saving_settings_cannot_reset_inflight_or_finished_cooldown(smart_runtime, monkeypatch):
    smart = enable(smart_runtime, monkeypatch)
    now = time.time()
    token = smart.policy.reserve({}, now, kind='manual')
    smart.apply(copy.deepcopy(smart.cfg))
    assert not smart.policy.request_gate(now + 1)[0]
    smart.policy.complete({'usage_known': True}, True, now + 2, reservation=token)
    smart.apply(copy.deepcopy(smart.cfg))
    assert not smart.policy.request_gate(now + 6.99)[0]
    assert smart.policy.request_gate(now + 7)[0]
