"""实时语音的独立配置页与非模态通话面板。"""
import copy

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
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

from .desktop_control import STYLE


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
        self.transcription = QCheckBox('显示双方实时转写及回复气泡（模型需支持）')
        self.transcription.setChecked(cfg['transcription'])
        layout.addWidget(self.transcription)
        refresh = QPushButton('刷新音频设备')
        refresh.clicked.connect(self.refresh_devices)
        layout.addWidget(refresh)
        self.save_button = QPushButton('保存实时语音设置')
        self.save_button.clicked.connect(self.save_settings)
        layout.addWidget(self.save_button)
        self.feedback = QLabel(error or '打开通话面板不会自动开麦；点击“开始通话”后才连接。设备在开始时锁定，丢失后不会改播其他设备。')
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
                   setup_timeout=self.setup_timeout.value(), transcription=self.transcription.isChecked())
        try:
            self.store.save(cfg)
        except (OSError, ValueError) as exc:
            self.feedback.setText(str(exc))
            return
        self.config = cfg
        self.feedback.setText('实时语音设置已保存；如正在通话，将结束后按新设置重新开始。')
        self.settings_saved.emit(copy.deepcopy(cfg))


class LiveCallWindow(QWidget):
    start_requested = pyqtSignal()
    stop_requested = pyqtSignal()
    settings_requested = pyqtSignal()

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool)
        self.setWindowTitle('小七桌宠 · 实时语音')
        self.setStyleSheet(STYLE)
        self.resize(600, 480)
        self.setMinimumSize(340, 280)
        layout = QVBoxLayout(self)
        self.status = QLabel('未连接 · 点击开始后连续对话，直接说话可打断桌宠。建议使用耳机。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.transcript = QPlainTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.document().setMaximumBlockCount(1500)
        self.transcript.setPlaceholderText('双方实时转写会显示在这里。音频仅在内存中，结束后释放。')
        layout.addWidget(self.transcript)
        buttons = QHBoxLayout()
        self.start, self.stop = QPushButton('开始通话'), QPushButton('结束通话')
        settings = QPushButton('语音设置')
        self.start.clicked.connect(self.start_requested)
        self.stop.clicked.connect(self.stop_requested)
        settings.clicked.connect(self.settings_requested)
        for button in (self.start, self.stop, settings):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.role = None
        self.set_active(False, self.status.text())

    def set_active(self, active, status):
        self.start.setEnabled(not active)
        self.stop.setEnabled(active)
        self.status.setText(status)

    def add_text(self, role, text):
        from PyQt6.QtGui import QTextCursor
        self.transcript.moveCursor(QTextCursor.MoveOperation.End)
        if role != self.role:
            self.transcript.insertPlainText('\n' + {'input': '你', 'output': '桌宠', 'notice': '提示'}[role] + '：')
            self.role = role
        self.transcript.insertPlainText(text)
        if self.transcript.document().characterCount() > 60000:
            self.transcript.setPlainText(self.transcript.toPlainText()[-40000:])
            self.transcript.moveCursor(QTextCursor.MoveOperation.End)
        self.transcript.ensureCursorVisible()

    def closeEvent(self, event):
        self.stop_requested.emit()
        event.accept()
