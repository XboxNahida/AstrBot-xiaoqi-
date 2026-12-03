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
    original = SimpleNamespace(_is_analyzing=False, bridge=SimpleNamespace(summary_busy=False),
        voice_input=SimpleNamespace(busy=False), desktop_control=None,
        config_mgr=SimpleNamespace(get=lambda k, d=None: d),
        speaker=SimpleNamespace(stop=lambda: speakers.append('stop')),
        pet=SimpleNamespace(show_critique=bubbles.append))
    panel = LiveSettingsPanel(LiveStore(tmp_path / 'live.json'))
    monkeypatch.setattr('live_voice.runtime.connection', lambda cfg, ctrl: ('ws://127.0.0.1', {}))
    live = LiveController(original, panel, session_factory=Session, audio_factory=lambda **kw: FakeAudio())
    live.open()
    assert not live.busy and not sessions
    assert live.start()
    assert live.busy and speakers == ['stop']
    pump_until(lambda: '连续通话中' in live.window.status.text())
    old = live.generation
    sessions[0].notify('output', '你好')
    sessions[0].notify('turn_complete', None)
    pump_until(lambda: bubbles == ['你好'])
    assert not live.start() and len(sessions) == 1
    live.stop()
    pump_until(lambda: not live.busy)
    assert '迟到' not in live.window.transcript.toPlainText()
    assert live.start()
    live.event.emit(old, 'finished', None)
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
