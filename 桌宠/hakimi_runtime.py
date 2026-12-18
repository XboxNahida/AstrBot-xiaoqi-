"""小七独立联动本地IDE；工作状态与模型请求、物理动作独立仲裁。"""
import copy
import time

from PyQt6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from codex_monitor import CodexMonitor
from hakimi_accessories import ACCESSORY_NAMES
from hakimi_style import ThemePainter
from hakimi_transport import ThemeLink
from hakimi_windows import composer_position, composer_snap_pct, foreground_ide
from peripheral_config import DEVICES, MAX_DISPLAY_DEVICES, sample_max_age

STATES = {'idle': '空闲', 'think': '思考中', 'tool': '执行工具', 'wait': '等待输入',
          'result': '已回复', 'success': '任务完成', 'error': '任务报错',
          'read': '查看文件', 'edit': '编辑文件', 'test': '验证 / 构建', 'cancelled': '已停止'}

STATE_DOTS = {
    'think': '#93c5fd',
    'tool': '#8fb8ff',
    'wait': '#fde68a',
    'result': '#6ee7b7',
    'success': '#6ee7b7',
    'error': '#fda4af',
    'idle': '#cbd5e1',
    'read': '#a5d8ff', 'edit': '#c4b5fd', 'test': '#67e8f9', 'cancelled': '#cbd5e1',
}


class IdeStatusBadge(QWidget):
    """抗锯齿透明玻璃态 IDE 状态胶囊；零黑角、仅在非空闲时展示，自动避让底部快捷条。"""
    def __init__(self):
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.pill = QFrame(self)
        self.pill.setObjectName('IdeStatusPill')
        self.pill.setStyleSheet(
            'QFrame#IdeStatusPill{'
            'background:qlineargradient(x1:0,y1:0,x2:1,y2:1,'
            'stop:0 rgba(16,30,70,0.88),stop:1 rgba(50,24,64,0.86));'
            'border:1px solid rgba(214,224,255,0.34);'
            'border-radius:11px;}'
        )
        outer.addWidget(self.pill)
        rows = QVBoxLayout(self.pill)
        rows.setContentsMargins(9, 3, 10, 3)
        rows.setSpacing(3)
        self.rows = {}
        self._text = ''
        for source in ('Antigravity', 'Codex'):
            widget = QWidget(self.pill)
            widget.setStyleSheet('background:transparent;border:none;')
            row = QHBoxLayout(widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            dot = QFrame(widget)
            dot.setFixedSize(6, 6)
            row.addWidget(dot)
            label = QLabel('', widget)
            label.setStyleSheet('background:transparent;border:none;color:#f7f6ff;'
                               'font-family:"Microsoft YaHei UI","Segoe UI",sans-serif;'
                               'font-size:11px;font-weight:600;')
            row.addWidget(label)
            rows.addWidget(widget)
            self.rows[source] = (widget, dot, label)
            widget.hide()
        self.label = self.rows['Antigravity'][2]

    def set_state(self, state):
        self.set_states({'Antigravity': state})

    def set_states(self, states):
        lines = []
        for source, (widget, dot, label) in self.rows.items():
            state = states.get(source, 'idle')
            active = state != 'idle'
            widget.setVisible(active)
            if active:
                color = STATE_DOTS.get(state, '#93c5fd')
                dot.setStyleSheet(f'background:{color};border-radius:3px;border:none;')
                text = source + '：' + STATES.get(state, state)
                label.setText(text)
                lines.append(text)
        self._text = '\n'.join(lines)
        self.adjustSize()
        if not lines:
            self.hide()

    def setText(self, text):
        self._text = text
        self.label.setText(text)
        self.adjustSize()

    def text(self):
        return self._text


class PeripheralStatusBadge(QWidget):
    """独立外设气泡：最多三个设备单行横排，长名称省略，设备间距12px。"""
    def __init__(self):
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame(self)
        card.setObjectName('PeripheralStatusCard')
        card.setStyleSheet('QFrame#PeripheralStatusCard{'
                          'background:qlineargradient(x1:0,y1:0,x2:1,y2:1,'
                          'stop:0 rgba(16,30,70,0.88),stop:1 rgba(50,24,64,0.86));'
                          'border:1px solid rgba(214,224,255,0.34);border-radius:11px;}')
        outer.addWidget(card)
        self.row = QHBoxLayout(card)
        self.row.setContentsMargins(10, 5, 10, 5)
        self.row.setSpacing(12)
        self.device_labels, self._devices = [], ()

    def set_devices(self, devices):
        devices = tuple(devices)[:MAX_DISPLAY_DEVICES]
        if devices == self._devices:
            return
        self._devices = devices
        while self.row.count():
            widget = self.row.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.device_labels = []
        for name, status in devices:
            device = QWidget()
            device.setStyleSheet('background:transparent;border:none;')
            item = QHBoxLayout(device)
            item.setContentsMargins(0, 0, 0, 0)
            item.setSpacing(6)
            labels = []
            for column, text in enumerate((name, status)):
                label = QLabel(text)
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(False)
                label.setStyleSheet('background:transparent;border:none;color:#f7f6ff;'
                                   'font-family:"Microsoft YaHei UI","Segoe UI",sans-serif;'
                                   'font-size:11px;font-weight:600;')
                if column == 0:
                    label.ensurePolished()
                    label.setToolTip(name)
                    label.setText(label.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, 88))
                item.addWidget(label)
                label.show()
                labels.append(label)
            self.device_labels.append(tuple(labels))
            self.row.addWidget(device)
            device.show()
        self.row.activate()
        self.adjustSize()

    def text(self):
        return '   '.join(f'{name}：{status}' for name, status in self._devices)


class ThemeRuntime(QObject):
    event_received = pyqtSignal(int, str, dict)
    status_received = pyqtSignal(int, str)

    def __init__(self, controller, panel):
        super().__init__(controller)
        self.controller, self.panel, self.pet = controller, panel, controller.pet
        self.cfg = copy.deepcopy(panel.config)
        self.link = None
        self.closed, self.online, self.cdp = False, False, False
        self.generation = 0
        self.rect = None
        self.state = 'idle'
        self.codex_state = 'idle'
        self.codex_stamp = 0.
        self.ide_changed = {'Antigravity': 0., 'Codex': 0.}
        self.previous_state = None
        self.owned_action = None
        self.detached = False
        self.desktop_pos = None
        self.retry_at = 0
        self.disconnected_at = None
        self._drag_started_at = None
        self._drag_origin = None
        self._click_releasing = False
        self.painter = ThemePainter()
        from hakimi_perch import ComposerPerchView
        self.perch_view = ComposerPerchView(self.pet, getattr(controller, 'features', None))
        from hakimi_controls import CompanionControls
        self.controls = CompanionControls(self)
        from hakimi_interactions import InteractionCoordinator
        self.interactions = InteractionCoordinator(self)
        self.badge = IdeStatusBadge()
        self.peripheral_badge = PeripheralStatusBadge()
        self.controls.bar.installEventFilter(self)
        self.codex_monitor = CodexMonitor(self, autostart=False)
        self.codex_monitor.changed.connect(self._codex_state)
        self.codex_monitor.set_enabled(self.interactions.store.data['codex_enabled'])
        self.codex_monitor.start()
        self.event_received.connect(self._event)
        self.status_received.connect(self._status)
        panel.settings_saved.connect(self.apply)
        self.pet.installEventFilter(self)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.apply(self.cfg)

    def apply(self, cfg):
        keep_link = (
            self.cfg.get('enabled') and cfg.get('enabled')
            and self.cfg.get('port') == cfg.get('port')
            and self.link is not None and not self.link.stopped.is_set()
        )
        old_perch = bool(self.cfg.get('perch'))
        self.cfg = copy.deepcopy(cfg)
        self.cfg.setdefault('equipped_acc', 'none')
        self.refresh_accessories()
        if keep_link:
            if not self.cfg['perch']:
                self._leave()
            elif not old_perch:
                self.detached = False
            if not self.cfg['work_actions']:
                self._release_action()
                self.badge.hide()
            if self.cfg['sync_theme'] and self.cfg['preset'] != 'original':
                self.link.send('/api/theme-preset', {'themePreset': self.cfg['preset']})
            self.link.send('/api/pet-prefs', {'petPerchPct': self.cfg['perch_pct']})
            self.tick()
            return
        self.generation += 1
        if self.link:
            self.link.stop()
        self.online, self.cdp, self.rect = False, False, None
        self.disconnected_at = None
        self.state, self.previous_state = 'idle', None
        self.detached = False
        self._leave()
        self._release_action()
        self.badge.hide()
        self.retry_at = 0
        self.tick()

    def _start(self):
        generation = self.generation
        self.link = ThemeLink(self.cfg['port'],
            lambda name, body: self.event_received.emit(generation, name, body),
            lambda message: self.status_received.emit(generation, message))
        self.link.start()
        if self.cfg['sync_theme'] and self.cfg['preset'] != 'original':
            self.link.send('/api/theme-preset', {'themePreset': self.cfg['preset']})
        self.link.send('/api/pet-prefs', {'petPerchPct': self.cfg['perch_pct']})

    def _status(self, generation, message):
        if self.closed or generation != self.generation:
            return
        self.online = message.startswith('已连接')
        self.panel.status_label.setText(message)
        if self.controls.window is not None:
            self.controls.window.backend_status(self.online)
        if self.online:
            self.disconnected_at = None
        else:
            if self.disconnected_at is None:
                self.disconnected_at = time.monotonic()
            self.interactions.reset_ide()
            self.state = 'idle'
            self._antigravity_disconnected()

    def _antigravity_disconnected(self):
        # 只释放Antigravity持有的动作；Codex保持独立工作。
        if self.previous_state and self.previous_state[0] == 'Antigravity':
            self._release_action()
            self.previous_state = None
        self._ide_visuals()

    def _event(self, generation, name, body):
        if self.closed or generation != self.generation or not self.cfg['enabled']:
            return
        if name == 'cdp-status':
            self.cdp = body.get('connected') is True
            if not self.cdp:
                self.interactions.reset_ide()
                self.rect = None
                self.state = 'idle'
                self._leave()
                self._antigravity_disconnected()
        elif name == 'composer-rect':
            self.rect = body
        elif name == 'work-state' and body.get('state') in STATES:
            if self.state != body['state']:
                self.ide_changed['Antigravity'] = time.monotonic()
            self.state = body['state']
            if self.interactions.on_ide_state(self.state):
                self.previous_state = ('Antigravity', self.state)
        elif name == 'prefs':
            changed = False
            if (self.cfg['follow_theme'] and self.cfg['preset'] != 'original'
                    and body.get('themePreset') in ('crystal', 'velvet', 'aurora')
                    and body['themePreset'] != self.cfg['preset']):
                self.cfg['preset'] = body['themePreset']
                self.panel.preset.setCurrentIndex(self.panel.preset.findData(self.cfg['preset']))
                self.panel.config['preset'] = self.cfg['preset']
                changed = True
            size_px = body.get('sizePx')
            if isinstance(size_px, (int, float)) and 120 <= int(size_px) <= 420:
                target_h = int(size_px)
                if int(self.controller.config_mgr.get('target_height', 240)) != target_h:
                    self.controller.config_mgr.save({'target_height': target_h})
                if hasattr(self.pet, 'update_size'):
                    self.pet.update_size(target_h)
            care = body.get('care')
            if isinstance(care, dict):
                acc = care.get('equippedAcc')
                if acc in ACCESSORY_NAMES and acc != self.cfg.get('equipped_acc'):
                    self.cfg['equipped_acc'] = acc
                    self.panel.config['equipped_acc'] = acc
                    if hasattr(self.pet, 'set_accessory'):
                        self.pet.set_accessory(acc)
                    changed = True
            # 两套桌宠独立：原挂件的桌面/停靠状态不覆盖小七本地开关。
            perch_pct = body.get('petPerchPct')
            if isinstance(perch_pct, (int, float)) and 6 <= int(perch_pct) <= 94:
                pct = int(perch_pct)
                if pct != self.cfg['perch_pct']:
                    self.cfg['perch_pct'] = pct
                    self.panel.perch_pct.setValue(pct)
                    self.panel.config['perch_pct'] = pct
                    changed = True
            if changed:
                try:
                    self.panel.store.save(self.cfg)
                except OSError:
                    self.panel.status_label.setText('已同步远端偏好，本地保存失败')

    def set_accessory(self, acc_id):
        acc = acc_id if acc_id in ACCESSORY_NAMES else 'none'
        self.cfg['equipped_acc'] = acc
        self.panel.config['equipped_acc'] = acc
        if hasattr(self.pet, 'set_accessory'):
            self.pet.set_accessory(acc)
        try:
            self.panel.store.save(self.cfg)
        except OSError:
            pass

    def refresh_accessories(self):
        """槽位以本地养成存档为准，临时伴读配饰只参与绘制。"""
        care = self.interactions.store.data['local_care']
        slots = dict(care['equippedAccessories'])
        if getattr(self.controls, '_pomo_end', 0) > time.monotonic():
            slots['face'] = 'glasses'
        if hasattr(self.pet, 'set_accessory'):
            self.pet.set_accessory(slots)
        else:
            self.pet.equipped_accessory = slots
            features = getattr(self.controller, 'features', None)
            if features is not None:
                features._classic_overlay()
        self.pet.update()

    def _busy(self):
        return (getattr(self.controller, '_is_analyzing', False)
                or getattr(getattr(self.controller, 'desktop_control', None), 'busy', False)
                or getattr(getattr(self.controller, 'live_voice', None), 'busy', False)
                or getattr(getattr(self.controller, 'screenshot_qa', None), 'busy', False)
                or any(getattr(self.pet, key, False) for key in
                       ('is_dragging', 'feature_motion_active', 'feature_motion_input', '_thinking_active',
                        'feature_sleeping', '_desktop_running', '_menu_open')))

    def _release_action(self):
        if (self.owned_action and not self._busy()
                and getattr(self.pet, 'current_action_key', None) == self.owned_action):
            self.pet.set_action('idle')
        self.owned_action = None

    def _sync_bubble_pos(self):
        bubble = getattr(self.pet, 'bubble', None)
        controls = getattr(self, 'controls', None)
        calc = getattr(controls, 'bubble_position', None)
        if bubble is not None and bubble.isVisible() and callable(calc):
            bubble.move(calc(bubble.width(), bubble.height()))

    def _visible_ide(self):
        try:
            return foreground_ide(self.rect, self.cfg['perch_pct'])
        except TypeError:
            return foreground_ide()

    def dock_to_composer(self):
        """开启或重新吸回输入框停靠，自动解除拖动脱离状态并通知前端。"""
        self.detached = False
        self.panel.enabled.setChecked(True)
        self.panel.perch.setChecked(True)
        self.controls._stop_stroll(silent=True)
        self.panel.save_settings()
        self.tick()

    def _leave(self, move=True):
        self.perch_view.deactivate()
        if self.desktop_pos is not None:
            if move and not self._perch_motion_owned():
                self.pet.move(self.desktop_pos)
                self._sync_bubble_pos()
            self.desktop_pos = None

    def _theme(self):
        preset = self.cfg['preset']
        live = getattr(getattr(self.controller, 'live_voice', None), 'window', None)
        for widget in (self.controller.settings_win, getattr(self.pet, 'bubble', None),
                       getattr(self.pet, 'interaction_dialog', None),
                       getattr(getattr(self.controller, 'screenshot_qa', None), 'window', None),
                       getattr(getattr(self.controller, 'desktop_control', None), 'window', None),
                       live, getattr(live, 'transcript_window', None)):
            self.painter.apply(widget, preset, self.cfg['opacity'])

    def style_menu(self, menu):
        if self.cfg['preset'] != 'original':
            self.painter.menu(menu, self.cfg['preset'], self.cfg['opacity'])

    def status_size(self, agent_visible=None):
        if agent_visible is None:
            agent_visible = self.badge.isVisible()
        extra = self.peripheral_badge.height() if self.peripheral_badge.isVisible() else 0
        gap = 6 if agent_visible and extra else 0
        height = (self.badge.height() if agent_visible else 0) + gap + extra
        width = max(self.badge.width() if agent_visible else 0, self.peripheral_badge.width() if extra else 0)
        return QSize(width, height)

    def _position_badge(self, agent_visible=None):
        if agent_visible is None:
            agent_visible = self.badge.isVisible()
        status_position, bar_position = self.controls.stack_positions(
            self.status_size(agent_visible), bar_visible=self.controls.bar.isVisible())
        # 快捷栏Move事件不能反向重新进入状态布局，避免两套高度相互抢位置。
        self._positioning_badges = True
        try:
            if self.controls.bar.isVisible():
                self.controls.bar.move(bar_position)
        finally:
            self._positioning_badges = False
        width = self.status_size(agent_visible).width()
        gap = 6 if agent_visible and self.peripheral_badge.isVisible() else 0
        for widget, offset in ((self.badge, 0),
                               (self.peripheral_badge, self.badge.height() + gap if agent_visible else 0)):
            widget.move(status_position.x() + (width - widget.width()) // 2, status_position.y() + offset)
        self._sync_bubble_pos()

    def tick(self):
        if self.closed:
            return
        self._theme()
        self.controls.tick()
        self.interactions.tick()
        self.codex_monitor.set_enabled(self.interactions.store.data['codex_enabled'])
        if self.interactions.peek.active:
            self.badge.hide()
            self.peripheral_badge.hide()
            return
        self._ide_visuals()
        if not self.cfg['enabled']:
            self._leave()
            return
        if self.link is None or not self.link.thread.is_alive():
            if time.monotonic() >= self.retry_at:
                self.retry_at = time.monotonic() + 5
                self._start()
        elif self.link.stopped.is_set():
            return  # 等旧命令线程退出后再建立新连接，避免设置保存竞态。
        if not self.online and (self.disconnected_at is None or time.monotonic() - self.disconnected_at >= 4):
            self.cdp, self.rect = False, None
            self._leave()
            return
        has_ide = self.cdp or (isinstance(self.rect, dict) and self.rect.get('visible') is True)
        client = self._visible_ide() if has_ide else None
        if self._perch_motion_owned():
            self.perch_view.deactivate()
            return
        if self._drag_started_at is not None or self._click_releasing:
            if not client:
                self._leave(move=False)
            return
        point = (composer_position(self.rect, client, self.pet.width(), self.pet.height(), self.cfg['perch_pct'],
                                   anchor_y=self.perch_view.anchor_y)
                 if self.cfg['perch'] and not self.detached and client and self.rect else None)
        if point and self.pet.isVisible():
            if self.desktop_pos is None and self._busy():
                return
            if self.desktop_pos is None:
                self.desktop_pos = QPoint(self.pet.pos())
            self.perch_view.activate()
            if (self.pet.x(), self.pet.y()) != point:
                self.pet.move(*point)
                self._sync_bubble_pos()
                self.controls.tick()
        else:
            self._leave()
        if self.badge.isVisible() or self.peripheral_badge.isVisible():
            self._position_badge()

    def _codex_state(self, snapshot):
        if self.closed:
            return
        state = snapshot.get('state', 'idle') if self.interactions.store.data['codex_enabled'] else 'idle'
        if state not in STATES:
            state = 'idle'
        stamp = snapshot.get('changed', 0.)
        if state == self.codex_state and stamp == self.codex_stamp:
            return
        old_state = self.codex_state
        self.codex_stamp = stamp
        self.codex_state = state
        self.ide_changed['Codex'] = time.monotonic()
        if not snapshot.get('connected'):
            self.interactions.reset_ide('Codex')
        elif old_state != state and self.interactions.on_ide_state(state, 'Codex'):
            self.previous_state = ('Codex', state)

    def _ide_visuals(self):
        states = {'Antigravity': self.state if self.cfg['enabled'] and self.online and self.cdp else 'idle',
                  'Codex': self.codex_state if self.interactions.store.data['codex_enabled'] else 'idle'}
        visible = self.cfg['work_actions'] and self.pet.isVisible()
        self._peripheral_visuals()
        self.badge.set_states(states if visible else {})
        active = [(source, state) for source, state in states.items() if state != 'idle']
        if visible and active:
            self._position_badge(agent_visible=True)
            self.badge.show()
        elif self.peripheral_badge.isVisible():
            self._position_badge(agent_visible=False)
        # 真实请求/物理和阅读优先，被挡的状态不积压后补播。
        selected = max(active, key=lambda row: (
            row[1] in ('error', 'success') and time.monotonic() - self.ide_changed[row[0]] < 6,
            self.ide_changed[row[0]]), default=None)
        if selected == self.previous_state:
            return
        self.previous_state = selected
        if not visible or self._busy() or self.interactions.protected():
            return
        self._release_action()
        if selected is None:
            return
        state = selected[1]
        candidates = {
            'think': ('thinking',), 'tool': ('gemini:工作状态-忙碌点按', 'coding'),
            'read': ('gemini:工作状态-清点归档', 'thinking'),
            'edit': ('coding',), 'test': ('gemini:工作状态-忙碌点按', 'coding'),
            'wait': ('gemini:工作状态-原地踱步张望',),
            'result': ('gemini:工作状态-清点归档', 'happy'),
            'success': ('gemini:工作状态-雀跃庆祝', 'happy'),
            'error': ('shocked', 'gemini:玩游戏气急败坏'),
        }.get(state, ())
        catalog = getattr(self.pet, 'actions', {})
        key = next((k for k in candidates if isinstance(catalog, dict) and k in catalog), None)
        if key and hasattr(self.pet, 'play_action') and self.pet.play_action(key, loop=False):
            self.owned_action = key

    def _peripheral_visuals(self):
        """独立气泡仅复用悬停快捷栏显隐，不改变Agent状态或动作所有权。"""
        peripheral = getattr(self.controller, 'peripherals', None)
        controls = self.controls
        hover = controls._pet_hovered or controls._bar_hovered or controls._hide_timer.isActive()
        allowed = (peripheral is not None and not peripheral.closed and peripheral.cfg['enabled']
                   and controls.bar.isVisible() and hover and self.pet.isVisible()
                   and not self.pet.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        lines = []
        if allowed:
            for device, sample in peripheral.snapshots.items():
                if (not peripheral.cfg['devices'].get(device) or not peripheral.cfg.get('display', {}).get(device)
                        or not sample.get('available') or not 0 <= time.time() - sample.get('updated', 0) <= sample_max_age(device)):
                    continue
                name = peripheral.cfg.get('names', {}).get(device, DEVICES.get(device, device)).strip()
                battery = sample.get('battery')
                if sample.get('full'):
                    status = '已充满 100%'
                elif sample.get('charging'):
                    last = peripheral.last_good.get(device)
                    battery = sample.get('battery')
                    status = ('充电中 · ' + str(battery) + '%' if sample.get('battery_trusted_while_charging')
                              and type(battery) is int else '充电中' + (f' · 上次{last}%' if last is not None else ''))
                else:
                    status = f'{battery}%' if type(battery) is int else '等待电量'
                lines.append((name, status))
                if len(lines) >= MAX_DISPLAY_DEVICES:
                    break
        self.peripheral_badge.set_devices(lines)
        self.peripheral_badge.setVisible(bool(lines))

    def _perch_motion_owned(self):
        pending_click = (self._drag_started_at is not None or self._click_releasing) and not self.detached
        return ((not pending_click and any(getattr(self.pet, name, False) for name in
                    ('is_dragging', 'feature_motion_active', 'feature_motion_input')))
                or any(getattr(self.pet, name, False) for name in ('_desktop_running', 'feature_sleeping'))
                or getattr(getattr(self.controller, 'desktop_control', None), 'busy', False)
                or getattr(self.controls, '_stroll_active', False))

    def eventFilter(self, watched, event):
        if (not getattr(self, 'closed', True) and hasattr(self, 'badge')
                and not getattr(self, '_positioning_badges', False)
                and watched is self.controls.bar
                and event.type() in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.Move)):
            self._ide_visuals()
        if not getattr(self, 'closed', True) and watched is getattr(self, 'pet', None):
            if self.interactions.peek.handle_event(event):
                return True
            etype = event.type()
            if etype in (QEvent.Type.Enter, QEvent.Type.HoverEnter):
                self.controls.on_pet_enter()
            elif etype in (QEvent.Type.Leave, QEvent.Type.HoverLeave):
                self.controls.on_pet_leave()
            elif etype in (QEvent.Type.Move, QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.WinIdChange):
                if etype == QEvent.Type.Hide or self._perch_motion_owned():
                    self.perch_view.deactivate()
                self.controls.tick()
                if self.badge.isVisible() or self.peripheral_badge.isVisible():
                    self._position_badge()
            if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._drag_started_at = event.globalPosition().toPoint()
                self._drag_origin = QPoint(self.pet.pos())
            # 只有明显拖拽移动桌宠（>=24px）时才脱离输入框停靠；轻点或手抖绝不误脱离！
            if (etype == QEvent.Type.MouseMove
                    and self._drag_started_at is not None
                    and event.buttons() & Qt.MouseButton.LeftButton
                    and (event.globalPosition().toPoint() - self._drag_started_at).manhattanLength() >= 24):
                self.detached = True
                self._leave(move=False)
            elif etype == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                drag_dist = ((event.globalPosition().toPoint() - self._drag_started_at).manhattanLength()
                             if self._drag_started_at is not None else 0)
                self._drag_started_at = None
                self._drag_origin = None
                if drag_dist < 24:
                    # 物理层在下一轮事件才释放feature_motion_input；轻点在此期间仍保持手扶。
                    self._click_releasing = True
                    QTimer.singleShot(0, lambda: setattr(self, '_click_releasing', False))
                if (drag_dist >= 24 and self.cfg.get('enabled') and self.cfg.get('perch')
                        and isinstance(self.rect, dict)):
                    client = self._visible_ide()
                    snap_pct = composer_snap_pct(
                        self.rect, client, self.pet.width(), self.pet.height(), self.pet.x(), self.pet.y(),
                        anchor_y=self.perch_view.anchor_y)
                    if snap_pct is not None:
                        self.detached = False
                        if snap_pct != self.cfg['perch_pct']:
                            self.cfg['perch_pct'] = snap_pct
                            self.panel.config['perch_pct'] = snap_pct
                            self.panel.perch_pct.setValue(snap_pct)
                            try:
                                self.panel.store.save(self.cfg)
                            except OSError:
                                pass
                            if self.link:
                                self.link.send('/api/pet-prefs', {'petPerchPct': snap_pct})
                        target = composer_position(
                            self.rect, client, self.pet.width(), self.pet.height(), self.cfg['perch_pct'],
                            anchor_y=self.perch_view.anchor_y)
                        if target:
                            if self.desktop_pos is None:
                                self.desktop_pos = QPoint(self.pet.pos())
                            self.pet.move(*target)
                            self._sync_bubble_pos()
                            self.controls.tick()
                        if hasattr(self.pet, 'spawn_particles'):
                            self.pet.spawn_particles(6, chars=['✦', '✨'], colors=['#93c5fd', '#fde68a'])
        return super().eventFilter(watched, event)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        self.codex_monitor.close()
        self.pet.removeEventFilter(self)
        self.controls.bar.removeEventFilter(self)
        self.interactions.close()
        self.controls.close()
        self._release_action()
        self._leave()
        self.perch_view.close()
        self.badge.hide()
        self.badge.deleteLater()
        self.peripheral_badge.hide()
        self.peripheral_badge.deleteLater()
        if self.link:
            self.link.stop()
            self.link.thread.join(timeout=4)
