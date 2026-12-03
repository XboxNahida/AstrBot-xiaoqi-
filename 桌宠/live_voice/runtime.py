"""Qt主线程协调实时通话；后台线程不直接访问控件。"""
import threading

from PyQt6.QtCore import QObject, pyqtSignal

from .audio import AudioIO
from .config import connection
from .session import LiveSession


def is_live(controller):
    return bool(getattr(getattr(controller, 'live_voice', None), 'busy', False))


class LiveController(QObject):
    event = pyqtSignal(int, str, object)

    def __init__(self, original, panel, *, session_factory=LiveSession, audio_factory=AudioIO):
        super().__init__(original if isinstance(original, QObject) else None)
        self.original, self.panel = original, panel
        self.session_factory, self.audio_factory = session_factory, audio_factory
        self.window, self.session, self.worker = None, None, None
        self.busy, self.stopping, self.closed = False, False, False
        self.generation, self.output = 0, ''
        self.last_error = ''
        self.event.connect(self._event)
        panel.settings_saved.connect(lambda _cfg: self.stop('实时语音设置已更新，请重新开始通话。'))
        panel.personas_provider = self.personas

    def personas(self):
        state = getattr(getattr(self.original, 'screenshot_qa', None), 'state', None)
        if state is not None:
            return state.personas()
        from brain.prompts import PERSONA_GUIDES
        return [('local:' + key, '本地 · ' + key, row['desc']) for key, row in PERSONA_GUIDES.items()]

    def _system(self, selected):
        from brain.prompts import get_system_prompt
        cfg = self.original.config_mgr
        if selected == 'current' or selected.startswith('local:'):
            system = get_system_prompt(cfg.get('pet_name', '小七'), cfg.get('catchphrases'),
                cfg.get('custom_system_prompt', '') if selected == 'current' else '',
                persona_style=cfg.get('persona_style', '元气毒舌 (默认)') if selected == 'current' else selected[6:])
        else:
            row = next((p for p in self.personas() if p[0] == selected), None)
            if row is None:
                raise ValueError('所选人格尚未加载，请先在截图答疑加载云端人格，或选择本地人格')
            system = row[2]
        return system + ('\n【本次会话规则】当前为中文实时语音对话，保留以上人格和口癖，'
            '任务改为回应用户连续讲话，不使用锐评字数限制，不朗读情绪标签/Markdown。'
            '本会话没有截图或桌面工具，请勿声称能看到当前屏幕或已执行电脑操作。')

    def open(self):
        if self.closed:
            return
        if self.window is None:
            from ui.live_voice import LiveCallWindow
            self.window = LiveCallWindow()
            self.window.start_requested.connect(self.start)
            self.window.stop_requested.connect(self.stop)
            self.window.settings_requested.connect(self.settings)
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def settings(self):
        settings = getattr(self.original, 'settings_win', None)
        if settings is not None:
            self.panel.refresh_personas()
            settings.tabs.setCurrentIndex(settings.live_tab)
            settings.open_window()

    def start(self):
        if self.closed or self.busy:
            return False
        self.open()
        original = self.original
        smart = getattr(original, 'smart', None)
        if (original._is_analyzing or original.voice_input.busy or original.bridge.summary_busy
                or getattr(getattr(original, 'desktop_control', None), 'busy', False)
                or (getattr(smart, 'worker', None) and smart.worker.is_alive())):
            self.window.status.setText('请等待当前锐评、录音、总结或桌面任务结束后开始实时通话。')
            return False
        try:
            cfg = self.panel.store.load()
            endpoint, headers = connection(cfg, original)
            system = self._system(cfg['persona'])
            audio = self.audio_factory(input_device=cfg['input_device'],
                output_device=cfg['output_device'], volume=cfg['volume'])
        except (ValueError, OSError) as exc:
            self.window.status.setText(str(exc))
            return False
        self.generation += 1
        epoch = self.generation
        self.busy, self.stopping = True, False
        self.output, self.last_error = '', ''
        self.original.speaker.stop()
        if smart is not None:
            smart._pending_candidate = None
        self.window.add_text('notice', '\n新通话开始。')
        self.window.set_active(True, '正在连接并初始化；收到确认后才打开麦克风…')
        self.session = self.session_factory(endpoint, headers, cfg, system, audio,
            lambda kind, payload: self.event.emit(epoch, kind, payload))
        self.worker = threading.Thread(target=self.session.run, name='GeminiLive', daemon=True)
        self.worker.start()
        return True

    def stop(self, reason='通话已结束。'):
        if not self.busy:
            return
        self.stopping = True
        self.last_error = self.last_error or reason
        if self.window is not None and not self.closed:
            self.window.set_active(True, '正在结束通话并释放音频设备…')
        if self.session is not None:
            self.session.stop()

    def _event(self, epoch, kind, payload):
        if epoch != self.generation:
            return
        if kind == 'finished':
            self.busy, self.stopping = False, False
            self.output = ''
            self.session = None
            if self.window is not None and not self.closed:
                self.window.set_active(False, self.last_error or '通话已结束，连接和音频设备已释放。')
                self.window.role = None
            return
        if self.closed or self.stopping or not self.busy:
            return
        if kind == 'ready':
            self.window.set_active(True, '连续通话中 · 直接说话可打断回复；关闭窗口即可结束。')
        elif kind == 'error':
            self.last_error = payload
            self.window.status.setText(payload)
            self.window.add_text('notice', payload)
        elif kind in ('input', 'output'):
            self.window.add_text(kind, payload)
            if kind == 'output':
                self.output = (self.output + payload)[-8000:]
        elif kind == 'interrupted':
            self.output = ''
            self.window.add_text('notice', '回复已打断，正在听你说。')
        elif kind == 'turn_complete':
            if self.output.strip():
                # 直接显示气泡，不经过原控制器的TTS链，避免二次播报。
                self.original.pet.show_critique(self.output.strip())
            self.output = ''
            self.window.role = None
        elif kind == 'go_away':
            self.window.add_text('notice', '上游会话即将到期，断开后请手动开始新通话。')

    def close(self):
        self.closed = True
        self.stop()
        if self.window is not None:
            self.window.hide()
