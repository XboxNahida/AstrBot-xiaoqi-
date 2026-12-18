"""连续投喂和聊天气泡回归；使用离屏窗口、假时钟及外设护栏。"""
from PyQt6.QtCore import QPoint, QPointF, QRect, QSize
from PyQt6.QtTest import QTest

from tests.test_hakimi_docking import prepare
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414


def test_rapid_feeding_does_not_cancel_pending_snacks_or_eating(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    QTest.qWait(1)
    controls = theme.controls
    local, play = controls.hakimi, controls.play
    clock = [100.]
    local.fx.clock = lambda: clock[0]
    theme.interactions.clock = lambda: clock[0]
    theme.interactions.store.data.update(feed_combo_enabled=True, music_enabled=False, peek_enabled=False)
    before = theme.interactions.store.data['local_care']['feeds']
    completed, reasons = [], []
    hit = controls._feed_hit
    monkeypatch.setattr(controls, '_feed_hit', lambda kind: (completed.append(kind), hit(kind)))
    local.fx.finished.connect(reasons.append)
    for index in range(30):
        clock[0] = 100 + index * .06
        controls.feedback('feed', ('token', 'matcha', 'espresso', 'marshmallow')[index % 4])
        play.flights[-1]['start'] = clock[0]
        local.tick()
        play.advance(clock[0], QPointF(-10000, -10000))
        local.fx.tick()
    clock[0] += 1
    play.advance(clock[0], QPointF(-10000, -10000))
    local.tick()
    local.fx.tick()
    assert len(completed) == 30, '三连投喂不能切换底层动作而丢掉尚未命中的零食'
    assert local.fx.active and local.fx.current_clip == 'eat_token'
    assert local.fx.frame_index > 0
    assert not any('context' in reason for reason in reasons)
    assert theme.interactions.store.data['local_care']['feeds'] == before + 30
    # 原素材 eat_token 是96帧/12fps，共8秒，等待完整动画后再验奖励。
    clock[0] += 9
    local.fx.tick()
    assert not local.fx.active
    bonuses = []
    monkeypatch.setattr(theme.interactions, '_perform_feed_combo', lambda: bonuses.append(True))
    theme.interactions.tick()
    theme.interactions.tick()
    assert bonuses == [True], '吃完只补一次合并后的三连奖励，不丢失或堆积重播'
    assert not play.flights
    assert not smart_runtime.controller._is_analyzing


def test_business_interrupt_discards_deferred_feed_bonus(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    controls = theme.controls
    for _ in range(3):
        controls.feedback('feed', 'token')
    assert theme.interactions._feed_combo_pending is not None
    controls.hakimi.cancel('model-request')
    bonuses = []
    monkeypatch.setattr(theme.interactions, '_perform_feed_combo', lambda: bonuses.append(True))
    theme.interactions.tick()
    assert not bonuses and theme.interactions._feed_combo_pending is None


def test_chat_keeps_original_font_and_expands_to_all_lines(smart_runtime, monkeypatch, tmp_path):
    theme, _ = prepare(smart_runtime, monkeypatch)
    bubble = theme.pet.bubble
    expected_size = 10 if hasattr(theme.pet, 'avatar_label') else 9
    assert bubble.label.font().pointSize() == expected_size
    text = '余额查询 · 云服务器转发Gemini官方（43.139.154.164）\n这是第三行完整结果。\n最后一行也应显示。'
    short = bubble.calculate_size('短提示')
    bubble.show_text(text)
    bubble.type_timer.stop()
    bubble.label.setText(text)
    lines = bubble.label.display_lines()
    assert len(lines) > 2 and not any(line.endswith('…') for line in lines)
    assert bubble.height() > short[1]
    assert '最后一行也应显示。' in ''.join(lines)
    assert bubble.label.height() >= len(lines) * bubble.label.fontMetrics().lineSpacing()
    assert bubble.grab().save(str(tmp_path / '全文聊天气泡.png'))


def test_chat_prefers_previous_above_left_position_without_toolbar_jump():
    from ui.pet_layout import bubble_position
    body, area, size = QRect(600, 400, 180, 220), QRect(0, 0, 1600, 1000), QSize(300, 100)
    point = bubble_position(body, area, size)
    assert point == QPoint(body.center().x() - size.width() + 6, body.top() - size.height() - 6)
    toolbar = QRect(550, 650, 300, 45)
    assert bubble_position(body, area, size, [toolbar]) == point
    blocker = QRect(point, size)
    avoided = QRect(bubble_position(body, area, size, [blocker]), size)
    assert area.contains(avoided) and not avoided.intersects(blocker)
