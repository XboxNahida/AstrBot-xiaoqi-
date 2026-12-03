"""离屏验证原风格Live设置/通话窗口；不枚举真实设备。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication, QScrollArea

from tests.test_settings_layout import send_wheel

APP = QApplication.instance() or QApplication([])


def test_live_settings_roundtrip_narrow_and_no_wheel(tmp_path):
    from live_voice.config import LiveStore
    from ui.live_voice import LiveSettingsPanel
    store = LiveStore(tmp_path / 'live.json')
    panel = LiveSettingsPanel(store, device_provider=lambda: [
        {'id': 'mic', 'name': '耳机麦克风', 'direction': 'input'},
        {'id': 'phones', 'name': '耳机', 'direction': 'output'}])
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(panel)
    scroll.resize(360, 620)
    scroll.show()
    try:
        panel.refresh_devices()
        panel.input_device.setCurrentIndex(1)
        panel.output_device.setCurrentIndex(1)
        panel.model.setEditText('gemini-3.8-live')
        panel.volume.setValue(50)
        for widget in (panel.model, panel.voice, panel.input_device, panel.output_device, panel.volume, panel.setup_timeout):
            old = widget.value() if hasattr(widget, 'value') else widget.currentText()
            send_wheel(widget)
            assert (widget.value() if hasattr(widget, 'value') else widget.currentText()) == old
        saved = QSignalSpy(panel.settings_saved)
        panel.save_settings()
        assert len(saved) == 1 and store.load()['output_device'] == 'phones'
        APP.processEvents()
        assert scroll.horizontalScrollBar().maximum() == 0
        again = LiveSettingsPanel(store, device_provider=list)
        assert again.output_device.currentData() == 'phones'
        again.refresh_devices()
        assert again.output_device.currentData() == 'phones'  # 丢失设备也不悄悄切扬声器。
        again.deleteLater()
    finally:
        scroll.close()
        scroll.deleteLater()
        APP.processEvents()


def test_call_window_does_not_start_on_show_and_close_requests_stop():
    from ui.live_voice import LiveCallWindow
    window = LiveCallWindow()
    start, stop = QSignalSpy(window.start_requested), QSignalSpy(window.stop_requested)
    window.show()
    APP.processEvents()
    assert len(start) == 0
    window.start.click()
    assert len(start) == 1
    window.set_active(True, '连续通话中')
    assert not window.start.isEnabled() and window.stop.isEnabled()
    window.add_text('output', '<script>纯文字</script>')
    assert '<script>' in window.transcript.toPlainText()
    window.close()
    assert len(stop) == 1
    window.deleteLater()
    APP.processEvents()
