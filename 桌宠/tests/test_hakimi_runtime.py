"""主题/IDE工作状态/悬停快捷条/右键互动小窗口离屏验证，不连接实际IDE。"""
import copy
from types import SimpleNamespace

from PyQt6.QtCore import QPoint, QPointF, QRect, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication

from hakimi_windows import composer_position, composer_snap_pct
from tests.test_original_extension import consume_startup_greeting
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_settings_layout import send_wheel
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414


def test_composer_mapping_negative_screen_and_invalid_values():
    body = {'visible': True, 'relLeft': .1, 'relTop': .8, 'relRight': .9, 'relBottom': .95}
    assert composer_position(body, QRect(-1280, 10, 1280, 720), 200, 180, 50) == (-740, 437)
    for field in ('relLeft', 'relTop', 'relRight', 'relBottom'):
        assert composer_position(dict(body, **{field: float('nan')}), QRect(), 200, 180, 50) is None
    assert composer_position(dict(body, visible=False), QRect(), 200, 180, 50) is None
    # 拖回输入框附近自动吸附并计算横向百分比
    client = QRect(0, 0, 1000, 800)
    assert composer_snap_pct(body, client, 200, 180, 400, 490) == 50
    assert composer_snap_pct(body, client, 200, 180, 400, 100) is None


def test_theme_ui_and_runtime_keep_requests_physics_and_settings(smart_runtime, monkeypatch, tmp_path):
    runtime = smart_runtime
    controller = runtime.controller
    theme = controller.theme_link
    consume_startup_greeting(runtime)
    runtime.pet.bubble.hide()
    runtime.pet.interaction_dialog.hide()
    theme.interactions.last_text = runtime.pet.bubble.label.text()
    theme.interactions.read_until = 0
    theme.timer.stop()
    runtime.pet.show()
    runtime.controller.smart.timer.stop()
    before = copy.deepcopy(controller.config_mgr.config)

    class Link:
        def __init__(self, port, receive, status):
            self.thread = SimpleNamespace(is_alive=lambda: True, join=lambda **kw: None)
            self.stopped = SimpleNamespace(is_set=lambda: False)
            self.calls = []
        def start(self):
            pass
        def send(self, *args):
            self.calls.append(args)
        def stop(self):
            pass

    monkeypatch.setattr('hakimi_runtime.ThemeLink', Link)
    monkeypatch.setattr('hakimi_runtime.foreground_ide', lambda: QRect(100, 100, 1000, 700))
    panel = runtime.window.theme_panel
    runtime.window.tabs.setCurrentIndex(runtime.window.theme_tab)
    assert runtime.window.tabs.currentWidget() is runtime.window.theme_scroll
    assert runtime.window.tabs.tabText(runtime.window.extension_tab) == '云端与模型'
    assert not panel.config['enabled']

    # 快捷条默认隐藏，鼠标悬停时显现，锁定穿透时隐藏。
    monkeypatch.setattr('hakimi_controls.QCursor.pos', lambda: QPoint(-10000, -10000))
    theme.controls.tick()
    assert not theme.controls.bar.isVisible()
    theme.controls.on_pet_enter()
    assert theme.controls.bar.isVisible()
    flags = runtime.pet.windowFlags()
    runtime.pet.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
    theme.controls.tick()
    assert not theme.controls.bar.isVisible()
    runtime.pet.setWindowFlags(flags)
    runtime.pet.show()
    theme.controls.on_pet_enter()
    assert theme.controls.bar.isVisible()
    theme.controls.on_pet_leave()
    assert theme.controls._hide_timer.isActive()
    theme.controls._hide_timer.stop()  # 模拟宽限期已结束，再检查真实全局鼠标区域。
    theme.controls._check_hide()
    assert not theme.controls.bar.isVisible()

    # IDE 状态徽章必须开启透明通道且空闲时隐藏。
    assert theme.badge.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    old_value = panel.opacity.value()
    send_wheel(panel.opacity)
    assert panel.opacity.value() == old_value
    old_preset = panel.preset.currentData()
    send_wheel(panel.preset)
    assert panel.preset.currentData() == old_preset
    panel.enabled.setChecked(True)
    runtime.window.save_and_apply()
    assert panel.store.load()['enabled']
    assert theme.link.calls
    theme._status(theme.generation, '已连接本地IDE；小七已接管角色')
    theme._event(theme.generation, 'cdp-status', {'connected': True})
    theme._event(theme.generation, 'composer-rect', {'visible': True, 'relLeft': .1,
                 'relTop': .8, 'relRight': .9, 'relBottom': .95})
    start = QPoint(runtime.pet.pos())
    theme.tick()
    assert theme.desktop_pos == start and runtime.pet.pos() != start
    # 空闲(idle)状态下不显示 IDE 徽章
    assert not theme.badge.isVisible()

    # 此处验证IDE动作，启动问候的20秒阅读保护另有专门测试。
    controller.features.user_text_until = 0
    theme.interactions.read_until = 0
    theme.interactions.last_text = runtime.pet.bubble.label.text()
    theme._event(theme.generation, 'work-state', {'state': 'think'})
    theme.tick()
    assert theme.badge.isVisible() and theme.badge.text() == 'Antigravity：思考中'
    assert not getattr(runtime.pet, '_thinking_active', False)
    assert not controller._is_analyzing
    if controller.client_mode == 'dynamic':
        assert runtime.pet.current_action_key == 'thinking' and runtime.pet._loop_override is False
        runtime.pet.set_request_thinking(True)
        theme._event(theme.generation, 'work-state', {'state': 'success'})
        theme.tick()
        assert runtime.pet.current_action_key == 'thinking'
        runtime.pet.set_request_thinking(False)
    runtime.pet.feature_motion_active = True
    moved = runtime.pet.pos() + QPoint(80, 60)
    runtime.pet.move(moved)
    theme.tick()
    assert runtime.pet.pos() == moved
    runtime.pet.feature_motion_active = False
    theme._status(theme.generation, '本地IDE暂不可用，正在重连')
    theme.disconnected_at -= 5
    theme.tick()
    assert runtime.pet.pos() == start and not theme.badge.isVisible()
    theme._event(theme.generation - 1, 'work-state', {'state': 'error'})
    assert theme.state == 'idle'
    assert controller.config_mgr.config == before
    assert runtime.pet.bubble.property('hakimi_capsule')
    assert runtime.pet.bubble.preset == theme.cfg['preset']
    theme._event(theme.generation, 'cdp-status', {'connected': True})
    theme._event(theme.generation, 'work-state', {'state': 'think'})
    theme.tick()
    theme._event(theme.generation, 'cdp-status', {'connected': False})
    theme.tick()
    assert theme.state == 'idle' and not theme.badge.isVisible()
    assert theme.rect is None and theme.owned_action is None
    runtime.window.resize(950, 850)
    runtime.window.show()
    runtime.window.tabs.setCurrentIndex(runtime.window.theme_tab)
    QApplication.instance().processEvents()
    runtime.window.grab().save(str(tmp_path / (controller.client_mode + '-主题设置.png')))
    disabled = dict(panel.config, enabled=False)
    panel.store.save(disabled)
    theme.apply(disabled)
    assert theme.desktop_pos is None


def test_quickbar_hover_tip_reattach_and_restored_xiaoqi_controls(smart_runtime, monkeypatch):
    runtime = smart_runtime
    controller = runtime.controller
    theme = controller.theme_link
    theme.timer.stop()
    runtime.controller.smart.timer.stop()
    runtime.pet.show()

    class Link:
        def __init__(self, port, receive, status):
            self.thread = SimpleNamespace(is_alive=lambda: True, join=lambda **kw: None)
            self.stopped = SimpleNamespace(is_set=lambda: False)
            self.calls = []
        def start(self):
            pass
        def send(self, *args):
            self.calls.append(args)
        def stop(self):
            pass

    monkeypatch.setattr('hakimi_runtime.ThemeLink', Link)
    monkeypatch.setattr('hakimi_runtime.foreground_ide', lambda: QRect(0, 0, 1200, 900))
    panel = runtime.window.theme_panel
    panel.enabled.setChecked(True)
    panel.perch.setChecked(True)
    panel.save_settings()
    theme._status(theme.generation, '已连接本地IDE；小七已接管角色')
    theme._event(theme.generation, 'cdp-status', {'connected': True})
    theme._event(theme.generation, 'composer-rect', {
        'visible': True, 'relLeft': .2, 'relTop': .85, 'relRight': .8, 'relBottom': .95
    })
    theme.tick()
    assert not theme.detached

    # 脱离停靠后再次点击快捷停靠应直接吸回输入框，而不是关闭开关
    theme.detached = True
    theme.controls.bar.show()
    theme.controls.bar._pending_tip_key = 'weather'
    theme.controls.bar._show_pending_tip()
    assert theme.controls.bar.hover_tip.isVisible()
    assert '天气' in theme.controls.bar.hover_tip.label.text()
    theme.controls.bar._hide_hover_tip()
    assert not theme.controls.bar.hover_tip.isVisible()

    theme.controls.activate('perch')
    assert not theme.detached and theme.cfg['perch']

    # 拖离再拖回输入框附近自动吸附回停靠区
    theme.detached = True
    snap_x, snap_y = composer_position(theme.rect, QRect(0, 0, 1200, 900), runtime.pet.width(), runtime.pet.height(), 70,
                                      anchor_y=theme.perch_view.anchor_y)
    press_g = QPointF(snap_x - 80, snap_y - 80)
    rel_g = QPointF(snap_x + 10, snap_y + 10)
    QApplication.sendEvent(runtime.pet, QMouseEvent(
        QMouseEvent.Type.MouseButtonPress, QPointF(10, 10), press_g,
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    runtime.pet.move(snap_x, snap_y)
    QApplication.sendEvent(runtime.pet, QMouseEvent(
        QMouseEvent.Type.MouseButtonRelease, QPointF(10, 10), rel_g,
        Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert not theme.detached and 60 <= theme.cfg['perch_pct'] <= 80

    # 验证右键整合面板完整还原额度/天气/用量/音乐/镜像/动作库/喂食/小睡/恢复/扩展设置
    theme.controls.open_xiaoqi()
    ctrl_panel = theme.controls.panel()
    page = ctrl_panel.xiaoqi_page
    expected = {'critique', 'reopen', 'qa', 'live', 'balance', 'weather', 'usage', 'media',
                'outfit', 'action_lib', 'feed_ext', 'mirror', 'desktop', 'stop_desktop',
                'tts', 'auto', 'perch', 'sleep', 'lock', 'rescue', 'settings', 'features', 'theme', 'quit'}
    assert expected.issubset(page.buttons)

    calls = []
    monkeypatch.setattr(controller.features, 'request', lambda cmd: calls.append(cmd))
    page.buttons['balance'].click()
    page.buttons['weather'].click()
    page.buttons['usage'].click()
    page.buttons['media'].click()
    page.buttons['sleep'].click()
    page.buttons['lock'].click()
    page.buttons['rescue'].click()
    assert calls == ['balance:refresh', 'weather:current', 'usage:report',
                     'media:refresh', 'tools:sleep', 'tools:toggle_input_lock', 'tools:rescue']

    shown = []
    monkeypatch.setattr(runtime.pet, 'show_critique', lambda msg, **kw: shown.append(msg))
    page._media_watch = True
    page._on_media_completed(('media:refresh', 1, {
        'status': {'media': {'available': True, 'title': '星光序曲', 'artist': '小七'}},
        'text': '{"ok":true}\n星光落在键盘上',
    }, None))
    assert shown and '星光序曲' in shown[-1] and '星光落在键盘上' in shown[-1]

    before_mirror = bool(getattr(runtime.pet, 'manual_mirrored', False))
    page.buttons['mirror'].click()
    assert bool(getattr(runtime.pet, 'manual_mirrored', False)) is (not before_mirror)
    page.buttons['mirror'].click()
    assert bool(getattr(runtime.pet, 'manual_mirrored', False)) is before_mirror
    ctrl_panel.hide()


def test_new_interactions_keep_existing_stores_and_use_real_completion(smart_runtime, monkeypatch, tmp_path):
    from tests.test_original_extension import consume_startup_greeting

    runtime = smart_runtime
    consume_startup_greeting(runtime)
    theme, controller = runtime.controller.theme_link, runtime.controller
    theme.timer.stop()
    controller.smart.timer.stop()
    controller.features.timer.stop()
    runtime.pet.show()
    runtime.pet.bubble.hide()
    runtime.pet.interaction_dialog.hide()
    theme_before = theme.panel.store.load()
    features_before = controller.features.panel.store.load()
    theme.controls.open_xiaoqi()
    page = theme.controls.window.xiaoqi_page
    for key in ('milestone_enabled', 'music_enabled', 'context_enabled', 'feed_combo_enabled', 'peek_enabled'):
        before = theme.interactions.store.data[key]
        page.buttons[key].click()
        assert theme.interactions.store.data[key] is (not before)
        page.buttons[key].click()
    assert theme.panel.store.load() == theme_before
    assert controller.features.panel.store.load() == features_before
    calls = []
    monkeypatch.setattr(theme.interactions, 'on_feature_result', lambda *args: calls.append(args))
    data = {'text': '当前模型剩余50次', 'status': {'balance': {'available': True, 'total': 50}}}
    controller.features._complete(('balance:refresh', controller.features.generation, data, None))
    assert calls == [('balance:refresh', data)]
    controller.features._complete(('balance:refresh', controller.features.generation - 1, data, None))
    assert len(calls) == 1
    assert runtime.pet.bubble._full_text == data['text']
    theme.controls.open_wheel(runtime.pet.pos())
    wheel = theme.controls.wheel
    QApplication.processEvents()
    assert wheel.isVisible() and len(wheel.keys) in (4, 6)
    image = wheel.grab().toImage()
    assert image.pixelColor(3, wheel.height() // 2).alpha() > 0
    assert image.pixelColor(0, 0).alpha() == 0
    wheel.grab().save(str(tmp_path / (controller.client_mode + '-动作轮盘.png')))
    theme.controls.window.xiaoqi_page.scroll.verticalScrollBar().setValue(10000)
    theme.controls.open_xiaoqi()
    QApplication.processEvents()
    theme.controls.window.grab().save(str(tmp_path / (controller.client_mode + '-互动开关.png')))
    wheel.hide()
    theme.controls.window.hide()
