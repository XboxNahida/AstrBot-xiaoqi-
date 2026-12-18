"""事件互动设置编辑器；仅编辑草稿，持久化统一交由智能设置页。"""
import copy

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

import event_config


class NoWheelSpinBox(QSpinBox):
    def wheelEvent(self, event):
        event.ignore()


class NoWheelComboBox(QComboBox):
    def wheelEvent(self, event):
        event.ignore()


def fold(layout, title):
    button = QPushButton(title + ' ▸')
    button.setCheckable(True)
    layout.addWidget(button)
    body = QWidget()
    body.setMinimumWidth(0)
    layout.addWidget(body)
    body.hide()
    button.toggled.connect(body.setVisible)
    return body


class EventSettingsWidget(QWidget):
    def __init__(self, config, save_callback):
        super().__init__()
        self._config = copy.deepcopy(config)
        self._loading = True
        self.save_callback = save_callback
        self.controls = {}
        self.scenes = {}
        self.probabilities = {}
        self.care_probabilities = {}
        self.interactions = {}
        self.advanced_bodies = []
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.preset_combo = NoWheelComboBox()
        self.preset_combo.setMinimumWidth(0)
        self.preset_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        root.addWidget(self.preset_combo)
        for text, callback in [('一键应用并保存', self.apply_selected),
                               ('另存为我的预设', self._ask_save_as),
                               ('恢复所选预设默认值', self.restore_selected)]:
            button = QPushButton(text)
            button.clicked.connect(callback)
            root.addWidget(button)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        root.addLayout(form)
        spin = self._spin(1, 10000, ' 次')
        self.controls['daily_limit'] = spin
        form.addRow('每日成功互动上限（含锐评与养成短句）', spin)
        spin = self._spin(0, 3600, ' 秒')
        self.controls['completion_cooldown_seconds'] = spin
        form.addRow('锐评接收结束后冷却（0为关闭）', spin)
        for key, text in [('dynamic_probability', '按剩余额度动态调整触发概率'),
                          ('idle_once', '确认挂机时锐评一次，恢复使用前不再自动请求'),
                          ('sync_interactions', '同步全天互动统计到小七（仍需云端记录授权）')]:
            control = QCheckBox(text)
            control.toggled.connect(self._changed)
            self.controls[key] = control
            form.addRow(control)
        label = QLabel('失败不扣成功额度；实际尝试与Token另计。启用动态概率时，按10:00—22:00规划，仅剩余额度低于30%后平滑下降；关闭时保持基础概率。')
        label.setWordWrap(True)
        root.addWidget(label)
        note = QLabel('新版仅有接收结束后的冷却：完整回复、超时或失败后开始计时；接收中不并发。无场景稳定等待、永久窗口去重、手势停顿或失败退避。每日额度、概率、挂机一次及免打扰仍生效。')
        note.setWordWrap(True)
        root.addWidget(note)
        for enabled, title, fields, description in [
            ('activity_enabled', '同窗持续活动候选', [
                ('activity_samples', '累计活动采样数', 1, 1000, ' 个'),
                ('activity_probability', '基础触发概率', 0, 100, ' %')],
             '窗口标题不变也可触发。根据最后输入时间变化和手柄活动累计采样，不记录输入内容，不等同于具体点击、滚轮或按键次数；达标后本批只抽一次概率。'),
            ('quiet_enabled', '长期安静兜底候选', [
                ('quiet_min_minutes', '随机评估最短间隔', 1, 1440, ' 分钟'),
                ('quiet_max_minutes', '随机评估最长间隔', 1, 1440, ' 分钟'),
                ('quiet_probability', '基础触发概率', 0, 100, ' %')],
             '仍有活动证据，或在阅读、视频、游戏场景时，即使窗口不变也形成候选；确认挂机、免打扰及会议时不请求。随机评估间隔只产生候选，不限制其他触发。'),
        ]:
            group = QGroupBox(title)
            rows = QVBoxLayout(group)
            line = QHBoxLayout()
            check = QCheckBox('启用')
            check.toggled.connect(self._changed)
            self.controls[enabled] = check
            line.addWidget(check)
            button = QPushButton('高级 ▸')
            button.setCheckable(True)
            line.addWidget(button)
            rows.addLayout(line)
            body = QWidget()
            body.hide()
            rows.addWidget(body)
            self.advanced_bodies.append(body)
            button.toggled.connect(body.setVisible)
            advanced = QFormLayout(body)
            advanced.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            label = QLabel(description)
            label.setWordWrap(True)
            advanced.addRow(label)
            if enabled == 'activity_enabled':
                rhythm = QCheckBox('操作转为阅读/停顿时也形成活动节奏候选')
                rhythm.toggled.connect(self._changed)
                self.controls['rhythm_enabled'] = rhythm
                advanced.addRow(rhythm)
            for key, text, low, high, suffix in fields:
                control = self._spin(low, high, suffix)
                self.controls[key] = control
                advanced.addRow(text, control)
            root.addWidget(group)
        scenes_group = QGroupBox('场景开关')
        scenes_layout = QVBoxLayout(scenes_group)
        root.addWidget(scenes_group)
        for key, text in event_config.SCENES.items():
            check = QCheckBox(text)
            check.toggled.connect(self._changed)
            scenes_layout.addWidget(check)
            self.scenes[key] = check
        body = fold(scenes_layout, '高级：场景基础概率')
        self.advanced_bodies.append(body)
        probabilities = QFormLayout(body)
        probabilities.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        note = QLabel('窗口/标题/媒体变化立即形成新事件；返回旧窗口也有效。同一未变化事件只抽一次概率。同窗活动与安静候选另有独立概率。')
        note.setWordWrap(True)
        probabilities.addRow(note)
        for key, text in [('ordinary', '普通事件'), ('boundary', '明确任务边界'), ('strong', '强事件')]:
            control = self._spin(0, 100, ' %')
            self.probabilities[key] = control
            probabilities.addRow(text, control)
        care_group = QGroupBox('养成事件')
        care_layout = QVBoxLayout(care_group)
        note = QLabel('升级、彩蛋、稀有零食、任务报错/完成及专注结束时按概率回应。'
                      '跟随智能陪伴总开关、统一额度、冷却、免打扰与语音规则；未触发时保留本地台词。')
        note.setWordWrap(True)
        care_layout.addWidget(note)
        body = fold(care_layout, '高级：各养成事件概率（0为关闭）')
        self.advanced_bodies.append(body)
        care_form = QFormLayout(body)
        care_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for key, title in event_config.CARE_EVENTS.items():
            control = self._spin(0, 100, ' %')
            self.care_probabilities[key] = control
            care_form.addRow(title, control)
        root.addWidget(care_group)
        group = QGroupBox('鼠标互动')
        interactions_layout = QVBoxLayout(group)
        root.addWidget(group)
        for key, text in event_config.INTERACTIONS.items():
            check = QCheckBox(text)
            check.toggled.connect(self._changed)
            line = QHBoxLayout()
            line.addWidget(check)
            button = QPushButton('高级 ▸')
            button.setCheckable(True)
            line.addWidget(button)
            interactions_layout.addLayout(line)
            body = QWidget()
            interactions_layout.addWidget(body)
            body.hide()
            button.toggled.connect(body.setVisible)
            self.advanced_bodies.append(body)
            rows = QFormLayout(body)
            rows.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            entry = {'enabled': check}
            for field, title, low, high, suffix in [
                ('window_seconds', '短时间窗口', 1, 60, ' 秒'),
                ('threshold', '计数超过此值触发', 0, 100, ' 次'),
                ('probability', '基础触发概率', 0, 100, ' %'),
            ]:
                entry[field] = self._spin(low, high, suffix)
                rows.addRow(title, entry[field])
            self.interactions[key] = entry
        self.status_label = QLabel('修改后由窗口底部保存；恢复默认仅修改草稿。')
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        self.set_value(config)

    def _spin(self, low, high, suffix):
        control = NoWheelSpinBox()
        control.setRange(low, high)
        control.setSuffix(suffix)
        control.valueChanged.connect(self._changed)
        return control

    def _changed(self, *_):
        if not self._loading:
            self._config['preset'] = 'custom'
            self._refresh_presets()

    def _refresh_presets(self):
        self.preset_combo.clear()
        for key, title in event_config.PRESETS.items():
            self.preset_combo.addItem(title, key)
        for name in self._config['saved_presets']:
            self.preset_combo.addItem(name, name)
        self.preset_combo.addItem('自定义（当前修改）', 'custom')
        self.preset_combo.setCurrentIndex(self.preset_combo.findData(self._config['preset']))

    def set_value(self, config):
        self._loading = True
        self._config = copy.deepcopy(config)
        for key, control in self.controls.items():
            if isinstance(control, QCheckBox):
                control.setChecked(config[key])
            else:
                control.setValue(config[key])
        for key, control in self.scenes.items():
            control.setChecked(config['scenes'][key])
        for key, control in self.probabilities.items():
            control.setValue(config['probabilities'][key])
        for key, control in self.care_probabilities.items():
            control.setValue(config['care_probabilities'][key])
        for key, entry in self.interactions.items():
            for field, control in entry.items():
                if field == 'enabled':
                    control.setChecked(config['interactions'][key][field])
                else:
                    control.setValue(config['interactions'][key][field])
        self._refresh_presets()
        self._loading = False

    def value(self):
        result = copy.deepcopy(self._config)
        for key, control in self.controls.items():
            result[key] = control.isChecked() if isinstance(control, QCheckBox) else control.value()
        result['scenes'] = {key: control.isChecked() for key, control in self.scenes.items()}
        result['probabilities'] = {key: control.value() for key, control in self.probabilities.items()}
        result['care_probabilities'] = {key: control.value() for key, control in self.care_probabilities.items()}
        result['interactions'] = {
            key: {field: control.isChecked() if field == 'enabled' else control.value()
                  for field, control in entry.items()} for key, entry in self.interactions.items()}
        return result

    def apply_selected(self):
        name = self.preset_combo.currentData()
        if name != 'custom':
            self.set_value(event_config.apply_preset(self.value(), name))
        return self.save_callback()

    def save_as(self, name):
        name = name.strip()
        cfg = self.value()
        if not name or name in (*event_config.PRESETS, 'custom', *cfg['saved_presets']):
            self.status_label.setText('名称为空或已存在，请使用新的预设名称；不会覆盖已有预设。')
            return False
        cfg['saved_presets'][name] = event_config.preset_snapshot(cfg)
        cfg['preset'] = name
        try:
            event_config.validate(cfg)
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return False
        self.set_value(cfg)
        return self.save_callback()

    def _ask_save_as(self):
        name, accepted = QInputDialog.getText(self, '另存为我的预设', '新预设名称（不覆盖已有预设）')
        if accepted:
            self.save_as(name)

    def restore_selected(self):
        name = self.preset_combo.currentData()
        if name == 'custom':
            self.status_label.setText('请先选择需要恢复的内置或已保存预设。')
            return False
        self.set_value(event_config.apply_preset(self.value(), name))
        self.status_label.setText('已恢复所选预设的默认值；点击底部保存后生效。')
        return True
