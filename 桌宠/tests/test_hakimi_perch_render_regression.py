"""停靠高清源、当前帧和唯一绘制仲裁的离屏回归；不访问设备。"""
import json
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from hakimi_fx import HakimiFxOverlay
from hakimi_perch import ComposerPerchView
from tests.test_dynamic_actions import pet as pet  # noqa: PLC0414

APP = QApplication.instance() or QApplication([])


class OwnPet(QWidget):
    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(100, 120)
        image = QImage(400, 200, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.fillRect(20, 10, 140, 180, QColor('red'))
        painter.fillRect(240, 10, 140, 180, QColor('blue'))
        painter.end()
        self._current_pixmap = QPixmap.fromImage(image)
        self._sheet_cache = SimpleNamespace(get=lambda path: self._current_pixmap)
        self.scale_factor = .4
        self.actions = {'idle': {'path': 'own-idle', 'frame_w': 200, 'frame_h': 200,
                                 'count': 2, 'columns': 2}}
        self.current_action_key, self.current_frame = 'idle', 0
        self.play_scale_x, self.play_scale_y = 1., 1.


@pytest.fixture
def perched():
    pet = OwnPet()
    view = ComposerPerchView(pet)
    view.activate()
    yield pet, view
    view.close()
    pet.close()
    pet.deleteLater()
    APP.processEvents()


def test_perch_idle_uses_own_current_frame_with_stable_anchor(perched):
    pet, view = perched
    first = pet.grab().toImage()
    anchor, canvas = view.anchor_y, QRectF(view.canvas)
    pet.current_frame = 1
    second = pet.grab().toImage()
    assert first != second, '停靠不能冻结在小七待机第0帧'
    assert (anchor, canvas) == (view.anchor_y, QRectF(view.canvas))
    assert second.pixelColor(40, 30) == QColor('blue')


def test_perch_draws_full_resolution_source_at_hidpi(perched):
    pet, view = perched
    image = QImage(pet.width() * 2, pet.height() * 2, QImage.Format.Format_ARGB32)
    image.setDevicePixelRatio(2)
    image.fill(Qt.GlobalColor.transparent)
    pet.render(image)
    assert not hasattr(view, '_scaled_rest'), '1x逻辑像素缓存会丢失HiDPI源细节'
    target, pixmap, source, _transform = view.frame_mapping()
    assert pixmap.width() == 400 and source.width() == 200
    assert target.width() == view.canvas.width()


def test_perch_hidpi_preserves_high_frequency_source_detail(perched):
    pet, view = perched
    painter = QPainter(pet._current_pixmap)
    for x in range(200):
        painter.fillRect(x, 0, 1, 140, QColor('white' if x % 2 else 'black'))
    painter.end()
    image = QImage(200, 240, QImage.Format.Format_ARGB32)
    image.setDevicePixelRatio(2)
    image.fill(Qt.GlobalColor.transparent)
    pet.render(image)
    # 源的200列直接投射到160物理像素。若先缩成80逻辑像素再放大，细节已不可恢复。
    direct = QImage(200, 240, QImage.Format.Format_ARGB32)
    direct.setDevicePixelRatio(2)
    direct.fill(Qt.GlobalColor.transparent)
    painter = QPainter(direct)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.drawPixmap(QRectF(view.canvas), pet._current_pixmap,
                       QRectF(0, 0, 200, view.rest.height()))
    painter.end()
    assert image.copy(36, 36, 140, 30) == direct.copy(36, 36, 140, 30)


def test_real_source_mirror_only_has_bounded_sampler_roundoff(pet):
    view = ComposerPerchView(pet)
    try:
        view.activate()
        original = pet.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        pet.manual_mirrored = True
        reverse = pet.grab().toImage().mirrored(True, False).convertToFormat(
            QImage.Format.Format_ARGB32_Premultiplied)
        first = original.constBits().asstring(original.sizeInBytes())
        second = reverse.constBits().asstring(reverse.sizeInBytes())
        differences = [abs(a - b) for a, b in zip(first, second)]
        print('高清采样镜像最大通道差：', max(differences), '平均差：', sum(differences) / len(differences))
        assert max(differences) <= 3
        assert sum(differences) / len(differences) < .1
    finally:
        view.close()


def test_perch_hit_mapping_uses_current_alpha_and_full_frame_semantics(perched):
    pet, view = perched
    pet.current_frame = 1
    pet.manual_mirrored = True
    pet.play_scale_x, pet.play_scale_y = 1.1, .8
    target, _pixmap, _source, transform = view.frame_mapping()
    original = QPointF(target.x() + target.width() * .5, target.y() + target.height() * .25)
    point = transform.map(original)
    assert view.hit_test(point.x(), point.y())
    normalized = view.interaction_point(point.x(), point.y())
    assert normalized == pytest.approx((.5, .25 * view.rest.height() / 200))
    assert view.interaction_point(50, view.anchor_y + 2) is None


@pytest.mark.parametrize('fx_installed_last', [False, True])
@pytest.mark.parametrize('classic', [False, True])
@pytest.mark.parametrize('interruption', ['finished', 'business'])
@pytest.mark.parametrize('business_adapter', [False, True])
def test_perch_is_only_paint_owner_and_restores_current_idle(tmp_path, fx_installed_last, classic, interruption,
                                                          business_adapter):
    pet = OwnPet()
    features = None
    if classic:
        del pet.actions
        label = pet.avatar_label = QLabel(pet)
        label.setGeometry(5, 5, 90, 100)
        label.setPixmap(pet._current_pixmap.copy(0, 0, 200, 200))
        label.show()
        overlay = QLabel(pet)
        overlay.setGeometry(pet.rect())
        overlay.setPixmap(pet._current_pixmap.copy(200, 0, 200, 200))
        overlay.show()
        features = SimpleNamespace(resource_overlay=overlay, _avatar_hidden_for_overlay=False,
                                   _classic_overlay=lambda: overlay.show())
    root = tmp_path / 'sheets'
    root.mkdir()
    image = QImage(6, 4, QImage.Format.Format_ARGB32)
    image.fill(QColor('magenta'))
    image.save(str(root / 'clip.png'))
    manifest = {'cols': 1, 'rows': 1, 'framesPerSheet': 1, 'frames': 1,
                'frameW': 6, 'frameH': 4,
                'clips': {'click_happy': {'files': ['clip.png'], 'fps': 2}}}
    (root / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    controller = SimpleNamespace(_is_analyzing=False, features=features)
    clock = [100.]
    view = ComposerPerchView(pet, features) if fx_installed_last else None
    fx = HakimiFxOverlay(pet, controller=controller, assets_dir=tmp_path, clock=lambda: clock[0])
    view = view or ComposerPerchView(pet, features)
    controller.theme_link = SimpleNamespace(perch_view=view)
    pet.hakimi_local = SimpleNamespace(fx=fx, controls=SimpleNamespace(
        play=SimpleNamespace(paint_background=lambda painter: None, artwork=view.artwork)))
    if not business_adapter:
        del pet.hakimi_local
    view.activate()
    try:
        pet.current_frame = 1
        own = pet.grab().toImage()
        assert fx.play('click_happy')
        active = pet.grab().toImage()
        assert active != own
        assert all(active.pixelColor(x, view.anchor_y + 2).alpha() == 0 for x in range(pet.width()))
        target, _sheet, _source, transform = view.frame_mapping()
        if not classic:
            unmirrored_target = QRectF(target)
            pet.manual_mirrored = True
            pet.play_scale_x, pet.play_scale_y = 1.1, .8
            target, _sheet, _source, transform = view.frame_mapping()
            assert target == unmirrored_target, '镜像只由共享变换执行，不能把目标包络再次镜像'
            point = transform.map(QPointF(target.center().x(), target.y() + target.height() * .25))
            assert view.interaction_point(point.x(), point.y()) == pytest.approx((.5, .25))
            pet.manual_mirrored = False
            pet.play_scale_x = pet.play_scale_y = 1.
        if interruption == 'finished':
            clock[0] = 101.
        else:
            pet._thinking_active = True
        assert pet.grab().toImage() == own
        assert not fx.active and view.active
        if classic:
            assert pet.avatar_label.isHidden()
            assert features.resource_overlay.isHidden()
            view.deactivate()
            assert not pet.avatar_label.isHidden()
            assert not features.resource_overlay.isHidden()
    finally:
        fx.close()
        view.close()
        pet.close()
        pet.deleteLater()
        APP.processEvents()
