"""手扶输入栏的裁剪、锚点与恢复；全部离屏，不连接实际IDE。"""
import pytest
from PyQt6.QtCore import QPoint, QRect
from PyQt6.QtGui import QRegion
from PyQt6.QtWidgets import QApplication

from hakimi_windows import composer_position, composer_snap_pct
from tests.test_dynamic_actions import pet as pet  # noqa: PLC0414
from tests.test_original_extension import consume_startup_greeting
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414

APP = QApplication.instance() or QApplication(['perch-tests'])
BODY = {'visible': True, 'relLeft': .1, 'relTop': .8, 'relRight': .9, 'relBottom': .95}


def test_composer_uses_hand_anchor_instead_of_feet():
    client = QRect(-1280, 10, 1280, 720)
    assert composer_position(BODY, client, 200, 180, 50, anchor_y=110) == (-740, 476)
    assert composer_snap_pct(BODY, client, 200, 180, -740, 476, anchor_y=110) == 50


def test_perch_clips_body_below_input_and_restores_mask(pet, tmp_path):
    from hakimi_perch import ComposerPerchView

    pet.show()
    pet.setMask(QRegion(pet.rect().adjusted(2, 2, -2, -2)))
    previous = QRegion(pet.mask())
    view = ComposerPerchView(pet)
    try:
        assert view.activate()
        assert not pet.mask().contains(QPoint(pet.width() // 2, view.anchor_y + 1))
        shot = pet.grab().toImage()
        assert any(shot.pixelColor(x, view.anchor_y - 2).alpha() for x in range(shot.width()))
        assert all(shot.pixelColor(x, view.anchor_y + 2).alpha() == 0 for x in range(shot.width()))
        shot.save(str(tmp_path / '手扶停靠.png'))
        view.deactivate()
        assert pet.mask() == previous and not view.active
    finally:
        view.close()


def test_real_perch_restores_full_pet_for_motion_and_keeps_request_animation(smart_runtime, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from PyQt6.QtGui import QColor, QImage, QPainter

    runtime = smart_runtime
    consume_startup_greeting(runtime)
    pet, controller = runtime.pet, runtime.controller
    theme = controller.theme_link
    theme.timer.stop()
    controller.smart.timer.stop()
    controller.features.timer.stop()
    pet.show()
    if hasattr(pet, 'play_action'):
        pet.play_action('idle', loop=True)
    origin, flags, mask = QPoint(pet.pos()), pet.windowFlags(), QRegion(pet.mask())
    client = QRect(0, 0, 800, 500)
    monkeypatch.setattr(theme, '_visible_ide', lambda: client)
    theme.link = SimpleNamespace(thread=SimpleNamespace(is_alive=lambda: True, join=lambda **kw: None),
                                 stopped=SimpleNamespace(is_set=lambda: False), stop=lambda: None)
    theme.cfg.update(enabled=True, perch=True, perch_pct=50)
    theme.online = theme.cdp = True
    theme.rect = dict(BODY, relTop=.65)
    theme.tick()
    assert theme.perch_view.active and theme.desktop_pos == origin
    assert theme.perch_view.scale >= min(.4, pet.height() / 480)
    assert pet.y() + theme.perch_view.anchor_y == 325
    theme.controls.on_pet_enter()
    theme.controls.tick()
    assert theme.controls.bar.frameGeometry().bottom() < pet.y() + theme.perch_view.body_rect.top()
    image = QImage(800, 500, QImage.Format.Format_ARGB32)
    image.fill(QColor('#171d34'))
    painter = QPainter(image)
    painter.setPen(QColor('#b9b6e8'))
    painter.setBrush(QColor('#303956'))
    painter.drawRoundedRect(QRect(80, 325, 640, 100), 15, 15)
    painter.drawPixmap(pet.pos(), pet.grab())
    painter.end()
    image.save(str(tmp_path / (controller.client_mode + '-手扶输入栏.png')))
    if hasattr(pet, 'set_request_thinking'):
        pet.set_request_thinking(True)
        theme.tick()
        assert theme.perch_view.active and pet.current_action_key == 'thinking'
        pet.set_request_thinking(False)
    pet.feature_motion_active = True
    theme.tick()
    assert not theme.perch_view.active and pet.mask() == mask
    pet.feature_motion_active = False
    theme.tick()
    assert theme.perch_view.active
    if hasattr(pet, 'avatar_label'):
        pet.manual_mirrored = True
        controller.features._classic_overlay()
        pet.grab()
    theme._event(theme.generation, 'cdp-status', {'connected': False})
    assert not theme.perch_view.active and pet.pos() == origin
    assert pet.mask() == mask and pet.windowFlags() == flags
    if hasattr(pet, 'avatar_label'):
        pet.manual_mirrored = False
        controller.features._classic_overlay()
        assert not pet.avatar_label.isHidden()


@pytest.mark.parametrize('mirrored', [False, True])
def test_perch_keeps_animation_and_mirroring_without_touching_motion(pet, mirrored):
    from hakimi_perch import ComposerPerchView

    view = ComposerPerchView(pet)
    pet.manual_mirrored = mirrored
    pet.feature_motion_input = True
    try:
        assert view.activate()
        idle = pet.grab().toImage()
        pet.manual_mirrored = not mirrored
        reversed_image = pet.grab().toImage()
        # 高清源直接交给Qt按DPR平滑采样；负缩放存在至多低位通道舍入差，不能退回1x位图。
        from PyQt6.QtGui import QImage
        first = idle.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        second = reversed_image.mirrored(True, False).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        differences = [abs(a - b) for a, b in zip(first.constBits().asstring(first.sizeInBytes()),
                                                 second.constBits().asstring(second.sizeInBytes()))]
        assert max(differences) <= 3
        assert sum(differences) / len(differences) < .1
        pet.manual_mirrored = mirrored
        assert pet.play_action('happy', loop=False)
        action, frame = pet.current_action_key, pet.current_frame
        animated = pet.grab().toImage()
        # 未声明手部锚点的全身动作不再机械裁65%，停靠外观保持稳定，动作本身继续运行。
        assert animated == idle
        assert pet.current_action_key == action and pet.current_frame == frame
        assert pet.feature_motion_input and pet.manual_mirrored is mirrored
    finally:
        view.close()


def test_supported_perch_action_uses_explicit_hand_anchor(pet):
    from hakimi_perch import ComposerPerchView

    view = ComposerPerchView(pet)
    action = dict(pet.actions['happy'], meta={'ComposerPerchAnchor': [320, 250]})
    target, source = view.frame_geometry(action, 1)
    assert target.bottom() == view.anchor_y
    assert target.x() + 320 * view.scale == pet.width() / 2
    assert source.height() == 250 and source.x() == action['frame_w']
    assert view.frame_geometry(dict(action, meta={}), 0) is None
    assert view.frame_geometry(dict(action, meta={'ComposerPerchAnchor': [float('nan'), 0]}), 0) is None
    view.close()


def test_perch_status_stack_stays_close_to_visible_head(pet):
    from types import SimpleNamespace

    from PyQt6.QtCore import QSize
    from PyQt6.QtGui import QRegion

    from hakimi_controls import CompanionControls
    from hakimi_perch import ComposerPerchView

    view = ComposerPerchView(pet)
    controls = object.__new__(CompanionControls)
    controls.pet = pet
    controls.theme = SimpleNamespace(perch_view=view)
    controls.bar = SimpleNamespace(size=lambda: QSize(218, 30))
    try:
        view.activate()
        pet.move(100, 350)
        alpha = QRegion(view.rest.mask()).boundingRect()
        head_y = pet.y() + view.canvas.y() + alpha.y() * view.canvas.height() / view.rest.height()
        _point, bar = controls.stack_positions(QSize(100, 24))
        assert 2 <= head_y - (bar.y() + 30) <= 6
    finally:
        view.close()


def test_resize_and_close_restore_complete_hit_region(pet):
    from hakimi_perch import ComposerPerchView

    view = ComposerPerchView(pet)
    assert view.activate()
    pet.scale_factor = .8
    pet._apply_size()
    APP.processEvents()
    assert not pet.mask().contains(QPoint(pet.width() // 2, view.anchor_y + 2))
    view.close()
    view.close()
    assert pet.mask().isEmpty() and not view.active
