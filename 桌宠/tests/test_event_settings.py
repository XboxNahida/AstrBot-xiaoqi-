"""新版设置页离屏回归，配置只写入临时目录。"""
import copy

from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTimeEdit,
)

from smart_config import SmartSettingsStore
from tests.test_settings_layout import send_wheel

APP = QApplication.instance() or QApplication([])


def test_event_settings_collapsed_roundtrip_and_custom(tmp_path):
    from ui.smart_settings import SmartSettingsPanel
    panel = SmartSettingsPanel(SmartSettingsStore(tmp_path / 'smart.json'))
    assert panel.controls['strategy'].currentData() == 'events'
    editor = panel.controls['event_settings']
    assert not panel.legacy_body.isVisible()
    assert all(body.isHidden() for body in editor.advanced_bodies)
    editor.controls['daily_limit'].setValue(173)
    editor.interactions['fling']['probability'].setValue(91)
    editor.care_probabilities['egg'].setValue(23)
    editor.care_probabilities['pomo'].setValue(0)
    assert editor.value()['preset'] == 'custom'
    assert panel.save_settings()
    loaded = panel.store.load()
    assert loaded['event_settings']['daily_limit'] == 173
    assert loaded['event_settings']['interactions']['fling']['probability'] == 91
    assert loaded['event_settings']['care_probabilities']['egg'] == 23
    assert loaded['event_settings']['care_probabilities']['pomo'] == 0
    panel.deleteLater()


def test_presets_preserve_limits_named_and_failed_save(tmp_path):
    from ui.smart_settings import SmartSettingsPanel
    panel = SmartSettingsPanel(SmartSettingsStore(tmp_path / 'smart.json'))
    editor = panel.controls['event_settings']
    editor.controls['daily_limit'].setValue(177)
    editor.controls['sync_interactions'].setChecked(False)
    assert editor.save_as('我的安静')
    snapshot = copy.deepcopy(editor.value()['saved_presets']['我的安静'])
    assert not editor.save_as('我的安静')
    assert editor.value()['saved_presets']['我的安静'] == snapshot
    editor.preset_combo.setCurrentIndex(editor.preset_combo.findData('quiet'))
    assert editor.apply_selected()
    loaded = panel.store.load()
    assert loaded['event_settings']['daily_limit'] == 177
    assert loaded['event_settings']['sync_interactions'] is False
    before = copy.deepcopy(panel.config)
    emitted = []
    panel.settings_saved.connect(emitted.append)
    def fail(_):
        raise OSError('测试保存失败')
    panel.store.save = fail
    editor.controls['daily_limit'].setValue(178)
    assert not panel.save_settings()
    assert panel.config == before and emitted == []
    panel.deleteLater()


def test_new_controls_ignore_wheel_directly_and_restore_is_draft(tmp_path):
    from ui.smart_settings import SmartSettingsPanel
    panel = SmartSettingsPanel(SmartSettingsStore(tmp_path / 'smart.json'))
    editor = panel.controls['event_settings']
    for control in panel.findChildren(QSpinBox):
        before = control.value()
        send_wheel(control)
        assert control.value() == before
    for control in panel.findChildren(QComboBox):
        before = control.currentIndex()
        send_wheel(control)
        assert control.currentIndex() == before
    for control in panel.findChildren(QTimeEdit):
        before = control.time()
        send_wheel(control)
        assert control.time() == before
    editor.controls['daily_limit'].setValue(199)
    editor.preset_combo.setCurrentIndex(editor.preset_combo.findData('active'))
    assert editor.restore_selected()
    assert not panel.store.path.exists()
    assert editor.value()['probabilities']['ordinary'] == 35
    assert editor.value()['daily_limit'] == 199
    panel.controls['strategy'].setCurrentIndex(panel.controls['strategy'].findData('legacy'))
    panel.controls['debounce_seconds'].setValue(77)
    assert panel.save_settings()
    assert panel.store.load()['strategy'] == 'legacy'
    assert panel.store.load()['debounce_seconds'] == 77
    panel.deleteLater()


def test_expanded_event_controls_fit_narrow_scroll(tmp_path):
    from ui.smart_settings import SmartSettingsPanel
    panel = SmartSettingsPanel(SmartSettingsStore(tmp_path / 'smart.json'))
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(panel)
    scroll.resize(620, 640)
    for body in panel.controls['event_settings'].advanced_bodies:
        body.show()
    for button in panel.findChildren(QPushButton):
        if button.isCheckable():
            button.setChecked(True)
    panel.legacy_body.show()
    scroll.show()
    APP.processEvents()
    assert scroll.horizontalScrollBar().maximum() == 0
    scroll.hide()
    scroll.deleteLater()


def test_voice_probabilities_hidden_and_shared_guards_outside_legacy(tmp_path):
    from ui.smart_settings import SmartSettingsPanel
    panel = SmartSettingsPanel(SmartSettingsStore(tmp_path / 'smart.json'))
    for entry in panel.controls['voice_sources'].values():
        assert entry['probability'].isHidden()
        entry['probability'].setValue(23)
    for button in panel.findChildren(QPushButton):
        if button.text() == '高级 ▸':
            button.setChecked(True)
    assert all(not entry['probability'].isHidden() for entry in panel.controls['voice_sources'].values())
    for key in ('token_limit_enabled', 'daily_tokens', 'backoff_enabled', 'backoff_minutes'):
        assert not panel.legacy_body.isAncestorOf(panel.controls[key])
    for key in ('count_limit_enabled', 'hourly_limit', 'daily_limit'):
        assert panel.legacy_body.isAncestorOf(panel.controls[key])
    assert panel.save_settings()
    assert all(entry['probability'] == 23 for entry in panel.store.load()['voice_sources'].values())
    panel.deleteLater()


def test_new_cooldown_and_fallback_settings_persist_without_wheel_changes(tmp_path):
    from ui.smart_settings import SmartSettingsPanel
    panel = SmartSettingsPanel(SmartSettingsStore(tmp_path / 'smart.json'))
    editor = panel.controls['event_settings']
    assert editor.controls['completion_cooldown_seconds'].value() == 5
    assert editor.controls['activity_enabled'].isChecked()
    assert editor.controls['quiet_enabled'].isChecked()
    for key, value in [('completion_cooldown_seconds', 8), ('activity_samples', 9),
                       ('activity_probability', 47), ('quiet_min_minutes', 4),
                       ('quiet_max_minutes', 7), ('quiet_probability', 61)]:
        editor.controls[key].setValue(value)
        send_wheel(editor.controls[key])
        assert editor.controls[key].value() == value
    assert all(body.isHidden() for body in editor.advanced_bodies)
    assert panel.save_settings()
    loaded = panel.store.load()['event_settings']
    assert loaded['completion_cooldown_seconds'] == 8
    assert loaded['quiet_probability'] == 61 and loaded['activity_samples'] == 9
    panel.deleteLater()
