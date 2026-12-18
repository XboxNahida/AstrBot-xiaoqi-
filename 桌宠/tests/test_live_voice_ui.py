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
        panel.context_compression.setChecked(False)
        for widget in (panel.model, panel.voice, panel.input_device, panel.output_device, panel.volume, panel.setup_timeout):
            old = widget.value() if hasattr(widget, 'value') else widget.currentText()
            send_wheel(widget)
            assert (widget.value() if hasattr(widget, 'value') else widget.currentText()) == old
        saved = QSignalSpy(panel.settings_saved)
        panel.save_settings()
        assert len(saved) == 1 and store.load()['output_device'] == 'phones'
        assert store.load()['context_compression'] is False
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


def test_capsule_default_compact_folded_and_buttons():
    from ui.live_voice import LiveCallWindow
    window = LiveCallWindow()
    stop = QSignalSpy(window.stop_requested)
    muted = QSignalSpy(window.muted_changed)
    window.show()
    APP.processEvents()
    assert window.width() <= 400 and window.height() <= 80
    assert not window.transcript_window.isVisible()
    window.set_active(True, '聆听中')
    window.mute.click()
    assert len(muted) == 1 and muted[0] == [True]
    assert '已静音' in window.status.text()
    window.records.click()
    assert window.transcript_window.isVisible()
    window.records.click()
    assert not window.transcript_window.isVisible()
    window.add_text('output', '<script>纯文字</script>')
    assert '<script>' in window.transcript.toPlainText()
    window.close()
    assert len(stop) == 1
    window.deleteLater()
    APP.processEvents()


def test_notice_is_one_paragraph_each_and_transcription_chunks_stay_together():
    from ui.live_voice import LiveCallWindow
    window = LiveCallWindow()
    try:
        window.add_text('notice', '\n正在连接。')
        window.add_text('notice', '开始说话吧。')
        window.add_text('output', '你')
        window.add_text('output', '好')
        window.end_turn()
        window.add_text('output', '下一轮')
        assert window.transcript.toPlainText() == '提示：正在连接。\n提示：开始说话吧。\n桌宠：你好\n桌宠：下一轮'
    finally:
        window.deleteLater()


def test_capsule_and_records_anchor_in_current_screen():
    from PyQt6.QtCore import QRect

    from ui.live_voice import LiveCallWindow
    window = LiveCallWindow()
    try:
        window.show()
        window.records.click()
        screen = QRect(-1200, 0, 1200, 800)
        window.follow(QRect(-100, 700, 100, 100), screen)
        assert screen.contains(window.geometry())
        assert screen.contains(window.transcript_window.geometry())
        old = window.pos()
        window.follow(QRect(-900, 300, 100, 100), screen)
        assert window.pos() != old
    finally:
        window.hide()
        window.transcript_window.hide()
        window.deleteLater()
