"""停靠连接宽限、点击/拖回及忙碌跟踪，双桌宠离屏回归。"""
from types import SimpleNamespace

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication

from hakimi_windows import composer_snap_pct
from tests.test_original_extension import consume_startup_greeting
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414

BODY = {'visible': True, 'relLeft': .1, 'relTop': .8, 'relRight': .9, 'relBottom': .95}


def prepare(runtime, monkeypatch):
    consume_startup_greeting(runtime)
    theme = runtime.controller.theme_link
    theme.timer.stop()
    runtime.controller.smart.timer.stop()
    runtime.controller.features.timer.stop()
    runtime.pet.show()
    theme.link = SimpleNamespace(thread=SimpleNamespace(is_alive=lambda: True, join=lambda **kw: None),
                                 stopped=SimpleNamespace(is_set=lambda: False), stop=lambda: None)
    theme.cfg.update(enabled=True, perch=True)
    theme.online = theme.cdp = True
    theme.rect = dict(BODY)
    client = [QRect(0, 0, 1000, 800)]
    monkeypatch.setattr(theme, '_visible_ide', lambda: client[0])
    theme.tick()
    assert theme.perch_view.active
    return theme, client


def mouse(theme, kind, point):
    event = QMouseEvent(kind, QPointF(10, 10), QPointF(point), Qt.MouseButton.LeftButton,
                        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    theme.eventFilter(theme.pet, event)


def test_short_disconnect_keeps_perch_and_long_disconnect_leaves(smart_runtime, monkeypatch):
    theme, _client = prepare(smart_runtime, monkeypatch)
    origin, docked = QPoint(theme.desktop_pos), QPoint(theme.pet.pos())
    clock = [100.]
    monkeypatch.setattr('hakimi_runtime.time', SimpleNamespace(monotonic=lambda: clock[0]))
    theme._status(theme.generation, '本地IDE连接中断，正在重连')
    theme.tick()
    assert theme.perch_view.active and theme.pet.pos() == docked
    clock[0] += 2
    theme._status(theme.generation, '已连接本地IDE；小七独立联动')
    theme.tick()
    assert theme.perch_view.active
    theme._status(theme.generation, '本地IDE连接中断，正在重连')
    clock[0] += 5
    theme.tick()
    assert not theme.perch_view.active and theme.pet.pos() == origin and theme.rect is None


def test_light_click_keeps_perch_then_true_drag_detaches(smart_runtime, monkeypatch):
    theme, _client = prepare(smart_runtime, monkeypatch)
    start = QPoint(200, 200)
    mouse(theme, QEvent.Type.MouseButtonPress, start)
    assert theme.perch_view.active
    theme.pet.is_dragging = True
    theme.tick()
    assert theme.perch_view.active
    theme.pet._press_moved = True
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(10, 10), QPointF(start + QPoint(25, 0)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    theme.eventFilter(theme.pet, event)
    assert theme.detached and not theme.perch_view.active
    theme.pet.is_dragging = False


def test_busy_request_tracks_window_and_leaves_when_minimized(smart_runtime, monkeypatch):
    theme, client = prepare(smart_runtime, monkeypatch)
    origin, docked = QPoint(theme.desktop_pos), QPoint(theme.pet.pos())
    smart_runtime.controller._is_analyzing = True
    try:
        client[0].translate(30, 40)
        theme.tick()
        assert theme.pet.pos() == docked + QPoint(30, 40)
        client[0] = None
        theme.tick()
        assert not theme.perch_view.active and theme.pet.pos() == origin
        assert smart_runtime.controller._is_analyzing
    finally:
        smart_runtime.controller._is_analyzing = False


def test_full_body_lower_half_can_snap_back():
    client = QRect(0, 0, 1000, 800)
    # 输入栏上沿640，角色高400，拖回时脚底580；不能只比较窗口顶端。
    assert composer_snap_pct(BODY, client, 200, 400, 400, 180, anchor_y=150) == 50
    assert composer_snap_pct(BODY, client, 200, 400, 400, -100, anchor_y=150) is None


def test_offline_entry_keeps_local_six_pages(smart_runtime, monkeypatch):
    from tests.test_hakimi_offline import fake_web
    from ui.hakimi_panel import OriginalPanel

    # WebEngine真实加载在独立子进程测试；此处只检查双版入口，不污染共享Qt进程。
    monkeypatch.setattr(OriginalPanel, '_ensure_web',
                        lambda panel: fake_web(panel) if panel.view is None else None)
    theme, _client = prepare(smart_runtime, monkeypatch)
    theme.online = False
    theme.controls.open()
    panel = theme.controls.window
    assert panel.mode == 'original' and panel.view is not None
    assert panel.view.loads[0].isLocalFile()
    assert panel.web_container.isVisible()


def test_real_mouse_press_and_release_keeps_perch(smart_runtime, monkeypatch):
    theme, _client = prepare(smart_runtime, monkeypatch)
    start = theme.pet.pos() + QPoint(10, 10)
    for kind, buttons in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                          (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        QApplication.sendEvent(theme.pet, QMouseEvent(kind, QPointF(10, 10), QPointF(start),
                               Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier))
        theme.tick()
        assert theme.perch_view.active and not theme.detached


def test_default_dock_local_preference_and_weather_shortcut(smart_runtime, monkeypatch):
    from hakimi_config import ThemeStore

    assert ThemeStore.defaults()['perch']
    theme, _client = prepare(smart_runtime, monkeypatch)
    theme._event(theme.generation, 'prefs', {'petDockMode': 'desktop'})
    assert theme.cfg['perch']  # 旧挂件自由模式不再关闭小七的本地停靠。
    calls = []
    monkeypatch.setattr(smart_runtime.controller.features, 'request', calls.append)
    bar = theme.controls.bar
    assert 'weather' in bar.buttons and 'perch' not in bar.buttons
    assert '天气查询' in bar._describe_tip('weather')
    assert '气泡' in bar.buttons['weather'].toolTip()
    assert not bar.buttons['weather'].icon().isNull()
    bar.buttons['weather'].click()
    assert calls == ['weather:current']


def test_status_stack_uses_visible_body_instead_of_transparent_frame(smart_runtime, tmp_path):
    from PyQt6.QtCore import QSize
    from PyQt6.QtGui import QColor, QImage, QPainter

    from ui.pet_artwork import PetArtwork

    theme, pet = smart_runtime.controller.theme_link, smart_runtime.pet
    consume_startup_greeting(smart_runtime)
    theme.timer.stop()
    pet.show()
    if hasattr(pet, 'set_action'):
        pet.set_action('idle')
    pet.move(100, 100)
    visible = PetArtwork(pet).body_rect().translated(pet.pos())
    point, _bar = theme.controls.stack_positions(QSize(100, 24))
    assert point.y() == visible.bottom() + 3
    theme.badge.set_states({'Codex': 'think'})
    theme.badge.show()
    QApplication.processEvents()
    point, bar = theme.controls.stack_positions(theme.badge.size())
    theme.badge.move(point)
    theme.controls.bar.move(bar)
    widgets = (pet, theme.badge, theme.controls.bar)
    bounds = pet.frameGeometry()
    for widget in widgets[1:]:
        bounds = bounds.united(widget.frameGeometry())
    image = QImage(bounds.size(), QImage.Format.Format_ARGB32)
    image.fill(QColor('#181818'))
    painter = QPainter(image)
    for widget in widgets:
        painter.drawPixmap(widget.pos() - bounds.topLeft(), widget.grab())
    painter.end()
    image.save(str(tmp_path / (smart_runtime.controller.client_mode + '-脚底紧凑状态栏.png')))
