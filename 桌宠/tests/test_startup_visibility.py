"""设置启动时可收起，桌宠和手动唤回不受影响。"""
from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication, QWidget

from tests.test_original_extension import original_config as original_config  # noqa: PLC0414


@pytest.fixture(autouse=True)
def isolated_log(tmp_path, monkeypatch):
    import log_manager
    monkeypatch.setattr(log_manager.LogManager, '_instance', None)
    monkeypatch.setattr(log_manager, 'LOG_FILE', str(tmp_path / 'test.log'))


def test_existing_configuration_keeps_visible_startup_default():
    from config_manager import DEFAULT_CONFIG
    assert DEFAULT_CONFIG['start_minimized'] is False


@pytest.mark.parametrize('hidden', [False, True])
def test_startup_keeps_pet_visible_and_settings_can_be_reopened(hidden):
    from original_main import apply_startup_visibility

    app = QApplication.instance() or QApplication([])
    class Settings(QWidget):
        def open_window(self):
            self.showNormal()
    pet, window = QWidget(), Settings()
    runtime = SimpleNamespace(pet=pet, window=window)
    try:
        apply_startup_visibility(runtime, hidden)
        app.processEvents()
        assert pet.isVisible()
        assert window.isVisible() is (not hidden)
        window.open_window()
        app.processEvents()
        assert window.isVisible()
    finally:
        pet.close()
        window.close()


@pytest.mark.parametrize('hidden', [False, True])
def test_settings_persists_startup_visibility_and_keeps_autostart_independent(original_config, monkeypatch, hidden):
    from PyQt6.QtWidgets import QMessageBox
    from ui.settings_window import SettingsWindow

    app = QApplication.instance() or QApplication([])
    window = SettingsWindow()
    autostart = []
    monkeypatch.setattr(window.config_mgr, 'set_autostart', autostart.append)
    monkeypatch.setattr(window.speech_panel, 'save_settings', lambda: None)
    monkeypatch.setattr(QMessageBox, 'information', lambda *_args: None)
    try:
        assert not window.chk_start_minimized.isChecked()
        window.chk_start_minimized.setChecked(hidden)
        window.chk_autostart.setChecked(True)
        window.save_and_apply()
        assert window.config_mgr.get('start_minimized') is hidden
        assert autostart == [True]
        window.chk_start_minimized.setChecked(not hidden)
        window._load_values()
        assert window.chk_start_minimized.isChecked() is hidden
    finally:
        window.hide()
        window.deleteLater()
        app.processEvents()
