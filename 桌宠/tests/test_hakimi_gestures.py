"""原版分区与顺毛参数回归；离屏鼠标、假时钟，不播放音频。"""
import importlib.util
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt6.QtGui import QHoverEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication, QWidget

APP = QApplication.instance() or QApplication(['hakimi-gesture-tests'])


def gestures():
    assert importlib.util.find_spec('hakimi_gestures') is not None, '缺少原版手势控制器'
    import hakimi_gestures
    return hakimi_gestures


@pytest.fixture
def scene():
    module = gestures()
    pet = QWidget()
    pet.resize(720, 480)
    pet.setMouseTracking(True)
    pet.show()
    now, busy, feedback = [100.0], [False], []
    ctrl = module.HakimiGestureController(
        pet, lambda **kw: feedback.append(kw), clock=lambda: now[0],
        blocked=lambda: busy[0], random_value=lambda: 0.0)
    yield ctrl, pet, now, busy, feedback
    ctrl.close()
    pet.close()


def mouse(ctrl, pet, kind, x, y, *, button=Qt.MouseButton.NoButton,
          buttons=Qt.MouseButton.NoButton, global_offset=(0, 0)):
    p = QPointF(x, y)
    g = QPointF(x + global_offset[0], y + global_offset[1])
    event = QMouseEvent(kind, p, g, button, buttons, Qt.KeyboardModifier.NoModifier)
    assert ctrl.eventFilter(pet, event) is False


def click(scene, nx=.50, ny=.34):
    ctrl, pet, now, _busy, _feedback = scene
    mouse(ctrl, pet, QEvent.Type.MouseButtonPress, nx * 720, ny * 480,
          button=Qt.MouseButton.LeftButton, buttons=Qt.MouseButton.LeftButton)
    mouse(ctrl, pet, QEvent.Type.MouseButtonRelease, nx * 720, ny * 480,
          button=Qt.MouseButton.LeftButton)
    now[0] += .2


@pytest.mark.parametrize('nx,ny,zone', [(.58,.32,'hairpin'), (.5,.24,'ahoge'),
    (.4,.34,'head'), (.5,.46,'face'), (.6,.8,'tail'), (.4,.60,'body')])
def test_original_six_zones_and_mirror(nx, ny, zone):
    detect = gestures().detect_hit_zone
    assert detect(nx * 720, ny * 480, 720, 480) == zone
    assert detect((1 - nx) * 720, ny * 480, 720, 480, True) == zone


@pytest.mark.parametrize('nx,ny,clip,popup,sound', [(.4,.34,'click_happy','+1 ♥','nya'),
    (.5,.46,'click_shy',None,'nya'), (.4,.6,'click_tickle',None,'bonk'),
    (.58,.32,'click_wave','✦ 星辉共鸣','starChime')])
def test_click_original_feedback(scene, nx, ny, clip, popup, sound):
    click(scene, nx, ny)
    event = scene[-1][-1]
    assert event['clip'] == clip
    assert event.get('popup') == popup
    assert event['sound'] == sound
    assert event['text'] in gestures().load_dialogue()['ZONES'][event['zone']]
    assert event['burst']['count'] in (8, 9, 12)


def test_fourth_poke_is_tsundere_and_2600ms_resets(scene):
    for _ in range(4):
        click(scene)
    assert scene[-1][-1]['clip'] == 'click_tsundere'
    assert scene[-1][-1]['text'] in gestures().load_dialogue()['ACTIONS']['tsundere']
    scene[2][0] += 2.6
    click(scene)
    assert scene[-1][-1]['clip'] == 'click_happy'


def test_face_streak_precedes_fourth_poke_and_seventh_tax(scene):
    for _ in range(4):
        click(scene, .5, .46)
    assert scene[-1][-1]['easter_egg'] == 'heterochromia'
    for _ in range(3):
        click(scene, .5, .46)
    assert scene[-1][-1]['easter_egg'] == 'tokentax'


def test_drag_returning_to_start_never_pokes_or_consumes_event(scene):
    ctrl, pet, _now, _busy, feedback = scene
    pet._click_count = 4
    mouse(ctrl, pet, QEvent.Type.MouseButtonPress, 360, 150,
          button=Qt.MouseButton.LeftButton, buttons=Qt.MouseButton.LeftButton)
    mouse(ctrl, pet, QEvent.Type.MouseMove, 360, 150,
          buttons=Qt.MouseButton.LeftButton, global_offset=(40, 0))
    mouse(ctrl, pet, QEvent.Type.MouseButtonRelease, 360, 150,
          button=Qt.MouseButton.LeftButton)
    assert feedback == []
    assert pet._click_count == 4


def test_model_busy_mid_press_and_hover_never_feedback(scene):
    ctrl, pet, now, busy, feedback = scene
    mouse(ctrl, pet, QEvent.Type.MouseButtonPress, 360, 150,
          button=Qt.MouseButton.LeftButton, buttons=Qt.MouseButton.LeftButton)
    busy[0] = True
    mouse(ctrl, pet, QEvent.Type.MouseButtonRelease, 360, 150,
          button=Qt.MouseButton.LeftButton)
    for i in range(20):
        now[0] += .2
        mouse(ctrl, pet, QEvent.Type.MouseMove, 320 + (i % 2) * 40, 150)
    assert feedback == []
    busy[0] = False
    mouse(ctrl, pet, QEvent.Type.MouseMove, 340, 150)
    assert all(set(item) == {'target_tilt', 'x', 'y'} for item in feedback)


def test_original_stroke_musicbox_after_fourteen_165ms_notes(scene):
    ctrl, pet, now, _busy, feedback = scene
    mouse(ctrl, pet, QEvent.Type.MouseMove, 330, 170)
    for i in range(14):
        now[0] += .165
        mouse(ctrl, pet, QEvent.Type.MouseMove, 370 if i % 2 == 0 else 330, 170)
    assert any(e.get('popup') == '呼噜~ ✨' for e in feedback)
    assert any(e.get('popup') == '顺毛呼噜 +1 ♥' for e in feedback)
    assert any(e.get('sound') == 'purrNote' for e in feedback)
    assert any(p['shape'] == 'note' for e in feedback for p in e.get('particles', []))
    assert feedback[-1]['easter_egg'] == 'musicbox'
    assert feedback[-1]['clip'] == 'click_happy'
    assert feedback[-1]['text'] == '呼噜呼噜♪ 这是只唱给你听的星光八音盒~'


def test_stroke_rejects_teleport_low_motion_and_outside_hair(scene):
    ctrl, pet, now, _busy, feedback = scene
    for x, y in [(250,170), (252,170), (340,170), (341,170), (400,400), (380,170)]:
        now[0] += .2
        mouse(ctrl, pet, QEvent.Type.MouseMove, x, y)
    assert all(set(item) == {'target_tilt', 'x', 'y'} for item in feedback)


def test_translated_geometry_doubleclick_does_not_steal_existing_business(scene):
    ctrl, pet, _now, _busy, feedback = scene
    ctrl.geometry = lambda: QRectF(40, 20, 360, 240)
    mouse(ctrl, pet, QEvent.Type.MouseButtonDblClick, 184, 101.6,
          button=Qt.MouseButton.LeftButton, buttons=Qt.MouseButton.LeftButton)
    mouse(ctrl, pet, QEvent.Type.MouseButtonRelease, 184, 101.6,
          button=Qt.MouseButton.LeftButton)
    assert feedback[-1]['zone'] == 'head'
    ctrl.close()
    click(scene)
    assert len(feedback) == 1


def test_dialogue_shuffle_bag_preserves_all_original_lines():
    module = gestures()
    bank = module.DialogueBank(random_value=lambda: 0)
    original = module.load_dialogue()['ACTIONS']['rubPurr']
    picked = [bank.pick_action('rubPurr') for _ in original]
    assert len(set(picked)) == len(original)
    assert set(picked) == set(original)
    assert module.pick_snack('token') in module.load_dialogue()['SNACKS']['token']


def test_downward_weight_and_1200ms_pause_reset(scene):
    ctrl, pet, now, _busy, feedback = scene
    mouse(ctrl, pet, QEvent.Type.MouseMove, 300, 120)
    now[0] += .2
    mouse(ctrl, pet, QEvent.Type.MouseMove, 300, 135)
    # 15px 向下顺毛按原版1.28加权，越过18px呼噜阈值。
    assert feedback[-1]['popup'] == '呼噜~ ✨'
    feedback.clear()
    now[0] += 1.201
    mouse(ctrl, pet, QEvent.Type.MouseMove, 300, 160)
    assert all(set(item) == {'target_tilt', 'x', 'y'} for item in feedback)


def test_side_hair_requires_side_or_active_bliss(scene):
    ctrl, pet, now, _busy, feedback = scene
    for x in (350, 375):
        now[0] += .2
        mouse(ctrl, pet, QEvent.Type.MouseMove, x, 270)
    # 胸前中央仅产生悬停微倾，不产生顺毛反馈。
    assert all(set(item) == {'target_tilt', 'x', 'y'} for item in feedback)
    mouse(ctrl, pet, QEvent.Type.MouseMove, 280, 240)
    now[0] += .2
    mouse(ctrl, pet, QEvent.Type.MouseMove, 300, 240)
    assert feedback[-1]['popup'] == '呼噜~ ✨'
    feedback.clear()
    now[0] += .2
    mouse(ctrl, pet, QEvent.Type.MouseMove, 340, 240)
    assert feedback  # 560ms顺毛享受期允许穿过中央。


def test_three_distinct_zones_five_second_combo_is_once_per_unlock(scene):
    for nx, ny in ((.4,.34), (.5,.46), (.4,.6)):
        click(scene, nx, ny)
    assert scene[-1][-1]['easter_egg'] == 'combo_fever'
    scene[2][0] += 3
    for nx, ny in ((.4,.34), (.5,.46), (.4,.6)):
        click(scene, nx, ny)
    assert scene[-1][-1].get('easter_egg') != 'combo_fever'


def test_installed_filter_keeps_widget_business_mouse_events(scene):
    _ctrl, _pet, _now, _busy, feedback = scene
    received = []

    class BusinessWidget(QWidget):
        def mouseReleaseEvent(self, event):
            received.append(event.button())

    business = BusinessWidget()
    business.resize(720, 480)
    actual = gestures().HakimiGestureController(business, lambda **kw: feedback.append(kw))
    try:
        for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
            event = QMouseEvent(kind, QPointF(288, 163), QPointF(288, 163),
                                Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                                Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(business, event)
        assert received == [Qt.MouseButton.LeftButton]
        assert feedback[-1]['zone'] == 'head'
    finally:
        actual.close()
        business.close()


def test_hovermove_immediately_tilts_and_light_brush_purrs(scene):
    ctrl, pet, now, _busy, feedback = scene
    assert pet.testAttribute(Qt.WidgetAttribute.WA_Hover)
    for x in (300, 320):
        event = QHoverEvent(QEvent.Type.HoverMove, QPointF(x, 150), QPointF(x - 20, 150),
                            Qt.KeyboardModifier.NoModifier)
        ctrl.eventFilter(pet, event)
        now[0] += .02
    assert feedback[0]['target_tilt'] == pytest.approx((300 / 720 - .5) * 2 * 9.5)
    assert any(item.get('sound') == 'purrNote' for item in feedback)


def test_transparent_edge_grace_preserves_stroke_but_far_and_drag_reset(scene):
    ctrl, pet, now, _busy, feedback = scene
    ctrl.on_cat = lambda x, y: y != 151
    ctrl.process_hair_stroke(300, 150)
    now[0] += .02
    ctrl.process_hair_stroke(310, 150)
    ctrl.process_hair_stroke(315, 151)
    assert ctrl.stroke_dist == 10
    now[0] += .2
    ctrl.process_hair_stroke(320, 150)
    assert any(item.get('popup') == '呼噜~ ✨' for item in feedback)
    ctrl.process_hair_stroke(-200, 150)
    assert ctrl.stroke_last is None
    ctrl.process_hair_stroke(300, 150)
    ctrl.process_hair_stroke(700, 151)
    assert ctrl.stroke_last is None  # 仍在大画布内但已远离上次顺毛位置。
    ctrl.process_hair_stroke(300, 150)
    ctrl.process_hair_stroke(315, 151)
    now[0] += .241
    ctrl.process_hair_stroke(320, 150)
    assert ctrl.stroke_dist == 0
    pet.is_dragging = True
    ctrl.process_hover_move(340, 150)
    assert ctrl.stroke_last is None


def test_normalized_point_preserves_original_frame_zones_and_feedback_coordinates(scene):
    ctrl, _pet, _now, _busy, feedback = scene
    ctrl.normalized_point = lambda x, y: (.58, .32) if x == 50 else None
    ctrl.geometry = lambda: QRectF(0, 0, 100, 80)
    ctrl.facing_left = lambda: True
    ctrl.poke(50, 20)
    assert feedback[-1]['zone'] == 'hairpin'
    assert (feedback[-1]['x'], feedback[-1]['y']) == (50, 20)
    ctrl.poke(40, 20)
    assert len(feedback) == 1
