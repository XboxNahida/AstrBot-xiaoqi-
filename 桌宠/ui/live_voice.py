"""实时语音的独立配置页与非模态通话面板。"""
import copy

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


class LiveSettingsPanel(QWidget):
    settings_saved = pyqtSignal(dict)

    def __init__(self, store, device_provider=None):
        super().__init__()
        self.store, self.device_provider = store, device_provider
        self.personas_provider = list
        try:
            self.config, error = store.load(), ''
        except (ValueError, OSError) as exc:
            self.config, error = store.defaults(), str(exc)
        cfg = self.config
        layout = QVBoxLayout(self)
        note = QLabel('Gemini Live 连续通话：手动开始/结束，可打断。此页独立保存，原录音识别和微软播报保留。建议使用耳机；不会自动截图或执行桌面操作。')
        note.setWordWrap(True)
        layout.addWidget(note)
        self.inherit = QCheckBox('沿用当前主模型配置的地址与客户端密钥')
        self.inherit.setChecked(cfg['inherit'])
        layout.addWidget(self.inherit)
        self.url = QLineEdit(cfg['url'])
        self.url.setPlaceholderText('https://服务器/gemini 或完整 wss://…')
        self.key = QLineEdit(cfg['key'])
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.model, self.voice = QComboBox(), QComboBox()
        for widget, values, value in ((self.model, ['gemini-3.8-live'], cfg['model']),
                                      (self.voice, ['', 'Aoede', 'Kore', 'Puck'], cfg['voice'])):
            widget.setEditable(True)
            widget.addItems(values)
            widget.setCurrentText(value)
        self.persona = QComboBox()
        self.input_device, self.output_device = QComboBox(), QComboBox()
        self.volume, self.setup_timeout = QSpinBox(), QSpinBox()
        self.volume.setRange(0, 100)
        self.volume.setSuffix(' %')
        self.volume.setValue(cfg['volume'])
        self.setup_timeout.setRange(5, 120)
        self.setup_timeout.setSuffix(' 秒')
        self.setup_timeout.setValue(cfg['setup_timeout'])
        fields = [('专用Live地址（不继承时填写）', self.url), ('专用客户端密钥（本机加密保存）', self.key),
                  ('Live模型（与聊天模型独立，可直接填写）', self.model),
                  ('人格', self.persona), ('声音名称（留空使用模型默认，支持情况由模型决定）', self.voice),
                  ('麦克风', self.input_device), ('播放设备', self.output_device),
                  ('通话音量（独立于原微软播报）', self.volume), ('建连/初始化超时', self.setup_timeout)]
        for text, widget in fields:
            label = QLabel(text)
            label.setWordWrap(True)
            layout.addWidget(label)
            widget.setMinimumWidth(0)
            widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            layout.addWidget(widget)
            widget.installEventFilter(self)
            if isinstance(widget, QComboBox) and widget.lineEdit():
                widget.lineEdit().installEventFilter(self)
            if isinstance(widget, QSpinBox):
                widget.lineEdit().installEventFilter(self)
        self.context_compression = QCheckBox('启用长对话上下文压缩')
        self.context_compression.setChecked(cfg['context_compression'])
        layout.addWidget(self.context_compression)
        hint = QLabel('若中转不支持此初始化参数，请关闭后重新开聊。字幕记录默认折叠，模型需支持转写。')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.transcription = QCheckBox('接收双方实时转写与气泡')
        self.transcription.setChecked(cfg['transcription'])
        layout.addWidget(self.transcription)
        refresh = QPushButton('刷新音频设备')
        refresh.clicked.connect(self.refresh_devices)
        layout.addWidget(refresh)
        self.save_button = QPushButton('保存实时语音设置')
        self.save_button.clicked.connect(self.save_settings)
        layout.addWidget(self.save_button)
        self.feedback = QLabel(error or '右键“开启实时语音”或快捷键即可开聊。设备在开始时锁定，丢失后不会改播其他设备；通话中可从迷你控制条闭麦、展开字幕或挂断。')
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        layout.addStretch()
        self.inherit.toggled.connect(self._inherit_changed)
        self._inherit_changed(cfg['inherit'])
        self.refresh_personas(cfg['persona'])
        self._fill_devices([], cfg['input_device'], cfg['output_device'])

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Wheel:
            parent = watched.parentWidget()
            while parent is not None and not isinstance(parent, QScrollArea):
                parent = parent.parentWidget()
            if parent:
                bar = parent.verticalScrollBar()
                bar.setValue(bar.value() - event.angleDelta().y())
            return True
        return super().eventFilter(watched, event)

    def _inherit_changed(self, checked):
        self.url.setEnabled(not checked)
        self.key.setEnabled(not checked)

    def refresh_personas(self, selected=None):
        selected = selected or self.persona.currentData() or self.config['persona']
        self.persona.clear()
        self.persona.addItem('沿用当前桌宠人格', 'current')
        for identity, label, _prompt in self.personas_provider():
            self.persona.addItem(label, identity)
        if self.persona.findData(selected) < 0:
            self.persona.addItem('待加载的人格 · ' + selected, selected)
        self.persona.setCurrentIndex(self.persona.findData(selected))

    def _fill_devices(self, rows, incoming, outgoing):
        for combo, direction, selected in ((self.input_device, 'input', incoming),
                                           (self.output_device, 'output', outgoing)):
            combo.clear()
            combo.addItem('开始时使用系统默认设备（通话期间不切换）', '')
            for row in rows:
                if row['direction'] == direction:
                    combo.addItem(row['name'], row['id'])
            if selected and combo.findData(selected) < 0:
                combo.addItem('已保存设备（未刷新或已离线）', selected)
            combo.setCurrentIndex(max(0, combo.findData(selected)))

    def refresh_devices(self):
        incoming, outgoing = self.input_device.currentData(), self.output_device.currentData()
        try:
            from live_voice.audio import devices
            rows = (self.device_provider or devices)()
            self._fill_devices(rows, incoming, outgoing)
            self.feedback.setText('设备列表已刷新，请选择麦克风和播放设备后保存。')
        except Exception:  # noqa: BLE001 -- 音频驱动枚举边界，保留用户选择并显示中文错误。
            self.feedback.setText('未能读取音频设备，已保留原选择；请检查设备连接和Windows音频服务。')

    def save_settings(self):
        cfg = copy.deepcopy(self.config)
        cfg.update(inherit=self.inherit.isChecked(), url=self.url.text().strip(), key=self.key.text().strip(),
                   model=self.model.currentText().strip(), persona=self.persona.currentData(),
                   voice=self.voice.currentText().strip(), input_device=self.input_device.currentData(),
                   output_device=self.output_device.currentData(), volume=self.volume.value(),
                   setup_timeout=self.setup_timeout.value(), transcription=self.transcription.isChecked(),
                   context_compression=self.context_compression.isChecked())
        try:
            self.store.save(cfg)
        except (OSError, ValueError) as exc:
            self.feedback.setText(str(exc))
            return
        self.config = cfg
        self.feedback.setText('实时语音设置已保存；如正在通话，将结束后按新设置重新开始。')
        self.settings_saved.emit(copy.deepcopy(cfg))


class LiveCallWindow(QWidget):
    stop_requested = pyqtSignal()
    settings_requested = pyqtSignal()
    muted_changed = pyqtSignal(bool)

    def __init__(self):
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        super().__init__(None, flags)
        self.setWindowTitle('小七桌宠 · 实时语音')
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setStyleSheet("""QFrame#LiveCard{background:rgba(255,242,249,242);border:1px solid #f2aac6;border-radius:20px}
            QLabel{color:#6f3755;background:transparent;font-family:'Microsoft YaHei';font-size:12px}
            QPushButton{background:#ffe0ed;color:#923f65;border:0;border-radius:12px;padding:5px 8px}
            QPushButton:hover{background:#ffc9de}QPushButton:checked{background:#ff4e88;color:white}
            QPlainTextEdit{background:rgba(255,255,255,215);color:#403345;border:0;border-radius:10px;padding:6px}
        """)
        self.setFixedSize(364, 54)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        card = QFrame(self)
        card.setObjectName('LiveCard')
        row = QHBoxLayout(card)
        row.setContentsMargins(12, 6, 10, 6)
        row.setSpacing(5)
        layout.addWidget(card)
        self.status = QLabel('● 连接中')
        row.addWidget(self.status, 1)
        self.mute, self.records = QPushButton('闭麦'), QPushButton('字幕')
        self.mute.setCheckable(True)
        self.records.setCheckable(True)
        self.mute.setToolTip('暂停向模型发送麦克风音频；再次点击恢复')
        self.records.setToolTip('展开或收起双方转写记录')
        self.stop, settings = QPushButton('挂断'), QPushButton('⚙')
        settings.setToolTip('实时语音设置')
        self.stop.clicked.connect(self.stop_requested)
        settings.clicked.connect(self.settings_requested)
        self.mute.toggled.connect(self._mute_changed)
        self.records.toggled.connect(self._records_changed)
        for button in (self.mute, self.records, self.stop, settings):
            button.setFixedHeight(30)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(button)
        self.transcript_window = QWidget(self, flags)
        self.transcript_window.setWindowTitle('小七桌宠 · 语音字幕')
        self.transcript_window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.transcript_window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.transcript_window.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus)
        self.transcript_window.setFixedSize(364, 230)
        outer = QVBoxLayout(self.transcript_window)
        outer.setContentsMargins(2, 2, 2, 2)
        record_card = QFrame()
        record_card.setObjectName('LiveCard')
        outer.addWidget(record_card)
        record_layout = QVBoxLayout(record_card)
        title = QHBoxLayout()
        title.addWidget(QLabel('实时字幕 · 仅本次运行保留'))
        title.addStretch()
        fold = QPushButton('收起')
        fold.clicked.connect(lambda: self.records.setChecked(False))
        title.addWidget(fold)
        record_layout.addLayout(title)
        self.transcript = QPlainTextEdit(record_card)
        self.transcript.setReadOnly(True)
        self.transcript.document().setMaximumBlockCount(1500)
        self.transcript.setPlaceholderText('双方实时转写会显示在这里。音频仅在内存中，结束后释放。')
        record_layout.addWidget(self.transcript)
        self.role = None
        self.active, self.state = False, '连接中'

    def _mute_changed(self, muted):
        self.mute.setText('开麦' if muted else '闭麦')
        self.set_state(self.state)
        self.muted_changed.emit(muted)

    def _records_changed(self, expanded):
        if expanded and self.isVisible():
            self.transcript_window.show()
        else:
            self.transcript_window.hide()

    def set_state(self, state):
        self.state = state
        self.status.setText('● ' + ('已静音' if self.mute.isChecked() else state))

    def follow(self, pet_rect, screen_rect):
        def position(widget, x, y):
            x = max(screen_rect.left(), min(x, screen_rect.right() - widget.width() + 1))
            y = max(screen_rect.top(), min(y, screen_rect.bottom() - widget.height() + 1))
            widget.move(x, y)
        x = pet_rect.center().x() - self.width() // 2
        y = pet_rect.bottom() + 6
        if y + self.height() > screen_rect.bottom():
            y = pet_rect.top() - self.height() - 6
        position(self, x, y)
        record_y = self.y() - self.transcript_window.height() - 6
        if record_y < screen_rect.top():
            record_y = self.y() + self.height() + 6
        position(self.transcript_window, self.x(), record_y)

    def set_active(self, active, status):
        self.active = active
        self.stop.setEnabled(active)
        self.mute.setEnabled(active)
        self.set_state(status)
        if not active:
            self.records.setChecked(False)
            self.mute.setChecked(False)

    def end_turn(self):
        self.role = None

    def add_text(self, role, text):
        from PyQt6.QtGui import QTextCursor
        self.transcript.moveCursor(QTextCursor.MoveOperation.End)
        if role == 'notice':
            text = text.strip()
        if not text:
            return
        if role != self.role or role == 'notice':
            separator = '\n' if self.transcript.document().characterCount() > 1 else ''
            self.transcript.insertPlainText(separator + {'input': '你', 'output': '桌宠', 'notice': '提示'}[role] + '：')
            self.role = role
        self.transcript.insertPlainText(text)
        if self.transcript.document().characterCount() > 60000:
            self.transcript.setPlainText(self.transcript.toPlainText()[-40000:])
            self.transcript.moveCursor(QTextCursor.MoveOperation.End)
        self.transcript.ensureCursorVisible()

    def closeEvent(self, event):
        if self.active:
            self.stop_requested.emit()
        self.transcript_window.hide()
        event.accept()

    def hideEvent(self, event):
        self.transcript_window.hide()
        super().hideEvent(event)
