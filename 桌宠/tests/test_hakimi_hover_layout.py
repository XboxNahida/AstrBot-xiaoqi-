"""快捷栏桥接、隐藏宽限及四角/停靠气泡避让。"""
import time

import pytest
from PyQt6.QtCore import QPoint, QRect, QSize
from PyQt6.QtTest import QTest

from tests.test_hakimi_docking import prepare
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414


def test_tick_preserves_bar_during_hide_grace(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    controls = theme.controls
    controls.on_pet_enter()
    assert controls.bar.isVisible()
    controls.on_pet_leave()
    monkeypatch.setattr('hakimi_controls.QCursor.pos', lambda: QPoint(-10000, -10000))
    controls.tick()
    assert controls._hide_timer.isActive() and controls.bar.isVisible()
    controls._hide_timer.stop()
    controls._check_hide()
    assert not controls.bar.isVisible()


def test_pointer_bridge_and_wand_keep_toolbar_visible(smart_runtime, monkeypatch):
    theme, _ = prepare(smart_runtime, monkeypatch)
    controls, pet = theme.controls, theme.pet
    controls.on_pet_enter()
    bar = controls.bar.geometry()
    point = QPoint(bar.center().x(), (bar.bottom() + pet.geometry().top()) // 2)
    monkeypatch.setattr('hakimi_controls.QCursor.pos', lambda: point)
    controls._pet_hovered = controls._bar_hovered = False
    controls._hide_timer.stop()
    controls.tick()
    assert controls.bar.isVisible()
    controls.play.set_wand(True)
    monkeypatch.setattr('hakimi_controls.QCursor.pos', lambda: QPoint(-10000, -10000))
    controls.tick()
    assert controls.bar.isVisible()


@pytest.mark.parametrize('perched', [False, True])
@pytest.mark.parametrize('corner', ['top_left', 'top_right', 'bottom_left', 'bottom_right', 'middle'])
@pytest.mark.parametrize('bubble_height', [62, 180])
def test_bubble_is_disjoint_from_status_and_bar(smart_runtime, monkeypatch, corner, perched, bubble_height):
    theme, _ = prepare(smart_runtime, monkeypatch)
    controls, pet = theme.controls, theme.pet
    QTest.qWait(1)
    theme.perch_view.activate() if perched else theme.perch_view.deactivate()
    area = pet.screen().availableGeometry()
    x = area.left() + 5 if corner.endswith('left') else area.right() - pet.width() - 5
    y = area.top() + 5 if corner.startswith('top') else area.bottom() - pet.height() - 5
    pet.move(area.center() - pet.rect().center() if corner == 'middle' else QPoint(x, y))
    controls._pet_hovered = True
    theme.interactions.store.data['codex_enabled'] = True
    theme.codex_state = 'read'
    theme.state = 'edit'
    peripheral = theme.controller.peripherals
    device = next(iter(peripheral.cfg['devices']))
    peripheral.cfg['enabled'] = True
    peripheral.cfg['devices'][device] = peripheral.cfg['display'][device] = True
    peripheral.cfg['names'][device] = '鼠标'
    peripheral.snapshots[device] = {'available': True, 'battery': 81, 'updated': time.time()}
    theme._ide_visuals()
    controls.tick()
    size = theme.status_size()
    assert theme.badge.isVisible() and size.height() > 0
    assert theme.peripheral_badge.isVisible()
    status, bar = controls.stack_positions(size)
    position = controls.bubble_position(320, bubble_height)
    bubble = QRect(position, QSize(320, bubble_height))
    assert area.contains(bubble)
    assert not bubble.intersects(QRect(status, size))
    assert not bubble.intersects(QRect(bar, controls.bar.size()))
    pet.show_critique('气泡与快捷栏不能重合。')
    theme._sync_bubble_pos()
    assert pet.bubble.pos() == controls.bubble_position(pet.bubble.width(), pet.bubble.height())
