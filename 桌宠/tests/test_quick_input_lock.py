"""快捷锁定独立于已保存行为设置，提供无需模型的气泡反馈。"""
import copy
from types import SimpleNamespace

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QWidget

from pet_features.config import FeaturesStore
from pet_features.runtime import FeatureRuntime
from ui.features_settings import FeaturesSettingsPanel

APP = QApplication.instance() or QApplication([])


def test_quick_lock_passes_mouse_and_restores_behavior_with_bubbles(tmp_path):
    pet, window = QWidget(), QWidget()
    bubbles = []
    pet.show_critique = bubbles.append
    panel = FeaturesSettingsPanel(FeaturesStore(tmp_path / 'features.json'))
    controller = SimpleNamespace(pet=pet, settings_win=window, speaker=SimpleNamespace(config={}),
                                 smart=SimpleNamespace(blocked=lambda: False), _is_analyzing=False)
    runtime = FeatureRuntime(controller, panel, tmp_path)
    try:
        original = copy.deepcopy(runtime.cfg)
        pet.show()
        runtime.request('tools:toggle_input_lock')
        assert runtime.tools.quick_locked
        assert pet.windowFlags() & Qt.WindowType.WindowTransparentForInput
        assert runtime.interaction.blocked()
        assert '已锁定' in bubbles[-1] and '穿透' in bubbles[-1]
        runtime.apply(copy.deepcopy(original))
        assert pet.windowFlags() & Qt.WindowType.WindowTransparentForInput
        runtime.request('tools:toggle_input_lock')
        assert not runtime.tools.quick_locked
        assert not pet.windowFlags() & Qt.WindowType.WindowTransparentForInput
        assert not runtime.interaction.blocked()
        assert '已解锁' in bubbles[-1]
        assert runtime.cfg == original
        runtime.request('tools:toggle_input_lock')
        runtime.tools.rescue()
        assert not runtime.tools.quick_locked
        assert not pet.windowFlags() & Qt.WindowType.WindowTransparentForInput
    finally:
        runtime.close()
        for widget in (pet, panel, window):
            widget.hide()
