"""经济交易不访问真实模型/设备；覆盖存档迁移和写入失败边界。"""
import copy
import json

import pytest

from hakimi_economy import transact
from hakimi_interactions import InteractionStore


def test_migrate_old_accessories_and_preserve_growth(tmp_path):
    path = tmp_path / 'care.json'
    path.write_text(json.dumps({'local_care': {'starCoins': 1033, 'exp': 1984,
        'equippedAcc': 'wings', 'ownedAccs': ['none', 'wings', 'halo']}}), encoding='utf-8')
    store = InteractionStore(path)
    assert not store.error
    care = store.data['local_care']
    assert (care['starCoins'], care['exp']) == (1033, 1984)
    assert care['equippedAccessories'] == {'head': 'none', 'face': 'none', 'back': 'wings'}
    assert care['unlockedAccessories'] == ['none', 'wings', 'halo']


def test_inventory_consumes_first_then_quick_buys_and_persists(tmp_path):
    store = InteractionStore(tmp_path / 'care.json')
    transact(store, 'buy', 'matcha', 2)
    assert store.data['local_care']['starCoins'] == 16
    transact(store, 'feed', 'matcha')
    transact(store, 'feed', 'matcha')
    assert store.data['local_care']['starCoins'] == 16
    transact(store, 'feed', 'matcha')
    assert InteractionStore(store.path).data['local_care']['starCoins'] == 4
    before = copy.deepcopy(store.data)
    with pytest.raises(ValueError, match='不足'):
        transact(store, 'feed', 'matcha')
    assert store.data == before


def test_feed_payment_and_rewards_share_one_atomic_write(tmp_path, monkeypatch):
    store = InteractionStore(tmp_path / 'care.json')
    before = copy.deepcopy(store.data)
    def fail(*args, **kwargs):
        raise OSError('磁盘写入失败')
    with monkeypatch.context() as patch:
        patch.setattr('hakimi_interactions.write_json', fail)
        with pytest.raises(OSError):
            transact(store, 'feed', 'star_soda', settle_feed=True, today='2026-12-18')
    assert store.data == before
    transact(store, 'feed', 'star_soda', settle_feed=True, today='2026-12-18')
    care = InteractionStore(store.path).data['local_care']
    assert (care['starCoins'], care['exp'], care['feeds'], care['dailyFeeds']) == (19, 8, 1, 1)


@pytest.mark.parametrize('field,value', [('inventory', {'matcha': True}),
    ('inventory', {'unknown': 1}), ('inventory', {'matcha': -1}),
    ('unlockedAccessories', ['none', 'none']),
    ('equippedAccessories', {'face': 'crown'}), ('equippedAccessories', {'head': 'halo'})])
def test_reject_bad_economy_data_without_overwriting(tmp_path, field, value):
    store = InteractionStore(tmp_path / 'care.json')
    with pytest.raises(ValueError):
        store.update(local_care={**store.data['local_care'], field: value})
    assert not store.path.exists()


def test_three_slots_box_refund_and_failed_write(tmp_path, monkeypatch):
    store = InteractionStore(tmp_path / 'care.json')
    store.update(local_care={**store.data['local_care'], 'starCoins': 300})
    for item in ('halo', 'glasses', 'wings'):
        transact(store, 'accessory', item)
    care = store.data['local_care']
    assert care['equippedAccessories'] == {'head': 'halo', 'face': 'glasses', 'back': 'wings'}
    before = care['starCoins']
    result = transact(store, 'blind_box', choose=lambda choices: 'halo')
    assert result['duplicate'] and store.data['local_care']['starCoins'] == before - 20
    before = copy.deepcopy(store.data)
    def fail(*args, **kwargs):
        raise OSError('磁盘写入失败')
    monkeypatch.setattr('hakimi_interactions.write_json', fail)
    with pytest.raises(OSError):
        transact(store, 'buy', 'espresso')
    assert store.data == before


@pytest.mark.parametrize('quantity', [True, 0, -1, 100, 1.2])
def test_invalid_quantity(tmp_path, quantity):
    store = InteractionStore(tmp_path / 'care.json')
    with pytest.raises(ValueError):
        transact(store, 'buy', 'matcha', quantity)


def test_legacy_panel_migration_once_and_stale_snapshot_preserves_purchase(tmp_path):
    from types import SimpleNamespace

    from hakimi_panel_local import LocalPanelState
    store = InteractionStore(tmp_path / 'care.json')
    path = tmp_path / 'panel.json'
    path.write_text(json.dumps({'care': {'ownedAccs': ['none', 'halo'], 'equippedAcc': 'halo'}}), encoding='utf-8')
    theme = SimpleNamespace(interactions=SimpleNamespace(store=store), cfg={})
    state = LocalPanelState(theme, path)
    base = state.snapshot()['care']
    transact(store, 'buy', 'matcha')
    state.patch({'care': {**base, 'exp': base['exp'] + 8}}, base)
    care = state.snapshot()['care']
    assert care['starCoins'] == 28 and care['inventory']['matcha'] == 1
    assert care['exp'] == 8 and care['equippedAccessories']['head'] == 'halo'
    transact(store, 'accessory', 'halo')  # 卸下后重启，不能重新迁移旧单选。
    reloaded = LocalPanelState(theme, path)
    assert reloaded.snapshot()['care']['equippedAccessories']['head'] == 'none'


@pytest.mark.parametrize('value', [None, [], {'equippedAcc': []}, {'ownedAccs': [True]}])
def test_corrupt_legacy_shape_is_preserved_without_crash(tmp_path, value):
    path = tmp_path / 'care.json'
    content = json.dumps({'local_care': value})
    path.write_text(content, encoding='utf-8')
    store = InteractionStore(path)
    assert store.error and path.read_text(encoding='utf-8') == content


def test_multiple_accessory_paint_equals_sequential_layers():
    from PyQt6.QtCore import QRectF, Qt
    from PyQt6.QtGui import QImage, QPainter

    from hakimi_accessories import draw_accessory_behind, draw_accessory_front
    def render(grouped):
        image = QImage(400, 400, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0, 0, 400, 400)
        for draw in (draw_accessory_behind, draw_accessory_front):
            if grouped:
                draw(painter, rect, {'head': 'halo', 'face': 'glasses', 'back': 'wings'}, 1.)
            else:
                for item in ('wings', 'halo', 'glasses'):
                    draw(painter, rect, item, 1.)
        painter.end()
        return image
    assert render(True) == render(False)
