"""双版玻璃聊天气泡；保留原字号，按完整文字自动换行与调整大小。"""

from PyQt6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
    QTextLayout,
    QTextOption,
)
from PyQt6.QtWidgets import QFrame, QLabel, QWidget

TONE_COLORS = {'work': '#93c5fd', 'success': '#6ee7b7',
               'error': '#fda4af', 'egg': '#fde68a'}


class CapsuleText(QLabel):
    """用统一的文本布局测量和绘制全文，不截断聊天内容。"""
    def display_lines(self, width=None):
        width = max(1, self.width() if width is None else width)
        text = self.text().replace('\r\n', '\n').replace('\n', '\u2028')
        layout = QTextLayout(text, self.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        lines, encoded = [], text.encode('utf-16-le')
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            start, length = line.textStart(), line.textLength()
            lines.append(encoded[start * 2:(start + length) * 2].decode('utf-16-le').rstrip('\u2028'))
        layout.endLayout()
        return lines

    def setFixedWidth(self, width):
        # LivePetView仍会传旧漫画布局的padding；胶囊宽度由父窗统一分配。
        if not self.window().property('hakimi_capsule'):
            super().setFixedWidth(width)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setPen(QColor('#f7f6ff'))
        painter.setFont(self.font())
        lines = self.display_lines()
        spacing = self.fontMetrics().lineSpacing()
        for index, line in enumerate(lines):
            # 全文尺寸预先固定；打字机新增行时第一行始终贴合上内边距，不随行数居中漂移。
            painter.drawText(QRectF(0, index * spacing, self.width(), spacing),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, line)


class HakimiBubble(QWidget):
    closed = pyqtSignal()
    clicked = pyqtSignal()  # 保留连接兼容性；穿透胶囊不消费鼠标事件。
    font_point_size = 9
    default_max_width = 260

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.ToolTip | Qt.WindowType.WindowTransparentForInput
                            | Qt.WindowType.WindowDoesNotAcceptFocus)
        for attribute in (Qt.WidgetAttribute.WA_TranslucentBackground,
                          Qt.WidgetAttribute.WA_ShowWithoutActivating,
                          Qt.WidgetAttribute.WA_TransparentForMouseEvents):
            self.setAttribute(attribute, True)
        self.setProperty('hakimi_capsule', True)
        self.setProperty('glass_radius', 12)
        self._tail_target = None
        self._full_text, self._current_index = '', 0
        self.max_width = self.default_max_width
        self.preset, self.opacity = 'crystal', 80
        self.tone, self.tone_color = '', None
        self.card = QFrame(self)
        self.card.setObjectName('HakimiCapsuleCard')
        self.card.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.label = CapsuleText(self.card)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        font = QFont()
        font.setFamilies(['PingFang SC', 'Microsoft YaHei UI', 'Segoe UI', 'sans-serif'])
        font.setPointSize(self.font_point_size)
        font.setWeight(QFont.Weight.DemiBold)
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        self.label.setFont(font)
        self.label.setStyleSheet('background:transparent;border:none;color:#f7f6ff;')
        self.type_timer = QTimer(self)
        self.type_timer.timeout.connect(self._type_next_char)
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self.hide_bubble)

    def set_theme(self, preset, opacity):
        self.preset, self.opacity = preset, opacity
        self.update()

    def set_tone(self, tone=''):
        self.tone = tone if tone in TONE_COLORS else ''
        self.tone_color = QColor(TONE_COLORS[self.tone]) if self.tone else None
        self._layout_content()
        self.update()

    def set_max_width(self, width):
        self.max_width = max(100, int(width))

    def _text_overhead(self):
        # 外侧阴影16px、左右文字边距各12px；状态圆点仅在需要时占位。
        return 40 + (14 if self.tone_color is not None else 0)

    def calculate_size(self, text: str) -> tuple[int, int]:
        fm = self.label.fontMetrics()
        natural = max((fm.horizontalAdvance(line) for line in text.splitlines()), default=0)
        width = min(self.max_width, max(90, natural + self._text_overhead()))
        old_text = self.label.text()
        self.label.setText(text)
        count = max(1, len(self.label.display_lines(width - self._text_overhead())))
        self.label.setText(old_text)
        return width, 48 + count * fm.lineSpacing()

    def _layout_content(self):
        # 上下各预留10px尾巴空间，翻转方向时不改变文字尺寸/窗口位置。
        self.card.setGeometry(8, 18, max(1, self.width() - 16), max(1, self.height() - 36))
        left = 12 + (14 if self.tone_color is not None else 0)
        self.label.setGeometry(left, 6, max(1, self.width() - self._text_overhead()),
                               max(self.label.fontMetrics().lineSpacing(), self.card.height() - 12))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_content()

    def set_tail_target(self, point):
        self._tail_target = QPoint(point)
        self.update()

    def message_shape(self, spread=0):
        """消息轮廓与裁剪共用一份路径，尾巴随避让后的位置指向人物。"""
        rect = QRectF(self.card.geometry()).adjusted(.5, .5, -.5, -.5)
        point = self.mapFromGlobal(self._tail_target) if self._tail_target is not None else None
        above = point is not None and point.y() < rect.center().y()
        tip_x = point.x() if point is not None else rect.right() - 24
        x = max(rect.left() + 24, min(tip_x, rect.right() - 24))
        y, direction = (rect.top(), -1) if above else (rect.bottom(), 1)
        expanded = rect.adjusted(-spread, -spread, spread, spread)
        path = QPainterPath()
        path.addRoundedRect(expanded, 12 + spread, 12 + spread)
        tail = QPainterPath()
        tail.addPolygon(QPolygonF([QPointF(x - 8 - spread, y - direction * 2),
                                   QPointF(x + 8 + spread, y - direction * 2),
                                   QPointF(x + 3, y + direction * (10 + spread))]))
        tail.closeSubpath()
        return path.united(tail)

    def show_text(self, text: str, duration_ms: int | None = None, tone=''):
        self.type_timer.stop()
        self.hide_timer.stop()
        self._full_text, self._current_index = text, 0
        self.set_tone(tone)
        self.setFixedSize(*self.calculate_size(text))
        self._layout_content()
        self.label.clear()
        self.show()
        self.raise_()
        self.type_timer.start(getattr(self, 'type_interval', 20))
        self.hide_timer.start(duration_ms if duration_ms is not None else max(7000, 6000 + len(text) * 70))

    def _type_next_char(self):
        if self._current_index < len(self._full_text):
            self._current_index += 1
        else:
            self.type_timer.stop()
        self.label.setText(self._full_text[:self._current_index])

    def hide_bubble(self):
        self.type_timer.stop()
        self.hide_timer.stop()
        self.label.clear()
        self.hide()
        self.closed.emit()

    def paintEvent(self, event):
        from hakimi_style import COLORS, effective_alpha

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.card.geometry()).adjusted(.5, .5, -.5, -.5)
        path = self.message_shape()
        painter.setPen(Qt.PenStyle.NoPen)
        # 原版双层短阴影；保留逐像素透明，不创建方形DWM模糊窗口。
        for spread in range(7, 0, -1):
            painter.setBrush(QColor(4, 6, 20, 5 + (7 - spread) * 2))
            painter.drawPath(self.message_shape(spread))
        painter.save()
        painter.setClipPath(path)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        alpha = round(effective_alpha(self.opacity) * 255)
        for stop, rgb in zip((0., .55, 1.), COLORS.get(self.preset, COLORS['crystal'])):
            gradient.setColorAt(stop, QColor(*map(int, rgb.split(',')), alpha))
        painter.fillPath(path, gradient)
        for point, rgb in ((rect.topLeft(), (128, 178, 255)), (rect.bottomRight(), (248, 160, 218))):
            light = QRadialGradient(point, rect.width() * .7)
            light.setColorAt(0, QColor(*rgb, 52))
            light.setColorAt(1, QColor(*rgb, 0))
            painter.fillPath(path, light)
        painter.restore()
        border = QColor(210, 220, 255, 87)
        if self.tone == 'egg':
            border = QColor(248, 224, 166, 153)
        elif self.preset == 'velvet':
            border = QColor(236, 218, 180, 87)
        elif self.preset == 'aurora':
            border = QColor(214, 228, 255, 102)
        painter.setPen(QPen(border, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        sheen = QLinearGradient(rect.topLeft(), rect.topRight())
        for pos, color in ((0., QColor(184, 220, 255, 0)), (.34, QColor(184, 220, 255, 117)),
                           (.5, QColor(250, 228, 180, 128)), (.66, QColor(250, 176, 226, 107)),
                           (1., QColor(250, 176, 226, 0))):
            sheen.setColorAt(pos, color)
        painter.setPen(QPen(sheen, 1))
        painter.drawLine(QPointF(rect.left() + 10, rect.top()), QPointF(rect.right() - 10, rect.top()))
        painter.setPen(Qt.PenStyle.NoPen)
        if self.tone_color is not None:
            center = QPointF(rect.left() + 14, rect.center().y())
            glow = QRadialGradient(center, 7)
            glow.setColorAt(0, self.tone_color)
            edge = QColor(self.tone_color)
            edge.setAlpha(0)
            glow.setColorAt(1, edge)
            painter.setBrush(glow)
            painter.drawEllipse(center, 7, 7)
            painter.setBrush(self.tone_color)
            painter.drawEllipse(center, 3, 3)
