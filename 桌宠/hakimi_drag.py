"""只观察拖动方向，原拖动/物理结束后才播放视觉回弹，不写窗口坐标。"""
import time
from collections import deque

from PyQt6.QtCore import QEvent, Qt, QTimer


class DragFeedback:
    def __init__(self, local, clock=time.monotonic):
        self.local, self.clock = local, clock
        self.last, self.pressed, self.moved = None, False, False
        self.direction, self.reversals = 0, deque(maxlen=8)
        self.pending = None
        self.timer = QTimer(local)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self.tick)

    def observe(self, event):
        kind = event.type()
        if kind in (QEvent.Type.Hide, QEvent.Type.Close):
            self.reset()
        elif kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self.reset()
            self.pressed = True
            self.last = (event.globalPosition().x(), event.globalPosition().y(), self.clock())
        elif kind == QEvent.Type.MouseMove and self.pressed and event.buttons() & Qt.MouseButton.LeftButton:
            self.sample(event.globalPosition().x(), event.globalPosition().y(), self.clock())
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            self.pressed = False
            if self.moved:
                now = self.clock()
                self.pending = (now, len([stamp for stamp in self.reversals if now - stamp <= 1.2]) >= 4)
                self.timer.start()

    def sample(self, x, y, now):
        if self.last is None:
            self.last = (x, y, now)
            return
        px, py, at = self.last
        dx, dy, dt = x - px, y - py, now - at
        if abs(dx) + abs(dy) < 12:
            return
        self.moved = True
        self.last = (x, y, now)
        if dt <= 0 or abs(dx) < 12 or abs(dx) / dt < 250:
            return
        direction = 1 if dx > 0 else -1
        if self.direction and direction != self.direction:
            self.reversals.append(now)
        self.direction = direction

    def tick(self):
        if self.pending is None:
            self.timer.stop()
            return
        at, dizzy = self.pending
        if self.local.closed or self.clock() - at > 2:
            self.reset()
            return
        if self.local.blocked() or getattr(self.local.pet, 'is_dragging', False):
            return
        self.pending = None
        self.timer.stop()
        if dizzy:
            self.local.gestures.trigger_egg('dizzy', self.local.pet.width() / 2, self.local.pet.height() * .3)
        self.local.controls.play.land()

    def reset(self):
        self.last, self.pressed, self.moved = None, False, False
        self.direction = 0
        self.reversals.clear()
        self.pending = None
        self.timer.stop()
