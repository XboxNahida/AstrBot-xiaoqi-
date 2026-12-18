"""离屏模拟真实鼠标事件，检查答疑窗口缩放及输入互不干扰。"""
import os
import subprocess
import sys
import textwrap
from pathlib import Path


def test_qa_resize_edges_corners_minimum_and_busy(tmp_path):
    script = textwrap.dedent('''
        import sys
        from pathlib import Path
        from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        from PyQt6.QtQuick import QQuickWindow, QSGRendererInterface
        QQuickWindow.setGraphicsApi(QSGRendererInterface.GraphicsApi.Software)
        from PyQt6.QtGui import QFontDatabase, QMouseEvent
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication
        from ui.qa_window import QAWindow
        app = QApplication(['qa-resize-offscreen'])
        assert QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc') >= 0
        win = QAWindow(Path(sys.argv[1]) / 'render')
        win.resize(600, 540)
        win.move(100, 100)
        win.show()
        QTest.qWait(100)
        assert 0 < win.grab().toImage().pixelColor(0, 30).alpha() <= 2

        def mouse(target, kind, point, buttons):
            button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
            QApplication.sendEvent(target, QMouseEvent(kind, QPointF(target.mapFromGlobal(point)),
                QPointF(point), button, buttons, Qt.KeyboardModifier.NoModifier))
            app.processEvents()

        def drag(target, delta):
            start = target.mapToGlobal(target.rect().center())
            mouse(target, QEvent.Type.MouseButtonPress, start, Qt.MouseButton.LeftButton)
            mouse(target, QEvent.Type.MouseMove, start + delta, Qt.MouseButton.LeftButton)
            mouse(target, QEvent.Type.MouseButtonRelease, start + delta, Qt.MouseButton.NoButton)

        # 透明无边框窗口的四边与四角必须有实际可命中的拖拽区域。
        points = [(0, 270), (300, 0), (599, 270), (300, 539),
                  (0, 0), (599, 0), (0, 539), (599, 539)]
        for x, y in points:
            win.setGeometry(100, 100, 600, 540)
            app.processEvents()
            target = win.childAt(QPoint(x, y)) or win
            before = win.geometry()
            drag(target, QPoint(36, 24))
            after = win.geometry()
            assert after != before, ('边缘无法缩放', x, y, target)
            if x == 0:
                assert after.right() == before.right() and after.left() == before.left() + 36
            if x == 599:
                assert after.left() == before.left() and after.right() == before.right() + 36
            if y == 0:
                assert after.bottom() == before.bottom() and after.top() == before.top() + 24
            if y == 539:
                assert after.top() == before.top() and after.bottom() == before.bottom() + 24

        win.setGeometry(100, 100, 600, 540)
        app.processEvents()
        opposite = win.geometry().bottomRight()
        drag(win.childAt(QPoint(0, 0)), QPoint(2000, 2000))
        assert win.size() == win.minimumSize()
        assert win.geometry().bottomRight() == opposite

        from hakimi_style import ThemePainter
        painter = ThemePainter()
        painter.apply(win, 'crystal', 58)
        QTest.qWait(40)
        for handle in win._resize_handles:
            assert win.mask().isEmpty() or win.mask().contains(handle.geometry().center()), '玻璃裁剪不能删除缩放命中层'
        before = win.geometry()
        drag(next(iter(win._resize_handles)), QPoint(-30, 0))
        assert win.geometry() != before
        painter.apply(win, 'original', 58)

        win.resize(600, 540)
        win.input.setPlainText('保留问题和追问')
        win.set_busy(True)
        app.processEvents()
        old = win.size()
        drag(win.childAt(QPoint(win.width()-1, win.height()//2)), QPoint(90, 0))
        assert win.width() == old.width() + 90
        assert win.input.toPlainText() == '保留问题和追问'
        assert not win.send.isEnabled()
        geometry = win.geometry()
        win.close()
        win.show()
        app.processEvents()
        assert win.geometry() == geometry

        win.set_busy(False)
        old = win.size()
        drag(win.size_grip, QPoint(30, 30))
        assert win.width() == old.width() + 30 and win.height() == old.height() + 30
        start = win.pos()
        drag(win.title, QPoint(45, 30))
        assert win.pos() == start + QPoint(45, 30)
        assert win.input.toPlainText() == '保留问题和追问'
        win.grab().save(str(Path(sys.argv[1]) / '答疑缩放.png'))
        win.close()
        print('答疑四边四角/最小尺寸/忙碌缩放/重开/标题拖动通过')
    ''')
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen', QTWEBENGINE_DISABLE_SANDBOX='1',
               QTWEBENGINE_CHROMIUM_FLAGS='--disable-gpu --disable-gpu-compositing',
               QT_SCALE_FACTOR='2')
    result = subprocess.run([sys.executable, '-u', '-X', 'utf8', '-c', script, str(tmp_path)],
                            cwd=Path(__file__).resolve().parents[1], env=env,
                            capture_output=True, text=True, encoding='utf-8', timeout=40, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '答疑四边四角' in result.stdout
