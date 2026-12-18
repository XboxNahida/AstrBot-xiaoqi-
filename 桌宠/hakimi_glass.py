"""玻璃窗口装饰与无边框缩放；避免 Windows 11 DWM 矩形模糊造成的方形边框与锯齿。"""
import ctypes
import sys
from ctypes import wintypes

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QPainterPath, QPolygonF, QRegion
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QWidget,
)


def clip_shape(window):
    """计算消息卡片及尾巴的统一轮廓，保留旧漫画窗口兼容。"""
    if window.property('hakimi_capsule') and hasattr(window, 'message_shape'):
        return QRegion(window.message_shape().toFillPolygon().toPolygon())
    card = getattr(window, 'card', None)
    if card is None and not isinstance(window, QMainWindow):
        card = next((frame for frame in window.findChildren(QFrame)
                     if frame.objectName() == 'LiveCard'), None)
    rect = QRectF(card.geometry() if card is not None else window.rect())
    if card is None:
        inset = window.property('glass_inset') or 0
        rect.adjust(inset, inset, -inset, -inset)
    path = QPainterPath()
    radius = window.property('glass_radius') or 16
    path.addRoundedRect(rect, radius, radius)
    if (not window.property('hakimi_capsule') and card is not None
            and hasattr(window, 'title_label') and hasattr(window, 'label')):
        dynamic = hasattr(window, 'tail_flipped')
        x = rect.right() - (28 if dynamic else 40) - 1
        end = rect.right() - (14 if dynamic else 20) - 1
        tail = QPainterPath()
        tail.addPolygon(QPolygonF([QPointF(x, rect.bottom() - 3),
                                   QPointF(x + (14 if dynamic else 18), rect.bottom() - 3),
                                   QPointF(end, rect.bottom() + (9 if dynamic else 11))]))
        tail.closeSubpath()
        path = path.united(tail)
    return QRegion(path.toFillPolygon().toPolygon())


def native_blur(handle, enabled):
    """安全配置原生窗口圆角属性（不启用导致 Windows 11 方形黑框的 Accent BlurBehind）。"""
    if sys.platform != 'win32' or QApplication.platformName() != 'windows':
        return False
    try:
        dwmapi = ctypes.WinDLL('dwmapi', use_last_error=True)
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33; DWMWCP_ROUND = 2, DWMWCP_DEFAULT = 0
        pref = ctypes.c_int(2 if enabled else 0)
        hr = dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(handle),
            wintypes.DWORD(33),
            ctypes.byref(pref),
            ctypes.sizeof(pref),
        )
        return hr == 0
    except (AttributeError, OSError):
        return False


class GlassTitle(QWidget):
    """毛玻璃设置窗的轻量标题栏，原设置内容与底部操作全部保留。"""
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setObjectName('GlassTitle')
        self.setFixedHeight(34)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 4, 0)
        label = QLabel('✦  小七桌宠 · 控制台与设置中心')
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(label)
        row.addStretch()
        for text, tooltip, action in (('—', '最小化', window.showMinimized),
                                      ('□', '最大化 / 还原', self.toggle_maximized),
                                      ('×', '关闭设置窗口', window.close)):
            button = QPushButton(text)
            button.setFixedSize(28, 26)
            button.setToolTip(tooltip)
            button.clicked.connect(action)
            row.addWidget(button)

    def toggle_maximized(self):
        self.window.showNormal() if self.window.isMaximized() else self.window.showMaximized()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.window.windowHandle():
            self.window.windowHandle().startSystemMove()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggle_maximized()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


class ResizeEdge(QWidget):
    def __init__(self, window, edges, cursor):
        super().__init__(window)
        self.edges = edges
        self.setObjectName('GlassResizeEdge')
        self.setCursor(cursor)

    def mousePressEvent(self, event):
        handle = self.window().windowHandle()
        if event.button() == Qt.MouseButton.LeftButton and handle:
            handle.startSystemResize(self.edges)
            event.accept()
        else:
            super().mousePressEvent(event)


class GlassWindow(QObject):
    """透明抗锯齿玻璃装饰器：不注入矩形 DWM Blur，彻底杜绝方形模糊边框与圆角锯齿。"""
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.enabled, self.pending = False, False
        self.original_flags = window.windowFlags()
        self.original_translucent = window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.original_mask = QRegion(window.mask())
        self.title, self.edges = None, []
        self.native_active = False
        window.installEventFilter(self)

    def set_enabled(self, enabled):
        if enabled == self.enabled:
            return
        self.enabled = enabled
        window = self.window
        if isinstance(window, QMainWindow):
            visible, geometry, state = window.isVisible(), window.geometry(), window.windowState()
            if self.title is None and enabled:
                self.title = GlassTitle(window)
                window.centralWidget().layout().insertWidget(0, self.title)
                edges = Qt.Edge
                for flags, cursor in ((edges.LeftEdge, Qt.CursorShape.SizeHorCursor),
                                      (edges.RightEdge, Qt.CursorShape.SizeHorCursor),
                                      (edges.TopEdge, Qt.CursorShape.SizeVerCursor),
                                      (edges.BottomEdge, Qt.CursorShape.SizeVerCursor),
                                      (edges.LeftEdge | edges.TopEdge, Qt.CursorShape.SizeFDiagCursor),
                                      (edges.RightEdge | edges.TopEdge, Qt.CursorShape.SizeBDiagCursor),
                                      (edges.LeftEdge | edges.BottomEdge, Qt.CursorShape.SizeBDiagCursor),
                                      (edges.RightEdge | edges.BottomEdge, Qt.CursorShape.SizeFDiagCursor)):
                    self.edges.append(ResizeEdge(window, flags, cursor))
            if self.title:
                self.title.setVisible(enabled)
            if not enabled and window.windowHandle():
                native_blur(int(window.winId()), False)
            window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground,
                                enabled or self.original_translucent)
            window.setWindowFlags(self.original_flags | Qt.WindowType.FramelessWindowHint
                                  if enabled else self.original_flags)
            window.setGeometry(geometry)
            window.setWindowState(state)
            if visible:
                window.show()
        else:
            if not enabled and window.windowHandle():
                native_blur(int(window.winId()), False)
            window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground,
                                enabled or self.original_translucent)
        self.native_active = False
        window.setProperty('native_glass_active', False)
        window.setProperty('glass_clip_active', False)
        if hasattr(window, '_layout_resize_handles'):
            window._layout_resize_handles()
        # 始终保留平滑逐像素透明通道，不用粗糙 SetWindowRgn 裁切圆角/尾巴。
        if not self.original_mask.isEmpty():
            window.setMask(self.original_mask)
        else:
            window.clearMask()
        self._position_edges()
        self.schedule()

    def schedule(self):
        if self.enabled and not self.pending:
            self.pending = True
            QTimer.singleShot(0, self._apply_native)

    def _apply_native(self):
        self.pending = False
        if self.enabled and not sip.isdeleted(self.window):
            if self.window.layout():
                self.window.layout().activate()
            # 仅对无透明留白的矩形主窗口设置原生圆角属性；异形/透明卡片窗由 Qt 逐像素抗锯齿渲染。
            if isinstance(self.window, QMainWindow) and self.window.isVisible():
                self.native_active = native_blur(int(self.window.winId()), True)
                self.window.setProperty('native_glass_active', self.native_active)
            else:
                self.native_active = False
                self.window.setProperty('native_glass_active', False)

    def _position_edges(self):
        w, h, g = self.window.width(), self.window.height(), 7
        rectangles = [(0, g, g, h - 2 * g), (w - g, g, g, h - 2 * g), (g, 0, w - 2 * g, g),
                      (g, h - g, w - 2 * g, g), (0, 0, g, g), (w - g, 0, g, g),
                      (0, h - g, g, g), (w - g, h - g, g, g)]
        for edge, rect in zip(self.edges, rectangles):
            edge.setGeometry(*rect)
            edge.setVisible(self.enabled and not self.window.isMaximized())
            edge.raise_()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.WinIdChange):
            self.schedule()
        elif event.type() in (QEvent.Type.Resize, QEvent.Type.WindowStateChange):
            self._position_edges()
            self.schedule()
        return super().eventFilter(watched, event)
