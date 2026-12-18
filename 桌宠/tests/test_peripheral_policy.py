"""电量协议与多阈值持久规则，不访问真实设备。"""
import copy
import json

import pytest


def test_old_config_adds_charge_and_display_without_reset(tmp_path):
    from peripheral_config import DEVICE_ID, PeripheralStore
    store = PeripheralStore(tmp_path / 'settings.json')
    old = PeripheralStore.defaults()
    old.pop('charge_events', None)
    old.pop('display', None)
    old.pop('names', None)
    old['rules'][0]['text'] = '保留我的文案'
    store.path.write_text(json.dumps(old), encoding='utf-8')
    cfg = store.load()
    assert cfg['rules'] == old['rules']
    assert cfg['display'][DEVICE_ID]
    assert cfg['names'][DEVICE_ID]
    assert cfg['charge_events'][DEVICE_ID]['started']['enabled']
    assert cfg['charge_events'][DEVICE_ID]['stopped']['mode'] == 'local'
    assert json.loads(store.path.read_text(encoding='utf-8')) == old
    cfg['charge_events'][DEVICE_ID]['started']['text'] = '{bad}'
    with pytest.raises(ValueError):
        store.save(cfg)


def test_new_device_options_fill_missing_entries(tmp_path):
    from peripheral_config import DEVICE_ID, PeripheralStore
    store = PeripheralStore(tmp_path / 'settings.json')
    cfg = store.defaults()
    cfg.update(display={}, charge_events={})
    store.path.write_text(json.dumps(cfg), encoding='utf-8')
    loaded = store.load()
    assert loaded['display'][DEVICE_ID]
    assert loaded['charge_events'][DEVICE_ID] == store.defaults()['charge_events'][DEVICE_ID]


def test_device_names_templates_and_three_device_limit(tmp_path, monkeypatch):
    from peripheral_config import DEVICE_ID, DEVICES, PeripheralStore, render_text
    store = PeripheralStore(tmp_path / 'settings.json')
    cfg = store.defaults()
    cfg['display'] = {key: key == DEVICE_ID for key in cfg['display']}
    cfg['names'][DEVICE_ID] = '我的鼠标'
    assert '我的鼠标' in render_text(cfg['rules'][0], 19, cfg['names'])
    for index in range(3):
        key = f'fake-{index}'
        monkeypatch.setitem(DEVICES, key, f'模拟设备{index}')
        cfg['display'][key] = True
        cfg['names'][key] = f'外设{index}'
    with pytest.raises(ValueError, match='最多.*3'):
        store.save(cfg)
    cfg['display']['fake-2'] = False
    store.save(cfg)
    assert store.load()['names'][DEVICE_ID] == '我的鼠标'
    for bad in ('', ' ' * 3, '名' * 41, '名\n字'):
        cfg['names'][DEVICE_ID] = bad
        with pytest.raises(ValueError, match='名称'):
            store.save(cfg)


def test_protocol_filters_charging_and_placeholders():
    from peripheral_hid import FrameFilter
    parser = FrameFilter()
    assert parser.feed(bytes.fromhex('0330400153'), 100) == {'battery': 83, 'charging': False, 'full': False}
    assert parser.feed(bytes.fromhex('0330100153'), 101) is None
    assert parser.feed(bytes.fromhex('03304001ff'), 101) is None
    assert parser.feed(bytes.fromhex('0330400364'), 102) == {'battery': None, 'charging': True, 'full': False}
    assert parser.feed(bytes.fromhex('0330400164'), 103) is None
    assert parser.feed(bytes.fromhex('0330400164'), 107)['battery'] == 100
    assert parser.feed(bytes.fromhex('0330400264'), 108)['full']


def test_store_validation_atomic_and_multiple_rules(tmp_path):
    from peripheral_config import PeripheralStore
    store = PeripheralStore(tmp_path / 'peripherals.json')
    cfg = store.load()
    assert len(cfg['rules']) == 4 and all(r['mode'] == 'local' for r in cfg['rules'])
    store.save(cfg)
    invalid = copy.deepcopy(cfg)
    invalid['rules'][1]['threshold'] = invalid['rules'][0]['threshold']
    with pytest.raises(ValueError):
        store.save(invalid)
    assert store.load() == cfg
    invalid = copy.deepcopy(cfg)
    invalid['rules'][0]['text'] = '{bad}'
    with pytest.raises(ValueError):
        store.save(invalid)
    store.path.write_text('{broken', encoding='utf-8')
    with pytest.raises(ValueError):
        store.load()
    assert store.path.read_text(encoding='utf-8') == '{broken'


def test_alerts_crossing_restart_rearm_and_jump(tmp_path):
    from peripheral_config import DEVICE_ID, AlertPolicy, PeripheralStore
    cfg = PeripheralStore(tmp_path / 'settings.json').load()
    path = tmp_path / 'state.json'
    policy = AlertPolicy(path)
    sample = {'battery': 19, 'charging': False, 'full': False, 'available': True}
    rule = policy.candidate(DEVICE_ID, sample, cfg)
    assert rule['threshold'] == 20
    assert policy.candidate(DEVICE_ID, sample, cfg) == rule  # 未展示前不消费。
    policy.consume(DEVICE_ID, rule, cfg)
    assert AlertPolicy(path).candidate(DEVICE_ID, sample, cfg) is None
    sample['battery'] = 9
    assert policy.candidate(DEVICE_ID, sample, cfg)['threshold'] == 10
    policy.consume(DEVICE_ID, policy.candidate(DEVICE_ID, sample, cfg), cfg)
    sample.update(battery=None, charging=True)
    assert policy.candidate(DEVICE_ID, sample, cfg) is None
    sample.update(battery=100, full=True)
    assert policy.candidate(DEVICE_ID, sample, cfg) is None
    sample.update(battery=5, charging=False, full=False)
    urgent = policy.candidate(DEVICE_ID, sample, cfg)
    assert urgent['threshold'] == 10
    policy.consume(DEVICE_ID, urgent, cfg)
    assert policy.candidate(DEVICE_ID, sample, cfg) is None
    sample['battery'] = 24
    assert policy.candidate(DEVICE_ID, sample, cfg) is None
    sample['battery'] = 20
    assert policy.candidate(DEVICE_ID, sample, cfg)['threshold'] == 20
    assert policy.candidate(DEVICE_ID, dict(sample, available=False), cfg) is None


def test_local_template_and_disabled_rules(tmp_path):
    from peripheral_config import DEVICE_ID, AlertPolicy, PeripheralStore, render_text
    cfg = PeripheralStore(tmp_path / 'settings.json').load()
    cfg['rules'][0].update(text='{device}只剩{battery}%，提醒线{threshold}%。', mode='model')
    assert '19%' in render_text(cfg['rules'][0], 19)
    cfg['enabled'] = False
    assert AlertPolicy(tmp_path / 'state.json').candidate(DEVICE_ID,
        {'available': True, 'battery': 9, 'charging': False, 'full': False}, cfg) is None


def test_native_read_timeout_cancels_before_releasing_buffers():
    import ctypes as c
    from ctypes import wintypes as w
    from types import SimpleNamespace

    from peripheral_hid import WindowsBatteryReader
    calls = []
    reader = WindowsBatteryReader.__new__(WindowsBatteryReader)
    reader.handle = 123
    def pending(*args):
        c.set_last_error(997)
        return False
    reader.kernel = SimpleNamespace(
        CreateEventW=lambda *a: 456,
        ReadFile=pending,
        WaitForSingleObject=lambda *a: 258,
        CancelIoEx=lambda *a: calls.append('cancel'),
        GetOverlappedResult=lambda *a: calls.append(('wait', a[-1])),
        CloseHandle=lambda handle: calls.append(('close', handle)),
    )
    assert reader.read() is None
    assert calls == ['cancel', ('wait', True), ('close', 456)]
    def complete(_handle, buffer, _size, count, _over):
        c.memmove(buffer, bytes.fromhex('0330400153'), 5)
        c.cast(count, c.POINTER(w.DWORD))[0] = 5
        return True
    reader.kernel.ReadFile = complete
    assert reader.read() == bytes.fromhex('0330400153')
    reader.close()
    reader.close()
    assert calls.count(('close', 123)) == 1


def test_corrupt_reminder_state_stops_requests_and_preserves_file(tmp_path):
    from peripheral_config import DEVICE_ID, AlertPolicy, PeripheralStore
    path = tmp_path / 'state.json'
    path.write_text('{bad', encoding='utf-8')
    policy = AlertPolicy(path)
    assert policy.error
    sample = {'available': True, 'battery': 1, 'charging': False}
    assert policy.candidate(DEVICE_ID, sample, PeripheralStore.defaults()) is None
    assert path.read_text(encoding='utf-8') == '{bad'
