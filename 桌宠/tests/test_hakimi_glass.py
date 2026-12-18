"""玻璃装饰与原生圆角属性替身验证；全部窗口离屏，不操作用户桌面。"""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QMainWindow, QPushButton, QVBoxLayout, QWidget

from hakimi_glass import GlassWindow, native_blur


def test_glass_keeps_antialiased_bubble_without_jagged_mask_or_square_blur():
    from PyQt6.QtCore import QPoint

    from hakimi_glass import clip_shape
    from ui.bubble_widget import SpeechBubble
    from ui.dynamic_bubble_widget import DynamicSpeechBubble
    app = QApplication.instance() or QApplication([])
    for cls in (SpeechBubble, DynamicSpeechBubble):
        window = cls()
        glass = GlassWindow(window)
        try:
            window.resize(360, 140)
            window.show()
            app.processEvents()
            glass.set_enabled(True)
            app.processEvents()
            shape = clip_shape(window)
            rect = window.card.geometry()
            assert not shape.contains(QPoint(0, 0))
            assert shape.contains(rect.center())
            assert not shape.contains(QPoint(rect.center().x(), rect.bottom() + 4))
            # 气泡使用逐像素透明抗锯齿，绝不设置粗糙 SetWindowRgn 或 DWM 矩形模糊。
            assert window.mask().isEmpty()
            assert not glass.native_active
            assert window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            glass.set_enabled(False)
            assert window.mask().isEmpty()
        finally:
            window.close()


def test_glass_frame_restore_and_resize_without_changing_content(monkeypatch):
    app = QApplication.instance() or QApplication([])
    calls = []
    monkeypatch.setattr('hakimi_glass.native_blur', lambda *args: calls.append(args) or True)
    window = QMainWindow()
    central = QWidget()
    window.setCentralWidget(central)
    layout = QVBoxLayout(central)
    original = QPushButton('原有功能')
    layout.addWidget(original)
    flags = window.windowFlags()
    glass = GlassWindow(window)
    try:
        glass.set_enabled(True)
        assert not window.isVisible()  # 应用主题不能把收起的设置窗弹出来。
        window.show()
        app.processEvents()
        assert window.windowFlags() & Qt.WindowType.FramelessWindowHint
        assert glass.native_active and calls[-1][1] is True
        assert layout.indexOf(original) == 1 and original.isVisible()
        assert len(glass.edges) == 8 and all(edge.isVisible() for edge in glass.edges)
        window.resize(900, 700)
        app.processEvents()
        assert glass.edges[1].x() == 893
        glass.set_enabled(False)
        app.processEvents()
        assert window.windowFlags() == flags and window.isVisible()
        assert not window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        assert not glass.title.isVisible() and not any(edge.isVisible() for edge in glass.edges)
        assert original.isVisible() and any(not enabled for _, enabled in calls)
    finally:
        window.close()


def test_glass_keeps_bubble_mouse_passthrough_and_offscreen_has_no_native_effect():
    app = QApplication.instance() or QApplication([])
    window = QWidget(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                     | Qt.WindowType.WindowTransparentForInput)
    window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    before = window.windowFlags()
    glass = GlassWindow(window)
    try:
        glass.set_enabled(True)
        window.show()
        app.processEvents()
        assert not native_blur(int(window.winId()), True)
        assert not glass.native_active and window.windowFlags() == before
        glass.set_enabled(False)
        assert window.windowFlags() == before
        assert window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    finally:
        window.close()


def test_native_blur_uses_dwm_round_corners_and_handles_unsupported_system(monkeypatch):
    import ctypes
    from types import SimpleNamespace

    import hakimi_glass
    calls = []

    def fake_dwm(handle, attr, pref_ptr, size):
        pref = ctypes.cast(pref_ptr, ctypes.POINTER(ctypes.c_int))[0]
        calls.append((handle.value, attr.value, pref))
        return 0

    monkeypatch.setattr(hakimi_glass.sys, 'platform', 'win32')
    monkeypatch.setattr(hakimi_glass.QApplication, 'platformName', lambda: 'windows')
    monkeypatch.setattr(ctypes, 'WinDLL', lambda *args, **kwargs:
                        SimpleNamespace(DwmSetWindowAttribute=fake_dwm))
    assert native_blur(123, True) and native_blur(123, False)
    assert calls == [(123, 33, 2), (123, 33, 0)]
    monkeypatch.setattr(ctypes, 'WinDLL', lambda *args, **kwargs: SimpleNamespace())
    assert not native_blur(123, True)
