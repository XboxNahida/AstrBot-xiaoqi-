"""养成短句集成智能陪伴，使用假模型验证概率、共享计量与迟到隔离。"""
import threading
import time
from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication

from hakimi_dynamic import DynamicRemarks
from hakimi_interactions import InteractionStore
from tests.test_event_runtime import enable
from tests.test_original_extension import consume_startup_greeting
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414

APP = QApplication.instance() or QApplication(['dynamic-tests'])


def test_context_snapshot_is_readonly_and_owner_cleanup():
    from brain.prompts import get_system_prompt
    from hakimi_context import clear, publish, snapshot
    owner = object()
    care = {'hunger': 20, 'energy': 80, 'mood': 100, 'exp': 60,
            'equippedAccessories': {'head': 'halo'}}
    try:
        publish(owner, care, '刚吃完抹茶')
        snapshot()['hunger'] = 100
        prompt = get_system_prompt(custom_prompt='保留这个人格')
        assert prompt.startswith('保留这个人格')
        assert '饱食20' in prompt and '等级3' in prompt and '星轨圣环' in prompt
        assert '刚吃完抹茶' in prompt and care['hunger'] == 20
    finally:
        clear(owner)
    assert get_system_prompt(custom_prompt='保留这个人格') == '保留这个人格'


def setup_care(runtime, monkeypatch):
    consume_startup_greeting(runtime)
    smart = enable(runtime, monkeypatch)
    smart.cfg['event_settings'].update(dynamic_probability=False, completion_cooldown_seconds=0)
    smart.cfg['event_settings']['care_probabilities'] = dict.fromkeys(
        smart.cfg['event_settings']['care_probabilities'], 100)
    monkeypatch.setattr('smart_models.SmartModelClient.validate_configuration', lambda *args: None)
    def no_capture(**kwargs):
        raise AssertionError('养成事件不得截图')
    monkeypatch.setattr('smart_runtime.capture_screen_jpeg', no_capture)
    current, outputs, sources, calls = ['本地兜底'], [], [], []
    monkeypatch.setattr(smart, '_bubble_text', lambda: current[0])
    monkeypatch.setattr(runtime.controller, 'tag_reply', lambda text, source: sources.append(source))
    runtime.controller.critique_ready.connect(outputs.append)
    def model(info, image, kind):
        calls.append((info, image, kind, threading.current_thread()))
        return {'text': '一起庆祝吧喵', 'usage_known': True, 'total_tokens': 9}
    monkeypatch.setattr(smart, 'generate', model)
    return smart, current, outputs, sources, calls


def settle(smart):
    smart.worker.join(3)
    assert not smart.worker.is_alive()
    APP.processEvents()


def test_legacy_dynamic_settings_do_not_gate_integrated_probabilistic_request(smart_runtime, monkeypatch, tmp_path):
    smart, _current, outputs, sources, calls = setup_care(smart_runtime, monkeypatch)
    store = InteractionStore(tmp_path / 'interactions.json')
    store.update(dynamic_ai_enabled=False, dynamic_ai_budget=0, dynamic_ai_cooldown=3600)
    c = SimpleNamespace(store=store, theme=SimpleNamespace(controller=smart_runtime.controller, _busy=lambda: False))
    remarks = DynamicRemarks(c)
    assert remarks.request('egg', '本地兜底')
    assert not remarks.request('level', '升级')
    settle(smart)
    assert outputs == ['一起庆祝吧喵'] and sources == ['passive']
    assert calls[0][1:3] == (None, 'care')
    assert calls[0][3] is not threading.current_thread()
    assert smart.policy.ledger(time.time())['by_kind']['care'] == 1
    assert smart.policy.state['tokens'] == 9 and store.data['dynamic_ai_used'] == 0
    remarks.close()
    assert not remarks.request('egg', '关闭后不得触发')


@pytest.mark.parametrize('block', ['disabled', 'auto', 'dnd', 'zero_probability', 'budget', 'cooldown'])
def test_care_obeys_shared_switch_probability_budget_and_cooldown(smart_runtime, monkeypatch, block):
    smart, _current, outputs, _sources, calls = setup_care(smart_runtime, monkeypatch)
    if block == 'disabled':
        smart.cfg['enabled'] = False
    elif block == 'auto':
        smart.original.auto_mode = False
    elif block == 'dnd':
        smart.cfg['dnd_enabled'] = True
    elif block == 'zero_probability':
        smart.cfg['event_settings']['care_probabilities']['egg'] = 0
    elif block == 'budget':
        smart.policy.ledger(time.time())['success'] = smart.cfg['event_settings']['daily_limit']
    else:
        smart.cfg['event_settings']['completion_cooldown_seconds'] = 60
        smart.policy.state['critique_completed_at'] = time.time()
    assert not smart.request_care('egg', '本地兜底')
    assert not calls and not outputs and not smart.policy.state['calls']


def test_care_draws_once_with_existing_dynamic_probability(smart_runtime, monkeypatch):
    smart, _current, _outputs, _sources, calls = setup_care(smart_runtime, monkeypatch)
    smart.cfg['event_settings']['care_probabilities']['egg'] = 40
    draws = []
    monkeypatch.setattr(smart.policy, 'probability', lambda base, now: draws.append(base) or 25)
    monkeypatch.setattr('smart_runtime.random.random', lambda: .3)
    assert not smart.request_care('egg', '本地兜底')
    APP.processEvents()
    assert draws == [40] and not calls
    monkeypatch.setattr('smart_runtime.random.random', lambda: .2)
    assert smart.request_care('egg', '本地兜底')
    settle(smart)
    assert draws == [40, 40] and len(calls) == 1


@pytest.mark.parametrize('stale', ['bubble', 'user_epoch', 'settings', 'deadline', 'dnd'])
def test_care_late_reply_is_suppressed_but_usage_is_accounted(smart_runtime, monkeypatch, stale):
    smart, current, outputs, _sources, _calls = setup_care(smart_runtime, monkeypatch)
    assert smart.request_care('pomo', '专注完成')
    smart.worker.join(3)
    if stale == 'bubble':
        current[0] = '用户新对话'
    elif stale == 'user_epoch':
        smart.original.bridge.request_epoch += 1
        smart.original._is_analyzing = True
    elif stale == 'settings':
        smart.apply(smart.cfg)
    elif stale == 'deadline':
        now = time.time()
        monkeypatch.setattr('smart_runtime.time.time', lambda: now + 13)
    else:
        smart.cfg['dnd_enabled'] = True
    APP.processEvents()
    assert not outputs and smart.policy.state['tokens'] == 9
    assert smart.original._is_analyzing is (stale == 'user_epoch')


def test_care_failure_keeps_fallback_and_releases_shared_budget(smart_runtime, monkeypatch):
    from smart_models import SmartModelError
    smart, _current, outputs, _sources, _calls = setup_care(smart_runtime, monkeypatch)
    smart.cfg['event_settings']['daily_limit'] = 1
    def fail(*args):
        raise SmartModelError('离线', {'usage_known': True, 'total_tokens': 3})
    monkeypatch.setattr(smart, 'generate', fail)
    assert smart.request_care('level', '本地兜底')
    settle(smart)
    assert not outputs and smart.policy.state['tokens'] == 3
    assert smart.policy.ledger(time.time())['failed'] == 1
    assert smart.policy.budget(time.time(), 'care')[0]
