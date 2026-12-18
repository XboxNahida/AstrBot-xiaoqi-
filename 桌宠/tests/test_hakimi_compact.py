"""紧凑设置与最近吐槽局部样式，全部离屏，不请求模型。"""
from PyQt6.QtWidgets import QApplication

from hakimi_style import ThemePainter
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from ui.interaction_dialog import InteractionDialog
from ui.settings_window import SettingsWindow


def test_recent_critique_inline_styles_and_original_restore(tmp_path):
    app = QApplication.instance() or QApplication(['compact-test'])
    window = InteractionDialog()
    painter = ThemePainter()
    original = {obj: obj.styleSheet() for obj in (window.card, window.quote_frame, window.input_reply, window.quote_label)}
    try:
        painter.apply(window, 'crystal', 58)
        assert 'qlineargradient' in window.card.styleSheet()
        assert 'rgba' in window.quote_frame.styleSheet()
        assert '#f7f6ff' in window.input_reply.styleSheet()
        assert '#eee8ff' in window.quote_label.styleSheet()
        window.open_for_critique('最近吐槽：这次只验证界面，不发送请求。', window.pos())
        app.processEvents()
        window.grab().save(str(tmp_path / '最近吐槽.png'))
        painter.apply(window, 'original', 58)
        assert all(obj.styleSheet() == value for obj, value in original.items())
    finally:
        window.close()


def test_settings_compact_size_preserves_bottom_controls(original_config, tmp_path):
    app = QApplication.instance() or QApplication(['compact-test'])
    window = SettingsWindow(is_dynamic=True)
    painter = ThemePainter()
    try:
        painter.apply(window, 'crystal', 58)
        window.show()
        app.processEvents()
        assert window.width() <= 640
        assert window.minimumWidth() == 520
        assert window.height() <= 600
        for button in (window.btn_manual_test, window.btn_check_update, window.btn_save, window.btn_hide):
            assert button.isVisible()
            point = button.mapTo(window, button.rect().bottomRight())
            assert window.rect().contains(point), button.text()
        window.grab().save(str(tmp_path / '紧凑设置.png'))
    finally:
        window.close()
