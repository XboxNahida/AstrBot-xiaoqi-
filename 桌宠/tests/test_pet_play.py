"""双版逗猫棒/投喂共享驱动：注入时钟、鼠标，不操作真实输入。"""
from PyQt6.QtCore import QPointF, Qt

from tests.test_hakimi_docking import prepare
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414


def test_wand_three_catches_feed_arc_and_buff_lifecycle(smart_runtime, monkeypatch):
    theme, _client = prepare(smart_runtime, monkeypatch)
    from ui.pet_play import PetPlay

    # 此用例验证抓捕/投喂生命周期；固定 alpha 命中，避免动画帧透明边缘改变累计。
    monkeypatch.setattr(theme.controls.hakimi, '_on_cat', lambda x, y: True)
    play = PetPlay(theme.controls, autostart=False)
    calls = []
    play.set_wand(True)
    body = play.body()
    point = QPointF(body.center())
    try:
        # 原版每帧累积16至320、抓捕冷却1400ms，以60Hz驱动三次完整抓捕。
        for index in range(220):
            play.advance(100 + index * .016, point + QPointF((index % 2) * 3, 0))
        assert play.total_catches >= 3
        assert any('3/3' in note['text'] for note in play.notes)
        assert play.wand_window.windowFlags() & Qt.WindowType.WindowTransparentForInput
        play.feed('espresso', lambda: calls.append('命中'), now=104)
        assert play.flights and not calls
        before = play.flight_point(play.flights[0], 104)
        middle = play.flight_point(play.flights[0], 104.3)
        assert before != middle
        play.advance(104.8, point)
        assert calls == ['命中'] and not play.flights
        play.buff('zoomie', 12, now=104.8)
        play.advance(105, point)
        assert play.buff_kind == 'zoomie'
        play.advance(117, point)
        assert not play.buff_kind
        play.set_wand(False)
        play.advance(120, point)
        assert not play.wand_window.isVisible()
        assert smart_runtime.pet.play_scale_x == 1
    finally:
        play.close()


def test_hide_drag_and_lock_do_not_move_pet_or_leave_overlays(smart_runtime, monkeypatch):
    theme, _client = prepare(smart_runtime, monkeypatch)
    from ui.pet_play import PetPlay

    play = PetPlay(theme.controls, autostart=False)
    pet = smart_runtime.pet
    position = pet.pos()
    try:
        play.set_wand(True)
        pet.is_dragging = True
        play.advance(100, QPointF(play.body().center()))
        assert play.total_catches == 0 and pet.pos() == position
        pet.is_dragging = False
        play.feed('token', lambda: None, now=101)
        pet.hide()
        play.advance(102, QPointF(0, 0))
        assert not play.wand_window.isVisible() and not play.effects_window.isVisible()
        assert not play.flights
        play.close()
        assert not play.timer.isActive()
    finally:
        play.close()


def test_controls_feed_records_once_and_waits_for_impact(smart_runtime, monkeypatch):
    theme, _client = prepare(smart_runtime, monkeypatch)
    controls = theme.controls
    records, bubbles = [], []
    monkeypatch.setattr(theme.interactions, 'record_feed', records.append)
    monkeypatch.setattr(theme.pet, 'show_critique', bubbles.append)
    controls.feedback('feed', 'matcha')
    assert records == []  # 只有实际命中且交易成功后才记录投喂连击。
    assert controls.play.flights and not bubbles
    flight = controls.play.flights[0]
    controls.play.advance(flight['start'] + 1, QPointF(0, 0))
    assert len(bubbles) == 1 and records == ['matcha']


def test_shop_feed_charges_only_on_impact_and_insufficient_balance_rejects(smart_runtime, monkeypatch):
    theme, _client = prepare(smart_runtime, monkeypatch)
    store, controls = theme.interactions.store, theme.controls
    before = store.data['local_care']['starCoins']
    controls.feedback('feed', 'star_soda')
    assert store.data['local_care']['starCoins'] == before
    controls.play.cancel()
    assert store.data['local_care']['starCoins'] == before
    controls.feedback('feed', 'star_soda')
    controls.play.advance(controls.play.flights[0]['start'] + .4, QPointF(0, 0))
    assert store.data['local_care']['starCoins'] == before - 24 + 3
    assert store.data['local_care']['feeds'] == 1
    controls.play.cancel()
    controls.feedback('feed', 'idea_candy')
    controls.play.advance(controls.play.flights[0]['start'] + .4, QPointF(0, 0))
    assert store.data['local_care']['feeds'] == 1
    assert not controls.play.buff_kind


def test_music_and_landing_only_transform_visual_pose(smart_runtime, monkeypatch):
    theme, _client = prepare(smart_runtime, monkeypatch)
    play, pet = theme.controls.play, theme.pet
    play.autostart = False
    origin = pet.pos()
    play.set_music(True)
    play.advance(100., QPointF(0, 0))
    assert abs(pet.play_tilt) <= 1.5  # 停靠围绕手线微幅跟拍。
    assert any(item['shape'] == 'note' for item in play.particles)
    play.set_music(False)
    play.cancel()
    play.land(now=101.)
    play.advance(101.01, QPointF(0, 0))
    play.advance(101.25, QPointF(0, 0))
    assert pet.play_scale_x != 1 and pet.pos() == origin
    play.advance(103., QPointF(0, 0))
    assert play.landing_at is None and pet.pos() == origin
