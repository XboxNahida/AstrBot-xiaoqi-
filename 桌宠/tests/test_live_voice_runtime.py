"""主线程通话状态与迟到包隔离，不接触真实模型或音频。"""
import os
import threading
import time
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')


from tests.test_live_voice_session import FakeAudio
from tests.test_live_voice_ui import APP


def pump_until(predicate):
    deadline = time.monotonic() + 3
    while not predicate() and time.monotonic() < deadline:
        APP.processEvents()
        time.sleep(.005)
    assert predicate()


def test_runtime_start_stop_stale_epoch_and_plain_bubble(tmp_path, monkeypatch):
    from live_voice.config import LiveStore
    from live_voice.runtime import LiveController
    from ui.live_voice import LiveSettingsPanel
    sessions, bubbles, speakers = [], [], []
    class Session:
        def __init__(self, url, headers, cfg, system, audio, notify):
            self.notify, self.finished = notify, threading.Event()
            sessions.append(self)
        def run(self):
            self.notify('ready', None)
            self.finished.wait(3)
            self.notify('output', '结束后的迟到内容')
            self.notify('finished', None)
        def stop(self):
            self.finished.set()
        def set_muted(self, muted):
            self.muted = muted
    original = SimpleNamespace(_is_analyzing=False, bridge=SimpleNamespace(summary_busy=False),
        voice_input=SimpleNamespace(busy=False), desktop_control=None,
        config_mgr=SimpleNamespace(get=lambda k, d=None: d),
        speaker=SimpleNamespace(stop=lambda: speakers.append('stop')),
        pet=SimpleNamespace(show_critique=bubbles.append))
    panel = LiveSettingsPanel(LiveStore(tmp_path / 'live.json'))
    monkeypatch.setattr('live_voice.runtime.connection', lambda cfg, ctrl: ('ws://127.0.0.1', {}))
    live = LiveController(original, panel, session_factory=Session, audio_factory=lambda **kw: FakeAudio())
    live.open()
    assert live.busy and speakers == ['stop']
    assert len(sessions) == 1 and live.window.isVisible() and not live.window.transcript_window.isVisible()
    pump_until(lambda: '聆听中' in live.window.status.text())
    old = live.generation
    sessions[0].notify('output', '你好')
    pump_until(lambda: bubbles[-1] == '你好')  # 不等turnComplete。
    sessions[0].notify('output', '世界')
    pump_until(lambda: bubbles[-1] == '你好世界')
    live.window.mute.click()
    assert sessions[0].muted and '已静音' in live.window.status.text()
    sessions[0].notify('turn_complete', None)
    APP.processEvents()
    assert not live.start() and len(sessions) == 1
    live.stop()
    pump_until(lambda: not live.busy)
    assert '迟到' not in live.window.transcript.toPlainText()
    assert not live.window.isVisible() and not live.window.transcript_window.isVisible()
    assert live.start()
    live.event_received.emit(old, 'finished', None)
    APP.processEvents()
    assert live.busy
    live.close()
    pump_until(lambda: not live.busy)
    panel.deleteLater()
    live.window.deleteLater()


def test_live_blocks_critique_before_capture_and_original_asr(smart_runtime, monkeypatch):
    original = smart_runtime.controller
    original.live_voice = SimpleNamespace(busy=True, close=lambda: None)
    captures = []
    monkeypatch.setattr('smart_runtime.capture_screen_jpeg', lambda **kw: captures.append(1))
    monkeypatch.setattr(original.smart, '_perceive', lambda *a: captures.append(2))
    assert original.smart.blocked()
    assert original.bridge.busy
    original.smart.poll()
    original.trigger_manual_critique()
    assert original.smart.request({}, 'manual') is False
    original.voice_input.toggle()
    assert not captures and not original.voice_input.busy
    assert '实时通话' in original.pet.bubble._full_text
    original.live_voice.busy = False
    assert not original.smart.blocked()


# 复用两种原桌宠的隔离装配，禁止全局监听和真实设备。
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414 -- 复用隔离配置fixture。
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414 -- 复用两种原桌宠fixture。


def test_original_runtime_installs_live_tab_menu_tray_and_empty_hotkey(smart_runtime, monkeypatch):
    from hotkey_config import DEFAULT_KEYS
    from live_voice.runtime import LiveController
    runtime = smart_runtime
    assert isinstance(runtime.controller.live_voice, LiveController)
    assert runtime.window.tabs.tabText(runtime.window.live_tab) == '实时语音'
    assert runtime.window.tabs.tabText(runtime.window.tabs.count() - 1) == '云端与模型'
    assert DEFAULT_KEYS['live_voice'] == ''
    menu = runtime.pet._build_context_menu()
    names = [a.text() for a in menu.actions()]
    assert any('截图答疑' in n for n in names) and any('操作桌面' in n for n in names)
    assert sum('实时语音' in n for n in names) == 1
    assert any('实时语音' in a.text() for a in runtime.tray.contextMenu().actions())
    panel = runtime.window.live_panel
    panel.volume.setValue(42)
    runtime.window.tabs.setCurrentIndex(runtime.window.live_tab)
    runtime.window.save_and_apply()
    assert panel.store.load()['volume'] == 42
    opened = []
    monkeypatch.setattr(runtime.controller.live_voice, 'open', lambda: opened.append(1))
    next(a for a in menu.actions() if '实时语音' in a.text()).trigger()
    assert opened == [1]


def test_interruption_clears_streaming_bubble_and_stale_epoch_cannot_restore_it(smart_runtime, monkeypatch):
    live = smart_runtime.controller.live_voice
    live.busy = True
    live._ensure_window()
    live.view.begin()
    live._event(live.generation, 'ready', None)
    live._event(live.generation, 'output', '旧回复还没说完')
    assert smart_runtime.pet.bubble.label.text() == '旧回复还没说完'
    assert not smart_runtime.pet.bubble.type_timer.isActive()
    live._event(live.generation, 'interrupted', None)
    assert live.output == '' and '旧回复' not in smart_runtime.pet.bubble._full_text
    assert not smart_runtime.pet.bubble.isVisible()
    assert '聆听中' in live.window.status.text()
    live._event(live.generation - 1, 'output', '迟到')
    assert '迟到' not in smart_runtime.pet.bubble._full_text
    live._event(live.generation, 'finished', None)
    assert not live.busy


def test_menu_text_and_shortcut_are_single_step_toggles(smart_runtime, monkeypatch, tmp_path):
    live = smart_runtime.controller.live_voice
    names = lambda: [a.text() for a in smart_runtime.pet._build_context_menu().actions()]
    assert any('开启实时语音' in n for n in names())
    live.busy = True
    assert any('结束实时语音' in n for n in names())
    tray = smart_runtime.tray.contextMenu()
    tray.aboutToShow.emit()
    assert any('结束实时语音' in a.text() for a in tray.actions())
    calls = []
    monkeypatch.setattr(live, 'open', lambda: calls.append('toggle'))
    from desktop_bindings import install_bindings
    from hotkey_config import ConfiguredHotkeys
    monkeypatch.setattr(ConfiguredHotkeys, 'apply', lambda self, values, *a, **kw: setattr(self, 'bindings', values))
    manager = install_bindings(smart_runtime, tmp_path)
    manager.callbacks['live_voice']()
    assert calls == ['toggle']
    live.busy = False


def test_output_chunks_do_not_get_erased_by_late_input_or_grow_bubble_offscreen(smart_runtime):
    live = smart_runtime.controller.live_voice
    live.busy = True
    live._ensure_window()
    live.view.begin()
    live._event(live.generation, 'output', '回复' * 1000)
    live._event(live.generation, 'input', '延迟收到的用户转写')
    assert live.output == '回复' * 1000
    assert len(smart_runtime.pet.bubble._full_text) <= 350
    assert '回复' * 1000 in live.window.transcript.toPlainText()
    live._event(live.generation, 'finished', None)


def test_live_close_clears_owned_bubble_and_restores_random_without_waiting_network(smart_runtime):
    live = smart_runtime.controller.live_voice
    live.busy = True
    live._ensure_window()
    previous = getattr(smart_runtime.pet, 'random_actions_enabled', None)
    live.view.begin()
    live._bubble('尚在输出')
    live.close()
    assert not smart_runtime.pet.bubble.isVisible()
    assert getattr(smart_runtime.pet, 'random_actions_enabled', None) == previous
    assert not live.follow_timer.isActive()
    live._event(live.generation, 'finished', None)


def test_event_filter_during_partial_qobject_teardown_is_safe(smart_runtime):
    from PyQt6.QtCore import QEvent
    live = smart_runtime.controller.live_voice
    original = live.original
    del live.original
    try:
        assert live.eventFilter(smart_runtime.pet, QEvent(QEvent.Type.Move)) is False
    finally:
        live.original = original


def test_call_finish_restores_critique_tts_and_preserves_settings(smart_runtime, monkeypatch):
    import copy

    live = smart_runtime.controller.live_voice
    original = smart_runtime.controller
    saved_config = copy.deepcopy(original.config_mgr.config)
    saved_enabled = original.speaker.enabled
    timer_active = original.monitor_timer.isActive()
    class Session:
        def __init__(self, *args):
            self.notify = args[-1]
            self.finished = threading.Event()
        def run(self):
            self.notify('ready', None)
            self.finished.wait(3)
            self.notify('finished', None)
        def stop(self):
            self.finished.set()
    monkeypatch.setattr('live_voice.runtime.connection', lambda *args: ('ws://127.0.0.1', {}))
    live.session_factory, live.audio_factory = Session, lambda **kw: FakeAudio()
    assert live.start()
    assert original.smart.blocked() and original.speaker._blocker()
    live.stop()
    pump_until(lambda: not live.busy)
    assert not original.smart.blocked() and not original.speaker._blocker()
    assert original.speaker.enabled == saved_enabled
    assert original.config_mgr.config == saved_config
    assert original.monitor_timer.isActive() == timer_active
