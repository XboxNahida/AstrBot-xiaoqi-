"""外设电量设置；列表与编辑器分开，适应紧凑设置窗口。"""
import copy
from uuid import uuid4

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from peripheral_config import CHARGING_DEVICES, DEFAULT_TEXT, DEVICE_ID, DEVICES


class PeripheralPanel(QWidget):
    settings_saved = pyqtSignal(dict)
    refresh_requested = pyqtSignal()

    def __init__(self, store):
        super().__init__()
        self.store = store
        load_error = ''
        try:
            self.config = store.load()
        except (OSError, ValueError):
            self.config = store.defaults()
            self.config['enabled'] = False
            load_error = '外设配置无法读取，已暂停监测；原文件保留，手动保存将替换该文件。'
        self.rules = copy.deepcopy(self.config['rules'])
        self.current = -1
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        self.enabled = QCheckBox('启用外设电量监测')
        self.enabled.setChecked(self.config['enabled'])
        root.addWidget(self.enabled)
        self.device_editors = {}
        self.device_status = {}
        for key, name in DEVICES.items():
            group = QGroupBox('外设设备')
            form = QFormLayout(group)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
            label = QLabel(name)
            label.setWordWrap(True)
            form.addRow(label)
            monitor = QCheckBox('监测此设备电量')
            monitor.setChecked(self.config['devices'].get(key, False))
            form.addRow(monitor)
            display = QCheckBox('悬停时在独立气泡显示（最多3个设备）')
            display.setChecked(self.config['display'].get(key, False))
            form.addRow(display)
            alias = QLineEdit(self.config['names'].get(key, name))
            alias.setMaxLength(40)
            form.addRow('自定义设备名（1～40字）', alias)
            self.device_editors[key] = (monitor, display, alias)
            status = QLabel('等待设备状态…')
            status.setWordWrap(True)
            form.addRow(status)
            self.device_status[key] = status
            root.addWidget(group)
        self.device_enabled, self.display_enabled, self.device_name = self.device_editors[DEVICE_ID]
        self.status = QLabel('等待设备状态…')
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        refresh = QPushButton('重新检测外设')
        refresh.clicked.connect(self.refresh_requested.emit)
        root.addWidget(refresh)
        note = QLabel('无需启动鼠标/键盘驱动软件；键盘仅查询专用电量接口，每25秒一次。\n'
                      'K02S PRO通过Windows蓝牙读取电量，可同时使用2.4G音频；蓝牙断开自动隐藏。')
        note.setWordWrap(True)
        root.addWidget(note)
        self.charge_editors = {}
        self.charge_device_editors = {}
        for device in CHARGING_DEVICES:
            editors = self.charge_device_editors[device] = {}
            for key, title in (('started', '开始充电提醒'), ('stopped', '停止充电时播报剩余电量')):
                rule = self.config['charge_events'][device][key]
                group = QGroupBox(self.config['names'][device] + ' · ' + title)
                form = QFormLayout(group)
                form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
                enabled = QCheckBox('启用这条提醒')
                enabled.setChecked(rule['enabled'])
                form.addRow(enabled)
                mode = QComboBox()
                mode.addItem('本地自定义文案（不调用模型）', 'local')
                mode.addItem('请求当前主模型生成提醒', 'model')
                mode.setCurrentIndex(mode.findData(rule['mode']))
                form.addRow('文案来源', mode)
                text = QPlainTextEdit(rule['text'])
                text.setFixedHeight(60)
                form.addRow('本地文案 / 模型失败兜底', text)
                editors[key] = (enabled, mode, text)
                root.addWidget(group)
        self.charge_editors = self.charge_device_editors[DEVICE_ID]
        charge_tip = QLabel('仅在已连接期间的充电状态变化时提醒一次；首次连接、休眠恢复不提醒。\n'
                            '鼠标充电中显示上次可信电量；键盘显示协议返回的百分比。耳机不推断充电状态。')
        charge_tip.setWordWrap(True)
        root.addWidget(charge_tip)
        root.addWidget(QLabel('电量提醒规则'))
        self.list = QListWidget()
        self.list.setMinimumHeight(85)
        self.list.setMaximumHeight(130)
        root.addWidget(self.list)
        buttons = QHBoxLayout()
        for text, callback in (('添加提醒', self.add_rule), ('删除选中提醒', self.remove_rule)):
            button = QPushButton(text)
            button.clicked.connect(callback)
            buttons.addWidget(button)
        root.addLayout(buttons)
        self.editor = QWidget()
        form = QFormLayout(self.editor)
        form.setContentsMargins(0, 0, 0, 0)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        self.rule_enabled = QCheckBox('启用这条提醒')
        form.addRow(self.rule_enabled)
        self.device = QComboBox()
        for key, name in DEVICES.items():
            self.device.addItem(name, key)
        form.addRow('提醒设备', self.device)
        self.threshold = QSpinBox()
        self.threshold.setRange(1, 100)
        self.threshold.setSuffix(' %')
        form.addRow('电量不高于', self.threshold)
        self.mode = QComboBox()
        self.mode.addItem('本地自定义文案（不调用模型）', 'local')
        self.mode.addItem('请求当前主模型生成提醒', 'model')
        form.addRow('提醒文案来源', self.mode)
        self.text = QPlainTextEdit()
        self.text.setFixedHeight(76)
        self.text.setPlaceholderText('例如：{device}只剩{battery}%，记得充电！')
        form.addRow('本地文案 / 模型失败兜底', self.text)
        root.addWidget(self.editor)
        tip = QLabel('占位符：{device}设备名、{battery}电量、{threshold}阈值。\n'
                     '每档每轮放电只提醒一次，重启不重复；跨过多档只提醒最紧急一档。\n'
                     '模型模式沿用当前主模型及人设，额外请求一次；只发送设备名、电量和阈值，不截图。')
        tip.setWordWrap(True)
        root.addWidget(tip)
        save = QPushButton('保存外设设置并立即生效')
        save.clicked.connect(self.save_settings)
        root.addWidget(save)
        self.feedback = QLabel(load_error)
        self.feedback.setWordWrap(True)
        root.addWidget(self.feedback)
        root.addStretch()
        self.list.currentRowChanged.connect(self._select)
        self._rebuild(0)

    def _capture(self):
        if 0 <= self.current < len(self.rules):
            self.rules[self.current].update(device=self.device.currentData(), enabled=self.rule_enabled.isChecked(),
                threshold=self.threshold.value(), mode=self.mode.currentData(), text=self.text.toPlainText())

    def _select(self, index):
        self._capture()
        self.current = index
        self.editor.setEnabled(0 <= index < len(self.rules))
        if self.editor.isEnabled():
            rule = self.rules[index]
            self.device.setCurrentIndex(self.device.findData(rule['device']))
            self.rule_enabled.setChecked(rule['enabled'])
            self.threshold.setValue(rule['threshold'])
            self.mode.setCurrentIndex(self.mode.findData(rule['mode']))
            self.text.setPlainText(rule['text'])

    def _rebuild(self, index):
        self.current = -1
        self.list.blockSignals(True)
        self.list.clear()
        for rule in self.rules:
            mode = '模型' if rule['mode'] == 'model' else '本地'
            name = self.config['names'].get(rule['device'], DEVICES[rule['device']])
            self.list.addItem(f"{name} · {'启用' if rule['enabled'] else '停用'} · ≤{rule['threshold']}% · {mode}")
        self.list.blockSignals(False)
        self.list.setCurrentRow(index if self.rules else -1)
        if not self.rules:
            self._select(-1)

    def add_rule(self):
        self._capture()
        device = self.device.currentData() or DEVICE_ID
        used = {r['threshold'] for r in self.rules if r['device'] == device}
        threshold = next((n for n in (5, 15, 30, *range(1, 101)) if n not in used), None)
        if threshold is None:
            self.feedback.setText('该外设已配置全部电量阈值。')
            return
        self.rules.append({'id': uuid4().hex, 'device': device, 'enabled': True,
                           'threshold': threshold, 'mode': 'local', 'text': DEFAULT_TEXT})
        self._rebuild(len(self.rules) - 1)

    def remove_rule(self):
        if 0 <= self.current < len(self.rules):
            del self.rules[self.current]
        self._rebuild(min(self.current, len(self.rules) - 1))

    def save_settings(self):
        self._capture()
        cfg = copy.deepcopy(self.config)
        cfg.update(enabled=self.enabled.isChecked(), rules=copy.deepcopy(self.rules))
        for key, (monitor, display, alias) in self.device_editors.items():
            cfg['devices'][key] = monitor.isChecked()
            cfg['display'][key] = display.isChecked()
            cfg['names'][key] = alias.text().strip()
        for device, editors in self.charge_device_editors.items():
            for key, (enabled, mode, text) in editors.items():
                cfg['charge_events'][device][key] = {
                    'enabled': enabled.isChecked(), 'mode': mode.currentData(), 'text': text.toPlainText()}
        try:
            self.store.save(cfg)
        except (OSError, ValueError) as exc:
            self.feedback.setText('保存失败：' + str(exc))
            return
        self.config = copy.deepcopy(cfg)
        self._rebuild(self.current)
        self.settings_saved.emit(copy.deepcopy(cfg))
        self.feedback.setText('外设设置已保存并立即生效。')

    def update_status(self, row):
        if not row.get('available'):
            text = row.get('status', '暂无设备数据')
            if row.get('last_good') is not None:
                text += f"；上次电量{row['last_good']}%（非实时）"
        elif row.get('charging') and row.get('battery_trusted_while_charging'):
            text = f"充电中 · {row['battery']}%"
        elif row.get('charging'):
            text = '已充满 · 100%' if row.get('full') else '充电中 · 实时百分比暂不可信'
            if row.get('last_good') is not None and not row.get('full'):
                text += f"；上次电量{row['last_good']}%"
        else:
            suffix = ' · 充电状态不可读取' if row.get('charging_supported') is False else ' · 未充电'
            text = f"当前电量：{row['battery']}%" + suffix
        device = row.get('device')
        if device in self.device_status:
            self.device_status[device].setText(text)
            self.status.setText('外设状态已更新；断开设备会自动重试。')
        else:
            self.status.setText(text)
