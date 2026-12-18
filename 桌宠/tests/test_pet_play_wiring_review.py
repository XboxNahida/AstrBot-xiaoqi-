"""真实Qt事件分派的独立接线审查；不触发模型或声音。"""
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from tests.test_hakimi_docking import prepare
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414


def test_wand_pounce_survives_physical_release(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    pet, controls = theme.pet, theme.controls
    QTest.qWait(1)
    interaction = smart_runtime.controller.features.interaction
    interaction.configure(dict(interaction.cfg, enabled=True))
    controls.play.set_wand(True)
    controls.play.timer.stop()
    calls = []
    monkeypatch.setattr(controls.play, 'pounce', lambda point, **kw: calls.append(point))
    point = QPointF(controls.play.body().center())
    local = point - QPointF(pet.pos())
    for kind, buttons in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                          (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        QApplication.sendEvent(pet, QMouseEvent(kind, local, point, Qt.MouseButton.LeftButton,
                                              buttons, Qt.KeyboardModifier.NoModifier))
    QTest.qWait(5)
    assert calls == [point]


def test_model_lock_clears_wand_before_next_frame(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    play = theme.controls.play
    play.set_wand(True)
    point = QPointF(play.body().center())
    play.advance(100, point)
    assert play.wand_window.isVisible()
    smart_runtime.controller._is_analyzing = True
    try:
        theme.controls.hakimi.tick()
        assert not play.wand_window.isVisible()
        count = play.total_catches
        assert not play.pounce(point, now=102)
        play.advance(100.016, point)
        assert not play.wand_window.isVisible()
        assert not play.trail
        assert play.total_catches == count
    finally:
        smart_runtime.controller._is_analyzing = False
