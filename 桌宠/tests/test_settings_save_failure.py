"""失败不能通知运行时应用配置，或给出清空/保存成功提示。"""
from unittest.mock import Mock

import pytest
from PyQt6.QtWidgets import QApplication, QMessageBox

from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414
from ui.settings_window import SettingsWindow

_APP = QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def isolated_log(tmp_path, monkeypatch):
    import log_manager
    monkeypatch.setattr(log_manager.LogManager, '_instance', None)
    monkeypatch.setattr(log_manager, 'LOG_FILE', str(tmp_path / 'test.log'))


def test_settings_save_failure_does_not_apply_or_report_success(original_config, monkeypatch):
    window = SettingsWindow()
    warnings, successes, applied = [], [], []
    monkeypatch.setattr(window.speech_panel, 'save_settings', lambda: None)
    monkeypatch.setattr(window.config_mgr, 'save', lambda _: False)
    monkeypatch.setattr(window.config_mgr, 'last_save_error', '配置保存失败，原文件已保留。', raising=False)
    autostart = Mock()
    monkeypatch.setattr(window.config_mgr, 'set_autostart', autostart)
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args: warnings.append(args[2]))
    monkeypatch.setattr(QMessageBox, 'information', lambda *args: successes.append(args[2]))
    window.settings_applied.connect(lambda: applied.append(True))
    try:
        window.save_and_apply()
        assert warnings and '保存失败' in warnings[0]
        assert successes == [] and applied == []
        autostart.assert_not_called()
    finally:
        window.close()


def test_clear_memory_failure_does_not_report_success(original_config, monkeypatch):
    from brain.context_memory import ContextMemoryManager
    window = SettingsWindow()
    manager = ContextMemoryManager()
    monkeypatch.setattr(manager, 'clear', lambda: False)
    monkeypatch.setattr(manager, 'last_save_error', '记忆保存失败，原文件已保留。', raising=False)
    monkeypatch.setattr(QMessageBox, 'question', lambda *args: QMessageBox.StandardButton.Yes)
    warnings, successes = [], []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args: warnings.append(args[2]))
    monkeypatch.setattr(QMessageBox, 'information', lambda *args: successes.append(args[2]))
    try:
        window._clear_memory()
        assert warnings and '保存失败' in warnings[0]
        assert successes == []
    finally:
        window.close()


@pytest.mark.parametrize('method, attribute', [('toggle_auto', 'auto_mode'), ('toggle_tts', 'enabled')])
def test_immediate_toggle_failure_keeps_running_state(smart_runtime, monkeypatch, method, attribute):
    controller = smart_runtime.controller
    target = controller.speaker if method == 'toggle_tts' else controller
    before = getattr(target, attribute)
    monkeypatch.setattr(controller.config_mgr, 'save', lambda _: False)
    monkeypatch.setattr(controller.config_mgr, 'last_save_error', '配置保存失败，原文件已保留。')
    bubbles = []
    monkeypatch.setattr(controller.pet, 'show_critique', bubbles.append)
    getattr(controller, method)()
    assert getattr(target, attribute) == before
    assert bubbles and '保存失败' in bubbles[-1]


def test_random_action_save_failure_does_not_apply(original_config, monkeypatch):
    from ui.action_settings import ActionLibraryPanel
    panel = ActionLibraryPanel()
    changes = []
    panel.random_settings_changed.connect(lambda *args: changes.append(args))
    monkeypatch.setattr(panel.config_mgr, 'save', lambda _: False)
    monkeypatch.setattr(panel.config_mgr, 'last_save_error', '配置保存失败，原文件已保留。')
    try:
        panel.random_enabled_check.setChecked(False)
        assert changes == []
        assert panel.random_enabled_check.isChecked()
        assert '保存失败' in panel.status_label.text()
    finally:
        panel.close()
