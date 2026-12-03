"""聊天气泡与角色同步穿透；保留内容、计时、位置和解锁后的交互。"""
import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QWidget

from pet_features.desktop_tools import DesktopTools
from ui.bubble_widget import SpeechBubble
from ui.dynamic_bubble_widget import DynamicSpeechBubble

APP = QApplication.instance() or QApplication([])


@pytest.mark.parametrize('bubble_type', [SpeechBubble, DynamicSpeechBubble])
@pytest.mark.parametrize('visible_before', [False, True])
@pytest.mark.parametrize('quick', [False, True])
def test_bubble_tracks_effective_passthrough_and_restores(bubble_type, visible_before, quick):
    pet = QWidget()
    pet.bubble = bubble_type()
    tools = DesktopTools(pet)
    cfg = {'enabled': not quick, 'mode': 'stationary', 'click_through': False}
    bubble = pet.bubble
    try:
        tools.apply(cfg)
        bubble.move(73, 91)
        if visible_before:
            bubble.show_text('已经显示的聊天内容')
        geometry = bubble.geometry()
        tools.quick_locked = quick
        tools.apply(dict(cfg, click_through=not quick))
        assert pet.windowFlags() & Qt.WindowType.WindowTransparentForInput
        assert bubble.windowFlags() & Qt.WindowType.WindowTransparentForInput
        assert bubble.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert bubble.isVisible() is visible_before
        assert bubble.geometry() == geometry
        if visible_before:
            assert bubble._full_text == '已经显示的聊天内容'
            assert bubble.hide_timer.isActive()
        bubble.show_text('上锁后新出现的聊天气泡')
        assert bubble.isVisible()
        assert bubble.windowFlags() & Qt.WindowType.WindowTransparentForInput
        tools.quick_locked = False
        tools.apply(cfg)
        assert not bubble.windowFlags() & Qt.WindowType.WindowTransparentForInput
        assert not bubble.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        assert bubble.isVisible()
        assert bubble._full_text == '上锁后新出现的聊天气泡'
        tools.quick_locked = True
        tools.apply(cfg)
        tools.rescue()
        assert not bubble.windowFlags() & Qt.WindowType.WindowTransparentForInput
    finally:
        tools.close()
        bubble.hide_bubble()
        pet.close()
