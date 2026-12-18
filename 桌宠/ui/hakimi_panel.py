"""统一互动小窗口：原生「小七控制」页（0ms秒开，整合全部右键功能）+ 性能优化的原版六页互动面板。"""
import json
from pathlib import Path

from PyQt6.QtCore import (
    QFile,
    QIODevice,
    QObject,
    Qt,
    QTimer,
    QUrl,
    pyqtSignal,
    pyqtSlot,
)
from PyQt6.QtGui import QColor, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QStackedLayout,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app_paths import get_asset_path
from hakimi_panel_local import LocalPanelState
from hakimi_style import BORDER_LINES, COLORS, effective_alpha

TABS = ('care', 'play', 'eggs', 'wallpaper', 'shortcuts', 'settings')


def _make_local_requests(root, parent):
    from PyQt6.QtWebEngineCore import QWebEngineUrlRequestInterceptor

    class LocalRequests(QWebEngineUrlRequestInterceptor):
        def __init__(self, asset_root, req_parent):
            super().__init__(req_parent)
            self.root = Path(asset_root).resolve()
            self.blocked = []

        def interceptRequest(self, info):
            url = info.requestUrl()
            allowed = url.scheme() in ('about', 'data', 'blob', 'qrc')
            if url.isLocalFile():
                local = Path(url.toLocalFile()).resolve()
                allowed = (local.is_relative_to(self.root)
                           or local.is_relative_to(self.root.parent / 'interaction_snacks'))
            if not allowed:
                self.blocked.append(url.toString())
                self.blocked = self.blocked[-100:]
                info.block(True)

    return LocalRequests(root, parent)


class NativeBridge(QObject):
    received = pyqtSignal(dict)

    @pyqtSlot(str)
    def send(self, raw):
        if len(raw) > 65536:
            return
        try:
            body = json.loads(raw)
        except ValueError:
            return
        if isinstance(body, dict) and (body.get('type') == 'localApi' or (
                len(raw) <= 4096 and body.get('type') in (
                    'panel', 'dragPanel', 'setSize', 'setBound', 'setTheme', 'dock', 'focusAgy', 'close', 'command'))):
            self.received.emit(body)


class _PanelHeader(QFrame):
    """可拖动顶栏：品牌标题 + 「小七控制 / 哈基米互动」切换胶囊 + 关闭按钮。"""
    def __init__(self, panel, name):
        super().__init__(panel)
        self.panel = panel
        self.setObjectName('PanelHeader')
        self.setFixedHeight(36)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 4, 8, 4)
        row.setSpacing(6)

        self.title_lbl = QLabel(f'✦ {name}', self)
        self.title_lbl.setObjectName('PanelBrand')
        self.title_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.title_lbl)
        row.addStretch()

        self.btn_xiaoqi = QPushButton('小七控制', self)
        self.btn_xiaoqi.setObjectName('ModeTab')
        self.btn_xiaoqi.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_xiaoqi.clicked.connect(lambda: panel.switch_mode('xiaoqi'))
        row.addWidget(self.btn_xiaoqi)

        self.btn_original = QPushButton('哈基米互动', self)
        self.btn_original.setObjectName('ModeTab')
        self.btn_original.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_original.clicked.connect(lambda: panel.switch_mode('original'))
        row.addWidget(self.btn_original)

        self.btn_close = QPushButton('×', self)
        self.btn_close.setObjectName('PanelClose')
        self.btn_close.setFixedSize(24, 24)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setToolTip('关闭面板 (Esc)')
        self.btn_close.clicked.connect(panel.hide)
        row.addWidget(self.btn_close)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.panel.windowHandle():
            self.panel.windowHandle().startSystemMove()
            event.accept()
        else:
            super().mousePressEvent(event)


class XiaoqiControlPage(QWidget):
    """原右键菜单全面迁移至此：含额度/天气/用量/音乐/动作库/喂食/镜像等全部功能，0ms秒开。"""
    def __init__(self, panel, controller=None, theme=None):
        super().__init__(panel)
        self.panel = panel
        self.controller = controller
        self.theme = theme
        self.buttons = {}
        self._media_watch = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName('XiaoqiScroll')
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll)

        body = QWidget(self.scroll)
        body.setObjectName('XiaoqiScrollBody')
        self.scroll.setWidget(body)

        root = QVBoxLayout(body)
        root.setContentsMargins(12, 8, 12, 12)
        root.setSpacing(7)

        # 1. 核心 AI 互动 (2x2)
        root.addWidget(self._section_label('核心互动'))
        core_grid = QGridLayout()
        core_grid.setSpacing(6)
        core_items = (
            ('critique', '💬 呼叫锐评', 0, 0, self._do_critique, '立即截图吐槽当前屏幕'),
            ('reopen', '💭 最近吐槽', 0, 1, self._do_reopen, '打开气泡并继续回复对话'),
            ('qa', '📷 截图答疑', 1, 0, self._do_qa, '框选区域提问或识别'),
            ('live', '🎙 实时语音', 1, 1, self._do_live, '开启或结束实时语音对话'),
        )
        for key, text, r, c, cb, tip in core_items:
            btn = self._make_btn(key, text, 'PrimaryCardBtn', cb, min_h=34, tip=tip)
            core_grid.addWidget(btn, r, c)
        root.addLayout(core_grid)

        # 2. 额度与生活信息查询 (2x2)
        root.addWidget(self._section_label('额度与信息查询'))
        query_grid = QGridLayout()
        query_grid.setSpacing(6)
        query_items = (
            ('balance', '💰 额度 / 余额', 0, 0, lambda: self._do_feature('balance:refresh'), '查询模型/中转站当前剩余额度'),
            ('weather', '🌤 天气查询', 0, 1, lambda: self._do_feature('weather:current'), '查看已配置城市的实时天气'),
            ('usage', '📊 用量统计', 1, 0, lambda: self._do_feature('usage:report'), '统计本地调用次数与 Token 消耗'),
            ('media', '🎵 音乐与歌词', 1, 1, self._do_media, '读取系统正在播放的歌曲与歌词'),
        )
        for key, text, r, c, cb, tip in query_items:
            btn = self._make_btn(key, text, 'ToolCardBtn', cb, min_h=32, tip=tip)
            query_grid.addWidget(btn, r, c)
        root.addLayout(query_grid)

        # 3. 动作、喂食与桌面互动 (3x2)
        root.addWidget(self._section_label('动作与桌面互动'))
        act_grid = QGridLayout()
        act_grid.setSpacing(6)
        act_items = (
            ('outfit', '🎭 切换动作', 0, 0, self._do_outfit, '切换到下一个动作或神态'),
            ('action_lib', '🎬 动作库 / 造型', 0, 1, self._do_action_menu, '浏览 100 动作分类或更换造型'),
            ('feed_ext', '🍱 扩展喂食', 0, 2, self._do_feed_menu, '选择原扩展内的投喂美食菜单'),
            ('mirror', '↔ 水平镜像', 1, 0, self._do_mirror, '水平翻转小七朝向（左/右）'),
            ('desktop', '🖱 操作桌面', 1, 1, self._do_desktop, '让小七代为执行桌面键鼠任务'),
            ('stop_desktop', '⏹ 停止操作', 1, 2, self._do_stop_desktop, '立即中止进行中的桌面操作'),
        )
        for key, text, r, c, cb, tip in act_items:
            btn = self._make_btn(key, text, 'ToolCardBtn', cb, min_h=31, tip=tip)
            act_grid.addWidget(btn, r, c)
        root.addLayout(act_grid)
        wheel_button = self._make_btn('action_wheel', '🌟 常用动作轮盘', 'ToolCardBtn',
            lambda: self.theme.controls.open_wheel() if self.theme else None,
            tip='收藏最多6个常用动作；可设置中键或Shift+左键呼出')
        root.addWidget(wheel_button)

        # 4. 快捷开关与系统管理 (3x2 + 4x1)
        root.addWidget(self._section_label('开关与系统管理'))
        toggle_grid = QGridLayout()
        toggle_grid.setSpacing(6)
        toggle_items = (
            ('tts', '🔊 语音吐槽', 0, 0, self._do_tts, '开启或静音吐槽语音播报'),
            ('auto', '👁 自动感知', 0, 1, self._do_auto, '定时观察前台窗口自动吐槽'),
            ('perch', '📌 停靠框顶', 0, 2, self._do_perch, '停靠在 IDE 输入框上方 / 脱离时吸回'),
            ('sleep', '😴 小睡 / 唤醒', 1, 0, self._do_sleep, '让小七趴下休息或立即唤醒'),
            ('lock', '🔒 穿透锁定', 1, 1, self._do_lock, '开启/解除鼠标穿透防误触'),
            ('rescue', '🛟 恢复窗口', 1, 2, lambda: self._do_feature('tools:rescue'), '恢复位置并解除穿透/锁定'),
        )
        for key, text, r, c, cb, tip in toggle_items:
            btn = self._make_btn(key, text, 'ToolCardBtn', cb, min_h=31, tip=tip)
            toggle_grid.addWidget(btn, r, c)
        root.addLayout(toggle_grid)
        self.interaction_grid = QGridLayout()
        self.interaction_grid.setSpacing(6)
        for index, (key, title) in enumerate((('milestone_enabled', '🎉 IDE里程碑'),
                ('music_enabled', '🎧 听歌随动'), ('context_enabled', '🌤 情境动作'),
                ('feed_combo_enabled', '🍱 投喂连击'), ('peek_enabled', '👀 边缘探头'),
                ('codex_enabled', '💻 Codex联动'), ('interaction_sound_enabled', '🔊 互动音效'))):
            button = self._make_btn(key, title, 'ToolCardBtn',
                lambda _checked=False, k=key: self._toggle_interaction(k), min_h=31)
            self.interaction_grid.addWidget(button, index // 2, index % 2)
            if key == 'music_enabled':
                button.setToolTip('复用扩展设置中已开启的音乐监测，不额外查询；播放时随动，暂停6秒退出。')
            elif key == 'peek_enabled':
                button.setToolTip('默认关闭；空闲4分钟后从屏幕边缘探头3.5秒，忙碌、阅读和物理运动时避让。')
            elif key == 'codex_enabled':
                button.setToolTip('只读本地会话状态，不上传内容；文件通知实时唤醒，未打开Codex时降低检测开销。')
        root.addLayout(self.interaction_grid)

        sys_row = QHBoxLayout()
        sys_row.setSpacing(6)
        sys_items = (
            ('settings', '⚙️ 设置', 'SubBtn', self._do_settings, '打开小七主设置中心'),
            ('features', '🧩 扩展设置', 'SubBtn', self._do_features_settings, '配置天气城市/额度/物理等扩展项'),
            ('theme', '🎨 主题联动', 'SubBtn', self._do_theme, '配置哈基米主题与输入框停靠'),
            ('quit', '⏻ 退出', 'DangerBtn', self._do_quit, '退出桌宠程序'),
        )
        for key, text, obj, cb, tip in sys_items:
            btn = self._make_btn(key, text, obj, cb, min_h=30, tip=tip)
            sys_row.addWidget(btn)
        root.addLayout(sys_row)
        root.addStretch()

    def _section_label(self, title):
        lbl = QLabel(title, self)
        lbl.setObjectName('SectionTitle')
        return lbl

    def _make_btn(self, key, text, obj_name, callback, min_h=32, tip=''):
        btn = QPushButton(text, self)
        btn.setObjectName(obj_name)
        btn.setMinimumHeight(min_h)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setProperty('active', False)
        if tip:
            btn.setToolTip(tip)
        btn.clicked.connect(callback)
        self.buttons[key] = btn
        return btn

    def _set_active(self, key, active):
        btn = self.buttons.get(key)
        if btn is not None and bool(btn.property('active')) != bool(active):
            btn.setProperty('active', bool(active))
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def refresh_states(self):
        ctrl = self.controller
        if ctrl is None:
            return
        pet = getattr(ctrl, 'pet', None)
        coordinator = getattr(self.theme, 'interactions', None)
        if coordinator:
            for key in ('milestone_enabled', 'music_enabled', 'context_enabled', 'feed_combo_enabled', 'peek_enabled', 'codex_enabled'):
                self._set_active(key, coordinator.store.data[key])
            self._set_active('interaction_sound_enabled', self.theme.controls.sound_enabled())
        keys = getattr(pet, 'shortcut_labels', {}) if pet is not None else {}
        crit_key = keys.get('critique')
        self.buttons['critique'].setToolTip(f'立即呼叫小七锐评 ({crit_key})' if crit_key else '立即呼叫小七锐评')
        qa_key = keys.get('qa')
        self.buttons['qa'].setToolTip(f'框选屏幕截图答疑 ({qa_key})' if qa_key else '框选屏幕截图答疑')

        live_busy = bool(getattr(getattr(ctrl, 'live_voice', None), 'busy', False))
        self.buttons['live'].setText('🎙 结束语音' if live_busy else '🎙 实时语音')
        self._set_active('live', live_busy)

        desktop_busy = bool(getattr(getattr(ctrl, 'desktop_control', None), 'busy', False))
        self._set_active('desktop', desktop_busy)
        self.buttons['stop_desktop'].setEnabled(desktop_busy)

        actions = getattr(pet, 'actions', None)
        self.buttons['action_lib'].setText('🎬 动作库' if isinstance(actions, dict) and actions else '👗 更换造型')

        mirrored = bool(getattr(pet, 'manual_mirrored', False))
        self._set_active('mirror', mirrored)

        tts_on = bool(getattr(getattr(ctrl, 'speaker', None), 'enabled', False))
        self._set_active('tts', tts_on)

        auto_on = bool(getattr(ctrl, 'auto_mode', ctrl.config_mgr.get('auto_mode', True) if hasattr(ctrl, 'config_mgr') else False))
        self._set_active('auto', auto_on)

        perch_on = bool(
            self.theme and self.theme.cfg.get('enabled')
            and self.theme.cfg.get('perch') and not getattr(self.theme, 'detached', False)
        )
        self._set_active('perch', perch_on)

        sleeping = bool(getattr(pet, 'feature_sleeping', False))
        self.buttons['sleep'].setText('☀ 唤醒小七' if sleeping else '😴 小睡休息')
        self._set_active('sleep', sleeping)

        tools = getattr(getattr(ctrl, 'features', None), 'tools', None)
        locked = bool(getattr(tools, 'quick_locked', False)) or bool(
            pet is not None and (pet.windowFlags() & Qt.WindowType.WindowTransparentForInput))
        self._set_active('lock', locked)

    def _toggle_interaction(self, key):
        coordinator = getattr(self.theme, 'interactions', None)
        if coordinator:
            current = (self.theme.controls.sound_enabled() if key == 'interaction_sound_enabled'
                       else coordinator.store.data[key])
            coordinator.save(**{key: not current})
            if key == 'music_enabled' and not coordinator.store.data[key]:
                coordinator.release_music()
            if key == 'peek_enabled' and not coordinator.store.data[key]:
                coordinator.peek.cancel()
            if key == 'codex_enabled':
                self.theme.codex_monitor.set_enabled(coordinator.store.data[key])
                if not coordinator.store.data[key]:
                    self.theme._codex_state({'state': 'idle', 'connected': False})
            self.refresh_states()

    def _do_critique(self):
        self.panel.hide()
        if self.controller and getattr(self.controller, 'pet', None):
            self.controller.pet.request_critique.emit()

    def _do_reopen(self):
        self.panel.hide()
        if self.controller and getattr(self.controller, 'pet', None):
            self.controller.pet.reopen_last_bubble()

    def _do_qa(self):
        self.panel.hide()
        qa = getattr(self.controller, 'screenshot_qa', None)
        if qa:
            qa.open()

    def _do_live(self):
        self.panel.hide()
        lv = getattr(self.controller, 'live_voice', None)
        if lv:
            lv.open()

    def _do_feature(self, command):
        self.panel.hide()
        features = getattr(self.controller, 'features', None)
        if features:
            features.request(command)

    def _do_media(self):
        self.panel.hide()
        features = getattr(self.controller, 'features', None)
        if not features:
            return
        if not self._media_watch and hasattr(features, 'completed'):
            self._media_watch = True
            features.completed.connect(self._on_media_completed)
        features.request('media:refresh')

    def _on_media_completed(self, completion):
        action, _gen, data, error = completion
        if action != 'media:refresh':
            return
        features = getattr(self.controller, 'features', None)
        if features and hasattr(features, 'completed') and self._media_watch:
            try:
                features.completed.disconnect(self._on_media_completed)
            except (TypeError, RuntimeError):
                pass
            self._media_watch = False
        pet = getattr(self.controller, 'pet', None)
        if pet is None or getattr(getattr(features, 'panel', None), 'isVisible', lambda: False)():
            return
        if error:
            pet.show_critique(error)
            return
        media = (data.get('status') or {}).get('media') if isinstance(data, dict) else None
        if isinstance(media, dict) and media.get('available'):
            title = media.get('title') or '未知曲目'
            artist = media.get('artist') or ''
            head = f'🎵 {title}' + (f' - {artist}' if artist else '')
            raw_text = str(data.get('text', '') or '')
            lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip() and not ln.strip().startswith('{') and not ln.strip().startswith('"')]
            tail = lines[-1] if lines else ''
            pet.show_critique(f'{head}\n{tail}' if tail else head)
        else:
            raw_text = str(data.get('text', '') if isinstance(data, dict) else '')
            pet.show_critique('🎵 系统媒体：暂无正在播放的歌曲' if 'false' in raw_text.lower() or not raw_text else raw_text[:160])

    def _do_outfit(self):
        if self.controller and getattr(self.controller, 'pet', None):
            self.controller.pet.cycle_next_outfit()

    def _style_popup(self, menu):
        if self.theme is not None:
            self.theme.style_menu(menu)

    def _do_action_menu(self):
        pet = getattr(self.controller, 'pet', None)
        if pet is None:
            return
        btn = self.buttons['action_lib']
        menu = QMenu(self)
        actions = getattr(pet, 'actions', None)
        if isinstance(actions, dict) and actions:
            groups = {}
            for key, row in actions.items():
                category = row.get('category', '其他')
                if category not in groups:
                    groups[category] = menu.addMenu(category)
                choice = groups[category].addAction(row.get('title', key))
                choice.setCheckable(True)
                choice.setChecked(key == getattr(pet, 'current_action_key', None))
                choice.triggered.connect(lambda _checked=False, selected=key: pet.play_action(selected))
        else:
            for label, fname in (('元气自信 (默认)', 'avatar_standing.png'),
                                 ('认真工作 (半身)', 'avatar_bust.png'),
                                 ('吓一跳', 'avatar_shocked.png'),
                                 ('温柔松一口气', 'avatar_relieved.png')):
                choice = menu.addAction(label)
                choice.setCheckable(True)
                choice.setChecked(fname == getattr(pet, 'current_filename', ''))
                choice.triggered.connect(lambda _checked=False, f=fname: pet.change_outfit(f))
        self._style_popup(menu)
        menu.exec(btn.mapToGlobal(btn.rect().bottomLeft()))
        menu.deleteLater()

    def _do_feed_menu(self):
        features = getattr(self.controller, 'features', None)
        if features is None:
            return
        from pet_features.events import FOODS
        btn = self.buttons['feed_ext']
        menu = QMenu(self)
        for key, (label, _lines) in FOODS.items():
            act = menu.addAction(label)
            act.triggered.connect(lambda _checked=False, k=key: (self.panel.hide(), features.request('feed:' + k)))
        self._style_popup(menu)
        menu.exec(btn.mapToGlobal(btn.rect().bottomLeft()))
        menu.deleteLater()

    def _do_mirror(self):
        features = getattr(self.controller, 'features', None)
        pet = getattr(self.controller, 'pet', None)
        if features and hasattr(features, '_set_mirrored'):
            curr = bool(features.cfg.get('resources', {}).get('mirrored', getattr(pet, 'manual_mirrored', False)))
            features._set_mirrored(not curr)
            self.refresh_states()

    def _do_desktop(self):
        self.panel.hide()
        dc = getattr(self.controller, 'desktop_control', None)
        if dc:
            dc.open()

    def _do_stop_desktop(self):
        self.panel.hide()
        dc = getattr(self.controller, 'desktop_control', None)
        if dc:
            dc.stop()

    def _do_tts(self):
        if self.controller and getattr(self.controller, 'pet', None):
            self.controller.pet.toggle_tts.emit()
            self.refresh_states()

    def _do_auto(self):
        if self.controller and getattr(self.controller, 'pet', None):
            self.controller.pet.toggle_auto.emit()
            self.refresh_states()

    def _do_perch(self):
        if self.theme is not None:
            if self.theme.cfg.get('enabled') and self.theme.panel.perch.isChecked() and self.theme.detached:
                self.theme.dock_to_composer()
            else:
                checkbox = self.theme.panel.perch
                want = not checkbox.isChecked() if self.theme.cfg['enabled'] else True
                if want:
                    self.theme.dock_to_composer()
                else:
                    checkbox.setChecked(False)
                    self.theme.panel.save_settings()
            self.refresh_states()

    def _do_sleep(self):
        self.panel.hide()
        features = getattr(self.controller, 'features', None)
        pet = getattr(self.controller, 'pet', None)
        if features:
            sleeping = bool(getattr(pet, 'feature_sleeping', False))
            features.request('tools:wake' if sleeping else 'tools:sleep')

    def _do_lock(self):
        self.panel.hide()
        features = getattr(self.controller, 'features', None)
        if features:
            features.request('tools:toggle_input_lock')

    def _do_settings(self):
        self.panel.hide()
        if self.controller and getattr(self.controller, 'pet', None):
            self.controller.pet.open_settings.emit()

    def _do_features_settings(self):
        self.panel.hide()
        win = getattr(self.controller, 'settings_win', None)
        if win and hasattr(win, 'open_features'):
            win.open_features()

    def _do_theme(self):
        self.panel.hide()
        if self.controller and getattr(self.controller, 'settings_win', None):
            win = self.controller.settings_win
            win.tabs.setCurrentIndex(win.theme_tab)
            win.open_window()

    def _do_quit(self):
        self.panel.hide()
        if self.controller and getattr(self.controller, 'pet', None):
            self.controller.pet.quit_app.emit()


class OriginalPanel(QWidget):
    """统一互动小窗口（400×384）：零方框、无卡顿，支持「小七控制」与「哈基米六页」无缝切换。"""
    native_requested = pyqtSignal(dict)
    command_requested = pyqtSignal(str, object)

    def __init__(self, port, name='小七', controller=None, theme=None, defer_web=False):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle('小七 · 互动面板')
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.resize(400, 384)
        self.setMinimumSize(360, 340)
        self.port, self.name, self.tab, self.ready = port, name, 'care', False
        self.controller = controller
        self.theme = theme
        self.local_state = LocalPanelState(theme)
        self._local_snapshot = None
        self._local_ui_snapshot = None
        self.mode = 'xiaoqi' if defer_web else 'original'
        self.pending = []
        self._last_style_key = None
        self.view = None
        self.profile = None
        self.requests = None
        self.channel = None
        self.bridge = None
        self.backend_online = None
        self._probe = None
        self._disposed = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.shell = QFrame(self)
        self.shell.setObjectName('PanelShell')
        outer.addWidget(self.shell)

        shell_layout = QVBoxLayout(self.shell)
        shell_layout.setContentsMargins(1, 1, 1, 1)
        shell_layout.setSpacing(0)

        self.header = _PanelHeader(self, name)
        shell_layout.addWidget(self.header)

        self.stack = QStackedWidget(self.shell)
        shell_layout.addWidget(self.stack, 1)

        # Page 0: 原生小七控制页（0ms秒开，全部原右键菜单功能）
        self.xiaoqi_page = XiaoqiControlPage(self, controller=controller, theme=theme)
        self.stack.addWidget(self.xiaoqi_page)

        # Page 1: 原版六页互动 WebEngine 容器（按需初始化，避免右键面板无谓创建内核）
        self.web_container = QWidget(self.shell)
        self._web_layout = QStackedLayout(self.web_container)
        self._web_layout.setContentsMargins(0, 0, 0, 0)

        self.error = QWidget(self.web_container)
        self.error.setObjectName('PanelError')
        error_layout = QVBoxLayout(self.error)
        error_layout.setContentsMargins(24, 24, 24, 24)
        error_layout.setSpacing(10)
        error_layout.addStretch()
        message = QLabel('本地互动页面未能加载。\n请重新加载；无需启动旧桌宠或主题后台。\n也可切换到「小七控制」。', self.error)
        message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        message.setWordWrap(True)
        error_layout.addWidget(message)
        retry = QPushButton('重新加载本地面板', self.error)
        retry.setObjectName('PrimaryCardBtn')
        retry.setMinimumHeight(34)
        retry.clicked.connect(self.reload)
        error_layout.addWidget(retry)
        to_xiaoqi = QPushButton('切回「小七控制」', self.error)
        to_xiaoqi.setObjectName('SubBtn')
        to_xiaoqi.setMinimumHeight(32)
        to_xiaoqi.clicked.connect(lambda: self.switch_mode('xiaoqi'))
        error_layout.addWidget(to_xiaoqi)
        error_layout.addStretch()
        self._web_layout.addWidget(self.error)

        self.stack.addWidget(self.web_container)
        if not defer_web:
            self._ensure_web()
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.hide)
        self.apply_theme('crystal', 58)
        self.switch_mode(self.mode, load_web=False)

    def _ensure_web(self):
        if self.view is not None:
            return
        from PyQt6.QtWebChannel import QWebChannel
        from PyQt6.QtWebEngineCore import (
            QWebEnginePage,
            QWebEngineProfile,
            QWebEngineScript,
        )
        from PyQt6.QtWebEngineWidgets import QWebEngineView

        self.view = QWebEngineView(self.web_container)
        self.profile = QWebEngineProfile(self)
        self.view.setPage(QWebEnginePage(self.profile, self.view))
        self.view.page().setBackgroundColor(QColor(0, 0, 0, 0))
        self.view.page().setAudioMuted(True)
        self.requests = _make_local_requests(get_asset_path('hakimi_panel'), self.view.page())
        self.profile.setUrlRequestInterceptor(self.requests)
        self.channel = QWebChannel(self.view.page())
        self.bridge = NativeBridge(self.channel)
        self.channel.registerObject('xiaoqi', self.bridge)
        self.view.page().setWebChannel(self.channel)
        self.bridge.received.connect(self._native)

        resource = QFile(':/qtwebchannel/qwebchannel.js')
        if not resource.open(QIODevice.OpenModeFlag.ReadOnly):
            raise RuntimeError('缺少Qt页面桥接资源')
        channel_js = bytes(resource.readAll()).decode('utf-8')
        resource.close()

        bootstrap = QWebEngineScript()
        bootstrap.setName('小七原生桥接')
        bootstrap.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        bootstrap.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        bootstrap.setSourceCode(channel_js + '\n' + Path(
            get_asset_path('hakimi_panel/local_bridge.js')).read_text(encoding='utf-8'))
        self.view.page().scripts().insert(bootstrap)
        self.view.loadFinished.connect(self._loaded)
        self._web_layout.addWidget(self.view)

    def apply_theme(self, preset, opacity):
        key = (preset, opacity)
        if key == self._last_style_key:
            return
        self._last_style_key = key
        p = preset if preset in COLORS else 'crystal'
        a, b, c = COLORS[p]
        border = BORDER_LINES.get(p, BORDER_LINES['crystal'])
        alpha = round(effective_alpha(opacity), 3)
        self.setStyleSheet(f'''
QFrame#PanelShell {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba({a},{alpha}), stop:0.54 rgba({b},{alpha}), stop:1 rgba({c},{alpha}));
    border: 1px solid {border};
    border-radius: 15px;
}}
QFrame#PanelHeader {{
    background: rgba(10, 12, 30, 0.24);
    border: none;
    border-bottom: 1px solid rgba(210, 220, 255, 0.16);
    border-top-left-radius: 14px;
    border-top-right-radius: 14px;
}}
QLabel#PanelBrand {{
    color: #f4d898;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 12px;
    font-weight: 700;
    background: transparent;
}}
QLabel#SectionTitle {{
    color: rgba(226, 230, 252, 0.72);
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 11px;
    font-weight: 600;
    padding-left: 2px;
    background: transparent;
}}
QPushButton#ModeTab {{
    background: rgba(140, 152, 216, 0.14);
    color: rgba(236, 240, 255, 0.82);
    border: 1px solid rgba(204, 214, 255, 0.18);
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#ModeTab:hover {{
    background: rgba(154, 174, 242, 0.26);
    color: #ffffff;
}}
QPushButton#ModeTab[active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(132,174,255,0.42), stop:1 rgba(246,162,218,0.36));
    border-color: rgba(220, 228, 255, 0.52);
    color: #ffffff;
}}
QPushButton#PanelClose {{
    background: rgba(255, 255, 255, 0.08);
    color: rgba(240, 242, 255, 0.85);
    border: 1px solid rgba(210, 220, 255, 0.20);
    border-radius: 12px;
    font-size: 14px;
    font-weight: bold;
    padding: 0px;
}}
QPushButton#PanelClose:hover {{
    background: rgba(245, 166, 216, 0.42);
    color: #ffffff;
}}
QPushButton#PrimaryCardBtn, QPushButton#ToolCardBtn, QPushButton#SubBtn {{
    background: rgba(140, 156, 222, 0.15);
    color: #f7f6ff;
    border: 1px solid rgba(204, 214, 255, 0.22);
    border-radius: 10px;
    padding: 4px 8px;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton#PrimaryCardBtn {{
    font-weight: 600;
}}
QPushButton#ToolCardBtn, QPushButton#SubBtn {{
    font-size: 11px;
}}
QPushButton#PrimaryCardBtn:hover, QPushButton#ToolCardBtn:hover, QPushButton#SubBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(132,174,255,0.34), stop:1 rgba(246,162,218,0.30));
    border-color: rgba(220, 228, 255, 0.48);
}}
QPushButton#PrimaryCardBtn[active="true"], QPushButton#ToolCardBtn[active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(132,178,255,0.44), stop:1 rgba(246,162,220,0.40));
    border-color: rgba(244, 216, 152, 0.65);
    color: #fff8e2;
}}
QPushButton#ToolCardBtn:disabled {{
    color: rgba(200, 196, 220, 0.45);
    background: rgba(80, 76, 110, 0.16);
    border-color: rgba(204, 214, 255, 0.10);
}}
QPushButton#DangerBtn {{
    background: rgba(244, 114, 156, 0.16);
    color: #ffd6e4;
    border: 1px solid rgba(253, 164, 175, 0.28);
    border-radius: 10px;
    padding: 4px 8px;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#DangerBtn:hover {{
    background: rgba(244, 114, 156, 0.42);
    border-color: rgba(253, 164, 175, 0.65);
    color: #ffffff;
}}
QWidget#PanelError {{
    background: transparent;
}}
QScrollArea#XiaoqiScroll, QWidget#XiaoqiScrollBody {{
    background: transparent;
    border: none;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 5px;
    margin: 4px 2px 4px 0px;
}}
QScrollBar::handle:vertical {{
    background: rgba(204, 214, 255, 0.28);
    border-radius: 2px;
    min-height: 24px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
    height: 0px;
}}
QWidget#PanelError QLabel {{
    color: #eee8ff;
    font-size: 12px;
    background: transparent;
}}
''')

    def switch_mode(self, mode, load_web=True):
        self.mode = 'xiaoqi' if mode == 'xiaoqi' else 'original'
        self.stack.setCurrentIndex(0 if self.mode == 'xiaoqi' else 1)
        for btn, active in ((self.header.btn_xiaoqi, self.mode == 'xiaoqi'),
                            (self.header.btn_original, self.mode == 'original')):
            btn.setProperty('active', active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if self.mode == 'xiaoqi':
            self.xiaoqi_page.refresh_states()
        elif load_web and not self.ready:
            self.reload()

    def reload(self):
        if self._disposed:
            return
        self.ready = False
        # 新文档必须重新接收完整本地快照，不能沿用上一页的“已同步”缓存。
        self._local_snapshot = None
        self._local_ui_snapshot = None
        self._show_web(False)
        self._ensure_web()
        self.view.load(self.local_url())

    def local_url(self):
        url = QUrl.fromLocalFile(get_asset_path('hakimi_panel/pet-window.html'))
        url.setQuery('view=panel&tab=' + self.tab)
        return url

    def _show_web(self, visible):
        if self.view is not None:
            self.view.setVisible(visible)
        self.error.setVisible(not visible)
        self._web_layout.setCurrentWidget(self.view if visible else self.error)
        if not visible:
            self.error.raise_()

    def backend_status(self, online):
        if self._disposed:
            return
        self.backend_online = bool(online)
        if self.ready:
            self._emit_local('cdp-status', {'connected': bool(online)})

    def open_near(self, pet, tab='care', mode='original', anchor_pos=None):
        self.tab = tab if tab in TABS else 'care'
        if anchor_pos is not None:
            tx = anchor_pos.x() - self.width() // 2
            ty = anchor_pos.y() - self.height() // 2
        else:
            tx = pet.x() - self.width() + pet.width()
            ty = pet.y() - self.height() - 8
        screen = pet.screen()
        if screen:
            area = screen.availableGeometry()
            tx = max(area.left() + 6, min(tx, area.right() - self.width() - 6))
            ty = max(area.top() + 6, min(ty, area.bottom() - self.height() - 6))
        self.move(tx, ty)
        self.switch_mode(mode, load_web=(mode == 'original'))
        self.show()
        self.raise_()
        self.activateWindow()
        if self.mode == 'original' and self.ready:
            self.view.page().runJavaScript('document.querySelector(' +
                json.dumps('.qp-tab[data-tab="' + self.tab + '"]') + ')?.click()')

    def command(self, cmd, arg=None, *, notify=True):
        if cmd not in ('feed', 'wand', 'pat', 'quota', 'stroll', 'nap', 'groom'):
            return
        if not self.ready:
            self.pending.append((cmd, arg, notify))
            self.pending = self.pending[-8:]
            self.reload()
            return
        self.view.page().runJavaScript('sendPetCmd(' + json.dumps(cmd) + ',' + json.dumps(arg)
                                      + ',' + json.dumps(notify) + ')')

    def _loaded(self, ok):
        if self._disposed or not self.view.url().isLocalFile():
            return
        self.ready = bool(ok)
        self._show_web(bool(ok))
        if not ok:
            self.pending.clear()
            return
        # 性能关键补丁：关闭透明 WebView 下无效却极度拖慢帧率的 backdrop-filter 与高频鼠标径向光斑，
        # 同时去除内层重复边距与双边框，让原版六页与外层容器无缝融合且丝滑流畅。
        self.view.page().runJavaScript('''
(() => {
  document.documentElement.setAttribute('data-gh-specular', '0');
  if (!document.getElementById('xiaoqi-perf-css')) {
    const s = document.createElement('style');
    s.id = 'xiaoqi-perf-css';
    s.textContent = `
      *, *::before, *::after {
        -webkit-backdrop-filter: none !important;
        backdrop-filter: none !important;
      }
      body.panel-only #quick-panel {
        inset: 0 !important;
        border-radius: 0 0 14px 14px !important;
        border: none !important;
        box-shadow: none !important;
        background-image: none !important;
        background: transparent !important;
      }
      body.panel-only #quick-panel::before { display: none !important; }
      body.panel-only .qp-head { display: none !important; }
    `;
    document.head.appendChild(s);
  }
  const brandName = ''' + json.dumps(self.name) + ''';
  const brandNode = document.getElementById('qp-name');
  if (brandNode) {
    brandNode.textContent = brandName;
    new MutationObserver(() => {
      if (brandNode.textContent !== brandName) brandNode.textContent = brandName;
    }).observe(brandNode, {childList: true, characterData: true, subtree: true});
  }
  const originalSend = window.sendPetCmd;
  if (typeof originalSend === 'function') {
    window.sendPetCmd = (cmd, arg = null, notify = true) => {
      // 只走本地动作桥；禁止原方法再次发旧后台HTTP命令。
      try {
        if (cmd === 'acc' && typeof arg === 'string' && typeof handleAccessoryClick === 'function') {
          economyTrade('accessory', arg);
          return;
        } else if (cmd === 'checkin' && typeof doDailyCheckIn === 'function') {
          doDailyCheckIn();
        } else if (cmd === 'claimQuest' && typeof arg === 'string' && typeof claimDailyQuest === 'function') {
          claimDailyQuest(arg);
        } else if (cmd === 'fortune' && typeof drawDailyFortune === 'function') {
          drawDailyFortune();
        }
        if (typeof renderQuickPanel === 'function') {
          renderQuickPanel();
        }
      } catch (_e) {}
      if (notify) window.__xiaoqiSend({type: 'command', cmd, arg});
    };
  }
  // 原页面主题按钮由本地API处理一次，不再叠加捕获监听重复保存。
  document.addEventListener('change', e => {
    // 停靠由本地API转发一次，不与原页面change处理重复执行。
  }, true);
  window.hidePet = () => window.__xiaoqiSend({type: 'close'});
  document.querySelector('.qp-head')?.addEventListener('mousedown', e => {
    if (e.button === 0 && !e.target.closest('button')) window.__xiaoqiSend({type: 'dragPanel'});
  });
  document.addEventListener('wheel', e => {
    if (e.target.closest('select,input[type=number],input[type=range]')) e.preventDefault();
  }, {passive: false});
})();
''')
        self._sync_local(force=True)
        if not hasattr(self, '_local_timer'):
            self._local_timer = QTimer(self)
            self._local_timer.setInterval(1000)
            self._local_timer.timeout.connect(self._sync_local)
            self._local_timer.start()
        for cmd, arg, notify in self.pending:
            self.command(cmd, arg, notify=notify)
        self.pending.clear()

    def _emit_local(self, name, data):
        if self.view is not None:
            self.view.page().runJavaScript('window.__xiaoqiEmit?.(' +
                json.dumps(name) + ',' + json.dumps(data, ensure_ascii=False) + ')')

    def _sync_local(self, force=False):
        if self._disposed or not self.ready or (not force and not self.isVisible()):
            return
        snapshot = self.local_state.snapshot()
        if snapshot != self._local_snapshot:
            self._local_snapshot = snapshot
            self._emit_local('prefs', snapshot)
        pet = getattr(self.theme, 'pet', None)
        controls = getattr(self.theme, 'controls', None)
        ui_state = {
            'wandMode': bool(getattr(pet, 'wand_mode', False)),
            'strollActive': bool(getattr(controls, '_stroll_active', False))}
        if ui_state != self._local_ui_snapshot:
            self._local_ui_snapshot = ui_state
            self._emit_local('pet-cmd', {'cmd': 'uiState', 'arg': ui_state})

    def _local_api(self, request):
        identity = request.get('id')
        if type(identity) is not int or not 0 < identity < 1000000000:
            return
        path, method = request.get('path', ''), request.get('method', 'GET')
        result = {'ok': True}
        try:
            body = request.get('body')
            body = json.loads(body) if isinstance(body, str) else (body or {})
            if not isinstance(body, dict):
                raise TypeError('本地请求参数无效')
            if path == '/api/pet-economy' and method == 'POST':
                from hakimi_economy import transact
                store = self.local_state._store()
                if store is None:
                    raise ValueError('本地养成尚未就绪')
                result['transaction'] = transact(store, body.get('action'), body.get('item'), body.get('quantity', 1))
                refresh = getattr(self.theme, 'refresh_accessories', None)
                if callable(refresh):
                    refresh()
                result['prefs'] = self.local_state.snapshot()
                self._local_snapshot = None
                self._sync_local(force=True)
            elif path == '/api/pet-prefs' and method == 'POST':
                result['prefs'] = self.local_state.patch(body, request.get('careBase'))
                if 'petDockMode' in body:
                    self.native_requested.emit({'type': 'setBound', 'bound': body['petDockMode'] == 'composer'})
                self._local_snapshot = None
                self._sync_local(force=True)
            elif path == '/api/pet-prefs' and method == 'GET':
                result = self.local_state.snapshot()
            elif path == '/sheets/manifest.json' and method == 'GET':
                result = json.loads(Path(get_asset_path('hakimi_fx/sheets/manifest.json')).read_text(encoding='utf-8'))
            elif path == '/health' and method == 'GET':
                result = {'ok': True, 'cdpConnected': bool(self.backend_online), 'local': True}
            elif path == '/api/pet-cmd' and method == 'POST' and isinstance(body.get('cmd'), str):
                self.command_requested.emit(body['cmd'], body.get('arg'))
            elif path == '/api/pet-dock' and method == 'POST':
                self.native_requested.emit({'type': 'setBound', 'bound': body.get('dockMode') == 'composer'})
            elif path == '/api/pet-toggle' and method == 'POST':
                if body.get('visible') is False:
                    self.native_requested.emit({'type': 'close'})
                else:
                    raise ValueError('本地面板不启动或恢复旧桌宠')
            elif path == '/api/quota' and method == 'GET':
                # 只显示现有服务商状态；不从原插件导入账号或配额密钥。
                features = getattr(self.controller, 'features', None)
                value = getattr(features, 'snapshot', {}).get('balance', {})
                result = {'ok': bool(value), 'source': '小七当前服务商',
                          'message': value.get('summary', '') if isinstance(value, dict) else '',
                          'models': [], 'remainingPct': None}
            elif method == 'POST' and (path == '/api/theme-preset' or (
                    path == '/api/wallpaper' and set(body) == {'themePreset'})):
                preset = body.get('themePreset')
                if preset not in ('crystal', 'velvet', 'aurora'):
                    old = self.local_state.snapshot()['themePreset']
                    choices = ('crystal', 'velvet', 'aurora')
                    preset = choices[(choices.index(old) + 1) % 3] if old in choices else 'crystal'
                self.local_state.patch({'themePreset': preset})
                self.native_requested.emit({'type': 'setTheme', 'preset': preset})
                result['themePreset'] = preset
            else:
                raise ValueError('此项属于IDE主题后台功能；本地互动不依赖它，也不会启动旧桌宠。'
                                 if path in ('/api/wallpaper', '/api/pick-wallpaper', '/api/agv-action',
                                     '/api/relaunch-antigravity', '/api/bg-dim') else
                                 '此项为原插件管理功能。请使用小七设置中心，个人配置与密钥不会导入旧插件。')
        except (ValueError, TypeError, OSError, KeyError) as exc:
            result = {'ok': False, 'error': str(exc)}
            pet = getattr(self.theme, 'pet', None)
            if pet is not None:
                pet.show_critique(str(exc))
        if not self._disposed and self.view is not None:
            self.view.page().runJavaScript('window.__xiaoqiReply?.(' + str(identity) + ',' +
                                          json.dumps(result, ensure_ascii=False) + ')')

    def _native(self, body):
        if self._disposed:
            return
        if body['type'] == 'localApi':
            self._local_api(body)
        elif body['type'] == 'panel' and body.get('open') is False:
            self.hide()
        elif body['type'] == 'dragPanel' and self.windowHandle():
            self.windowHandle().startSystemMove()
        elif body['type'] == 'command' and isinstance(body.get('cmd'), str):
            self.command_requested.emit(body['cmd'], body.get('arg'))
        else:
            self.native_requested.emit(body)

    def resizeEvent(self, event):
        super().resizeEvent(event)

    def dispose(self):
        self._disposed = True
        if hasattr(self, '_local_timer'):
            self._local_timer.stop()
        if self._probe is not None:
            probe, self._probe = self._probe, None
            probe.abort()
            probe.deleteLater()
        self.hide()
        self.pending.clear()
        if self.view is not None:
            self.view.stop()
            self.view.setUrl(QUrl('about:blank'))
