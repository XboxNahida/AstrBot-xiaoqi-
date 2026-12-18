"""本体素材、稳定包络与上下状态栈：不读取屏幕或旧桌宠。"""
import math

from PyQt6.QtCore import QSize

from tests.test_hakimi_docking import prepare
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414


def test_perch_uses_own_artwork_and_preserves_identity(smart_runtime, monkeypatch):
    theme, _client = prepare(smart_runtime, monkeypatch)
    from ui.pet_artwork import PetArtwork

    art = PetArtwork(theme.pet)
    baseline = art.baseline()
    rest = theme.perch_view.rest
    assert rest.toImage() == baseline.pixmap.copy(0, 0, baseline.pixmap.width(), art.hand_line()).toImage()
    assert 'composer_perch.png' not in theme.perch_view.__class__.__init__.__code__.co_consts


def test_ten_seconds_breathing_does_not_move_upper_or_lower_stack(smart_runtime, monkeypatch):
    theme, _client = prepare(smart_runtime, monkeypatch)
    pet = theme.pet
    # 两种姿态都验证10秒的呼吸/摇摆/动画帧变化，纯推进时间，不阻塞等待。
    for perched in (False, True):
        if perched:
            theme.perch_view.activate()
        else:
            theme.perch_view.deactivate()
        pet.show_critique('静态气泡锚点验证')
        theme._sync_bubble_pos()
        bubble_position = pet.bubble.pos()
        first = theme.controls.stack_positions(QSize(150, 52))
        for frame in range(121):
            pet.scale_x_ease = 1 + math.sin(frame / 5) * .02
            pet.scale_y_ease = 1 - math.sin(frame / 5) * .02
            pet.tilt_angle = math.sin(frame / 5) * 2
            if hasattr(pet, 'current_frame'):
                pet.current_frame = frame % pet.actions[pet.current_action_key]['count']
            else:
                pet.avatar_label.move(0, 5 + frame % 4)
            assert theme.controls.stack_positions(QSize(150, 52)) == first
            theme._sync_bubble_pos()
            assert pet.bubble.pos() == bubble_position
        pet.move(pet.x() + 30, pet.y() - 25)
        moved = theme.controls.stack_positions(QSize(150, 52))
        assert moved[0] == first[0] + type(pet.pos())(30, -25)


def test_small_layout_noise_is_ignored_but_real_move_is_followed(smart_runtime, monkeypatch):
    theme, _client = prepare(smart_runtime, monkeypatch)
    first = theme.controls.stack_positions(QSize(100, 30))
    noisy = theme.controls.stack_positions(QSize(100, 26))
    assert noisy == first
    theme.pet.move(theme.pet.x(), theme.pet.y() + 2)
    moved = theme.controls.stack_positions(QSize(100, 34))
    assert moved != first
