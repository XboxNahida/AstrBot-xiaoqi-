"""人物下方原版同款悬停快捷条、番茄钟胶囊、真实桌面散步与全套哈基米细节互动调度。"""
import math
import random
import time

from PyQt6.QtCore import (
    QByteArray,
    QCoreApplication,
    QEvent,
    QPoint,
    QRect,
    QSize,
    Qt,
    QTimer,
)
from PyQt6.QtGui import QCursor, QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QWidget,
)

from hakimi_accessories import ACCESSORY_NAMES
from hakimi_style import BORDER_LINES, COLORS, effective_alpha

# 原版哈基米动作键 -> 小七 100 动作库精准映射（优先顺序）
CLIP_TO_XIAOQI = {
    'idle': ('idle',),
    'click_happy': ('happy', 'gemini:可爱宅舞'),
    'click_wave': ('gemini:点击回应-元气挥手', 'happy'),
    'click_shy': ('gemini:点击回应-害羞惊讶', 'happy'),
    'click_tsundere': ('gemini:点击回应-傲娇生气', 'shocked'),
    'eat_token': ('gemini:吃Token', 'gemini:大口吃零食'),
    'work_think': ('thinking', 'gemini:深度思考碎碎念'),
    'work_tool': ('gemini:工作状态-忙碌点按', 'coding'),
    'work_wait': ('gemini:工作状态-原地踱步张望', 'thinking'),
    'work_result': ('gemini:工作状态-清点归档', 'happy'),
    'work_success': ('gemini:工作状态-雀跃庆祝', 'happy'),
    'work_error': ('shocked', 'gemini:玩游戏气急败坏'),
    'drag': ('dangling',),
    'turn': ('gemini:小幅度原地360度旋转展示', 'happy'),
    'stroll': ('gemini:原地左转奔跑', 'gemini:原地漂浮踏步'),
    'walk': ('gemini:原地左转奔跑', 'gemini:螃蟹走路'),
    'sleep': ('gemini:原地小憩沉眠', 'gemini:哈欠连天'),
    'nap': ('gemini:原地小憩沉眠', 'gemini:哈欠连天'),
}


def companion_stack_positions(body, area, status_size, bar_size, force_above=False):
    """状态与快捷栏统一向下排列；底部不足时整组翻到角色上方。"""
    safe = area.adjusted(4, 4, -4, -4)
    gap = 6 if status_size.height() and bar_size.height() else 0
    height = status_size.height() + gap + bar_size.height()
    top = body.bottom() + 3
    if force_above or top + height - 1 > safe.bottom():
        top = body.top() - height - 4
    top = max(safe.top(), min(top, safe.bottom() - height + 1))

    width = max(status_size.width(), bar_size.width())
    desired = body.x() + (body.width() - width) // 2
    left = max(safe.left(), min(desired, safe.right() - width + 1))

    return (QPoint(left + (width - status_size.width()) // 2, top),
            QPoint(left + (width - bar_size.width()) // 2, top + status_size.height() + gap))


class PomoPill(QWidget):
    """原版 #pomo-pill 同款抗锯齿透明番茄钟倒计时胶囊，点击可结束专注。"""
    def __init__(self, on_click):
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.on_click = on_click
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip('点击结束番茄专注')
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.pill = QFrame(self)
        self.pill.setObjectName('PomoCard')
        self.pill.setStyleSheet(
            'QFrame#PomoCard{'
            'background:qlineargradient(x1:0,y1:0,x2:1,y2:1,'
            'stop:0 rgba(16,30,70,0.88),stop:1 rgba(50,24,64,0.86));'
            'border:1px solid rgba(214,224,255,0.34);border-radius:11px;}'
        )
        outer.addWidget(self.pill)
        row = QHBoxLayout(self.pill)
        row.setContentsMargins(9, 2, 10, 2)
        row.setSpacing(5)
        dot = QFrame(self.pill)
        dot.setFixedSize(6, 6)
        dot.setStyleSheet('background:#93c5fd;border-radius:3px;border:none;')
        row.addWidget(dot)
        self.label = QLabel('', self.pill)
        self.label.setStyleSheet(
            'background:transparent;border:none;color:#f4d898;'
            'font-family:"Segoe UI","Microsoft YaHei UI",sans-serif;'
            'font-size:11px;font-weight:700;'
        )
        row.addWidget(self.label)

    def set_remaining(self, seconds):
        m, s = divmod(max(0, int(seconds)), 60)
        self.label.setText(f'🍅 {m:02d}:{s:02d}')
        self.adjustSize()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.on_click()
            event.accept()


class _QuickHoverTip(QWidget):
    """自绘抗锯齿玻璃态悬停提示胶囊，确保无焦点工具条上稳定显示中文说明文字。"""
    def __init__(self):
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.card = QFrame(self)
        self.card.setObjectName('QuickTipCard')
        outer.addWidget(self.card)
        row = QHBoxLayout(self.card)
        row.setContentsMargins(10, 4, 10, 5)
        self.label = QLabel('', self.card)
        self.label.setStyleSheet(
            'background:transparent;border:none;color:#f7f6ff;'
            'font-family:"Microsoft YaHei UI","Segoe UI",sans-serif;'
            'font-size:11px;font-weight:600;'
        )
        row.addWidget(self.label)
        self._last_style_key = None
        self.apply_theme('crystal', 58)

    def apply_theme(self, preset, opacity):
        key = (preset, opacity)
        if key == self._last_style_key:
            return
        self._last_style_key = key
        p = preset if preset in COLORS else 'crystal'
        a, b, c = COLORS[p]
        border = BORDER_LINES.get(p, BORDER_LINES['crystal'])
        alpha = round(max(0.86, min(0.96, effective_alpha(opacity) + 0.14)), 3)
        self.card.setStyleSheet(
            f'QFrame#QuickTipCard{{'
            f'background:qlineargradient(x1:0,y1:0,x2:1,y2:1,'
            f'stop:0 rgba({a},{alpha}),stop:0.55 rgba({b},{alpha}),stop:1 rgba({c},{alpha}));'
            f'border:1px solid {border};border-radius:10px;}}'
        )

    def show_near(self, target, text):
        self.label.setText(text)
        self.adjustSize()
        gpos = target.mapToGlobal(target.rect().topLeft())
        tx = gpos.x() + (target.width() - self.width()) // 2
        ty = gpos.y() - self.height() - 6
        screen = QApplication.screenAt(gpos) or target.screen() or QApplication.primaryScreen()
        if screen:
            area = screen.availableGeometry()
            tx = max(area.left() + 4, min(tx, area.right() - self.width() - 4))
            if ty < area.top() + 4:
                ty = gpos.y() + target.height() + 6
            ty = max(area.top() + 4, min(ty, area.bottom() - self.height() - 4))
        self.move(tx, ty)
        self.show()
        self.raise_()


class QuickBar(QWidget):
    """原版 #pet-controls 同款紧凑玻璃胶囊条：无方框模糊、悬停显现、激活态微光。"""
    def __init__(self, owner):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.owner = owner
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(218, 30)
        self._hovered = False
        self._last_style_key = None
        self.hover_tip = _QuickHoverTip()
        self._pending_tip_key = None
        self._tip_timer = QTimer(self)
        self._tip_timer.setSingleShot(True)
        self._tip_timer.setInterval(260)
        self._tip_timer.timeout.connect(self._show_pending_tip)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.card = QFrame(self)
        self.card.setObjectName('QuickCard')
        outer.addWidget(self.card)

        row = QHBoxLayout(self.card)
        row.setContentsMargins(6, 2, 6, 2)
        row.setSpacing(2)

        paths = {
            'menu': '<path d="M4 7h16M4 12h16M4 17h16"/>',
            'quota': '<path d="M13 2L3 14h9l-1 8 10-12h-9z"/>',
            'feed': '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/>',
            'wand': '<path d="M15 4V2m0 14v-2M8 9h2m10 0h2m-4.2 2.8L19 13m-1.2-6.8L19 5M3 21l9-9m.2-5.8L11 5"/>',
            'dim': '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>',
            'weather': '<path d="M8 5V2m-5 6H1m3-4L2 2m12 2 2-2"/><path d="M4 12a5 5 0 1 1 9-4"/><path d="M7 20a4 4 0 0 1 0-8 5 5 0 0 1 9-2 5 5 0 1 1 2 10z"/>',
            'settings': '<circle cx="12" cy="12" r="3"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3"/>',
            'close': '<path d="M18 6L6 18M6 6l12 12"/>',
        }
        items = (
            ('menu', '互动小面板（养成 / 彩蛋 / 小七全部功能）'),
            ('quota', '查询当前模型额度与账户余额'),
            ('feed', '投喂星光零食（轮换 4 种零食与 Buff）'),
            ('wand', '逗猫棒互动开关（悬停晃鼠标逗小七）'),
            ('dim', '切换 IDE 壁纸背景亮度'),
            ('weather', '天气查询（查询已配置城市，结果显示在桌宠气泡）'),
            ('settings', '打开小七设置中心'),
            ('close', '隐藏小七（可从系统托盘重新呼出）'),
        )
        self.buttons = {}
        self._btn_keys = {}
        for key, tooltip in items:
            button = QToolButton(self.card)
            button.setObjectName(f'QuickBtn_{key}')
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
                'fill="none" stroke="#eef0ff" stroke-width="1.8" '
                'stroke-linecap="round" stroke-linejoin="round">'
                + paths[key] + '</svg>'
            )
            pixmap = QPixmap(28, 28)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            QSvgRenderer(QByteArray(svg.encode('utf-8'))).render(painter)
            painter.end()
            pixmap.setDevicePixelRatio(2)
            button.setIcon(QIcon(pixmap))
            button.setIconSize(pixmap.deviceIndependentSize().toSize())
            button.setToolTip(tooltip)
            button.setFixedSize(24, 24)
            button.setProperty('active', False)
            button.installEventFilter(self)
            button.clicked.connect(lambda _checked=False, k=key: (self._hide_hover_tip(), owner.activate(k)))
            self.buttons[key] = button
            self._btn_keys[button] = key
            row.addWidget(button)

        self.apply_theme('crystal', 58)

    def _describe_tip(self, key):
        base = self.buttons[key].toolTip()
        pet = getattr(self.owner, 'pet', None)
        if key == 'wand':
            on = bool(getattr(pet, 'wand_mode', False))
            return f'🪄 逗猫棒互动（当前：{"已开启" if on else "未开启"}）'
        if key == 'weather':
            return '🌤 天气查询（已配置城市，点击查询，气泡显示结果）'
        return base

    def _show_pending_tip(self):
        if not self.isVisible() or self._pending_tip_key not in self.buttons:
            return
        btn = self.buttons[self._pending_tip_key]
        self.hover_tip.show_near(btn, self._describe_tip(self._pending_tip_key))

    def _hide_hover_tip(self):
        self._tip_timer.stop()
        self._pending_tip_key = None
        self.hover_tip.hide()

    def eventFilter(self, watched, event):
        key = self._btn_keys.get(watched)
        if key is not None:
            etype = event.type()
            if etype in (QEvent.Type.Enter, QEvent.Type.HoverEnter):
                self._pending_tip_key = key
                self._tip_timer.start()
            elif etype in (QEvent.Type.Leave, QEvent.Type.HoverLeave, QEvent.Type.MouseButtonPress):
                self._hide_hover_tip()
            elif etype == QEvent.Type.ToolTip:
                return True
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
        self._hide_hover_tip()
        super().hideEvent(event)

    def apply_theme(self, preset, opacity):
        key = (preset, opacity)
        self.hover_tip.apply_theme(preset, opacity)
        if key == self._last_style_key:
            return
        self._last_style_key = key
        p = preset if preset in COLORS else 'crystal'
        a, b, c = COLORS[p]
        border = BORDER_LINES.get(p, BORDER_LINES['crystal'])
        alpha = round(effective_alpha(opacity), 3)
        self.setStyleSheet(f'''
QFrame#QuickCard {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba({a},{alpha}), stop:0.54 rgba({b},{alpha}), stop:1 rgba({c},{alpha}));
    border: 1px solid {border};
    border-radius: 15px;
}}
QToolButton {{
    background: transparent;
    border: none;
    border-radius: 12px;
    padding: 0px;
}}
QToolButton:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(132,174,255,0.34), stop:1 rgba(246,162,218,0.32));
}}
QToolButton[active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(132,178,255,0.46), stop:1 rgba(246,162,220,0.42));
    border: 1px solid rgba(240,246,255,0.38);
}}
''')

    def set_active(self, key, active):
        btn = self.buttons.get(key)
        if btn is not None and bool(btn.property('active')) != bool(active):
            btn.setProperty('active', bool(active))
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def enterEvent(self, event):
        self._hovered = True
        self.owner.on_bar_enter()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.owner.on_bar_leave()
        super().leaveEvent(event)


class CompanionControls:
    def __init__(self, theme):
        self.theme = theme
        self.controller, self.pet = theme.controller, theme.pet
        self.window = None
        self.bar = QuickBar(self)
        from ui.pet_play import PetPlay
        self.play = PetPlay(self)
        from hakimi_local import LocalHakimiInteractions
        self.hakimi = LocalHakimiInteractions(self)
        self.pet.feature_hakimi_gestures = True
        self.pomo_pill = PomoPill(lambda: self.feedback('pomo', 0))
        self._pet_hovered = False
        self._bar_hovered = False
        self._snack_idx = 0
        self.wheel = None
        # 过滤器在运行时协调器装配完成后安装，避免覆盖原有拖拽初始化。
        self._wheel_gesture = None
        QTimer.singleShot(0, self._install_wheel_gesture)

        # 番茄钟状态
        self._pomo_end = 0.0
        self._pomo_study_at = 0.
        self._pomo_timer = QTimer(theme)
        self._pomo_timer.setInterval(1000)
        self._pomo_timer.timeout.connect(self._tick_pomo)

        # 真实桌面散步状态
        self._stroll_active = False
        self._stroll_end = 0.0
        self._stroll_dir = -1
        self._stroll_timer = QTimer(theme)
        self._stroll_timer.setInterval(33)
        self._stroll_timer.timeout.connect(self._tick_stroll)

        self._hide_timer = QTimer(theme)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(360)
        self._hide_timer.timeout.connect(self._check_hide)

    def panel(self, defer_web=False):
        if self.window is None:
            from ui.hakimi_panel import OriginalPanel
            self.window = OriginalPanel(
                self.theme.cfg['port'],
                self.controller.config_mgr.get('pet_name', '小七'),
                controller=self.controller,
                theme=self.theme,
                defer_web=defer_web,
            )
            self.window.command_requested.connect(self.feedback)
            self.window.native_requested.connect(self.native)
        return self.window

    def _install_wheel_gesture(self):
        if not self.theme.closed and self._wheel_gesture is None:
            from ui.action_wheel import WheelGesture
            self._wheel_gesture = WheelGesture(self)

    def open_wheel(self, point=None):
        if not self.pet.isVisible() or self.pet.windowFlags() & Qt.WindowType.WindowTransparentForInput:
            return
        if self.wheel is None:
            from ui.action_wheel import ActionWheelPopup
            self.wheel = ActionWheelPopup(self)
        if self.window:
            self.window.hide()
        self.wheel.open_at(point)

    def open(self, tab='care', mode='original'):
        self.panel(defer_web=(mode == 'xiaoqi')).open_near(self.pet, tab=tab, mode=mode)
        self.tick()

    def open_xiaoqi(self, pos=None):
        """右键桌宠直接打开统一互动小窗口的「小七控制」页（0ms秒开，不依赖外部后端）。"""
        self.panel(defer_web=True).open_near(self.pet, mode='xiaoqi', anchor_pos=pos)
        self.tick()

    def on_pet_enter(self):
        self._pet_hovered = True
        self._hide_timer.stop()
        self.tick()

    def on_pet_leave(self):
        self._pet_hovered = False
        self._hide_timer.start()

    def on_bar_enter(self):
        self._bar_hovered = True
        self._hide_timer.stop()

    def on_bar_leave(self):
        self._bar_hovered = False
        self._hide_timer.start()

    def _check_hide(self):
        if not self._should_show_bar():
            self.bar.hide()

    def _should_show_bar(self):
        locked = bool(self.pet.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        if not self.pet.isVisible() or locked or getattr(self.pet, 'feature_sleeping', False):
            return False
        panel_open = self.window is not None and self.window.isVisible()
        # 顶层窗口之间的空隙也属于通路；真实鼠标位置不依赖Enter/Leave先后顺序。
        point = QCursor.pos()
        on_pet = self.pet.geometry().contains(point)
        bridge = self.pet.geometry().united(self.bar.geometry()).adjusted(-3, -3, 3, 3)
        over_group = self.bar.isVisible() and bridge.contains(point)
        return (on_pet or over_group or self._pet_hovered or self._bar_hovered or panel_open
                or bool(getattr(self.pet, 'wand_mode', False))
                or (self.bar.isVisible() and self._hide_timer.isActive()))

    def activate(self, key):
        if key == 'menu':
            self.open(tab='care', mode='original')
        elif key == 'settings':
            self.controller.settings_win.open_window()
        elif key == 'quota':
            self.controller.features.request('balance:refresh')
        elif key == 'weather':
            self.controller.features.request('weather:current')
        elif key == 'feed':
            snacks = ('token', 'matcha', 'espresso', 'marshmallow')
            snack = snacks[self._snack_idx % len(snacks)]
            self._snack_idx += 1
            self.feedback('feed', snack)
        elif key == 'wand':
            self.feedback('wand', None)
            if self.window is not None and self.window.ready:
                self.panel().command('wand', bool(getattr(self.pet, 'wand_mode', False)), notify=False)
        elif key == 'dim':
            panel = self.panel()
            if not panel.ready:
                self.open(tab='wallpaper', mode='original')
            else:
                panel.view.page().runJavaScript("document.getElementById('btn-dim')?.click()")
        elif key == 'perch':
            if self.theme.cfg['enabled'] and self.theme.panel.perch.isChecked() and self.theme.detached:
                self.theme.dock_to_composer()
                self._burst(10, chars=['✦', '✨'], colors=['#93c5fd', '#fde68a'])
                self.pet.show_critique('📌 已重新吸回输入框上方陪你喵~')
                return
            want = not self.theme.panel.perch.isChecked() if self.theme.cfg['enabled'] else True
            if want:
                self.theme.dock_to_composer()
            else:
                self.theme.panel.perch.setChecked(False)
                self.theme.panel.save_settings()
            self.pet.show_critique('📌 已开启输入框停靠，马上趴上去陪你喵~' if want else '已切换回自由桌面模式喵~')
        elif key == 'close':
            self._stop_stroll(silent=True)
            self.pet.hide()
            self.pet.bubble.hide()
            self.bar.hide()
            self.pomo_pill.hide()

    def _burst(self, count=10, chars=None, colors=None):
        if hasattr(self.pet, 'spawn_particles'):
            self.pet.spawn_particles(count=count, chars=chars, colors=colors)
        elif hasattr(self.pet, 'trigger_happy_reaction'):
            self.pet.trigger_happy_reaction()

    def _pick_action(self, *candidates):
        raw = getattr(self.pet, 'actions', None)
        catalog = raw if isinstance(raw, dict) else {}
        for key in candidates:
            if key in catalog:
                return key
        return 'happy' if 'happy' in catalog else None

    def _play_feedback_action(self, *candidates, arg=None, loop=False):
        self.hakimi.cancel('manual-action')
        if self.theme._busy() or not hasattr(self.pet, 'play_action'):
            return
        raw = getattr(self.pet, 'actions', None)
        catalog = raw if isinstance(raw, dict) else {}
        for key in candidates:
            if key in catalog:
                self.pet.play_action(key, loop=loop)
                return
        if isinstance(arg, str) and arg:
            matches = [k for k, item in catalog.items() if arg in str(item.get('title', ''))]
            if matches:
                self.pet.play_action(matches[0], loop=loop)
                return
        if 'happy' in catalog:
            self.pet.play_action('happy', loop=loop)

    def _start_stroll(self, duration=18.0):
        if self.theme._busy() or not self.pet.screen():
            return
        self.theme.detached = True
        self._stroll_active = True
        self._stroll_end = time.monotonic() + duration
        self._stroll_dir = random.choice((-1, 1))
        if hasattr(self.pet, 'feature_flipped'):
            self.pet.feature_flipped = self._stroll_dir > 0
        self._play_feedback_action('gemini:原地左转奔跑', 'gemini:原地漂浮踏步', loop=True)
        self._stroll_timer.start()

    def _stop_stroll(self, silent=False):
        if not self._stroll_active:
            return
        self._stroll_active = False
        self._stroll_timer.stop()
        if hasattr(self.pet, 'feature_flipped'):
            self.pet.feature_flipped = False
        if not self.theme._busy() and hasattr(self.pet, 'set_action'):
            self.pet.set_action('idle')
        if not silent:
            self.pet.show_critique('巡逻散步结束，回来乖乖待机啦喵~ 🐾')

    def _tick_stroll(self):
        if not self._stroll_active or self.theme._busy() or not self.pet.isVisible():
            self._stop_stroll(silent=True)
            return
        if time.monotonic() >= self._stroll_end:
            self._stop_stroll(silent=False)
            return
        screen = self.pet.screen()
        if not screen:
            return
        area = screen.availableGeometry()
        nx = self.pet.x() + self._stroll_dir * 4
        if nx <= area.left() + 6:
            nx = area.left() + 6
            self._stroll_dir = 1
            if hasattr(self.pet, 'feature_flipped'):
                self.pet.feature_flipped = True
        elif nx + self.pet.width() >= area.right() - 6:
            nx = area.right() - self.pet.width() - 6
            self._stroll_dir = -1
            if hasattr(self.pet, 'feature_flipped'):
                self.pet.feature_flipped = False
        self.pet.move(nx, self.pet.y())

    def _position_pomo(self):
        if not self.pomo_pill.isVisible():
            return
        px = self.pet.x() + (self.pet.width() - self.pomo_pill.width()) // 2
        py = self.pet.y() - self.pomo_pill.height() - 4
        screen = self.pet.screen()
        if screen:
            area = screen.availableGeometry()
            px = max(area.left() + 4, min(px, area.right() - self.pomo_pill.width() - 4))
            py = max(area.top() + 4, min(py, area.bottom() - self.pomo_pill.height() - 4))
        self.pomo_pill.move(px, py)

    def _tick_pomo(self):
        if self._pomo_end <= 0:
            self._pomo_timer.stop()
            self.pomo_pill.hide()
            return
        rem = self._pomo_end - time.monotonic()
        if rem <= 0:
            self._pomo_end = 0.0
            self._pomo_timer.stop()
            self.pomo_pill.hide()
            self.theme.refresh_accessories()
            self.theme.interactions.reward_local({'coins': 35, 'exp': 30, 'dailySpecial': 1})
            self.play.receive_feedback(burst={'count': 42, 'colors': ['#fde68a', '#6ee7b7', '#f9a8d4', '#93c5fd'], 'shape': 'star4'})
            self._burst(18, chars=['🎆', '✨', '⭐', '♥'], colors=['#fde68a', '#6ee7b7', '#f9a8d4', '#93c5fd'])
            self._play_feedback_action('gemini:放烟花', 'gemini:工作状态-雀跃庆祝', 'happy')
            self.pet.show_critique('🎉 番茄专注完成啦！辛苦了，快站起来伸个懒腰喝口水喵~ ✨')
            self.theme.interactions.dynamic.request('pomo', '番茄专注自然结束了，庆祝并提醒伸懒腰喝水')
            return
        now = time.monotonic()
        if now - self._pomo_study_at >= 25 and not self.theme.interactions.blocked():
            self._pomo_study_at = now
            self._play_feedback_action('gemini:轻快记录', 'gemini:工作状态-思索')
        self.pomo_pill.set_remaining(rem)
        if self.pet.isVisible():
            self.pomo_pill.show()
            self._position_pomo()
        else:
            self.pomo_pill.hide()

    def feedback(self, cmd, arg):
        if cmd == 'bubble':
            if isinstance(arg, dict) and isinstance(arg.get('text'), str) and arg['text']:
                tone = arg.get('tone', '')
                self.pet.show_critique(arg['text'][:4000],
                    tone=tone if tone in ('work', 'success', 'error', 'egg') else '')
            return  # 页面提示只更新气泡，不中断正在播放的投喂/点击动画。
        if cmd not in ('feed', 'wand', 'pat', 'groom'):
            self.hakimi.cancel('manual-command')
        if cmd == 'quota':
            self.controller.features.request('balance:refresh')
            return
        if cmd == 'acc' and isinstance(arg, str):
            from hakimi_economy import transact
            acc = arg if arg in ACCESSORY_NAMES else 'none'
            try:
                transact(self.theme.interactions.store, 'accessory', acc)
            except (OSError, ValueError) as exc:
                self.pet.show_critique(str(exc))
                return
            self.theme.refresh_accessories()
            name = ACCESSORY_NAMES[acc]
            self._burst(14, chars=['✦', '✨', '⭐'], colors=['#fde68a', '#93c5fd', '#f9a8d4'])
            self._play_feedback_action('gemini:整体换装试色', 'gemini:点击回应-元气挥手', 'happy')
            if acc == 'none':
                self.pet.show_critique('✦ 已卸下星光配饰，恢复【原初星姿】喵~')
            else:
                self.pet.show_critique(f'✦ 已实时佩戴【{name}】喵~ 好看吗？')
            return
        if cmd == 'wand':
            want = (not getattr(self.pet, 'wand_mode', False)) if arg is None else bool(arg)
            self.play.set_wand(want)
            self.bar.set_active('wand', want)
            self.pet.show_critique('✨ 逗猫棒模式开启！晃晃鼠标看我追你喵~' if want else '逗猫棒收起来啦，休息一下喵~')
            return
        if cmd == 'feed':
            kind = str(arg or 'token')
            self.play.feed(kind, lambda: self._feed_hit(kind))
            return
        if cmd == 'pat':
            from hakimi_gestures import pick_zone
            self.hakimi_feedback(clip='click_happy', text=pick_zone('head'), sound='nya',
                                 burst={'count': 8, 'colors': ['#f9a8d4', '#ddd6fe', '#fde68a'], 'shape': 'heart'})
            return
        if cmd == 'groom':
            from hakimi_gestures import pick_action
            self.hakimi_feedback(clip='click_happy', text=pick_action('groom'), sound='palm')
            return
        if cmd == 'checkin':
            self._burst(16, chars=['✦', '⭐', '✨'], colors=['#fde68a', '#6ee7b7', '#93c5fd'])
            self._play_feedback_action('gemini:收红包', 'gemini:写福字', 'happy')
            self.pet.show_critique('✦ 今日星光签到完成！星币和好感度 UP 喵~ ✨')
            return
        if cmd == 'claimQuest':
            self._burst(16, chars=['✦', '⭐', '♥'], colors=['#fde68a', '#6ee7b7', '#93c5fd'])
            self._play_feedback_action('gemini:拆礼物', 'gemini:放烟花', 'happy')
            self.pet.show_critique('✦ 每日任务奖励已领取！继续一起加油喵~ ✨')
            return
        if cmd == 'fortune':
            fortunes = [
                '【星辉大吉】零报错直通生产 · 宜重构、宜发布，忌手抖 rm -rf ✨',
                '【双子灵光】灵感如极光涌现 · 今天极适合写一个惊艳的小交互 ✦',
                '【反重力稳态】架构轻盈无耦合 · 卡住的 Bug 喝口水就能一眼看穿 ✨',
                '【猫猫加护】所有异步回调皆听话 · 一次编译通过率 +99% ♥',
                '【SSR·星神眷顾】欧气爆棚！今天写下的代码都将成为艺术 🌟',
            ]
            self._burst(16, chars=['✦', '⭐', '✨'], colors=['#fde68a', '#93c5fd', '#f5a6d8'])
            self._play_feedback_action('gemini:星星精灵现世', 'gemini:扑克魔术', 'thinking')
            self.pet.show_critique(random.choice(fortunes))
            return
        if cmd == 'nap':
            self._stop_stroll(silent=True)
            features = getattr(self.controller, 'features', None)
            sleeping = getattr(self.pet, 'feature_sleeping', False)
            if features:
                features.request('tools:wake' if sleeping else 'tools:sleep')
            self._play_feedback_action(
                'gemini:超大伸懒腰' if sleeping else 'gemini:原地小憩沉眠',
                'gemini:打瞌睡被惊醒' if sleeping else 'gemini:哈欠连天',
                loop=not sleeping,
            )
            self.pet.show_critique('伸个大懒腰醒来啦喵~ ☀' if sleeping else '困困的…先趴着小睡一会儿 Zzz… 🌙')
            return
        if cmd == 'stroll':
            if self._stroll_active:
                self._stop_stroll(silent=False)
            else:
                self._burst(10, chars=['✨', '✦'], colors=['#93c5fd', '#f9a8d4'])
                self._start_stroll(18.0)
                self.pet.show_critique('出发去桌面巡逻散步啦喵~ 再次点击或拖动我可以停下 🐾')
            return
        if cmd == 'pomo':
            mins = int(arg) if isinstance(arg, (int, float)) else 0
            if mins <= 0:
                self._pomo_end = 0.0
                self._pomo_timer.stop()
                self.pomo_pill.hide()
                self.theme.refresh_accessories()
                self._play_feedback_action('gemini:超大伸懒腰', 'happy')
                self.pet.show_critique('🍅 专注计时已结束，辛苦啦休息一下喵~')
            else:
                self._pomo_end = time.monotonic() + mins * 60.0
                self.theme.refresh_accessories()
                self._pomo_study_at = time.monotonic()
                self._tick_pomo()
                self._pomo_timer.start()
                self._burst(12, chars=['✦', '✨'], colors=['#93c5fd', '#fde68a'])
                self._play_feedback_action('gemini:轻快记录', 'thinking')
                self.pet.show_critique(f'🍅 {mins} 分钟心流结界展开！我守着你一起专注喵~')
            return
        if cmd in ('egg', 'spell', 'modelCameo', 'hint'):
            self._burst(16, chars=['✦', '✨', '♥', '⭐'], colors=['#fde68a', '#f9a8d4', '#93c5fd', '#6ee7b7'])
            if cmd == 'modelCameo':
                cameo_map = {
                    'claude': ('gemini:猫耳娘屈膝礼仪', '克劳德大小姐出山客串啦！小心她的风纪尺哦 👑'),
                    'gpt': ('gemini:变鸽子', '白龙娘大姐大上线客串啦 🐉'),
                    'gemini': ('gemini:星星精灵现世', '好耶！切回双子星小七主场啦 🐱⚡'),
                }
                act, line = cameo_map.get(str(arg), ('gemini:星星精灵现世', '✨ 客串联动触发成功喵！'))
                self._play_feedback_action(act, 'happy')
                self.pet.show_critique(line)
            else:
                act = random.choice(('gemini:星星精灵现世', 'gemini:凭空生花', 'gemini:放烟花',
                                     'gemini:优雅猫耳娘舞', 'gemini:可爱宅舞', 'gemini:小提琴演奏'))
                self._play_feedback_action(act, 'happy')
                if cmd == 'spell' and arg:
                    self.pet.show_critique(f'✨ 星光咒语「{arg}」发动成功喵！')
                elif cmd == 'egg' and arg:
                    self.pet.show_critique(f'🌟 触发专属星光彩蛋【{arg}】喵！')
            return
        if cmd == 'play' and isinstance(arg, str):
            from hakimi_fx import INTERACTION_CLIPS
            if arg in INTERACTION_CLIPS:
                self.hakimi_feedback(clip=arg)
                return
            mapped = CLIP_TO_XIAOQI.get(arg, (arg,))
            self._play_feedback_action(*mapped, arg=arg)
            return

    def native(self, body):
        kind = body['type']
        if kind == 'close':
            self.activate('close')
            if self.window:
                self.window.hide()
        elif kind == 'setSize' and isinstance(body.get('size'), (int, float)):
            size = max(120, min(420, int(body['size'])))
            self.controller.config_mgr.save({'target_height': size})
            if hasattr(self.pet, 'update_size'):
                self.pet.update_size(size)
            win = getattr(self.controller, 'settings_win', None)
            if win is not None and hasattr(win, 'slider_size'):
                win.slider_size.setValue(max(win.slider_size.minimum(), min(win.slider_size.maximum(), size)))
            self.pet.show_critique(f'已调整桌宠高度为 {size}px 喵~')
        elif kind == 'setBound':
            want = bool(body.get('bound'))
            self.theme.panel.perch.setChecked(want)
            if want:
                self.theme.panel.enabled.setChecked(True)
                self.theme.detached = False
                self._stop_stroll(silent=True)
            self.theme.panel.save_settings()
        elif kind == 'setTheme' and body.get('preset') in ('crystal', 'velvet', 'aurora'):
            preset = body['preset']
            idx = self.theme.panel.preset.findData(preset)
            if idx >= 0:
                self.theme.panel.preset.setCurrentIndex(idx)
                self.theme.panel.save_settings()
        elif kind == 'dock' and not self.theme._busy() and self.pet.screen():
            self._stop_stroll(silent=True)
            self.theme.detached = True
            area = self.pet.screen().availableGeometry()
            self.pet.move(area.right() - self.pet.width() + 1, area.bottom() - self.pet.height() + 1)

    def tick(self):
        self.hakimi.tick()
        if self.wheel is not None:
            self.wheel.refresh()
            if not self.pet.isVisible() or self.pet.windowFlags() & Qt.WindowType.WindowTransparentForInput:
                self.wheel.hide()
        # 端口只用于可选IDE状态联动；本地六页面板不随连接变化重建。
        if self.window is not None:
            self.window.apply_theme(self.theme.cfg['preset'], self.theme.cfg['opacity'])
        self.bar.apply_theme(self.theme.cfg['preset'], self.theme.cfg['opacity'])
        self.bar.set_active('wand', bool(getattr(self.pet, 'wand_mode', False)))
        self.bar.set_active('menu', bool(self.window is not None and self.window.isVisible()))

        if self.pomo_pill.isVisible():
            self._position_pomo()

        locked = bool(self.pet.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        if locked and self.window:
            self.window.hide()
        if not self._should_show_bar():
            self.bar.hide()
            return

        _status, bar_position = self.stack_positions(self.theme.status_size())
        self.bar.move(bar_position)
        self.bar.show()
        self.theme._sync_bubble_pos()

    def _feed_hit(self, kind):
        from hakimi_economy import SNACK_CATALOG, transact
        from hakimi_gestures import pick_snack
        try:
            coordinator = self.theme.interactions
            old_exp = coordinator.store.data['local_care']['exp']
            transact(coordinator.store, 'feed', kind, settle_feed=True, today=coordinator.today())
        except (OSError, ValueError) as exc:
            self.pet.show_critique(str(exc))
            return False
        snack = SNACK_CATALOG[kind]
        coordinator.record_feed(kind)
        if kind == 'espresso':
            self.play.buff('zoomie', 12.)
        elif kind == 'marshmallow':
            self.play.buff('float', 10.)
        elif kind in ('star_soda', 'idea_candy'):
            self.play.buff(kind, 12. if kind == 'star_soda' else 8.)
        text = {'star_soda': '咕嘟…把整片星海的好心情都喝下去啦 ✨',
                'idea_candy': '叮！灵感亮起来了，和你一起把小点子变成现实喵 ✦'}.get(kind)
        self.hakimi_feedback(clip='eat_token', text=text or pick_snack(kind), sound='nom')
        coordinator.recent_interaction = '刚吃完' + snack['name']
        coordinator._publish_care()
        if int(math.sqrt((old_exp + 8) / 15)) > int(math.sqrt(old_exp / 15)):
            coordinator.dynamic.request('level', '刚投喂后升级了，一起庆祝一下吧！')
        if kind in ('star_soda', 'idea_candy'):
            self.theme.interactions.dynamic.request('rare_feed', text)
        return True

    def sound_enabled(self):
        interactions = getattr(self.theme, 'interactions', None)
        setting = interactions.store.data.get('interaction_sound_enabled') if interactions else None
        return bool(setting if setting is not None else
                    getattr(self.controller.features, 'cfg', {}).get('sound', {}).get('enabled', False))

    def hakimi_feedback(self, **values):
        return self.hakimi.feedback(**values)

    def stack_positions(self, status_size, bar_visible=True):
        screen = self.pet.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else self.pet.frameGeometry().adjusted(-1000, -1000, 1000, 1000)
        perch = getattr(self.theme, 'perch_view', None)
        if perch is not None and perch.active:
            body = perch.body_rect.translated(self.pet.pos())
        else:
            from ui.pet_artwork import PetArtwork
            if not hasattr(self, '_visible_body_bounds'):
                self._visible_body_bounds = PetArtwork(self.pet)
            body = self._visible_body_bounds.body_rect().translated(self.pet.pos())
        # 固定包络为最大Q弹伸展预留头顶余量，不随每帧缩放改变坐标；脚底仍紧凑。
        if not (perch is not None and perch.active):
            body = body.adjusted(0, -max(8, round(body.height() * .16)), 0, 0)
        bar_size = self.bar.size() if bar_visible else QSize(0, 0)
        positions = companion_stack_positions(body, area, status_size, bar_size,
                                              force_above=bool(perch is not None and perch.active))
        context = (self.pet.pos(), self.pet.size(), area, bool(perch and perch.active),
                   status_size.width(), bar_size, body.width(), body.height())
        previous = getattr(self, '_stack_anchor', None)
        if previous and context == previous[0]:
            shifts = [(a - b).manhattanLength() for a, b in zip(positions, previous[1], strict=True)]
            # 宽高变化的安全间距优先；只有仍无重叠且未越屏的微小噪声才忽略。
            old_status, old_bar = previous[1]
            safe = (not status_size.height() or not bar_size.height()
                    or old_status.y() + status_size.height() + 6 <= old_bar.y())
            if max(shifts) < 8 and safe:
                return previous[1]
        self._stack_anchor = (context, positions)
        return positions

    def bubble_position(self, width, height):
        from ui.pet_layout import bubble_position
        screen = self.pet.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else self.pet.geometry().adjusted(-1000, -1000, 1000, 1000)
        perch = self.theme.perch_view
        body = (perch.body_rect if perch.active else self.play.artwork.body_rect()).translated(self.pet.pos())
        self.pet.bubble.set_tail_target(body.center())
        size = self.theme.status_size()
        show_bar = self.bar.isVisible() or self._should_show_bar()
        status, bar = self.stack_positions(size, bar_visible=show_bar)
        obstacles = [QRect(status, size)] if size.height() else []
        if show_bar:
            obstacles.append(QRect(bar, self.bar.size()))
        return bubble_position(body, area, QSize(width, height), obstacles)

    def close(self):
        self.pet.feature_hakimi_gestures = False
        self.hakimi.close()
        self.play.close()
        if self._wheel_gesture:
            self.pet.removeEventFilter(self._wheel_gesture)
            self._wheel_gesture.deleteLater()
            self._wheel_gesture = None
        if self.wheel:
            self.wheel.hide()
            self.wheel.deleteLater()
        self._hide_timer.stop()
        self._pomo_timer.stop()
        self._stroll_timer.stop()
        self.pomo_pill.hide()
        self.pomo_pill.deleteLater()
        self.bar.hover_tip.hide()
        self.bar.hover_tip.deleteLater()
        self.bar.hide()
        self.bar.deleteLater()
        if self.window:
            self.window.dispose()
            self.window.deleteLater()
            QCoreApplication.sendPostedEvents(self.window, QEvent.Type.DeferredDelete)
            self.window = None
