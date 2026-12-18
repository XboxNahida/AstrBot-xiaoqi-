"""小剧场结算和外设单次演出，全部使用假时钟/快照。"""
import time
from types import SimpleNamespace

from tests.test_hakimi_docking import prepare
from tests.test_hakimi_interactions import scene as scene  # noqa: PLC0414
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414


def test_ide_combo_rewards_once_for_unique_success(scene):
    c, pet, _theme, _now = scene
    coins = c.store.data['local_care']['starCoins']
    for _ in range(3):
        c.on_ide_state('tool')
        c.on_ide_state('success')
        c.on_ide_state('success')
    assert c.store.data['local_care']['starCoins'] == coins + 6
    assert '协作连胜 x3' in pet.texts[-1]


def test_peripheral_one_per_discharge_and_rearm(scene):
    from peripheral_config import DEVICE_ID, PeripheralStore
    c, _pet, theme, _now = scene
    calls = []
    theme.controls.play = SimpleNamespace(receive_feedback=lambda **kwargs: calls.append(kwargs))
    sample = {'available': True, 'battery': 15, 'charging': False, 'updated': time.time()}
    peripheral = SimpleNamespace(closed=False, cfg=PeripheralStore.defaults(), snapshots={DEVICE_ID: sample})
    theme.controller.peripherals = peripheral
    c.tick_peripheral()
    c.tick_peripheral()
    assert len(calls) == 1 and calls[0]['burst']['shape'] == 'lightning'
    sample['charging'] = True
    c.tick_peripheral()
    sample['charging'] = False
    c.tick_peripheral()
    assert len(calls) == 2
    sample['updated'] = 0
    c.low_battery_notified.clear()
    c.tick_peripheral()
    assert len(calls) == 2
    # 关闭测试替身前补齐音乐收尾接口。
    theme.controls.play.set_music = lambda value: None


def test_pomo_cancel_has_no_reward_natural_finish_once_restores_glasses(smart_runtime, monkeypatch):
    theme, _client = prepare(smart_runtime, monkeypatch)
    from hakimi_economy import transact
    store, controls = theme.interactions.store, theme.controls
    transact(store, 'accessory', 'halo')
    original = dict(store.data['local_care']['equippedAccessories'])
    before = store.data['local_care']['starCoins']
    controls.feedback('pomo', 25)
    assert theme.pet.equipped_accessory['face'] == 'glasses'
    controls.feedback('pomo', 0)
    assert store.data['local_care']['starCoins'] == before
    assert theme.pet.equipped_accessory == original
    controls.feedback('pomo', 25)
    controls._pomo_end = time.monotonic() - 1
    controls._tick_pomo()
    controls._tick_pomo()
    assert store.data['local_care']['starCoins'] == before + 35
    assert store.data['local_care']['exp'] == 30
    assert theme.pet.equipped_accessory == original
