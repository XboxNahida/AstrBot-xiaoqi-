"""哈基米玻璃主题配色，逐像素抗锯齿透明渐变，零方形模糊边框，保留原样式以便随时切回。"""
import weakref
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QLabel, QPushButton

from app_paths import ASSETS_DIR
from hakimi_glass import GlassWindow

# 对应原版 pet-window.html 三套预设 --panel-a / --panel-b / --panel-c
COLORS = {
    'crystal': ('15,27,64', '28,22,60', '48,22,58'),
    'velvet': ('11,17,40', '20,16,40', '34,16,42'),
    'aurora': ('16,32,76', '34,24,72', '62,24,72'),
}

BORDER_LINES = {
    'crystal': 'rgba(210,220,255,0.34)',
    'velvet': 'rgba(236,218,180,0.34)',
    'aurora': 'rgba(214,228,255,0.40)',
}


def effective_alpha(opacity):
    """无 DWM 矩形糊底时将透明度微调到通透且清晰可读的玻璃区间。"""
    base = max(25, min(100, opacity)) / 100.0
    return min(0.94, max(0.68, base * 0.45 + 0.56))


def stylesheet(preset, opacity):
    a, b, c = COLORS[preset]
    border = BORDER_LINES.get(preset, BORDER_LINES['crystal'])
    alpha = effective_alpha(opacity)
    alpha_mid = round(alpha * 0.94, 3)
    alpha_end = round(alpha, 3)
    check = (Path(ASSETS_DIR) / 'theme-check.svg').as_posix()
    return f'''
QWidget{{background:transparent;color:#f7f6ff;}}
QMainWindow,QDialog{{background:transparent;color:#f7f6ff;}}
QWidget[glass_root="true"],QMenu,QFrame#BubbleCard,QFrame#DynamicBubbleCard,
QFrame#QACard,QFrame#ControlCard,QFrame#InteractionCard,QFrame#LiveCard{{
background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 rgba({a},{alpha_end}),
stop:0.54 rgba({b},{alpha_mid}),stop:1 rgba({c},{alpha_end}));
border:1px solid {border};border-radius:14px;}}
QLabel,QWidget#GlassTitle{{background:transparent;color:#f7f6ff;}}
QWidget#GlassResizeEdge{{background:rgba(0,0,0,0.004);border:none;}}
QWidget#GlassTitle QPushButton{{padding:0;border-radius:8px;}}
QGroupBox,QTabWidget::pane{{background:rgba(14,12,34,0.42);border:1px solid rgba(196,184,230,0.22);border-radius:12px;}}
QScrollArea{{background:transparent;border:none;}}
QGroupBox::title{{color:#eadfff;background:transparent;}}
QLineEdit,QTextEdit,QTextBrowser,QPlainTextEdit,QComboBox,QSpinBox,QDoubleSpinBox{{background:rgba(10,12,32,0.52);color:#f7f6ff;border:1px solid rgba(196,186,232,0.28);border-radius:9px;padding:5px;}}
QLineEdit:focus,QTextEdit:focus,QPlainTextEdit:focus,QComboBox:focus{{border:1px solid #93c5fd;}}
QPushButton,QPushButton#SecondaryBtn,QPushButton#QASend,QPushButton#ControlSend,QTabBar::tab{{background:rgba(140,152,216,0.18);color:#f7f6ff;border:1px solid rgba(204,214,255,0.26);border-radius:9px;padding:5px 10px;}}
QTabBar::tab{{margin:2px;font-weight:bold;}}
QPushButton:hover,QPushButton#SecondaryBtn:hover,QPushButton#QASend:hover,QMenu::item:selected,QTabBar::tab:selected{{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 rgba(132,174,255,0.38),stop:1 rgba(246,162,218,0.34));border-color:rgba(218,224,255,0.56);color:#ffffff;}}
QComboBox QAbstractItemView{{background:#1b1a36;color:#f7f6ff;selection-background-color:#4b3e72;}}
QMenu::item{{padding:6px 18px;background:transparent;}}
QMenu::item:selected{{background:rgba(157,141,201,0.36);border-radius:7px;}}
QMenu::separator{{height:1px;background:rgba(213,201,236,0.22);margin:4px 9px;}}
QCheckBox,QRadioButton{{background:transparent;color:#f7f6ff;}}
QCheckBox::indicator{{background:rgba(16,13,35,0.52);border:1px solid #8f81ad;border-radius:4px;}}
QCheckBox::indicator:checked{{background:#9f8fd8;border-color:#ded2ff;image:url("{check}");}}
QSlider::groove:horizontal{{background:rgba(12,10,28,0.55);height:4px;border-radius:2px;}}
QSlider::sub-page:horizontal,QProgressBar::chunk{{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #88b5ff,stop:0.55 #ce9aff,stop:1 #f5a6d8);border-radius:3px;}}
QLabel#QATitle,QLabel#ControlTitle{{color:#f4d898;}}
QLabel#QAStatus,QLabel#ControlStatus{{color:#c9bfdc;}}
QPushButton:disabled{{color:#9b91b0;background:rgba(60,52,82,0.28);}}
QScrollBar:vertical{{background:transparent;width:8px;}}
QScrollBar::handle:vertical{{background:rgba(196,184,230,0.38);border-radius:4px;min-height:24px;}}
'''


class ThemePainter:
    def __init__(self):
        self.saved = weakref.WeakKeyDictionary()
        self.applied = weakref.WeakKeyDictionary()
        self.glass = weakref.WeakKeyDictionary()

    def apply(self, widget, preset, opacity):
        if widget is None or sip.isdeleted(widget):
            return
        signature = (preset, opacity)
        if self.applied.get(widget) == signature:
            return
        if widget.property('hakimi_capsule'):
            # 胶囊由共享画笔绘制，不能叠加旧漫画卡片的QSS与尾巴属性。
            widget.set_theme(preset, opacity)
            self.applied[widget] = signature
            return
        if widget not in self.saved:
            self.saved[widget] = widget.styleSheet()
        if preset != 'original' and widget not in self.glass:
            self.glass[widget] = weakref.ref(GlassWindow(widget))
            root = widget.centralWidget() if hasattr(widget, 'centralWidget') else None
            if root:
                root.setProperty('glass_root', True)
        if widget in self.glass:
            glass = self.glass[widget]()
            if glass is not None:
                glass.set_enabled(preset != 'original')
        original = self.saved[widget]
        widget.setStyleSheet(original if preset == 'original' else original + stylesheet(preset, opacity))
        self.applied[widget] = signature
        for button in widget.findChildren(QPushButton):
            if button.styleSheet() or button in self.saved:
                if button not in self.saved:
                    self.saved[button] = button.styleSheet()
                button.setStyleSheet(self.saved[button] if preset == 'original' else
                                     'QPushButton{background:rgba(140,152,216,0.20);color:#f7f6ff;'
                                     'border:1px solid rgba(204,214,255,0.28);border-radius:9px;padding:5px 8px;}'
                                     'QPushButton:hover{background:rgba(156,170,240,0.36);}')
                if preset != 'original' and button.maximumWidth() <= 32:
                    button.setStyleSheet(button.styleSheet() + 'QPushButton{padding:0;}')
        if hasattr(widget, 'quote_frame') and hasattr(widget, 'input_reply'):
            controls = [widget.card, widget.quote_frame, widget.input_reply, *widget.findChildren(QLabel)]
            for child in controls:
                if child not in self.saved:
                    self.saved[child] = child.styleSheet()
                if preset == 'original':
                    child.setStyleSheet(self.saved[child])
                elif child is widget.card:
                    child.setStyleSheet(stylesheet(preset, opacity))
                elif isinstance(child, QLabel):
                    child.setStyleSheet('background:transparent;color:#eee8ff;border:none;')
                else:
                    child.setStyleSheet('background:rgba(12,14,36,0.48);color:#f7f6ff;'
                                        'border:1px solid rgba(205,196,238,0.30);border-radius:10px;padding:6px;')
        if hasattr(widget, 'card') and hasattr(widget, 'label') and hasattr(widget, 'title_label'):
            rgb = tuple(map(int, COLORS[preset][2].split(','))) if preset != 'original' else None
            tail_alpha = round(effective_alpha(opacity) * 255) if rgb else 0
            widget.setProperty('glass_tail_color', QColor(*rgb, tail_alpha) if rgb else None)
            widget.setProperty('glass_tail_line', QColor(210, 220, 255, 88) if rgb else None)
            widget.setProperty('glass_tail_width', 1.0 if rgb else None)
            for child in (widget.card, widget.label, widget.title_label, widget.close_btn):
                if child not in self.saved:
                    self.saved[child] = child.styleSheet()
                child.setStyleSheet(self.saved[child] if preset == 'original' else (
                    stylesheet(preset, opacity) if child is widget.card else
                    'background:transparent;color:#f4d898;border:none;' if child is widget.title_label else
                    'background:transparent;color:#f7f6ff;border:none;padding:0;'))
        widget.update()

    def menu(self, menu, preset, opacity):
        self.apply(menu, preset, opacity)
        for action in menu.actions():
            if action.menu():
                self.menu(action.menu(), preset, opacity)
