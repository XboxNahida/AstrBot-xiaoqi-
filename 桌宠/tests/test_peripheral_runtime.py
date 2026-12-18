"""外设后台/UI离屏测试，全部使用假设备和假模型。"""
import copy
import threading
import time

import pytest
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from tests.test_original_extension import consume_startup_greeting
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_settings_layout import send_wheel
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414

APP = QApplication.instance() or QApplication(['peripheral-tests'])


@pytest.mark.parametrize('origin, pet_rect, width', [
    (0, (500, 500, 200, 250), 220), (0, (0, 500, 200, 250), 220),
    (0, (600, 500, 200, 250), 220), (0, (300, 0, 200, 250), 220),
    (0, (300, 500, 200, 250), 650), (-800, (-500, 500, 200, 250), 220),
    (0, (0, 500, 200, 250), 650),
])
def test_status_stack_avoids_pet_bar_and_screen_edges(origin, pet_rect, width):
    from PyQt6.QtCore import QRect, QSize

    from hakimi_controls import companion_stack_positions
    area, body = QRect(origin, 0, 800, 800), QRect(*pet_rect)
    size, bar_size = QSize(width, 62), QSize(218, 30)
    position, bar_position = companion_stack_positions(body, area, size, bar_size)
    group, bar = QRect(position, size), QRect(bar_position, bar_size)
    assert area.contains(group)
    assert area.contains(bar)
    assert not group.intersects(body)
    assert not group.intersects(bar)
    assert not bar.intersects(body)
    assert group.bottom() + 6 <= bar.top()
    assert abs(group.center().x() - bar.center().x()) <= 1


def wait_until(check, seconds=3):
    deadline = time.monotonic() + seconds
    while not check() and time.monotonic() < deadline:
        QTest.qWait(10)
    assert check()


def test_settings_rules_save_wheel_and_layout(original_config, tmp_path):
    from companion_config import SettingsStore
    from ui.original_settings import ExtendedSettingsWindow
    window = ExtendedSettingsWindow(store=SettingsStore(tmp_path / 'extension.json'))
    try:
        window.resize(520, 560)
        window.tabs.setCurrentIndex(window.peripheral_tab)
        window.show()
        APP.processEvents()
        panel = window.peripheral_panel
        original_rule_count = len(panel.rules)
        from peripheral_config import DEVICE_ID
        panel.device_name.setText('我的鼠标')
        panel.display_enabled.setChecked(False)
        enabled, mode, text = panel.charge_editors['started']
        enabled.setChecked(False)
        mode.setCurrentIndex(mode.findData('model'))
        text.setPlainText('开始充电提示')
        send_wheel(mode)
        assert mode.currentData() == 'model'
        panel.add_rule()
        panel.threshold.setValue(5)
        panel.mode.setCurrentIndex(panel.mode.findData('model'))
        panel.text.setPlainText('{device}只剩{battery}%，快充电。')
        before = (panel.threshold.value(), panel.mode.currentData())
        send_wheel(panel.threshold)
        send_wheel(panel.mode)
        assert (panel.threshold.value(), panel.mode.currentData()) == before
        window.save_and_apply()
        cfg = panel.store.load()
        assert len(cfg['rules']) == original_rule_count + 1
        assert cfg['rules'][-1]['threshold'] == 5 and cfg['rules'][-1]['mode'] == 'model'
        assert not cfg['display'][DEVICE_ID]
        assert cfg['names'][DEVICE_ID] == '我的鼠标'
        assert cfg['charge_events'][DEVICE_ID]['started'] == {
            'enabled': False, 'mode': 'model', 'text': '开始充电提示'}
        assert window.tabs.tabText(window.extension_tab) == '云端与模型'
        assert window.extension_tab == window.tabs.count() - 1
        assert panel.minimumSizeHint().width() <= window.peripheral_scroll.viewport().width()
        window.grab().save(str(tmp_path / '外设设置.png'))
        panel.remove_rule()
        window.save_and_apply()
        assert len(panel.store.load()['rules']) == original_rule_count
    finally:
        window.hide()
        window.deleteLater()
        APP.processEvents()


def test_battery_below_agents_hover_only_follow_and_passthrough(smart_runtime, monkeypatch, tmp_path):
    from PyQt6.QtCore import QEvent, Qt

    from peripheral_config import DEVICE_ID
    p = prepare(smart_runtime, monkeypatch)
    pet, theme = smart_runtime.pet, smart_runtime.controller.theme_link
    theme.codex_monitor.close()
    theme.codex_state = 'read'
    pet.show()
    pet.bubble.hide()
    pet.interaction_dialog.hide()
    row = {'device': DEVICE_ID, 'available': True, 'battery': 83, 'charging': False, 'full': False, 'updated': time.time()}
    cfg = copy.deepcopy(p.cfg)
    cfg['names'][DEVICE_ID] = '桌面鼠标'
    p.apply(cfg)
    p._sample(row)
    theme.tick()
    battery = theme.peripheral_badge
    assert theme.badge.isVisible() and not battery.isVisible()
    theme.controls.on_pet_enter()
    theme.tick()
    assert battery.isVisible() and '83%' in battery.text() and '桌面鼠标' in battery.text()
    assert battery is not theme.badge and battery.parent() is None
    assert battery.y() >= theme.badge.y() + theme.badge.height() + 6
    from pet_features.motion_bounds import BodyBounds
    visible_body = BodyBounds().rect(pet).toAlignedRect().translated(pet.pos())
    assert not theme.badge.frameGeometry().intersects(visible_body)
    assert not battery.frameGeometry().intersects(visible_body)
    assert not theme.badge.frameGeometry().intersects(theme.controls.bar.frameGeometry())
    assert not battery.frameGeometry().intersects(theme.controls.bar.frameGeometry())
    assert '83%' not in theme.badge.text()
    assert battery.windowFlags() & Qt.WindowType.WindowTransparentForInput
    old = battery.pos()
    pet.move(pet.x() + 30, pet.y() - 40)
    theme.tick()
    assert battery.pos() != old
    battery.grab().save(str(tmp_path / '悬停电量.png'))
    theme.controls.on_pet_leave()
    theme.controls._hide_timer.stop()
    theme.controls._check_hide()
    assert not battery.isVisible() and theme.badge.isVisible()
    theme.controls.on_pet_enter()
    theme.codex_state = 'idle'
    theme.tick()
    assert battery.isVisible() and not theme.badge.isVisible()  # 没有Agent状态也展示。
    p._sample(dict(row, battery=None, charging=True))
    theme.tick()
    assert '充电中' in battery.text() and '上次83%' in battery.text()
    p._sample(dict(row, available=False))
    theme.tick()
    assert not battery.isVisible() and not theme.badge.isVisible()
    p._sample(row)
    cfg = copy.deepcopy(p.cfg)
    cfg['display'][DEVICE_ID] = False
    p.apply(cfg)
    p._sample(row)
    theme.tick()
    assert not battery.isVisible()
    cfg['display'][DEVICE_ID] = True
    p.apply(cfg)
    p._sample(row)
    pet.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
    pet.show()
    theme.tick()
    assert not battery.isVisible()
    pet.setWindowFlag(Qt.WindowType.WindowTransparentForInput, False)
    pet.show()
    theme.controls.on_pet_enter()
    theme.tick()
    assert battery.isVisible()
    area = pet.screen().availableGeometry()
    pet.move(pet.x(), area.bottom() - pet.height() + 30)
    theme.codex_state = 'read'
    theme.tick()
    visible_body = BodyBounds().rect(pet).toAlignedRect().translated(pet.pos())
    assert theme.controls.bar.frameGeometry().bottom() < visible_body.top()
    assert battery.frameGeometry().bottom() + 6 <= theme.controls.bar.y()
    assert not theme.badge.frameGeometry().intersects(visible_body)
    assert not battery.frameGeometry().intersects(visible_body)
    from PyQt6.QtGui import QColor, QImage, QPainter
    APP.processEvents()  # 让新设备行的Qt布局/子控件显示事件完成，再获取合成图。
    assert battery.device_labels[0][0].isVisible() and battery.width() > 80
    assert battery.frameGeometry().bottom() + 6 <= theme.controls.bar.y()
    widgets = (pet, theme.badge, battery, theme.controls.bar)
    bounds = pet.frameGeometry()
    for widget in widgets[1:]:
        bounds = bounds.united(widget.frameGeometry())
    canvas = QImage(bounds.size(), QImage.Format.Format_ARGB32)
    canvas.fill(QColor('#181818'))
    painter = QPainter(canvas)
    for widget in widgets:
        painter.drawPixmap(widget.pos() - bounds.topLeft(), widget.grab())
    painter.end()
    canvas.save(str(tmp_path / '屏幕底部整组避让-离屏合成.png'))
    theme.cfg['enabled'] = theme.online = theme.cdp = True
    theme.state = 'tool'
    theme._ide_visuals()
    APP.processEvents()
    assert 'Antigravity' in theme.badge.text() and 'Codex' in theme.badge.text()
    visible_body = BodyBounds().rect(pet).toAlignedRect().translated(pet.pos())
    assert not theme.badge.frameGeometry().intersects(visible_body)
    assert not battery.frameGeometry().intersects(visible_body)
    assert battery.frameGeometry().bottom() + 6 <= theme.controls.bar.y()
    assert theme.controls.bar.frameGeometry().bottom() < visible_body.top()
    theme.badge.grab().save(str(tmp_path / '双Agent状态.png'))
    cfg = copy.deepcopy(p.cfg)
    cfg['display'][DEVICE_ID] = False
    p.apply(cfg)
    theme._ide_visuals()
    assert not battery.isVisible() and theme.badge.isVisible()
    assert not theme.badge.frameGeometry().intersects(visible_body)
    assert theme.badge.frameGeometry().bottom() + 6 <= theme.controls.bar.y()
    pet.hide()
    APP.sendEvent(pet, QEvent(QEvent.Type.Hide))
    theme.tick()
    assert not battery.isVisible()


def test_three_devices_single_line_names_elided_without_overlap(tmp_path):
    from hakimi_runtime import PeripheralStatusBadge
    badge = PeripheralStatusBadge()
    try:
        badge.set_devices([('很长的设备名称' * 5, '充电中 · 上次83%'), ('另一只鼠标', '65%'),
                           ('耳机', '70%'), ('第四个设备不应显示', '80%')])
        badge.show()
        APP.processEvents()
        name1, status1 = badge.device_labels[0]
        name2, status2 = badge.device_labels[1]
        assert len(badge.device_labels) == 3
        assert '第四个设备' not in badge.text()
        assert '\n' not in badge.text()
        assert '…' in name1.text() and name1.toolTip() == '很长的设备名称' * 5
        assert name1.height() == name2.height()
        assert name1.mapToGlobal(name1.rect().topLeft()).y() == name2.mapToGlobal(name2.rect().topLeft()).y()
        assert name1.geometry().right() + 6 <= status1.geometry().left()
        assert status1.mapToGlobal(status1.rect().topRight()).x() + 12 <= name2.mapToGlobal(
            name2.rect().topLeft()).x()
        assert name2.geometry().right() + 6 <= status2.geometry().left()
        badge.grab().save(str(tmp_path / '多设备排版.png'))
    finally:
        badge.close()
        badge.deleteLater()


def test_visible_battery_refresh_has_final_size_without_waiting_for_timer():
    from hakimi_runtime import PeripheralStatusBadge
    badge = PeripheralStatusBadge()
    try:
        badge.set_devices([('鼠标', '83%')])
        badge.show()
        APP.processEvents()
        badge.set_devices([('我的鼠标', '充电中 · 上次83%')])
        assert badge.device_labels[0][0].isVisible()
        assert badge.width() > 100 and badge.height() > 20
    finally:
        badge.close()
        badge.deleteLater()


def test_worker_fake_device_releases_on_disable_and_close(tmp_path):
    from peripheral_runtime import PeripheralMonitor
    made = []
    class Reader:
        def __init__(self):
            self.closed = False
            made.append(self)
        def read(self):
            time.sleep(.01)
            return bytes.fromhex('0330400153')
        def close(self):
            self.closed = True
    monitor = PeripheralMonitor(reader_factory=Reader)
    rows = []
    monitor.updated.connect(rows.append)
    try:
        monitor.set_enabled(True)
        wait_until(lambda: any(r.get('battery') == 83 for r in rows))
        monitor.set_enabled(False)
        wait_until(lambda: made and made[-1].closed)
        monitor.set_enabled(True)
        wait_until(lambda: len(made) == 2)
    finally:
        monitor.close()
    assert not monitor.thread.is_alive() and all(r.closed for r in made)


def prepare(runtime, monkeypatch):
    consume_startup_greeting(runtime)
    runtime.controller.smart.timer.stop()
    runtime.controller.theme_link.timer.stop()
    p = runtime.controller.peripherals
    p.timer.stop()
    # 手工样本测试先失效后台epoch，避免排队的初始化/离线信号污染手工快照。
    for monitor in p.monitors.values():
        monitor.set_enabled(False)
        monitor.close()
    monkeypatch.setattr(p, 'blocked', lambda: False)
    return p


def test_charge_edges_initial_full_reconnect_and_stale(smart_runtime, monkeypatch):
    from peripheral_config import DEVICE_ID
    p = prepare(smart_runtime, monkeypatch)
    shown = []
    monkeypatch.setattr(smart_runtime.pet, 'show_critique', shown.append)
    def sample(charging, **extra):
        p._sample(dict(device=DEVICE_ID, available=True, battery=83, charging=charging,
                       full=False, updated=time.time(), **extra))
        p.tick()
    sample(False)
    assert not shown
    sample(True)
    sample(True)
    assert len(shown) == 1 and '开始充电' in shown[-1]
    row = dict(p.snapshots[DEVICE_ID], full=True, battery=100)
    p._sample(row)
    p.tick()
    assert len(shown) == 1
    sample(False)
    assert len(shown) == 2 and '剩余电量' in shown[-1] and '83%' in shown[-1]
    p._sample(dict(row, available=False))
    sample(True)
    assert len(shown) == 2  # 断连后只重建基线。
    p._sample(dict(row, updated=time.time() - 25))
    sample(False)
    assert len(shown) == 2  # 休眠长间隔不推断拔插。
    cfg = copy.deepcopy(p.cfg)
    cfg['charge_events'][DEVICE_ID]['started']['enabled'] = False
    p.apply(cfg)
    sample(False)
    sample(True)
    assert len(shown) == 2


def test_charge_pending_replaced_and_model_late_discarded(smart_runtime, monkeypatch):
    from peripheral_config import DEVICE_ID
    p = prepare(smart_runtime, monkeypatch)
    shown = []
    monkeypatch.setattr(smart_runtime.pet, 'show_critique', shown.append)
    row = {'device': DEVICE_ID, 'available': True, 'battery': 83, 'charging': False, 'full': False, 'updated': time.time()}
    cfg = copy.deepcopy(p.cfg)
    cfg['charge_events'][DEVICE_ID]['started']['mode'] = 'model'
    p.apply(cfg)
    entered, release = threading.Event(), threading.Event()
    def slow(*args):
        entered.set()
        release.wait(3)
        return '旧充电提醒'
    monkeypatch.setattr(smart_runtime.bridge, '_transport', slow)
    p._sample(row)
    p._sample(dict(row, charging=True))
    p.tick()
    assert entered.wait(1)
    p._sample(row)
    p._sample(dict(row, charging=True))  # 回到同状态也不能显示旧轮结果。
    release.set()
    wait_until(lambda: not p.busy)
    assert '旧充电提醒' not in shown
    monkeypatch.setattr(p, 'blocked', lambda: True)
    p._sample(row)
    p.tick()
    assert not shown
    monkeypatch.setattr(p, 'blocked', lambda: False)
    p.tick()
    assert len(shown) == 1 and '剩余电量' in shown[-1]


@pytest.mark.parametrize('mode', ['local', 'model'])
def test_unplug_reports_current_battery_and_waits_for_valid_sample(smart_runtime, monkeypatch, mode):
    from peripheral_config import DEVICE_ID
    p = prepare(smart_runtime, monkeypatch)
    cfg = copy.deepcopy(p.cfg)
    cfg['charge_events'][DEVICE_ID]['stopped'].update(mode=mode, text='鼠标已停止充电。')
    p.apply(cfg)
    prompts, shown = [], []
    monkeypatch.setattr(smart_runtime.pet, 'show_critique', shown.append)
    def model(prompt, *args):
        prompts.append(prompt)
        return '收到，鼠标停止充电啦。'
    monkeypatch.setattr(smart_runtime.bridge, '_transport', model)
    row = {'device': DEVICE_ID, 'available': True, 'battery': None, 'charging': True,
           'full': False, 'updated': time.time()}
    p._sample(row)
    p._sample(dict(row, charging=False))
    p.tick()
    assert not shown and not prompts
    p._sample(dict(row, charging=False, battery=81))
    p.tick()
    if mode == 'model':
        wait_until(lambda: not p.busy)
        assert len(prompts) == 1 and '81%' in prompts[0] and '不催促充电' in prompts[0]
    assert len(shown) == 1 and '81%' in shown[0]


def test_local_and_model_reminder_failure_no_repeat(smart_runtime, monkeypatch):
    from peripheral_config import DEVICE_ID
    runtime = smart_runtime
    p = prepare(runtime, monkeypatch)
    shown = []
    monkeypatch.setattr(runtime.pet, 'show_critique', shown.append)
    row = {'device': DEVICE_ID, 'available': True, 'battery': 19, 'charging': False, 'full': False, 'updated': time.time()}
    p._sample(row)
    p.tick()
    p.tick()
    assert len(shown) == 1 and '19%' in shown[0]
    cfg = copy.deepcopy(p.cfg)
    cfg['rules'][1]['mode'] = 'model'
    p.apply(cfg)
    calls = []
    def fail(prompt, config, system, image=None):
        calls.append((prompt, image))
        raise ValueError('模拟请求失败')
    monkeypatch.setattr(runtime.bridge, '_transport', fail)
    p._sample(dict(row, battery=9))
    p.tick()
    wait_until(lambda: not p.busy)
    assert len(calls) == 1 and calls[0][1] is None
    assert len(shown) == 2 and '9%' in shown[-1]
    p.tick()
    assert len(calls) == 1
    assert not runtime.controller._is_analyzing


def test_late_model_result_ignored_on_settings_change(smart_runtime, monkeypatch):
    from peripheral_config import DEVICE_ID
    runtime = smart_runtime
    p = prepare(runtime, monkeypatch)
    cfg = copy.deepcopy(p.cfg)
    cfg['rules'][0]['mode'] = 'model'
    p.apply(cfg)
    entered, release = threading.Event(), threading.Event()
    def slow(*args, **kwargs):
        entered.set()
        release.wait(3)
        return '旧提醒'
    monkeypatch.setattr(runtime.bridge, '_transport', slow)
    shown = []
    monkeypatch.setattr(runtime.pet, 'show_critique', shown.append)
    p._sample({'device': DEVICE_ID, 'available': True, 'battery': 19, 'charging': False, 'full': False, 'updated': time.time()})
    p.tick()
    assert entered.wait(1)
    cfg['enabled'] = False
    p.apply(cfg)
    release.set()
    wait_until(lambda: not p.busy)
    assert not shown and not runtime.controller._is_analyzing
    p.close()
    p.close()


def test_model_result_waits_for_user_request_and_never_clears_its_busy(smart_runtime, monkeypatch):
    from peripheral_config import DEVICE_ID
    runtime = smart_runtime
    p = prepare(runtime, monkeypatch)
    cfg = copy.deepcopy(p.cfg)
    cfg['rules'][0]['mode'] = 'model'
    p.apply(cfg)
    entered, release = threading.Event(), threading.Event()
    def slow(*args):
        entered.set()
        release.wait(3)
        return '请给鼠标充电喵'
    monkeypatch.setattr(runtime.bridge, '_transport', slow)
    shown = []
    monkeypatch.setattr(runtime.pet, 'show_critique', shown.append)
    p._sample({'device': DEVICE_ID, 'available': True, 'battery': 19, 'charging': False, 'full': False, 'updated': time.time()})
    p.tick()
    assert entered.wait(1)
    assert not runtime.controller._is_analyzing
    runtime.controller._is_analyzing = True
    monkeypatch.setattr(p, 'blocked', lambda: runtime.controller._is_analyzing)
    release.set()
    wait_until(lambda: not p.busy)
    assert runtime.controller._is_analyzing and not shown
    runtime.controller._is_analyzing = False
    p.tick()
    assert shown == ['请给鼠标充电喵'], (p.snapshots, p._model_result, p.generation)


def test_charging_discards_pending_model_reminder(smart_runtime, monkeypatch):
    from peripheral_config import DEVICE_ID
    runtime = smart_runtime
    p = prepare(runtime, monkeypatch)
    p._model_result = (p.generation, '过时提醒', DEVICE_ID, 20)
    p._sample({'device': DEVICE_ID, 'available': True, 'battery': None, 'charging': True,
               'full': False, 'updated': time.time()})
    shown = []
    monkeypatch.setattr(runtime.pet, 'show_critique', shown.append)
    p.tick()
    assert not shown and p._model_result is None
def test_stopped_charge_text_replaces_outdated_model_percentage():
    from peripheral_runtime import PeripheralRuntime
    assert PeripheralRuntime._remaining_text('剩余80％，够用啦。', {'battery': 81}) == '剩余81%，够用啦。'
