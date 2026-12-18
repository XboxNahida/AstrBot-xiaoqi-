"""Qt主线程协调实时通话；后台线程不直接访问控件。"""
import threading

from PyQt6.QtCore import QEvent, QObject, QTimer, pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget

from .audio import AudioIO
from .config import connection
from .pet_view import LivePetView
from .session import LiveSession


def is_live(controller):
    return bool(getattr(getattr(controller, 'live_voice', None), 'busy', False))


class LiveController(QObject):
    event_received = pyqtSignal(int, str, object)

    def __init__(self, original, panel, *, session_factory=LiveSession, audio_factory=AudioIO):
        super().__init__(original if isinstance(original, QObject) else None)
        self.original, self.panel = original, panel
        self.session_factory, self.audio_factory = session_factory, audio_factory
        self.window, self.session, self.worker = None, None, None
        self.busy, self.stopping, self.closed = False, False, False
        self.generation, self.output = 0, ''
        self.last_error = ''
        self.muted, self.speaking, self.turn_done = False, False, True
        self.view = LivePetView(original.pet)
        self.follow_timer = QTimer(self)
        self.follow_timer.setInterval(100)
        self.follow_timer.timeout.connect(self._follow)
        if isinstance(original.pet, QObject):
            original.pet.installEventFilter(self)
        self.event_received.connect(self._event)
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
            from hakimi_context import prompt_context
            system += prompt_context()
        return system + ('\n【本次会话规则】当前为中文实时语音对话，保留以上人格和口癖，'
            '任务改为回应用户连续讲话，不使用锐评字数限制，不朗读情绪标签/Markdown。'
            '本会话没有截图或桌面工具，请勿声称能看到当前屏幕或已执行电脑操作。')

    def open(self):
        if self.closed:
            return
        if self.busy:
            self.stop()
        else:
            self.start()

    def _ensure_window(self):
        if self.window is None:
            from ui.live_voice import LiveCallWindow
            self.window = LiveCallWindow()
            self.window.stop_requested.connect(self.stop)
            self.window.settings_requested.connect(self.settings)
            self.window.muted_changed.connect(self.set_muted)

    def eventFilter(self, watched, event):
        original = getattr(self, 'original', None)
        if (getattr(self, 'closed', True) or original is None):
            return False
        if watched is original.pet and self.busy and event.type() in (
                QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide):
            self._follow()
        return False

    def _follow(self):
        original = getattr(self, 'original', None)
        if getattr(self, 'closed', True) or original is None:
            return
        pet = original.pet
        if self.window is None or not isinstance(pet, QWidget) or not self.busy:
            return
        if not pet.isVisible():
            self.window.hide()
            return
        screen = pet.screen() or QApplication.primaryScreen()
        if screen:
            self.window.follow(pet.geometry(), screen.availableGeometry())
        if not self.window.isVisible() and not self.stopping:
            self.window.show()
        self.view.follow()

    def _state(self, state):
        self.window.set_state(state)
        self.view.set_state('已静音' if self.muted else state)

    def _bubble(self, text, *, new=False):
        if self.busy:
            self.view.show(text, new=new)
        else:
            self.original.pet.show_critique(text)

    def set_muted(self, muted):
        if not self.busy or self.stopping:
            return
        self.muted = bool(muted)
        if self.session is not None:
            self.session.set_muted(self.muted)
        self._state('说话中' if self.speaking else '聆听中')
        self.window.add_text('notice', '已闭麦，暂停发送麦克风音频。' if muted else '已开麦，我在听。')

    def settings(self):
        settings = getattr(self.original, 'settings_win', None)
        if settings is not None:
            self.panel.refresh_personas()
            settings.tabs.setCurrentIndex(settings.live_tab)
            settings.open_window()

    def start(self):
        if self.closed or self.busy:
            return False
        self._ensure_window()
        original = self.original
        smart = getattr(original, 'smart', None)
        if (original._is_analyzing or original.voice_input.busy or original.bridge.summary_busy
                or getattr(getattr(original, 'desktop_control', None), 'busy', False)
                or (getattr(smart, 'worker', None) and smart.worker.is_alive())):
            self._bubble('请等待当前锐评、录音、总结或桌面任务结束后开始实时通话。', new=True)
            return False
        try:
            cfg = self.panel.store.load()
            endpoint, headers = connection(cfg, original)
            system = self._system(cfg['persona'])
            audio = self.audio_factory(input_device=cfg['input_device'],
                output_device=cfg['output_device'], volume=cfg['volume'])
        except (ValueError, OSError) as exc:
            self._bubble(str(exc), new=True)
            return False
        self.generation += 1
        epoch = self.generation
        self.busy, self.stopping = True, False
        self.muted, self.speaking, self.turn_done = False, False, True
        self.output, self.last_error = '', ''
        self.original.speaker.stop()
        if smart is not None:
            smart._pending_candidate = None
        self.window.end_turn()
        self.window.add_text('notice', '新通话开始。')
        self.window.set_active(True, '连接中')
        self.view.begin()
        self._state('连接中')
        self._bubble('正在连接语音…', new=True)
        self._follow()
        self.window.show()
        self.follow_timer.start()
        try:
            self.session = self.session_factory(endpoint, headers, cfg, system, audio,
                lambda kind, payload: self.event_received.emit(epoch, kind, payload))
            self.worker = threading.Thread(target=self.session.run, name='GeminiLive', daemon=True)
            self.worker.start()
        except Exception:  # noqa: BLE001 -- 线程启动失败仍须恢复互斥，不能遗留busy。
            self.last_error = '实时语音线程启动失败，请稍后重试。'
            self._event(epoch, 'finished', None)
            return False
        return True

    def stop(self, reason='通话已结束。'):
        if not self.busy:
            return
        self.stopping = True
        self.last_error = self.last_error or reason
        if self.window is not None and not self.closed:
            self.window.set_state('正在挂断')
        if self.session is not None:
            self.session.stop()

    def _event(self, epoch, kind, payload):
        if epoch != self.generation:
            return
        if kind == 'finished':
            if not self.busy:
                return
            self.busy, self.stopping = False, False
            self.muted, self.speaking = False, False
            self.output = ''
            self.session = None
            self.follow_timer.stop()
            self.view.end()
            if self.window is not None and not self.closed:
                self.window.set_active(False, self.last_error or '通话已结束，连接和音频设备已释放。')
                self.window.role = None
                self.window.hide()
                self._bubble(self.last_error or '通话已结束。', new=True)
            return
        if self.closed or self.stopping or not self.busy:
            return
        if kind == 'ready':
            self._state('聆听中')
            self._bubble('我在听呢，直接说话就好~', new=True)
        elif kind == 'error':
            self.last_error = payload
            self.window.set_state('连接异常')
            self.window.add_text('notice', payload)
            self._bubble(payload, new=True)
        elif kind in ('input', 'output'):
            self.window.add_text(kind, payload)
            if kind == 'output':
                new = not self.output
                self.turn_done = False
                self.output = (self.output + payload)[-8000:]
                self._state('说话中')
                self._bubble(self.output, new=new)
            elif self.turn_done:
                self.turn_done = False
                self.output = ''
                self.view.clear()
                self._state('聆听中')
        elif kind == 'input_complete':
            self._state('思考中')
        elif kind == 'speaking':
            self.speaking = True
            self._state('说话中')
        elif kind == 'playback_idle':
            self.speaking = False
            if self.turn_done:
                self._state('聆听中')
        elif kind == 'interrupted':
            self.output = ''
            self.speaking, self.turn_done = False, True
            self.view.clear()
            self._state('聆听中')
            self.window.add_text('notice', '回复已打断，正在听你说。')
        elif kind == 'turn_complete':
            self.output = ''
            self.turn_done = True
            if not self.speaking:
                self._state('聆听中')
            self.window.role = None
        elif kind == 'go_away':
            self.window.add_text('notice', '上游会话即将到期，断开后请手动开始新通话。')

    def close(self):
        self.closed = True
        self.stop()
        if self.window is not None:
            self.window.hide()
        self.follow_timer.stop()
        self.view.end()
