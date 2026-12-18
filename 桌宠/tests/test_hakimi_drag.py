"""拖动观察不接管鼠标；方向反转判定和忙碌等待均用假事件。"""
from types import SimpleNamespace

from PyQt6.QtCore import QObject
from PyQt6.QtWidgets import QApplication, QWidget

from hakimi_drag import DragFeedback

APP = QApplication.instance() or QApplication(['drag-feedback-tests'])


def test_four_reversals_wait_for_physics_then_land_once():
    pet = QWidget()
    parent = QObject()
    parent.pet, parent.closed = pet, False
    blocked, now, calls = [True], [100.], []
    parent.blocked = lambda: blocked[0]
    parent.gestures = SimpleNamespace(trigger_egg=lambda *args: calls.append(args))
    parent.controls = SimpleNamespace(play=SimpleNamespace(land=lambda: calls.append('land')))
    drag = DragFeedback(parent, clock=lambda: now[0])
    try:
        drag.last = (0, 0, now[0])
        for x in (50, -50, 50, -50, 50):
            now[0] += .1
            drag.sample(x, 0, now[0])
        assert len(drag.reversals) == 4
        drag.pending = (now[0], True)
        drag.tick()
        assert not calls
        blocked[0] = False
        origin = pet.pos()
        drag.tick()
        drag.tick()
        assert calls[0][0] == 'dizzy' and calls[1:] == ['land']
        assert pet.pos() == origin
        drag.pending = (now[0], True)
        now[0] += 3
        drag.tick()
        assert len(calls) == 2
    finally:
        drag.reset()
        pet.close()
