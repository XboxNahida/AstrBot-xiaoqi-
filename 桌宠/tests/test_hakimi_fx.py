"""哈基米临时帧覆盖：离屏像素、单次时钟、中断及本体恢复。"""
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

import pytest
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

_APP = QApplication.instance() or QApplication([])


class Pet(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(60, 40)
        self.current_action_key = 'idle'
        self._thinking_active = False
        self._request_thinking_active = False
        self.is_dragging = False

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('green'))


def test_overlay_module_is_available():
    assert importlib.util.find_spec('hakimi_fx') is not None, '缺少独立临时覆盖状态机'


@pytest.fixture
def scene(tmp_path):
    from hakimi_fx import HakimiFxOverlay
    sheets = tmp_path / 'sheets'
    sheets.mkdir()
    for index, colors in enumerate((('red', 'blue'), ('yellow', 'magenta'))):
        image = QImage(12, 4, QImage.Format.Format_ARGB32)
        painter = QPainter(image)
        for column, color in enumerate(colors):
            painter.fillRect(column * 6, 0, 6, 4, QColor(color))
        painter.end()
        assert image.save(str(sheets / f'test_{index}.png'))
    manifest = {'cols': 2, 'rows': 1, 'framesPerSheet': 2, 'frames': 4,
                'frameW': 6, 'frameH': 4,
                'clips': {'click_happy': {'files': ['test_0.png', 'test_1.png'],
                                          'duration': 2, 'fps': 2}}}
    (sheets / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    pet = Pet()
    controller = SimpleNamespace(_is_analyzing=False)
    clock = [100.]
    context = [False]
    fx = HakimiFxOverlay(pet, controller=controller, assets_dir=tmp_path,
                        clock=lambda: clock[0], context=lambda: context[0])
    yield SimpleNamespace(fx=fx, pet=pet, clock=clock, controller=controller,
                          context=context, root=tmp_path)
    fx.close()
    pet.close()
    pet.deleteLater()
    _APP.processEvents()


def pixel(pet):
    image = QPixmap(pet.size())
    image.fill(Qt.GlobalColor.transparent)
    pet.render(image)
    return image.toImage().pixelColor(30, 20)


def test_manifest_clock_paints_each_sheet_and_finishes_once(scene):
    fx, pet = scene.fx, scene.pet
    assert pixel(pet) == QColor('green')
    original = (pet.geometry(), pet.current_action_key, pet._thinking_active,
                scene.controller._is_analyzing)
    assert fx.play('click_happy')
    assert fx.active and fx.current_clip == 'click_happy'
    assert fx.started_at == 100 and fx.fps == 2 and fx.loops == 1
    for stamp, expected_frame, color in ((100, 0, 'red'), (100.5, 1, 'blue'),
                                         (101, 2, 'yellow'), (101.5, 3, 'magenta')):
        scene.clock[0] = stamp
        fx.tick()
        assert fx.frame_index == expected_frame
        assert pixel(pet) == QColor(color)
    scene.clock[0] = 102
    fx.tick()
    assert not fx.active and not fx.timer.isActive()
    assert fx.current_clip is None and fx.started_at is None
    assert pixel(pet) == QColor('green')
    assert (pet.geometry(), pet.current_action_key, pet._thinking_active,
            scene.controller._is_analyzing) == original
    assert not fx._sheets


def test_rapid_interaction_requests_do_not_pin_first_frame_or_queue_unbounded(scene, monkeypatch):
    fx = scene.fx
    fx.manifest['clips']['click_shy'] = dict(fx.manifest['clips']['click_happy'])
    loads = []
    original = QPixmap
    monkeypatch.setattr('hakimi_fx.QPixmap', lambda path: loads.append(path) or original(path))
    request = getattr(fx, 'request', fx.play)
    assert request('click_happy')
    for index in range(1, 81):
        scene.clock[0] = 100 + index * .01
        request('click_happy' if index % 2 else 'click_shy')
        fx.tick()
    assert fx.frame_index > 0, '连点不应一直重置到第0帧'
    assert len(loads) <= 2, '连点不应在UI线程反复解码同一图集'
    scene.clock[0] = 110
    fx.tick()
    assert not fx.active and not fx.timer.isActive()
    assert not fx._pending_clip


@pytest.mark.parametrize('hidden', [False, True])
def test_classic_label_visibility_and_source_are_restored(scene, hidden):
    label = scene.pet.avatar_label = QLabel(scene.pet)
    label.setGeometry(scene.pet.rect())
    image = QPixmap(60, 40)
    image.fill(QColor('cyan'))
    label.setPixmap(image)
    label.setVisible(not hidden)
    assert scene.fx.play('click_happy')
    assert label.isHidden()
    assert pixel(scene.pet) == QColor('red')
    scene.fx.cancel('manual-switch')
    assert label.isHidden() == hidden
    assert label.pixmap().toImage() == image.toImage()


@pytest.mark.parametrize('target,flag', [('pet', 'is_dragging'),
    ('pet', '_thinking_active'), ('pet', '_request_thinking_active'),
    ('controller', '_is_analyzing')])
def test_busy_flags_reject_start_and_interrupt_without_releasing_locks(scene, target, flag):
    obj = getattr(scene, target)
    setattr(obj, flag, True)
    assert not scene.fx.play('click_happy')
    setattr(obj, flag, False)
    assert scene.fx.play('click_happy')
    setattr(obj, flag, True)
    scene.fx.tick()
    assert not scene.fx.active and getattr(obj, flag)
    assert not scene.fx.timer.isActive()


@pytest.mark.parametrize('change', ['action', 'context', 'filename', 'hide', 'close', 'resize'])
def test_changed_business_context_interrupts(scene, change):
    scene.pet.current_filename = '小七.png'
    assert scene.fx.play('click_happy')
    if change == 'action':
        scene.pet.current_action_key = 'thinking'
    elif change == 'context':
        scene.context[0] = True
    elif change == 'filename':
        scene.pet.current_filename = '小七2.png'
    elif change in ('hide', 'close'):
        _APP.sendEvent(scene.pet, QEvent(QEvent.Type.Hide if change == 'hide' else QEvent.Type.Close))
    else:
        scene.pet.resize(62, 40)
    scene.fx.tick()
    assert not scene.fx.active and not scene.fx.timer.isActive()
    assert pixel(scene.pet) == QColor('green')


def test_close_detaches_filter_and_is_idempotent(scene):
    assert scene.fx.play('click_happy')
    scene.fx.close()
    scene.fx.close()
    assert not scene.fx.play('click_happy')
    assert not scene.fx.timer.isActive()
    assert pixel(scene.pet) == QColor('green')


def test_close_rejects_synchronous_finished_slot_reentry(scene):
    results = []
    scene.fx.finished.connect(lambda reason: results.append(scene.fx.play('click_happy')))
    assert scene.fx.play('click_happy')
    scene.fx.close()
    assert results == [False]
    assert scene.fx.closed and not scene.fx.active
    assert not scene.fx.timer.isActive() and not scene.fx._sheets


@pytest.mark.parametrize('interrupt', ['close', 'busy'])
def test_replacement_respects_synchronous_finished_slot_interruption(scene, interrupt):
    def finished(reason):
        if reason == 'replaced':
            if interrupt == 'close':
                scene.fx.close()
            else:
                scene.controller._is_analyzing = True
    scene.fx.finished.connect(finished)
    assert scene.fx.play('click_happy')
    assert not scene.fx.play('click_happy')
    assert not scene.fx.active and not scene.fx.timer.isActive() and not scene.fx._sheets


def test_nested_replacement_keeps_latest_play_and_correct_label_snapshot(scene):
    label = scene.pet.avatar_label = QLabel(scene.pet)
    label.show()
    nested = []
    def finished(reason):
        if reason == 'replaced':
            nested.append(scene.fx.play('click_happy'))
    scene.fx.finished.connect(finished)
    assert scene.fx.play('click_happy')
    assert not scene.fx.play('click_happy'), '外层请求不能覆盖同步回调中新建的播放'
    assert nested == [True] and scene.fx.active
    scene.fx.cancel('test')
    assert not label.isHidden()
    assert not scene.fx.timer.isActive() and not scene.fx._sheets


@pytest.mark.parametrize('feature,manual,mirrored', [(False, False, False),
    (True, False, True), (False, True, True), (True, True, False)])
def test_classic_overlay_composes_manual_and_feature_mirroring(scene, feature, manual, mirrored):
    sheet = QImage(12, 4, QImage.Format.Format_ARGB32)
    sheet.fill(QColor('red'))
    painter = QPainter(sheet)
    painter.fillRect(3, 0, 3, 4, QColor('blue'))
    painter.end()
    assert sheet.save(str(scene.root / 'sheets/test_0.png'))
    scene.pet.feature_flipped, scene.pet.manual_mirrored = feature, manual
    assert scene.fx.play('click_happy')
    canvas = QPixmap(scene.pet.size())
    canvas.fill(Qt.GlobalColor.transparent)
    scene.pet.render(canvas)
    image = canvas.toImage()
    assert image.pixelColor(15, 20) == QColor('blue' if mirrored else 'red')
    assert image.pixelColor(45, 20) == QColor('red' if mirrored else 'blue')


def test_classic_overlay_applies_squash_offsets_and_tilt_without_moving_window(scene):
    scene.pet.play_scale_x = scene.pet.play_scale_y = .5
    scene.pet.play_offset_x, scene.pet.play_offset_y = 10., 0.
    scene.pet.play_tilt = 0.
    geometry = scene.pet.geometry()
    assert scene.fx.play('click_happy')
    def image():
        canvas = QPixmap(scene.pet.size())
        canvas.fill(Qt.GlobalColor.transparent)
        scene.pet.render(canvas)
        return canvas.toImage()
    squashed = image()
    assert squashed.pixelColor(30, 8).alpha() == 0
    assert squashed.pixelColor(20, 30).alpha() == 0
    assert squashed.pixelColor(40, 30) == QColor('red')
    scene.pet.play_tilt = 25.
    assert image() != squashed
    assert scene.pet.geometry() == geometry


def test_custom_transform_can_pin_perched_animation_to_hand_anchor(scene):
    from PyQt6.QtGui import QTransform
    # 停靠方可提供手部锚点矩阵；覆盖层不能自改停靠mask或窗口位置。
    scene.fx.transform = lambda: QTransform().translate(0, 20)
    assert scene.fx.play('click_happy')
    canvas = QPixmap(scene.pet.size())
    canvas.fill(Qt.GlobalColor.transparent)
    scene.pet.render(canvas)
    image = canvas.toImage()
    assert image.pixelColor(30, 8).alpha() == 0
    assert image.pixelColor(30, 30) == QColor('red')


def test_perched_transform_keeps_hand_anchor_and_existing_mask(scene):
    from PyQt6.QtCore import QPointF, QRect
    from PyQt6.QtGui import QRegion
    scene.controller.theme_link = SimpleNamespace(perch_view=SimpleNamespace(active=True, anchor_y=25))
    scene.pet.play_scale_x, scene.pet.play_scale_y = 1.2, .8
    scene.pet.play_offset_x, scene.pet.play_offset_y, scene.pet.play_tilt = 10., -10., 25.
    scene.pet.manual_mirrored = True
    scene.pet.setMask(QRegion(QRect(0, 0, 60, 26)))
    original_mask = scene.pet.mask()
    assert scene.fx.play('click_happy')
    anchor = QPointF(30, 25)
    assert scene.fx.body_transform().map(anchor) == anchor
    assert scene.pet.mask() == original_mask
    scene.fx.cancel('test')
    assert scene.pet.mask() == original_mask


def test_missing_or_invalid_resource_never_hides_original(scene):
    assert not scene.fx.play('idle')
    assert not scene.fx.play('not-present')
    (scene.root / 'sheets' / 'test_0.png').write_bytes(b'invalid image')
    assert not scene.fx.play('click_happy')
    assert not scene.fx.active and pixel(scene.pet) == QColor('green')


def test_missing_later_sheet_restores_original(scene):
    assert scene.fx.play('click_happy')
    (scene.root / 'sheets' / 'test_1.png').unlink()
    scene.clock[0] = 101
    scene.fx.tick()
    assert not scene.fx.active and pixel(scene.pet) == QColor('green')


def test_replacing_clip_restarts_single_cycle(scene):
    assert scene.fx.play('click_happy')
    scene.clock[0] = 101
    scene.fx.tick()
    assert scene.fx.play('click_happy')
    assert scene.fx.frame_index == 0 and scene.fx.started_at == 101
    assert pixel(scene.pet) == QColor('red')
    scene.clock[0] = 103
    scene.fx.tick()
    assert not scene.fx.active


def test_real_timer_finishes_once_and_releases_all_temporary_state(scene):
    from PyQt6.QtTest import QSignalSpy
    spy = QSignalSpy(scene.fx.finished)
    assert scene.fx.play('click_happy')
    scene.clock[0] = 102
    assert spy.wait(1000), '真实Qt计时器未发出结束信号'
    assert not scene.fx.active and not scene.fx.timer.isActive()
    assert [row[0] for row in spy] == ['finished']
    scene.fx.cancel('again')
    assert len(spy) == 1


def test_external_guard_interrupts_without_writing_business_state(scene):
    blocked = [False]
    scene.fx.blocked = lambda: blocked[0]
    assert scene.fx.play('click_happy')
    blocked[0] = True
    scene.fx.tick()
    assert not scene.fx.active and not scene.fx.play('click_happy')
    assert not scene.controller._is_analyzing and not scene.pet._thinking_active


@pytest.mark.parametrize('mode', ['dynamic', 'classic'])
def test_real_pet_widgets_restore_original_pixels_without_changing_geometry(scene, monkeypatch, mode):
    from hakimi_fx import HakimiFxOverlay
    from tests.test_dynamic_geometry import Config
    if mode == 'dynamic':
        from ui.dynamic_pet_widget import DynamicDesktopPetWidget
        pet = DynamicDesktopPetWidget(config_mgr=Config({'random_actions_enabled': False}))
        pet.physics_timer.stop()
    else:
        from ui import pet_widget
        monkeypatch.setattr(pet_widget, 'ConfigManager', lambda: Config({}))
        avatar = QImage(60, 100, QImage.Format.Format_ARGB32)
        avatar.fill(QColor('cyan'))
        filename = scene.root / 'avatar.png'
        assert avatar.save(str(filename))
        pet = pet_widget.DesktopPetWidget(str(filename), target_height=100)
        pet._anim_timer.stop()
    fx = HakimiFxOverlay(pet, assets_dir=scene.root, clock=lambda: scene.clock[0])
    def snapshot():
        canvas = QPixmap(pet.size())
        canvas.fill(Qt.GlobalColor.transparent)
        pet.render(canvas)
        return canvas.toImage()
    try:
        original = snapshot()
        geometry = pet.geometry()
        assert fx.play('click_happy')
        covered = snapshot()
        assert covered != original
        pet.play_scale_x, pet.play_scale_y = 1.12, .88
        pet.play_offset_x, pet.play_offset_y, pet.play_tilt = 3., -2., 7.
        pet.manual_mirrored = True
        assert snapshot() != covered
        if mode == 'dynamic':
            assert fx.body_transform() == pet._body_transform()
        else:
            assert fx.body_transform().m11() < 0
        assert pet.geometry() == geometry
        pet.play_scale_x = pet.play_scale_y = 1.
        pet.play_offset_x = pet.play_offset_y = pet.play_tilt = 0.
        pet.manual_mirrored = False
        scene.clock[0] = 102
        fx.tick()
        assert snapshot() == original
        assert pet.geometry() == geometry
    finally:
        fx.close()
        pet.bubble.hide()
        pet.bubble.deleteLater()
        pet.interaction_dialog.hide()
        pet.interaction_dialog.deleteLater()
        pet.deleteLater()


def test_all_shipped_interaction_sheets_decode_and_match_hashes():
    from hakimi_fx import HakimiFxOverlay
    root = Path(__file__).parents[1] / 'assets' / 'hakimi_fx'
    import hashlib
    records = json.loads((root / 'source_manifest.json').read_text(encoding='utf-8'))['files']
    assert records
    for record in records:
        path = root / record['path']
        assert path.stat().st_size == record['bytes']
        assert hashlib.sha256(path.read_bytes()).hexdigest() == record['sha256']
    pet = Pet()
    fx = HakimiFxOverlay(pet)
    try:
        required = {'click_happy', 'click_shy', 'click_tickle', 'click_tsundere', 'click_wave',
                    'eat_token', 'turn', 'drag', 'move_step', 'work_think', 'work_tool',
                    'work_wait', 'work_result', 'work_success', 'work_error'}
        assert required <= set(fx.manifest['clips'])
        for clip in sorted(required):
            assert fx.play(clip), clip
            meta = fx.manifest['clips'][clip]
            for index in (0, 48, 95):
                assert fx._load_sheet(index // 48)
                assert fx._sheets[index // 48].size().width() == 4800
                assert len(fx._sheets) <= 1
            assert fx.fps == meta['fps']
            fx.cancel('test')
        assert not fx.play('idle'), '本体 idle 不能换成哈基米'
    finally:
        fx.close()
        pet.deleteLater()
