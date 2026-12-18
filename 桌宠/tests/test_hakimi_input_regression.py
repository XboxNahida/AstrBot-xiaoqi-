"""新版互动的真实Qt事件链：不调用模型、不读取真实鼠标。"""
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QContextMenuEvent, QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from tests.test_hakimi_docking import prepare
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414


def send(pet, kind, point, button=Qt.MouseButton.LeftButton, buttons=None):
    local = QPointF(point)
    global_point = local + QPointF(pet.pos())
    if buttons is None:
        buttons = button if kind != QEvent.Type.MouseButtonRelease else Qt.MouseButton.NoButton
    return QApplication.sendEvent(pet, QMouseEvent(kind, local, global_point, button, buttons,
                                                   Qt.KeyboardModifier.NoModifier))


def test_hakimi_repeated_clicks_never_request_critique(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    pet = theme.pet
    QTest.qWait(1)
    requests = []
    pet.request_critique.disconnect()
    pet.request_critique.connect(lambda: requests.append(True))
    # 直接检查原widget入口，过滤器消费不能掩盖遗留触发分支。
    for index in range(8):
        point = QPointF(pet.width() / 2, pet.height() * .35)
        global_point = point + QPointF(pet.pos())
        kind = QEvent.Type.MouseButtonDblClick if index % 2 else QEvent.Type.MouseButtonPress
        event = QMouseEvent(kind, point, global_point, Qt.MouseButton.LeftButton,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        (pet.mouseDoubleClickEvent if index % 2 else pet.mousePressEvent)(event)
        pet.mouseReleaseEvent(QMouseEvent(QEvent.Type.MouseButtonRelease, point, global_point,
                              Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert not requests


def test_wand_click_is_exclusive_and_right_click_exits(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    QTest.qWait(1)
    pet, controls = theme.pet, theme.controls
    interaction = smart_runtime.controller.features.interaction
    interaction.configure(dict(interaction.cfg, enabled=True))
    controls.play.set_wand(True)
    calls = []
    monkeypatch.setattr(controls.play, 'pounce', lambda point, **kwargs: calls.append(point))
    point = QPointF(pet.width() * .5, pet.height() * .35)
    origin = pet.pos()
    send(pet, QEvent.Type.MouseButtonPress, point)
    assert len(calls) == 1
    assert not getattr(pet, 'is_dragging', False)
    assert not getattr(pet, 'feature_motion_input', False)
    send(pet, QEvent.Type.MouseMove, point + QPointF(45, 20), button=Qt.MouseButton.NoButton,
         buttons=Qt.MouseButton.LeftButton)
    send(pet, QEvent.Type.MouseButtonRelease, point + QPointF(45, 20))
    assert pet.pos() == origin and len(calls) == 1
    menu = []
    monkeypatch.setattr(pet, '_show_context_menu', lambda *_: menu.append(True))
    send(pet, QEvent.Type.MouseButtonPress, point, button=Qt.MouseButton.RightButton)
    send(pet, QEvent.Type.MouseButtonRelease, point, button=Qt.MouseButton.RightButton)
    assert not pet.wand_mode and not controls.play.wand and not menu
    # 合成事件可能没有系统生成的ContextMenu；下一次右键仍必须正常放行。
    send(pet, QEvent.Type.MouseButtonPress, point, button=Qt.MouseButton.RightButton)
    context = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point.toPoint(),
                                (point + QPointF(pet.pos())).toPoint())
    assert not controls.hakimi.eventFilter(pet, context)


def test_feedback_without_pending_input_is_synchronous(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    local = theme.controls.hakimi
    local.queue_feedback(clip='click_happy')
    assert local.fx.active


def test_hover_uses_event_driven_tracking_without_poll_timer(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    local = theme.controls.hakimi
    assert local.gestures.hover_events
    assert not hasattr(local, 'cursor_timer')
    assert theme.pet.hasMouseTracking()


def test_real_hover_event_updates_tilt_before_returning(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    local, pet = theme.controls.hakimi, theme.pet
    QTest.qWait(1)
    received = []
    monkeypatch.setattr(theme.controls.play, 'receive_feedback', lambda **values: received.append(values))
    region = local._gesture_geometry()
    point = next(QPointF(x, y) for y in range(int(region.top()), int(region.bottom()), 3)
                 for x in range(int(region.left()), int(region.right()), 3) if local._on_cat(x, y))
    send(pet, QEvent.Type.MouseMove, point, button=Qt.MouseButton.NoButton,
         buttons=Qt.MouseButton.NoButton)
    assert any('target_tilt' in values for values in received)


def test_actual_click_release_starts_feedback_without_critique(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    QTest.qWait(1)
    local, pet = theme.controls.hakimi, theme.pet
    region = local._gesture_geometry()
    point = next(QPointF(x, y) for y in range(int(region.top()), int(region.bottom()), 3)
                 for x in range(int(region.left()), int(region.right()), 3) if local._on_cat(x, y))
    send(pet, QEvent.Type.MouseButtonPress, point)
    send(pet, QEvent.Type.MouseButtonRelease, point)
    QTest.qWait(1)  # 仅等原物理释放，不额外推迟互动反馈。
    assert local.fx.active
    assert not smart_runtime.controller._is_analyzing


def test_light_press_and_small_jitter_do_not_cancel_running_animation(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    QTest.qWait(1)
    local, pet = theme.controls.hakimi, theme.pet
    assert local.fx.request('click_happy')
    start = local.fx.started_at
    rect = local._gesture_geometry()
    point = next(QPointF(x, y) for y in range(int(rect.top()), int(rect.bottom()), 3)
                 for x in range(int(rect.left()), int(rect.right()), 3) if local._on_cat(x, y))
    send(pet, QEvent.Type.MouseButtonPress, point)
    local.tick()
    local.fx.tick()
    assert local.fx.active and local.fx.started_at == start
    send(pet, QEvent.Type.MouseMove, point + QPointF(1, 0), button=Qt.MouseButton.NoButton,
         buttons=Qt.MouseButton.LeftButton)
    assert local.fx.active
    send(pet, QEvent.Type.MouseButtonRelease, point)
    QTest.qWait(1)


def test_rapid_actual_click_events_release_and_finish_back_to_own_pet(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    QTest.qWait(1)
    local, pet = theme.controls.hakimi, theme.pet
    clock = [100.]
    local.fx.clock = lambda: clock[0]
    assert local.fx.request('click_happy')
    for _ in range(30):
        region = local._gesture_geometry()
        point = next(QPointF(x, y) for y in range(int(region.top()), int(region.bottom()), 4)
                     for x in range(int(region.left()), int(region.right()), 4) if local._on_cat(x, y))
        clock[0] += .03
        send(pet, QEvent.Type.MouseButtonPress, point)
        local.tick()
        local.fx.tick()
        send(pet, QEvent.Type.MouseButtonRelease, point)
        QTest.qWait(1)
    assert not pet.feature_motion_input and not getattr(pet, 'is_dragging', False)
    clock[0] += 30
    local.fx.tick()
    assert not local.fx.active and not local.fx.timer.isActive()
    assert not local._pending_feedback and not local.fx._pending_clip
    assert theme.perch_view.active and not smart_runtime.controller._is_analyzing
