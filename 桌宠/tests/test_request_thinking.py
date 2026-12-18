"""思考循环与滚轮回归；仅离屏事件，不访问真实网络或鼠标。"""
import copy
import threading
import time

import pytest
from PyQt6.QtWidgets import QApplication

from tests.test_dynamic_actions import finish_current_cycle
from tests.test_dynamic_actions import pet as pet  # noqa: PLC0414 -- 复用离屏角色fixture。
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_settings_layout import send_wheel
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414

APP = QApplication.instance() or QApplication([])


@pytest.mark.parametrize('after_request', [False, True])
def test_curious_reply_finishes_animation_instead_of_looking_like_pending_request(pet, after_request):
    if after_request:
        pet.set_request_thinking(True)
        pet.set_request_thinking(False)
    pet.set_emotion('curious')
    assert not pet._thinking_active and not pet._request_thinking_active
    finish_current_cycle(pet)
    assert pet.current_action_key == 'idle'


def test_curious_feedback_during_request_keeps_waiting_until_request_finishes(pet):
    pet.set_request_thinking(True)
    pet.set_emotion('curious')
    for _ in range(2):
        finish_current_cycle(pet)
        assert pet.current_action_key == 'thinking' and pet._thinking_active
    pet.set_request_thinking(False)
    assert pet.current_action_key == 'idle'


def test_thinking_loops_and_cannot_be_overwritten_by_feedback_or_single_preview(pet):
    pet.set_thinking(True)
    pet.trigger_happy_reaction()
    assert pet.current_action_key == 'thinking'
    assert not pet.play_action('happy')
    pet.set_emotion('shocked')
    assert pet.current_action_key == 'thinking'
    pet.play_action('thinking', loop=False)
    for _ in range(3):
        finish_current_cycle(pet)
        assert pet.current_action_key == 'thinking' and pet.current_frame < pet.actions['thinking']['count']
    pet.set_thinking(False)
    assert pet.current_action_key == 'idle'
    assert pet.play_action('happy')


def test_owned_thinking_survives_unrelated_reply_until_owner_finishes(pet):
    pet.set_request_thinking(True)
    pet.set_thinking(False)  # 启动问候、云端通知等旧回复不能结束当前请求。
    pet.set_emotion('confident')
    assert pet._thinking_active and pet.current_action_key == 'thinking'
    pet.set_request_thinking(False)
    assert not pet._thinking_active and pet.current_action_key == 'idle'


def test_random_pool_excludes_thinking_and_resource_aliases_but_keeps_manual_preview(pet, monkeypatch):
    thinking = dict(pet.actions['thinking'])
    pet.actions['same-resource'] = dict(thinking, id='另一个名称')
    pet.actions['same-id'] = dict(thinking, path='另一个文件.webp')
    seen = []

    def choose(keys):
        assert not {'thinking', 'same-resource', 'same-id'}.intersection(keys)
        seen.append(list(keys))
        return keys[0]

    monkeypatch.setattr('ui.dynamic_pet_widget.random.choice', choose)
    pet.show()
    pet._next_random_at = 0
    pet._maybe_play_random()
    assert seen and pet.current_action_key != 'thinking'
    assert pet.play_action('thinking', loop=True)
    assert pet.current_action_key == 'thinking'
    pet.set_thinking(True)
    finish_current_cycle(pet)
    assert pet.current_action_key == 'thinking'


def test_desktop_run_still_temporarily_owns_movement_and_returns_to_thinking(pet):
    pet.set_thinking(True)
    pet.begin_desktop_move(100)
    assert pet.current_action_key == 'gemini:原地左转奔跑'
    pet.end_desktop_move()
    assert pet.current_action_key == 'thinking'


def test_wheel_never_cycles_pet_actions_but_explicit_cycle_still_works(smart_runtime, monkeypatch):
    pet = smart_runtime.pet
    calls = []
    monkeypatch.setattr(pet, 'cycle_next_outfit', lambda: calls.append(1))
    send_wheel(pet)
    assert calls == []
    pet.cycle_next_outfit()
    assert calls == [1]


def test_save_during_original_chat_does_not_leave_request_owned_thinking(smart_runtime, monkeypatch):
    if smart_runtime.controller.client_mode != 'dynamic':
        return
    smart = smart_runtime.controller.smart
    monkeypatch.setattr(smart.watcher, 'start', lambda: False)
    smart.original._is_analyzing = True
    smart.original.pet.set_thinking(True)
    smart.apply(copy.deepcopy(smart.cfg))
    assert smart.original.pet._thinking_active
    smart.original._is_analyzing = False
    smart.original.pet.set_thinking(False)
    assert not smart.original.pet._thinking_active


@pytest.mark.parametrize('worker_finished', [False, True])
def test_discarded_original_reply_after_save_releases_waiting_animation(smart_runtime, monkeypatch, worker_finished):
    if smart_runtime.controller.client_mode != 'dynamic':
        return
    from PyQt6.QtTest import QTest

    from tests.test_original_extension import consume_startup_greeting

    consume_startup_greeting(smart_runtime)
    controller = smart_runtime.controller
    smart = controller.smart
    monkeypatch.setattr(smart.watcher, 'start', lambda: False)
    old_generation = smart.generation
    controller._is_analyzing = True
    controller.pet.set_thinking(True)
    smart.apply(copy.deepcopy(smart.cfg))
    smart.timer.stop()
    text = '[curious] 保存设置前的旧回复'
    controller.tag_reply(text, 'user', old_generation)
    controller._is_analyzing = not worker_finished
    controller._on_critique_ready(text)
    if not worker_finished:
        assert controller.pet._thinking_active
        controller._is_analyzing = False
        deadline = time.monotonic() + 2
        while controller.pet._thinking_active and time.monotonic() < deadline:
            QTest.qWait(10)
    assert not controller.pet._thinking_active
    assert controller.pet.current_action_key == 'idle'


def test_delayed_discard_cleanup_cannot_release_next_request(smart_runtime, monkeypatch):
    if smart_runtime.controller.client_mode != 'dynamic':
        return
    from PyQt6.QtTest import QTest
    controller = smart_runtime.controller
    smart = controller.smart
    monkeypatch.setattr(smart.watcher, 'start', lambda: False)
    old_generation = smart.generation
    controller._is_analyzing = True
    controller.pet.set_thinking(True)
    smart.apply(copy.deepcopy(smart.cfg))
    smart.timer.stop()
    text = '[curious] 旧回复'
    controller.tag_reply(text, 'user', old_generation)
    controller._on_critique_ready(text)
    controller.bridge.request_epoch += 1
    controller.pet.set_request_thinking(True)
    QTest.qWait(60)
    assert controller.pet._thinking_active and controller.pet._request_thinking_active
    controller._is_analyzing = False
    controller.pet.set_request_thinking(False)


@pytest.mark.parametrize('failure', [False, True])
def test_request_starts_thinking_before_network_and_releases_on_complete_even_after_save(smart_runtime, monkeypatch, failure):
    smart = smart_runtime.controller.smart
    if smart_runtime.controller.client_mode != 'dynamic':
        return
    started, release = threading.Event(), threading.Event()
    monkeypatch.setattr('smart_models.SmartModelClient.validate_configuration', lambda *args: None)
    monkeypatch.setattr('smart_runtime.capture_screen_jpeg', lambda **kw: (b'jpeg', 'YWJj'))
    monkeypatch.setattr(smart.watcher, 'start', lambda: False)
    cfg = copy.deepcopy(smart.cfg)
    cfg.update(enabled=True, meeting_enabled=False)
    smart.apply(cfg)
    smart.timer.stop()

    def generate(*args):
        assert smart_runtime.pet.current_action_key == 'thinking'
        started.set()
        assert release.wait(3)
        if failure:
            raise ValueError('模拟网络超时')
        return {'text': '回复完成', 'usage_known': True}

    monkeypatch.setattr(smart, 'generate', generate)
    try:
        assert smart.request({'title': '测试', 'process': 'editor.exe'}, 'manual')
        assert started.wait(1)
        smart.apply(copy.deepcopy(smart.cfg))
        smart.timer.stop()
        smart_runtime.pet.set_thinking(False)
        smart_runtime.pet.trigger_happy_reaction()
        assert smart_runtime.pet._thinking_active
        assert smart_runtime.pet.current_action_key == 'thinking'
    finally:
        release.set()
        if smart.worker:
            smart.worker.join(timeout=3)
        APP.processEvents()
    assert not smart_runtime.pet._thinking_active
    assert smart.policy.request_gate(time.time())[0] is False
