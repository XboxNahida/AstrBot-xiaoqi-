"""键盘与耳机协议、离线回退及三设备迁移，不访问真实硬件。"""
import copy
import ctypes as c
import json
from ctypes import wintypes as w
from types import SimpleNamespace

import pytest
from PyQt6.QtTest import QTest

from peripheral_config import (
    DEVICE_ID,
    HEADSET_ID,
    KEYBOARD_ID,
    AlertPolicy,
    PeripheralStore,
)
from peripheral_devices import (
    WindowsHeadsetReader,
    WindowsKeyboardReader,
    keyboard_report,
    matches_headset,
    parse_bluetooth_battery,
    parse_keyboard_frame,
)
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414

FRAME = bytes.fromhex('13 4A 01 00 02 64 01 00 00 00 00 00 00 00 00 00 00 00 00 C5')


def changed(**values):
    frame = bytearray(FRAME)
    for key, value in values.items():
        frame[int(key)] = value
    frame[-1] = sum(frame[:-1]) & 0xff
    return bytes(frame)


def test_keyboard_exact_query_and_user_sample():
    assert keyboard_report() == bytes.fromhex('13 4A' + ' 00' * 17 + ' 5D')
    assert parse_keyboard_frame(FRAME)['battery'] == 100
    assert not parse_keyboard_frame(FRAME)['charging']
    assert parse_keyboard_frame(changed(**{'6': 0x10}))['full']
    assert parse_keyboard_frame(changed(**{'5': 49, '6': 0x10}))['charging']
    assert parse_keyboard_frame(changed(**{'1': 0xca}))['battery'] == 100


@pytest.mark.parametrize('frame', [FRAME[:-1], FRAME + b'\x00', bytes(20),
    changed(**{'0': 0}), changed(**{'1': 0x49}), changed(**{'5': 0}), changed(**{'5': 101}),
    FRAME[:-1] + b'\x00'])
def test_keyboard_invalid_report_is_ignored(frame):
    assert parse_keyboard_frame(frame) is None


def test_keyboard_collection_is_strict_and_write_timeout_cancels_before_free():
    reader = WindowsKeyboardReader.__new__(WindowsKeyboardReader)
    caps = SimpleNamespace(page=0xff02, usage=2, input=20, output=20)
    assert reader._matches_caps(caps)
    for key, value in [('page', 1), ('usage', 6), ('input', 8), ('output', 0)]:
        wrong = copy.copy(caps)
        setattr(wrong, key, value)
        assert not reader._matches_caps(wrong)
    calls = []
    reader.handle = 123
    def write(handle, buf, size, count, over):
        assert c.string_at(buf, size) == keyboard_report()
        c.set_last_error(997)
        return False
    reader.kernel = SimpleNamespace(CreateEventW=lambda *a: 456, WriteFile=write,
        WaitForSingleObject=lambda *a: 258, CancelIoEx=lambda *a: calls.append('cancel'),
        GetOverlappedResult=lambda *a: calls.append(('wait', a[-1])),
        CloseHandle=lambda handle: calls.append(('close', handle)))
    assert reader._write_query() is False
    assert calls == ['cancel', ('wait', True), ('close', 456)]


def test_keyboard_write_then_read_uses_native_overlapped_without_keyboard_input(monkeypatch):
    reader = WindowsKeyboardReader.__new__(WindowsKeyboardReader)
    reader.handle = 123
    queries = []
    monkeypatch.setattr(reader, '_write_query', lambda: queries.append(True) or True)
    def complete(handle, buf, size, count, over):
        assert size == 20
        c.memmove(buf, FRAME, 20)
        c.cast(count, c.POINTER(w.DWORD))[0] = 20
        return True
    reader.kernel = SimpleNamespace(CreateEventW=lambda *a: 456, ReadFile=complete, CloseHandle=lambda *a: None)
    assert reader.read()['battery'] == 100 and queries == [True]


def test_bluetooth_node_and_byte_property_are_exact():
    instance = 'BTHENUM\\{0000111E-0000-1000-8000-00805F9B34FB}\\50C0F0BB02E4'
    assert matches_headset(instance, '')
    assert matches_headset(instance.replace('50C0F0BB02E4', 'other'), 'K02S PRO Hands-Free AG')
    assert not matches_headset(instance.replace('0000111E', '0000110B'), 'K02S PRO')
    assert not matches_headset(instance.replace('50C0F0BB02E4', 'other'), '其他耳机')
    assert parse_bluetooth_battery(3, bytes([100])) == {
        'battery': 100, 'charging': None, 'full': False, 'charging_supported': False}
    assert parse_bluetooth_battery(3, bytes([0]))['battery'] == 0
    for kind, data in [(7, b'\x64'), (3, b'\x65'), (3, b''), (3, b'\x64\x00')]:
        assert parse_bluetooth_battery(kind, data) is None


def test_bluetooth_disconnected_returns_none_and_always_frees_list():
    reader = WindowsHeadsetReader.__new__(WindowsHeadsetReader)
    freed = []
    reader.setup = SimpleNamespace(SetupDiGetClassDevsW=lambda *a: 123,
        SetupDiEnumDeviceInfo=lambda *a: False,
        SetupDiDestroyDeviceInfoList=lambda handle: freed.append(handle))
    assert reader.read() is None and freed == [123]


def test_bluetooth_started_cached_node_cannot_report_disconnected_headset(monkeypatch):
    reader = WindowsHeadsetReader.__new__(WindowsHeadsetReader)
    freed, properties = [], []
    reader.setup = SimpleNamespace(SetupDiGetClassDevsW=lambda *a: 123,
        SetupDiEnumDeviceInfo=lambda handle, index, info: index == 0,
        SetupDiGetDeviceInstanceIdW=lambda handle, info, value, *args:
            setattr(value, 'value', 'BTHENUM\\{0000111E-0000-1000-8000-00805F9B34FB}\\50C0F0BB02E4') or True,
        SetupDiGetDevicePropertyW=lambda *a: properties.append(True),
        SetupDiDestroyDeviceInfoList=lambda handle: freed.append(handle))
    monkeypatch.setattr(reader, '_name', lambda *a: 'K02S PRO Hands-Free AG')
    monkeypatch.setattr(reader, '_is_online', lambda info: True)
    monkeypatch.setattr(reader, '_connected_headsets', lambda: set(), raising=False)
    assert reader.read() is None
    assert not properties, 'PnP节点即使启动且有旧电量，蓝牙未连接也不能显示'
    assert freed == [123]


@pytest.mark.parametrize('connected, expected', [(False, set()), (True, {'50C0F0BB02E4'})])
def test_native_bluetooth_queries_connection_without_inquiry_and_closes(connected, expected):
    from peripheral_devices import _BluetoothInfo, _BluetoothSearch
    reader = WindowsHeadsetReader.__new__(WindowsHeadsetReader)
    closed = []
    def first(search_ptr, info_ptr):
        search = c.cast(search_ptr, c.POINTER(_BluetoothSearch)).contents
        assert search.connected and not search.inquiry
        assert not search.authenticated and not search.remembered and not search.unknown
        info = c.cast(info_ptr, c.POINTER(_BluetoothInfo)).contents
        info.connected, info.address, info.name = connected, 0x50c0f0bb02e4, 'K02S PRO'
        return 123
    reader.bluetooth = SimpleNamespace(BluetoothFindFirstDevice=first,
        BluetoothFindNextDevice=lambda *a: False,
        BluetoothFindDeviceClose=closed.append)
    assert reader._connected_headsets() == expected
    assert closed == [123]


@pytest.mark.parametrize('flags, code, expected', [(8, 0, True), (0, 0, False), (0x408, 0, False), (8, 13, False)])
def test_bluetooth_cached_battery_is_rejected_if_node_not_started(flags, code, expected):
    reader = WindowsHeadsetReader.__new__(WindowsHeadsetReader)
    def state(status, problem, instance, options):
        c.cast(status, c.POINTER(w.DWORD))[0] = flags
        return code
    reader.cfgmgr = SimpleNamespace(CM_Get_DevNode_Status=state)
    assert reader._is_online(SimpleNamespace(DevInst=123)) is expected


def test_existing_mouse_data_migrates_without_resetting_user_choices(tmp_path):
    store = PeripheralStore(tmp_path / 'cfg.json')
    old = store.defaults()
    for group in ('devices', 'display', 'names', 'charge_events'):
        old[group] = {k: v for k, v in old[group].items() if k == DEVICE_ID}
    old['rules'] = [r for r in old['rules'] if r['device'] == DEVICE_ID]
    old['names'][DEVICE_ID] = '我的鼠标'
    old['display'][DEVICE_ID] = False
    old['rules'][0]['mode'] = 'model'
    store.path.write_text(json.dumps(old), encoding='utf-8')
    result = store.load()
    assert result['names'][DEVICE_ID] == '我的鼠标' and not result['display'][DEVICE_ID]
    assert result['rules'][:2] == old['rules']
    for key in (KEYBOARD_ID, HEADSET_ID):
        assert result['devices'][key] and result['display'][key]
        assert any(r['device'] == key for r in result['rules'])
    assert HEADSET_ID not in result['charge_events']
    assert json.loads(store.path.read_text(encoding='utf-8')) == old
    store.save(result)
    result['rules'] = [r for r in result['rules'] if r['device'] != KEYBOARD_ID]
    store.save(result)
    assert store.load() == result  # 用户删除规则后不再自动补回。


def test_keyboard_headset_low_battery_rules_are_independent(tmp_path):
    policy = AlertPolicy(tmp_path / 'state.json')
    cfg = PeripheralStore.defaults()
    for device in (KEYBOARD_ID, HEADSET_ID):
        sample = {'available': True, 'battery': 10, 'charging': None if device == HEADSET_ID else False}
        rule = policy.candidate(device, sample, cfg)
        assert rule and rule['device'] == device
        policy.consume(device, rule, cfg)
        assert policy.candidate(device, sample, cfg) is None


def test_query_monitor_device_epoch_offline_and_close():
    from peripheral_runtime import QueryPeripheralMonitor
    rows, closed = [], []
    class Reader:
        def read(self):
            return None
        def close(self):
            closed.append(True)
    monitor = QueryPeripheralMonitor(reader_factory=Reader, device=HEADSET_ID)
    monitor.updated.connect(rows.append)
    try:
        monitor.set_enabled(True)
        for _ in range(100):
            if rows:
                break
            QTest.qWait(10)
        assert rows and rows[0]['device'] == HEADSET_ID and not rows[0]['available']
        assert rows[0]['battery'] is None
    finally:
        monitor.close()
    assert not monitor.thread.is_alive() and closed


def test_three_devices_hover_names_age_and_independent_reminders(smart_runtime, monkeypatch):
    import time

    from tests.test_peripheral_runtime import prepare
    runtime = smart_runtime
    p = prepare(runtime, monkeypatch)
    theme = runtime.controller.theme_link
    theme.codex_monitor.close()
    theme.cfg['enabled'] = False
    theme.controls._pet_hovered = True
    pet, shown = runtime.pet, []
    monkeypatch.setattr(pet, 'show_critique', shown.append)
    for device, name, battery in [(DEVICE_ID, '鼠标', 83), (KEYBOARD_ID, '我的键盘', 19), (HEADSET_ID, '耳机', 18)]:
        p.cfg['names'][device] = name
        p._sample({'device': device, 'available': True, 'battery': battery,
            'charging': None if device == HEADSET_ID else False, 'full': False,
            'charging_supported': device != HEADSET_ID, 'updated': time.time()})
    theme.controls.tick()
    theme._ide_visuals()
    assert theme.peripheral_badge.isVisible()
    text = theme.peripheral_badge.text()
    assert all(value in text for value in ('鼠标', '83%', '我的键盘', '19%', '耳机', '18%'))
    p.tick()
    p.tick()
    # 后台设备采样先后不固定，两条提醒应各发一次，不约束设备顺序。
    assert len(shown) == 2
    assert sum('我的键盘' in message for message in shown) == 1
    assert sum('耳机' in message for message in shown) == 1
    p.tick()
    assert len(shown) == 2
    # 查询间隔25秒，不能沿用鼠标20秒过期规则而闪隐/漏提醒。
    for device in (KEYBOARD_ID, HEADSET_ID):
        p.snapshots[device]['updated'] = time.time() - 26
    theme._ide_visuals()
    assert '我的键盘' in theme.peripheral_badge.text() and '耳机' in theme.peripheral_badge.text()
    p._sample({'device': HEADSET_ID, 'available': False, 'battery': None, 'updated': 0})
    theme._ide_visuals()
    assert '耳机' not in theme.peripheral_badge.text() and '我的键盘' in theme.peripheral_badge.text()
    assert HEADSET_ID not in p.charge_pending


def test_keyboard_charge_transition_after_poll_interval_and_remaining(smart_runtime, monkeypatch):
    import time

    from tests.test_peripheral_runtime import prepare
    p = prepare(smart_runtime, monkeypatch)
    shown = []
    monkeypatch.setattr(smart_runtime.pet, 'show_critique', shown.append)
    row = {'device': KEYBOARD_ID, 'available': True, 'battery': 80, 'full': False,
           'charging_supported': True, 'battery_trusted_while_charging': True}
    p._sample(dict(row, charging=False, updated=time.time() - 26))
    p._sample(dict(row, charging=True, updated=time.time()))
    p.tick()
    assert len(shown) == 1 and '开始充电' in shown[0]
    p._sample(dict(row, charging=False, updated=time.time()))
    p.tick()
    assert len(shown) == 2 and '80%' in shown[1]


def test_all_device_editors_save_alias_rules_and_keyboard_charge(smart_runtime, monkeypatch):
    from tests.test_peripheral_runtime import prepare
    p = prepare(smart_runtime, monkeypatch)
    panel = p.panel
    panel.device_editors[KEYBOARD_ID][2].setText('游戏键盘')
    panel.device_editors[HEADSET_ID][2].setText('无线耳机')
    rule = next(i for i, value in enumerate(panel.rules) if value['device'] == HEADSET_ID)
    panel.list.setCurrentRow(rule)
    panel.threshold.setValue(25)
    panel.mode.setCurrentIndex(panel.mode.findData('model'))
    panel.text.setPlainText('{device}剩余{battery}%！')
    panel.charge_device_editors[KEYBOARD_ID]['started'][0].setChecked(False)
    panel.save_settings()
    cfg = panel.store.load()
    assert cfg['names'][KEYBOARD_ID] == '游戏键盘' and cfg['names'][HEADSET_ID] == '无线耳机'
    assert not cfg['charge_events'][KEYBOARD_ID]['started']['enabled']
    saved = next(value for value in cfg['rules'] if value['device'] == HEADSET_ID)
    assert saved['threshold'] == 25 and saved['mode'] == 'model'
