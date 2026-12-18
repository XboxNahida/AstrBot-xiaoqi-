"""原版互动接线回归：不联网、不操作主屏、不播放真实音频。"""
from PyQt6.QtCore import QPointF, QRect
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtTest import QTest

from tests.test_hakimi_docking import prepare
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414


def test_native_interaction_uses_overlay_and_returns_to_own_perch(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    controls = theme.controls
    controls.hakimi_feedback(clip='click_happy', text='本地互动')
    assert controls.hakimi.fx.active
    assert controls.hakimi.fx.current_clip == 'click_happy'
    assert not smart_runtime.controller._is_analyzing
    controls.hakimi.fx.clock = lambda: controls.hakimi.fx.started_at + 20
    controls.hakimi.fx.tick()
    assert not controls.hakimi.fx.active and theme.perch_view.active


def test_overlay_visible_character_matches_own_body_size(smart_runtime, monkeypatch):
    from PyQt6.QtGui import QRegion

    from ui.pet_artwork import PetArtwork
    theme, _ = prepare(smart_runtime, monkeypatch)
    pet = theme.pet
    theme.perch_view.deactivate()
    baseline = PetArtwork(pet).body_rect()
    assert theme.controls.hakimi.fx.play('click_happy')
    image = QPixmap(pet.size())
    image.fill(QColor(0, 0, 0, 0))
    pet.render(image)
    visible = QRegion(image.mask()).boundingRect()
    assert visible.height() >= baseline.height() * .65
    assert visible.width() >= baseline.width() * .65


def test_busy_request_cancels_local_effects_and_preserves_business_lock(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    theme.controls.hakimi_feedback(clip='click_shy')
    assert theme.controls.hakimi.fx.active
    theme.controls.play.feed('token', lambda: None)
    smart_runtime.controller._is_analyzing = True
    try:
        theme.controls.hakimi.tick()
        assert not theme.controls.hakimi.fx.active
        assert not theme.controls.play.flights
        assert smart_runtime.controller._is_analyzing
    finally:
        smart_runtime.controller._is_analyzing = False


def test_gesture_geometry_is_local_and_deferred_feedback_survives_release(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    local = theme.controls.hakimi
    theme.pet.move(280, 240)
    body = local.gestures.geometry()
    assert theme.pet.rect().intersects(body.toAlignedRect())
    reasons = []
    local.fx.finished.connect(reasons.append)
    local.queue_feedback(clip='click_happy', text='摸摸头')
    for _ in range(20):
        QTest.qWait(10)
        if local.fx.active:
            break
    assert local.fx.active, reasons
    local.cancel('test')
    local.pet.feature_motion_input = True
    local.queue_feedback(clip='click_shy')
    local.cancel('manual-switch')
    local.pet.feature_motion_input = False
    local._flush_feedback()
    QTest.qWait(30)
    assert not local.fx.active


def test_sound_offscreen_skip_and_independent_setting(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    controls = theme.controls
    theme.interactions.save(interaction_sound_enabled=True)
    assert controls.sound_enabled()
    assert controls.hakimi.sound.play('nom') is False
    assert controls.hakimi.sound.player is None
    controls.hakimi.close()
    controls.hakimi.close()
    assert controls.hakimi.closed


def test_offscreen_interaction_storyboard(smart_runtime, monkeypatch, tmp_path):
    theme, _ = prepare(smart_runtime, monkeypatch)
    theme.codex_monitor.close()
    theme.codex_state = 'read'
    theme.controls._pet_hovered = True
    theme.tick()
    controls, pet = theme.controls, theme.pet
    frames = []
    for state in ('小七停靠待机', '临时开心互动', '投喂命中回弹'):
        if state == '临时开心互动':
            controls.hakimi_feedback(clip='click_happy', text='呼噜呼噜♪ 这是只唱给你听的星光八音盒~',
                                     popup='♪ 呼噜~ ✨', burst={'count': 12, 'colors': ['#fde68a'], 'shape': 'star4'})
        elif state == '投喂命中回弹':
            controls.play.feed('matcha', lambda: controls._feed_hit('matcha'), now=100)
            controls.play.advance(100.35, QPointF(0, 0))
        else:
            controls.hakimi.cancel('snapshot-baseline')
        theme._sync_bubble_pos()
        windows = [pet, pet.bubble, theme.badge, controls.bar, controls.play.effects_window]
        visible = [w for w in windows if w.isVisible()]
        bounds = QRect(pet.geometry())
        for window in visible:
            bounds = bounds.united(window.geometry())
        image = QPixmap(bounds.size() + type(bounds.size())(20, 45))
        image.fill(QColor('#242132'))
        painter = QPainter(image)
        painter.setPen(QColor('#f4e5ff'))
        painter.drawText(10, 20, state)
        for window in visible:
            painter.drawPixmap(window.pos() - bounds.topLeft() + type(pet.pos())(10, 35), window.grab())
        painter.end()
        frames.append(image)
    canvas = QPixmap(sum(frame.width() for frame in frames), max(frame.height() for frame in frames))
    canvas.fill(QColor('#242132'))
    painter = QPainter(canvas)
    left = 0
    for frame in frames:
        painter.drawPixmap(left, 0, frame)
        left += frame.width()
    painter.end()
    assert canvas.save(str(tmp_path / '互动离屏合成.png'))
