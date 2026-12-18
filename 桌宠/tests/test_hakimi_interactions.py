"""新互动的时钟、状态和存储替身；不连接IDE、模型或真实媒体设备。"""
from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from hakimi_interactions import InteractionCoordinator, InteractionStore

APP = QApplication.instance() or QApplication(['interaction-tests'])


@pytest.fixture
def scene(tmp_path):
    pet = QWidget()
    pet.resize(160, 180)
    pet.show()
    pet.actions = {k: {} for k in ('happy', 'gemini:放烟花', 'gemini:超大伸懒腰',
                   'gemini:用蓬松紫色猫尾拍打地面')}
    pet.played, pet.texts, pet.bursts = [], [], []
    pet.play_action = lambda key, **kw: pet.played.append((key, kw)) or True
    pet.show_critique = pet.texts.append
    pet.spawn_particles = lambda *a, **kw: pet.bursts.append((a, kw))
    label = QLabel()
    now = [1000.0]
    theme = SimpleNamespace(pet=pet, closed=False, cfg={'work_actions': True},
        controller=SimpleNamespace(), panel=SimpleNamespace(
            store=SimpleNamespace(path=tmp_path / 'theme.json'), status_label=label),
        controls=SimpleNamespace(_stroll_active=False), _busy=lambda: False)
    coordinator = InteractionCoordinator(theme, clock=lambda: now[0], today=lambda: '2026-12-12')
    yield coordinator, pet, theme, now
    coordinator.close()
    pet.close()
    label.close()


def test_store_validation_corruption_and_atomic_preservation(tmp_path):
    path = tmp_path / 'interactions.json'
    store = InteractionStore(path)
    store.update(music_enabled=False)
    assert InteractionStore(path).data['music_enabled'] is False
    with pytest.raises(ValueError):
        store.update(peek_enabled=1)
    with pytest.raises(ValueError):
        store.update(favorite_actions=['happy'] * 7)
    assert InteractionStore(path).data['music_enabled'] is False
    path.write_text('{broken', encoding='utf-8')
    assert InteractionStore(path).error
    assert path.read_text(encoding='utf-8') == '{broken'


def test_local_rewards_persist_and_reset_daily_counts_without_ide(scene):
    coordinator, _pet, _theme, _now = scene
    assert coordinator.reward_local({'exp': 8, 'coins': 3, 'feeds': 1, 'hunger': 26,
                                     'energy': -100, 'dailyFeeds': 1}, 'wand_master')
    care = InteractionStore(coordinator.store.path).data['local_care']
    assert care['exp'] == 26 and care['starCoins'] == 58 and care['hunger'] == 100
    assert care['energy'] == 10 and care['dailyFeeds'] == 1 and care['feeds'] == 1
    assert care['unlockedEggs'] == ['wand_master']
    coordinator.today = lambda: '2026-12-16'
    assert coordinator.reward_local({'affinity': 2}, 'wand_master')
    care = coordinator.store.data['local_care']
    assert care['dailyFeeds'] == 0 and care['feeds'] == 1 and care['exp'] == 30
    assert care['dailySpecial'] == 1
    assert care['unlockedEggs'] == ['wand_master']


def test_partial_local_care_is_migrated_without_losing_existing_totals(tmp_path):
    import json
    path = tmp_path / 'partial-care.json'
    path.write_text(json.dumps({'local_care': {'exp': 7}}), encoding='utf-8')
    store = InteractionStore(path)
    assert not store.error and store.data['local_care']['exp'] == 7
    assert store.data['local_care']['dailyDate'] == ''
    assert store.data['local_care']['unlockedEggs'] == []


def test_ide_milestones_dedup_cooldown_and_midnight(scene):
    c, pet, _theme, now = scene
    for _ in range(3):
        c.on_ide_state('tool')
        c.on_ide_state('success')
        c.on_ide_state('success')
    assert c.store.data['daily_success_combo'] == 3
    assert pet.played[-1][0] == 'gemini:放烟花'
    c.on_ide_state('tool')
    c.on_ide_state('error')
    now[0] += 181
    c.on_ide_state('tool')
    c.on_ide_state('error')
    c.on_ide_state('tool')
    c.on_ide_state('error')
    assert pet.played[-1][0] == 'gemini:用蓬松紫色猫尾拍打地面'
    assert c.store.data['daily_success_combo'] == 0
    now[0] += 200
    c.on_ide_state('think')
    now[0] += 46
    assert c.on_ide_state('idle')
    assert pet.played[-1][0] == 'gemini:超大伸懒腰'
    c.today = lambda: '2026-12-13'
    c.on_ide_state('success')
    assert c.store.data['daily_success_combo'] == 1
    c.reset_ide()
    c.on_ide_state('success')
    assert c.store.data['daily_success_combo'] == 1


def test_busy_reading_disabled_and_classic_are_safe(scene):
    c, pet, theme, now = scene
    theme._busy = lambda: True
    for state in ('error', 'tool', 'error'):
        c.on_ide_state(state)
    assert not pet.played and not pet.texts
    theme._busy = lambda: False
    pet.bubble = QWidget()
    pet.bubble.label = QLabel('用户正在阅读')
    pet.bubble.show()
    assert not c.perform(('happy',), '不要覆盖')
    pet.bubble.hide()
    now[0] += 16
    assert c.perform(('happy',))
    pet.actions = None
    pet.set_emotion = lambda value: pet.played.append(value)
    assert c.perform(('不存在的动作',))
    assert pet.played[-1] == 'relieved'
    pet.bubble.close()


def test_sources_dedup_reset_and_errors_are_independent(scene):
    c, pet, _theme, _now = scene
    c.on_ide_state('think', 'Antigravity')
    c.on_ide_state('edit', 'Codex')
    c.on_ide_state('success', 'Antigravity')
    c.on_ide_state('success', 'Codex')
    c.on_ide_state('success', 'Antigravity')
    assert c.store.data['daily_success_combo'] == 2
    c.reset_ide('Antigravity')
    c.on_ide_state('success', 'Codex')
    assert c.store.data['daily_success_combo'] == 2
    c.on_ide_state('error', 'Antigravity')
    c.on_ide_state('error', 'Codex')
    assert len(pet.played) == 1  # 首次报错可安慰；不把两端各一次误算为同端连续报错。
    assert not any('连踩两个' in text for text in pet.texts)


def test_codex_work_suppresses_music_and_peek(scene):
    c, pet, theme, now = scene
    theme.state, theme.codex_state = 'idle', 'edit'
    c.save(peek_enabled=True)
    pet.actions['gemini:悠闲哼歌'] = {}
    now[0] += 241
    c.on_media_snapshot({'media': {'available': True, 'playing': True, 'title': '测试'}})
    c.tick_music()
    assert not pet.played and not pet.texts
    assert not c.peek.eligible()


def test_wheel_favorites_themes_classic_and_busy(scene):
    from ui.action_wheel import ActionWheelPopup
    c, pet, theme, _now = scene
    theme.interactions = c
    theme.cfg.update(preset='crystal', opacity=58)
    controls = SimpleNamespace(theme=theme, pet=pet)
    wheel = ActionWheelPopup(controls)
    try:
        pet.actions['test:extra'] = {'title': '额外动作'}
        assert wheel.set_favorite('happy', False)
        assert wheel.set_favorite('test:extra', True)
        assert 'test:extra' in InteractionStore(c.store.path).data['favorite_actions']
        for preset in ('crystal', 'velvet', 'aurora', 'original'):
            theme.cfg['preset'] = preset
            wheel.open_at(pet.pos())
            assert wheel.isVisible()
        wheel.choose(wheel.keys.index('test:extra'))
        assert pet.played[-1][0] == 'test:extra'
        before = list(pet.played)
        theme._busy = lambda: True
        wheel.choose(0)
        assert pet.played == before
        theme._busy = lambda: False
        pet.actions = None
        pet.change_outfit = lambda name: pet.played.append(name)
        wheel.refresh()
        assert len(wheel.keys) == 4
        wheel.choose(0)
        assert pet.played[-1] == 'avatar_standing.png'
    finally:
        wheel.close()
        wheel.deleteLater()


def test_wheel_gesture_is_optional_and_does_not_consume_normal_left_drag(scene):
    from PyQt6.QtCore import QEvent, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent

    from ui.action_wheel import WheelGesture
    c, pet, theme, _now = scene
    theme.interactions = c
    calls = []
    controls = SimpleNamespace(theme=theme, pet=pet, open_wheel=calls.append)
    gesture = WheelGesture(controls)
    def event(button, modifiers=Qt.KeyboardModifier.NoModifier):
        return QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(10, 10), QPointF(110, 110),
                           button, button, modifiers)
    assert not gesture.eventFilter(pet, event(Qt.MouseButton.LeftButton))
    assert gesture.eventFilter(pet, event(Qt.MouseButton.MiddleButton))
    assert len(calls) == 1
    c.save(wheel_gesture='disabled')
    assert not gesture.eventFilter(pet, event(Qt.MouseButton.MiddleButton))
    c.save(wheel_gesture='shift_left')
    assert gesture.eventFilter(pet, event(Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier))


def test_music_snapshot_pause_stale_busy_and_ide_priority(scene):
    c, pet, theme, now = scene
    theme.state = 'idle'
    pet.actions['gemini:悠闲哼歌'] = {}
    pet.current_action_key = 'idle'
    def play(key, **kw):
        pet.current_action_key = key
        pet.played.append((key, kw))
        return True
    pet.play_action = play
    pet.set_action = lambda key: setattr(pet, 'current_action_key', key)
    pet.bubble = QWidget()
    pet.bubble.label = QLabel()
    def caption(text):
        pet.texts.append(text)
        pet.bubble.label.setText(text)
        pet.bubble.show()
    pet.show_critique = caption
    c.on_media_snapshot({'media': {'available': True, 'playing': True, 'title': '测试曲目'}})
    c.tick()
    assert pet.current_action_key == 'gemini:悠闲哼歌'
    assert len(pet.texts) == 1 and '测试曲目' in pet.texts[0]
    c.on_media_snapshot({'media': {'available': True, 'playing': False}})
    c.tick()
    now[0] += 5
    c.tick()
    assert pet.current_action_key != 'idle'
    now[0] += 1
    c.tick()
    assert pet.current_action_key == 'idle'
    now[0] += 20
    c.on_media_snapshot({'media': {'available': True, 'playing': True, 'title': '新曲'}})
    c.tick()
    theme.state = 'think'
    c.tick()
    assert c.music_action is None
    before = list(pet.played)
    theme.state = 'idle'
    theme._busy = lambda: True
    c.tick()
    assert pet.played == before
    theme._busy = lambda: False
    now[0] += 13
    c.tick()
    assert c.music_action is None
    pet.bubble.close()


def test_peek_defaults_geometry_timeout_and_disable_restore(scene):
    from PyQt6.QtCore import QPoint, QRect, QRectF

    from hakimi_interactions import PeekBehavior
    c, pet, theme, now = scene
    theme.state = 'idle'
    assert not c.store.data['peek_enabled']
    assert not c.peek.start()
    c.save(peek_enabled=True)
    pet.move(100, 100)
    origin = pet.pos()
    now[0] += 241
    assert c.peek.start()
    c.peek.timer.stop()
    now[0] += .5
    c.peek.tick()
    assert c.peek.phase == 'hold' and pet.pos() != origin
    now[0] += 3.6
    c.peek.tick()
    now[0] += .5
    c.peek.tick()
    assert not c.peek.active and pet.pos() == origin
    # 负坐标、多DPI使用逻辑矩形和真实身体范围，不硬编码屏幕分辨率。
    body = QRectF(30, 20, 100, 150)
    left = PeekBehavior.edge_position(QRect(-1920, 0, 1920, 1040), body, QPoint(-500, 200), True)
    assert left.x() + body.right() == -1920 + 45
    now[0] += 241
    assert c.peek.start()
    c.save(peek_enabled=False)
    c.peek.tick()
    assert not c.peek.active and pet.pos() == origin


def test_peek_click_does_not_count_five_clicks_and_drag_returns_to_native(scene):
    from PyQt6.QtCore import QEvent, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    c, pet, theme, now = scene
    theme.state = 'idle'
    c.save(peek_enabled=True)
    now[0] += 241
    assert c.peek.start()
    c.peek.timer.stop()
    pet._click_count = 4
    origin = pet.pos()
    def event(kind, x=110):
        return QMouseEvent(kind, QPointF(10, 10), QPointF(x, 110), Qt.MouseButton.LeftButton,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    assert c.peek.handle_event(event(QEvent.Type.MouseButtonPress))
    assert c.peek.handle_event(event(QEvent.Type.MouseButtonRelease))
    assert pet._click_count == 0 and not c.peek.active and pet.pos() == origin
    assert '偷偷看' in pet.texts[-1]
    now[0] += 241
    assert c.peek.start()
    c.peek.timer.stop()
    assert c.peek.handle_event(event(QEvent.Type.MouseButtonPress))
    assert not c.peek.handle_event(event(QEvent.Type.MouseMove, 160))
    assert not c.peek.active and c.peek.press is None and pet.pos() == origin


@pytest.mark.parametrize('condition', ['busy', 'hidden', 'locked', 'sleeping', 'reading', 'stroll'])
def test_peek_respects_user_and_physics_priority(scene, condition):
    from PyQt6.QtCore import Qt
    c, pet, theme, now = scene
    theme.state = 'idle'
    c.save(peek_enabled=True)
    now[0] += 241
    if condition == 'busy':
        theme._busy = lambda: True
    elif condition == 'hidden':
        pet.hide()
    elif condition == 'locked':
        pet.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
        pet.show()
    elif condition == 'sleeping':
        pet.feature_sleeping = True
        theme._busy = lambda: pet.feature_sleeping
    elif condition == 'reading':
        c.read_until = now[0] + 15
    elif condition == 'stroll':
        theme.controls._stroll_active = True
    assert not c.peek.start()


@pytest.mark.parametrize(('text', 'expected'), [('北京：小雪 -3℃，湿度80%', 'gemini:堆雪人'),
    ('上海：晴 35℃，体感38℃', 'gemini:摇扇纳凉'), ('广州：雷阵雨 24℃', 'gemini:嘟嘴吹泡泡特效'),
    ('查询失败：暂不可用', None), ('杭州：多云 18℃', None)])
def test_weather_context_uses_actual_temperature(text, expected):
    actions = InteractionCoordinator.weather_action_for(text)
    assert (actions[0] if actions else None) == expected


def test_balance_respects_scope_and_feed_sources_share_combo(scene):
    c, pet, _theme, now = scene
    pet.actions.update({k: {} for k in ('gemini:偷吃零食被抓住', 'gemini:扑克魔术')})
    buffs = []
    pet.apply_buff = lambda *args: buffs.append(args)
    quota = {'available': True, 'request_quota': {'selected_model': 'mine', 'models': [
        {'model': 'other', 'remaining': 100, 'total': 100}, {'model': 'mine', 'remaining': 1, 'total': 100}]}}
    assert c.balance_action_for(quota) == ('gemini:余额-数金皱眉',)
    quota['request_quota']['selected_model'] = 'unknown'
    assert not c.balance_action_for(quota)
    assert not c.balance_action_for({'available': False, 'total': 0})
    assert c.balance_action_for({'available': True, 'total': 0}) == ('gemini:余额-分文不剩',)
    assert c.balance_action_for({'available': True, 'total': float('nan')}) == ()
    c.record_feed('token')
    c.on_feature_result('feed:fish', {'events': [{'source': 'feeding'}]})
    assert c.record_feed('matcha')
    assert buffs == [('zoomie', 8.0)]
    c.record_feed('fish')
    assert len(buffs) == 1
    now[0] += 301
    c.record_feed('cake')
    assert c.feed_count == 1
    before = list(pet.played)
    c.save(feed_combo_enabled=False)
    c.record_feed('token')
    c.record_feed('token')
    assert pet.played == before


def test_manual_media_completion_and_ide_reconnect_do_not_repeat(scene):
    c, _pet, _theme, _now = scene
    c.on_feature_result('media:refresh', {'text': '{"available":true,"playing":true,"title":"缓存曲目"}\n歌词'})
    assert c.media['title'] == '缓存曲目'
    c.on_feature_result('media:refresh', {'text': '无法读取媒体'})
    c.on_ide_state('success')
    assert c.store.data['daily_success_combo'] == 0
    c.on_ide_state('tool')
    c.on_ide_state('success')
    assert c.store.data['daily_success_combo'] == 1


def test_peek_never_restores_over_external_task_target(scene):
    from PyQt6.QtCore import QPoint
    c, pet, theme, now = scene
    theme.state = 'idle'
    c.save(peek_enabled=True)
    now[0] += 241
    assert c.peek.start()
    c.peek.timer.stop()
    external_target = pet.pos() + QPoint(100, 60)
    pet.move(external_target)
    theme._busy = lambda: True
    c.peek.tick()
    assert not c.peek.active and pet.pos() == external_target
