"""双端状态胶囊/独立配置/动作仲裁，使用模拟状态不连接用户IDE。"""
import copy

import pytest
from PyQt6.QtWidgets import QApplication

from tests.test_original_extension import consume_startup_greeting
from tests.test_original_extension import original_config as original_config  # noqa: PLC0414
from tests.test_smart_runtime import smart_runtime as smart_runtime  # noqa: PLC0414

APP = QApplication.instance() or QApplication(['dual-ide-tests'])


def test_badge_names_and_active_only(tmp_path):
    from hakimi_runtime import IdeStatusBadge

    badge = IdeStatusBadge()
    try:
        badge.set_states({'Antigravity': 'think', 'Codex': 'read'})
        assert badge.text() == 'Antigravity：思考中\nCodex：查看文件'
        badge.show()
        APP.processEvents()
        badge.grab().save(str(tmp_path / '双端状态.png'))
        badge.set_states({'Antigravity': 'idle', 'Codex': 'edit'})
        assert badge.text() == 'Codex：编辑文件'
        badge.set_states({'Antigravity': 'idle', 'Codex': 'idle'})
        assert badge.text() == '' and not badge.isVisible()
    finally:
        badge.close()
        badge.deleteLater()


@pytest.mark.parametrize('state', ['read', 'edit', 'test', 'wait', 'success', 'cancelled'])
def test_codex_independent_of_antigravity_connection(smart_runtime, monkeypatch, state):
    runtime = smart_runtime
    consume_startup_greeting(runtime)
    theme, pet = runtime.controller.theme_link, runtime.pet
    theme.timer.stop()
    runtime.controller.smart.timer.stop()
    theme.codex_monitor.close()
    pet.show()
    pet.bubble.hide()
    pet.interaction_dialog.hide()
    assert not theme.cfg['enabled']
    before = copy.deepcopy(runtime.controller.config_mgr.config)
    theme._codex_state({'state': state, 'changed': 100., 'connected': True})
    theme.tick()
    assert theme.badge.isVisible() and 'Codex：' in theme.badge.text()
    assert 'Antigravity' not in theme.badge.text()
    assert runtime.controller.config_mgr.config == before
    assert not getattr(pet, '_request_thinking_active', False)
    theme._codex_state({'state': 'idle', 'changed': 110., 'connected': False})
    theme.tick()
    assert not theme.badge.isVisible()


def test_codex_switch_persists_without_changing_theme_or_features(smart_runtime):
    theme = smart_runtime.controller.theme_link
    before_theme = theme.panel.store.load()
    before_features = smart_runtime.controller.features.panel.store.load()
    theme.controls.open_xiaoqi()
    page = theme.controls.window.xiaoqi_page
    assert theme.interactions.store.data['codex_enabled']
    page.buttons['codex_enabled'].click()
    assert not theme.interactions.store.data['codex_enabled']
    assert not theme.codex_monitor.enabled
    assert theme.panel.store.load() == before_theme
    assert smart_runtime.controller.features.panel.store.load() == before_features
    page.buttons['codex_enabled'].click()
    assert theme.codex_monitor.enabled
    theme.controls.window.hide()


def test_dual_arbitration_disconnect_and_busy_protection(smart_runtime, monkeypatch):
    runtime = smart_runtime
    consume_startup_greeting(runtime)
    theme, pet = runtime.controller.theme_link, runtime.pet
    theme.timer.stop()
    theme.codex_monitor.close()
    runtime.controller.smart.timer.stop()
    pet.show()
    monkeypatch.setattr(theme.interactions, 'protected', lambda: False)
    theme.cfg['enabled'] = True
    theme.online = theme.cdp = True
    played = []
    monkeypatch.setattr(pet, 'actions', {'thinking': {}, 'coding': {}, 'happy': {}} , raising=False)
    monkeypatch.setattr(pet, 'play_action', lambda key, **kw: played.append(key) or True, raising=False)
    theme.state, theme.codex_state = 'think', 'edit'
    theme.ide_changed.update(Antigravity=10., Codex=20.)
    theme._ide_visuals()
    assert theme.previous_state == ('Codex', 'edit')
    assert 'Antigravity：' in theme.badge.text() and 'Codex：' in theme.badge.text()
    assert played == ['coding']
    # Antigravity断连不能重置另一个来源的动作所有权。
    theme._status(theme.generation, '本地IDE暂不可用，正在重连')
    assert theme.previous_state == ('Codex', 'edit') and theme.owned_action == 'coding'
    assert theme.badge.text() == 'Codex：编辑文件'
    pet.feature_motion_active = True
    theme._codex_state({'state': 'think', 'connected': True, 'changed': 30.})
    theme._ide_visuals()
    assert played == ['coding']
    pet.feature_motion_active = False
    theme._ide_visuals()
    assert played == ['coding']  # 被物理挡住的反馈不积压。
    assert not theme.interactions.peek.eligible()
