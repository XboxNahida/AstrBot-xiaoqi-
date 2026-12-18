"""主题和本机IDE联动独立页，滚轮不修改输入值。"""
import copy

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from hakimi_config import PRESETS


class ThemePanel(QWidget):
    settings_saved = pyqtSignal(dict)

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.config = store.load()
        layout = QVBoxLayout(self)
        note = QLabel('小七独立连接IDE主题与工作状态，不隐藏、唤醒或关闭原哈基米桌宠。\n'
                      '仅连接本机后端，不新增模型请求。首次请开启联动并保存。')
        note.setWordWrap(True)
        layout.addWidget(note)
        self.enabled = QCheckBox('启用IDE联动（两套桌宠独立运行）')
        layout.addWidget(self.enabled)
        form = QFormLayout()
        self.preset = QComboBox()
        for key, label in PRESETS.items():
            self.preset.addItem(label, key)
        self.preset.setCurrentIndex(self.preset.findData(self.config['preset']))
        form.addRow('小七界面主题', self.preset)
        for key, label, lo, hi in (('port', '本机后端端口', 1024, 65535),
                                  ('opacity', '面板不透明度（%，仅小七）', 25, 100),
                                  ('perch_pct', '输入框停靠位置（%）', 6, 94)):
            spin = QSpinBox()
            spin.setRange(lo, hi)
            spin.setValue(self.config[key])
            setattr(self, key, spin)
            form.addRow(label, spin)
        layout.addLayout(form)
        for key, label in (('follow_theme', '跟随IDE的主题切换'), ('sync_theme', '保存时同步主题到IDE'),
                           ('work_actions', 'IDE工作状态提示与短动作'), ('perch', '停靠在IDE输入框上方')):
            control = QCheckBox(label)
            control.setChecked(self.config[key])
            setattr(self, key, control)
            layout.addWidget(control)
        self.enabled.setChecked(self.config['enabled'])
        tip = QLabel('拖动或甩飞小七会暂时脱离停靠；重新勾选停靠并保存可回到输入框。\n'
                     '真正请求、语音、拖动和物理运动优先；IDE失焦时恢复桌面位置。\n'
                     '玻璃效果由Windows模糊窗后内容；系统不支持时降级为半透明。\n'
                     '仅改变界面外观，不采集背景截图。原有风格可随时切回。')
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.status_label = QLabel('联动未开启')
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        save = QPushButton('保存主题与IDE联动')
        save.clicked.connect(self.save_settings)
        layout.addWidget(save)
        layout.addStretch()

    def save_settings(self):
        cfg = {'preset': self.preset.currentData(),
               'equipped_acc': self.config.get('equipped_acc', 'none'),
               **{key: getattr(self, key).value()
                  for key in ('port', 'opacity', 'perch_pct')}}
        cfg.update({key: getattr(self, key).isChecked()
                    for key in ('enabled', 'follow_theme', 'sync_theme', 'work_actions', 'perch')})
        try:
            self.store.save(cfg)
        except (OSError, ValueError) as exc:
            self.status_label.setText('保存失败：' + str(exc))
            return
        self.config = copy.deepcopy(cfg)
        self.settings_saved.emit(cfg)
        self.status_label.setText('已保存；联动正在连接' if cfg['enabled'] else '已保存；IDE联动已关闭')
