"""原版星光棒与投喂参数的离屏回归，不读取真实鼠标或播放声音。"""
import os
from types import SimpleNamespace

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

import pytest
from PyQt6.QtCore import QPointF, QRect, Qt
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication, QWidget

APP = QApplication.instance() or QApplication([])


@pytest.fixture
def scene():
    from ui.pet_play import PetPlay
    pet, theme = QWidget(), QWidget()
    pet.resize(360, 240)
    pet.move(-400, -300)
    pet.show()
    theme.perch_view = SimpleNamespace(active=True, body_rect=QRect(0, 0, 360, 240))
    theme.controller = SimpleNamespace(features=None)
    theme._perch_motion_owned = lambda: False
    calls = []
    owner = SimpleNamespace(pet=pet, theme=theme, hakimi_feedback=lambda **kw: calls.append(kw))
    play = PetPlay(owner, autostart=False)
    yield play, pet, calls
    play.close()
    pet.close()
    theme.close()


def test_original_feed_duration_arc_and_hit_effects(scene, monkeypatch):
    play, _pet, _calls = scene
    monkeypatch.setattr('ui.pet_play.random.random', lambda: .1)
    hits = []
    play.feed('matcha', lambda: hits.append('命中'), now=10)
    flight = play.flights[0]
    body = play.body()
    start, end = play.flight_point(flight, 10), play.flight_point(flight, 10.340)
    assert start == QPointF(body.left() + body.width() * .14, body.top() + body.height() * .16)
    assert end == QPointF(body.center().x(), body.top() + body.height() * .54)
    mid = play.flight_point(flight, 10.170)
    assert mid.y() == pytest.approx((start.y() + end.y()) / 2 - 58)
    play.advance(10.339, QPointF())
    assert not hits
    play.advance(10.341, QPointF())
    assert hits == ['命中'] and not play.flights
    assert len([p for p in play.particles if p['shape'] == 'heart']) == 14
    assert any('+4 ♥ 抹茶小鱼干' in n['text'] for n in play.notes)
    assert any('+8 EXP' in n['text'] for n in play.notes)
    assert play.pet.play_scale_x > 1 and play.pet.play_scale_y < 1


def test_wand_original_accumulation_cooldown_reward_and_leave(scene):
    play, pet, calls = scene
    play.set_wand(True)
    body = play.body()
    point = QPointF(body.center().x(), body.top() + body.height() * .52)
    play.advance(99.984, point + QPointF(3, 0))
    for i in range(20):
        play.advance(100 + i * .016, point + QPointF((i % 2) * 3, 0))
    assert play.total_catches == 1 and play.catch_step == 1
    for i in range(40):
        play.advance(100.32 + i * .016, point + QPointF((i % 2) * 3, 0))
    assert play.total_catches == 1
    for i in range(170):
        play.advance(100.96 + i * .016, point + QPointF((i % 2) * 3, 0))
    assert play.total_catches == 3 and play.catch_step == 3
    assert any(c.get('clip') == 'work_success' and c.get('easter_egg') == 'wand_master' for c in calls)
    play.advance(104, QPointF(body.right() + 400, body.bottom() + 400))
    assert not play.wand_window.isVisible() and play.catch_accum == 0
    for i in range(200):
        play.advance(104.016 + i * .016, QPointF(body.right() + 400, body.bottom() + 400))
    assert pet.play_tilt == pytest.approx(0, abs=1e-6)


def test_wand_stationary_cursor_decays_and_alpha_miss_never_catches(scene):
    play, pet, _calls = scene
    hits = []
    play.owner.hakimi = SimpleNamespace(blocked=lambda: False,
        _on_cat=lambda x, y: hits.append((x, y)) or x < 185)
    play.set_wand(True)
    point = QPointF(play.body().center())
    for i in range(100):
        play.advance(100 + i * .016, point)
    assert play.total_catches == 0 and play.catch_accum == 0
    for i in range(10):
        play.advance(102 + i * .016, point + QPointF((i % 2) * 3, 0))
    assert play.catch_accum > 0
    play.advance(102.2, point + QPointF(3, 0))
    assert play.catch_accum < 160
    play.catch_accum = 0
    for i in range(40):
        play.advance(103 + i * .016, point + QPointF(10 + (i % 2) * 3, 0))
    assert play.total_catches == 0 and play.catch_accum == 0
    assert hits and all(0 <= x <= pet.width() for x, _y in hits)
    assert play.pounce(point + QPointF(10, 0), now=105)
    assert play.total_catches == 0


def test_wand_ribbon_bounds_transparency_and_render(scene):
    play, _pet, _calls = scene
    play.set_wand(True)
    center = QPointF(play.body().center())
    for i in range(18):
        play.advance(20 + i * .016, center + QPointF(i * 3, 0))
    window = play.wand_window
    assert window.windowFlags() & Qt.WindowType.WindowTransparentForInput
    assert all(window.geometry().contains(point.toPoint()) for point, _stamp in play.trail)
    image = QImage(window.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    window.render(image)
    assert any(image.pixelColor(x, y).alpha() for x in range(image.width()) for y in range(image.height()))


def test_drag_cancels_flight_and_buff_without_late_callback(scene):
    play, pet, _calls = scene
    hits = []
    play.feed('token', lambda: hits.append(True), now=10)
    play.buff('float', 10, now=10)
    pet.is_dragging = True
    play.advance(10.4, QPointF(play.body().center()))
    assert not play.flights and not play.buff_kind and not hits
    assert not play.effects_window.isVisible()
    play.close()
    assert not play.notes and not play.particles and not play.trail


def test_manual_pounce_original_900ms_cooldown_and_miss(scene):
    play, _pet, calls = scene
    body = play.body()
    point = QPointF(body.center())
    assert not play.pounce(point, now=10)
    play.set_wand(True)
    assert play.pounce(point, now=10) and play.total_catches == 1
    assert play.pounce(point, now=10.8) and play.total_catches == 1
    assert calls[-1]['clip'] == 'move_step'
    assert play.pounce(point, now=10.901) and play.total_catches == 2


def test_gesture_feedback_preserves_original_particles_and_local_coordinates(scene):
    play, pet, _calls = scene
    original = {'x': 27., 'y': 31., 'vx': .21, 'vy': -.68, 'r': 4.4, 'alpha': .95, 'decay': .017,
                    'color': '#f9a8d4', 'shape': 'note', 'antiGrav': False, 'rot': .41, 'vrot': -.022, 'glyph': '♪'}
    play.receive_feedback(now=30, particles=[original], jelly=(.055, -.048, .48, -.48),
                          popup='呼噜~ ✨', popup_color='#f9a8d4', x=27, y=31, popup_dy=-10,
                          tilt=7.5, tilt_velocity=11,
                          shockwave={'radius': 54, 'color': 'rgba(250, 228, 174, 0.72)'})
    actual = play.particles[0]
    for key in ('vx', 'vy', 'r', 'alpha', 'decay', 'shape', 'rot', 'vrot', 'glyph'):
        assert actual[key] == original[key]
    assert actual['x'] == pet.x() + 27 and actual['y'] == pet.y() + 31
    assert original['x'] == 27
    assert play.notes[0]['point'] == QPointF(pet.x() + 27, pet.y() + 21)
    assert play.shockwaves[0]['max'] == 54
    play.advance(30.016, QPointF())
    image = QImage(play.effects_window.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    play.effects_window.render(image)
    assert play.pet.play_scale_x > 1 and play.pet.play_tilt > 0


def test_tilt_only_feedback_keeps_timer_until_spring_settles(scene):
    play, _pet, _calls = scene
    play.autostart = True
    play.receive_feedback(now=40, tilt=7.5)
    play.advance(40.016, QPointF())
    assert play.timer.isActive()
    for i in range(200):
        play.advance(40.032 + i * .016, QPointF())
    assert not play.timer.isActive() and play.pet.play_tilt == 0


@pytest.mark.parametrize('kind,duration', [('musicbox', 4800), ('spotlight', 5400),
    ('zerog', 6800), ('tokentax', 3600), ('shield', 3600), ('radar', 5200),
    ('heterochromia', 5200), ('crown', 6200)])
def test_source_egg_effect_lifetime_render_and_cancel(scene, kind, duration):
    play, _pet, _calls = scene
    play.autostart = True
    play.receive_feedback(now=50, egg_fx=kind, egg_duration_ms=duration)
    assert play.egg_fx['kind'] == kind and play.egg_fx['until'] == 50 + duration / 1000
    play.advance(50.31, QPointF())
    assert play.effects_window.isVisible() and play.timer.isActive()
    image = QImage(play.effects_window.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    play.effects_window.render(image)
    assert any(image.pixelColor(x, y).alpha() for x in range(image.width()) for y in range(image.height()))
    play.advance(50 + duration / 1000 + .01, QPointF())
    assert not play.egg_fx
    play.receive_feedback(now=60, egg_fx=kind, egg_duration_ms=duration)
    play.cancel()
    assert not play.egg_fx and not play.egg_events and not play.particles
    assert not play.effects_window.isVisible() and not play.timer.isActive()
    play.advance(61, QPointF())
    assert not play.particles and not play.notes


def test_musicbox_six_original_delayed_note_bursts(scene):
    play, _pet, _calls = scene
    play.receive_feedback(now=70, egg_fx='musicbox', egg_duration_ms=4800)
    for i in range(6):
        play.advance(70 + i * .620 + .001, QPointF())
        assert len([p for p in play.particles if p['shape'] == 'note' and p['start'] == 70 + i * .620]) == 3
    assert not play.egg_events


def test_hidden_non_wand_feed_stops_timer(scene):
    play, pet, _calls = scene
    play.autostart = True
    play.feed('token', lambda: None, now=80)
    assert play.timer.isActive()
    pet.hide()
    play.advance(80.1, QPointF())
    assert not play.flights and not play.timer.isActive()
    play.cancel()
    assert not play.timer.isActive()


def test_tax_choreography_and_zero_gravity_pose_source_parameters(scene, monkeypatch):
    import math
    play, _pet, _calls = scene
    play.receive_feedback(now=90, egg_fx='tokentax', egg_duration_ms=3600)
    assert play._sx == 1.24 and play._sy == .78
    assert len(play.particles) == 16
    play.advance(90.259, QPointF())
    assert not any(n['text'] == '猫粮税 +1' for n in play.notes)
    play.advance(90.261, QPointF())
    assert any(n['text'] == '猫粮税 +1' and n['start'] == 90.260 for n in play.notes)
    play.cancel()
    body = play.body()
    monkeypatch.setattr(play, 'body', lambda: body)
    play.theme.perch_view.active = False
    play._body_stamp = None
    play.receive_feedback(now=100, egg_fx='zerog', egg_duration_ms=6800)
    play.advance(101, QPointF())
    assert play.pet.play_tilt == pytest.approx(180 + math.sin(2.2) * 8)
    assert play.pet.play_offset_y == pytest.approx(-12 + math.sin(3.1) * 6 - round(34 + math.sin(2.4) * 6))
    play.cancel()
    assert play.pet.play_tilt == 0 and play.pet.play_offset_y == 0


def test_zero_gravity_orbits_have_independent_front_and_back_layers(scene):
    from PyQt6.QtCore import QRectF
    from PyQt6.QtGui import QPainter
    play, _pet, _calls = scene
    play.receive_feedback(now=100, egg_fx='zerog', egg_duration_ms=6800)
    layers = []
    for background in (True, False):
        image = QImage(360, 240, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        play.effects_window._paint_egg(painter, QRectF(0, 0, 360, 240), 100.8, background=background)
        painter.end()
        layers.append({(x, y) for x in range(360) for y in range(240) if image.pixelColor(x, y).alpha() > 50})
    assert len(layers[0]) > 100 and len(layers[1]) > 100
    assert len(layers[0] & layers[1]) < 12
