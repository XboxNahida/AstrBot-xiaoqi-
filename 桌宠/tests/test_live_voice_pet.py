"""双桌宠气泡与动作离屏回归，不改变物理、穿透与配置。"""
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414


def test_stream_immediate_and_preserves_input_flags_and_physics(smart_runtime):
    from PyQt6.QtCore import Qt

    from live_voice.pet_view import LivePetView
    pet = smart_runtime.pet
    view = LivePetView(pet)
    flags = pet.bubble.windowFlags()
    pet.feature_motion_active = True
    original_action = getattr(pet, 'current_action_key', None)
    old_random = getattr(pet, 'random_actions_enabled', None)
    view.begin()
    view.set_state('思考中')
    assert pet.feature_motion_active
    assert getattr(pet, 'current_action_key', None) == original_action
    view.show('第一段')
    view.show('第一段加上后续')
    assert pet.bubble.label.text() == '第一段加上后续'
    assert not pet.bubble.type_timer.isActive()
    assert pet.bubble.windowFlags() == flags
    pet.bubble.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
    view.show('锁定后继续回复')
    assert pet.bubble.windowFlags() & Qt.WindowType.WindowTransparentForInput
    view.clear()
    assert not pet.bubble.isVisible() and not pet.bubble._full_text
    pet.feature_motion_active = False
    view.end()
    assert getattr(pet, 'random_actions_enabled', None) == old_random


def test_live_state_actions_restore_idle_without_permanent_thinking_lock(smart_runtime):
    from live_voice.pet_view import LivePetView
    pet = smart_runtime.pet
    view = LivePetView(pet)
    view.begin()
    view.set_state('思考中')
    if hasattr(pet, 'play_action'):
        assert pet.current_action_key == 'thinking'
        assert not pet._thinking_active  # 不阻止拖拽/悬挂动作切换。
        assert not pet.random_actions_enabled
    view.set_state('说话中')
    view.set_state('聆听中')
    view.end()
    if hasattr(pet, 'play_action'):
        assert pet.current_action_key == 'idle' and not pet._thinking_active
