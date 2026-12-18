"""六格动作收藏轮盘与可配置手势，使用现有动作，不请求模型。"""
from PyQt6.QtCore import QEvent, QObject, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPen,
    QShortcut,
)
from PyQt6.QtWidgets import QGridLayout, QMenu, QPushButton, QWidget

from hakimi_interactions import DEFAULT_FAVORITES
from hakimi_style import COLORS, ThemePainter, effective_alpha

CLASSIC = {'classic:standing': ('元气自信', 'avatar_standing.png'),
           'classic:bust': ('认真工作', 'avatar_bust.png'),
           'classic:shocked': ('吓一跳', 'avatar_shocked.png'),
           'classic:relieved': ('温柔松口气', 'avatar_relieved.png')}


class WheelGesture(QObject):
    def __init__(self, controls):
        super().__init__(controls.pet)
        self.controls = controls
        self.pressed = None
        controls.pet.installEventFilter(self)

    def eventFilter(self, watched, event):
        if self.controls.theme.closed:
            return False
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            mode = self.controls.theme.interactions.store.data['wheel_gesture']
            matched = ((mode == 'middle' and event.button() == Qt.MouseButton.MiddleButton)
                       or (mode == 'shift_left' and event.button() == Qt.MouseButton.LeftButton
                           and event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            if matched:
                self.pressed = event.button()
                self.controls.open_wheel(event.globalPosition().toPoint())
                return True
        elif event.type() == QEvent.Type.MouseButtonRelease and event.button() == self.pressed:
            self.pressed = None
            return True
        return False


class ActionWheelPopup(QWidget):
    def __init__(self, controls):
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.controls, self.pet = controls, controls.pet
        self.coordinator = controls.theme.interactions
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setProperty('glass_root', True)
        self.setWindowTitle('小七 · 常用动作')
        self.setProperty('glass_radius', 16)
        self.resize(292, 194)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(10, 10, 10, 10)
        self.grid.setSpacing(6)
        self.cards = []
        for index in range(6):
            button = QPushButton(self)
            button.setFixedSize(132, 36)
            button.clicked.connect(lambda _checked=False, i=index: self.choose(i))
            self.grid.addWidget(button, index // 2, index % 2)
            self.cards.append(button)
        self.edit = QPushButton('✎ 编辑常用动作', self)
        self.edit.clicked.connect(self.edit_favorites)
        self.grid.addWidget(self.edit, 3, 0)
        self.gesture_button = QPushButton('呼出手势', self)
        self.gesture_button.clicked.connect(self.edit_gesture)
        self.grid.addWidget(self.gesture_button, 3, 1)
        self.esc = QShortcut(QKeySequence('Esc'), self)
        self.esc.activated.connect(self.hide)
        self.painter = ThemePainter()
        self.keys = []
        self.refresh()

    def paintEvent(self, event):
        # QWidget透明顶层不保证绘制样式背景，直接画抗锯齿玻璃卡片。
        cfg = self.controls.theme.cfg
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        gradient = QLinearGradient(0, 0, self.width(), self.height())
        colors = COLORS.get(cfg['preset'])
        if colors:
            for position, rgb in zip((0., .5, 1.), colors):
                color = QColor(*map(int, rgb.split(',')))
                color.setAlphaF(effective_alpha(cfg['opacity']))
                gradient.setColorAt(position, color)
        else:
            gradient.setColorAt(0, QColor('#fff4fa'))
            gradient.setColorAt(1, QColor('#eedcef'))
        painter.setBrush(gradient)
        painter.setPen(QPen(QColor(210, 220, 255, 100), 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 16, 16)

    def catalog(self):
        actions = getattr(self.pet, 'actions', None)
        if isinstance(actions, dict) and actions:
            return {key: row.get('title', key) for key, row in actions.items()}
        return {key: row[0] for key, row in CLASSIC.items()}

    def refresh(self):
        catalog = self.catalog()
        saved = self.coordinator.store.data['favorite_actions']
        keys = [key for key in saved if key in catalog]
        if not keys:
            keys = [key for key in DEFAULT_FAVORITES if key in catalog] or list(catalog)[:4]
        self.keys = keys[:6]
        for index, button in enumerate(self.cards):
            key = self.keys[index] if index < len(self.keys) else None
            title = catalog[key] if key else '空槽位'
            button.setText(button.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, 112))
            button.setToolTip(catalog[key] if key else '点击编辑常用动作添加收藏')
            button.setEnabled(key is not None)
        cfg = self.controls.theme.cfg
        self.painter.apply(self, cfg['preset'], cfg['opacity'])
        if cfg['preset'] == 'original':
            self.setStyleSheet('ActionWheelPopup{background:#fff4fa;border:1px solid #d5a4c8;border-radius:16px;}'
                               'QPushButton{background:#f6deef;border-radius:10px;padding:5px;color:#593c60;}')

    def open_at(self, point=None):
        self.refresh()
        point = point or QCursor.pos()
        screen = self.pet.screen()
        if screen:
            from PyQt6.QtWidgets import QApplication
            screen = QApplication.screenAt(point) or screen
            area = screen.availableGeometry()
            self.move(max(area.left(), min(point.x() - self.width() // 2, area.right() - self.width() + 1)),
                      max(area.top(), min(point.y() - self.height() // 2, area.bottom() - self.height() + 1)))
        else:
            self.move(point)
        self.show()
        self.raise_()

    def choose(self, index):
        if not 0 <= index < len(self.keys):
            return
        key = self.keys[index]
        self.hide()
        # 手动选动作也不能中断模型请求、物理运动或语音会话。
        if (self.controls.theme._busy()
                or getattr(getattr(self.controls.theme.controller, 'screenshot_qa', None), 'busy', False)):
            return
        catalog = getattr(self.pet, 'actions', {})
        if isinstance(catalog, dict) and key in catalog and hasattr(self.pet, 'play_action'):
            self.pet.play_action(key, loop=False)
            if hasattr(self.pet, 'spawn_particles'):
                self.pet.spawn_particles(6, chars=['✦', '✨'])
        elif key in CLASSIC and hasattr(self.pet, 'change_outfit'):
            self.pet.change_outfit(CLASSIC[key][1])

    def set_favorite(self, key, checked):
        if key not in self.catalog():
            return False
        keys = list(self.keys)
        if checked and key not in keys:
            if len(keys) >= 6:
                self.edit.setToolTip('已收藏6个动作，请先取消一个收藏。')
                return False
            keys.append(key)
        elif not checked and key in keys:
            keys.remove(key)
        if not keys:
            return False
        saved = self.coordinator.save(favorite_actions=keys)
        self.refresh()
        return saved

    def edit_favorites(self):
        menu = QMenu(self)
        menu.addAction('最多收藏6个；满额时先取消一个').setEnabled(False)
        for key, title in self.catalog().items():
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(key in self.keys)
            action.setEnabled(key in self.keys or len(self.keys) < 6)
            action.triggered.connect(lambda checked, k=key: self.set_favorite(k, checked))
        self.controls.theme.style_menu(menu)
        menu.exec(self.edit.mapToGlobal(self.edit.rect().bottomLeft()))
        menu.deleteLater()

    def edit_gesture(self):
        menu = QMenu(self)
        for key, title in (('middle', '中键轻点（替代中键牵引）'),
                           ('shift_left', 'Shift + 左键轻点'), ('disabled', '仅按钮打开')):
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(self.coordinator.store.data['wheel_gesture'] == key)
            action.triggered.connect(lambda _checked=False, k=key: self.coordinator.save(wheel_gesture=k))
        self.controls.theme.style_menu(menu)
        menu.exec(self.gesture_button.mapToGlobal(self.gesture_button.rect().bottomLeft()))
        menu.deleteLater()
