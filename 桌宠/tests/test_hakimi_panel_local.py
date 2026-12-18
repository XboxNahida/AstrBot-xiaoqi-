"""独立六页面板：持久化、无网络桥接和旧后台离线场景。"""
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace


def test_panel_assets_are_bundled_without_legacy_origin():
    from app_paths import get_asset_path
    root = Path(get_asset_path('hakimi_panel'))
    html = (root / 'pet-window.html').read_text(encoding='utf-8')
    assert '127.0.0.1:19829' not in html
    assert 'src="i18n.js"' in html and 'src="dialogue-bank.js"' in html
    assert (root / 'local_bridge.js').exists()


def test_local_preferences_survive_and_do_not_copy_keys(tmp_path):
    from hakimi_panel_local import LocalPanelState
    state = LocalPanelState(path=tmp_path / 'panel.json')
    state.patch({'language': 'zh-TW', 'soundEnabled': False, 'api_key': 'must-not-save',
                 'care': {'starCoins': 51, 'dailyClaimed': ['feed'], 'checkInDate': '2026-12-16',
                          'dailyDate': date.today().isoformat(), 'api_key': 'must-not-save'}})
    loaded = LocalPanelState(path=state.path).snapshot()
    assert loaded['language'] == 'zh-TW' and loaded['soundEnabled'] is False
    assert loaded['care']['starCoins'] == 51
    assert loaded['care']['dailyClaimed'] == ['feed']
    assert 'must-not-save' not in state.path.read_text(encoding='utf-8')


def test_local_care_merges_with_existing_interactions(tmp_path):
    from hakimi_interactions import InteractionStore
    from hakimi_panel_local import LocalPanelState
    store = InteractionStore(tmp_path / 'interactions.json')
    theme = SimpleNamespace(interactions=SimpleNamespace(store=store), cfg={})
    state = LocalPanelState(theme=theme, path=tmp_path / 'panel.json')
    base = state.snapshot()['care']
    changed = dict(base, starCoins=base['starCoins'] + 8, dailyClaimed=['feed'])
    store.update(local_care=dict(store.data['local_care'], feeds=3, starCoins=42))
    state.patch({'care': changed}, care_base=base)
    assert store.data['local_care']['feeds'] == 3
    assert store.data['local_care']['starCoins'] == 50
    assert state.snapshot()['care']['dailyClaimed'] == ['feed']
    assert json.loads(state.path.read_text(encoding='utf-8'))['care']['dailyClaimed'] == ['feed']


def test_local_page_notices_use_pet_bubble_without_interrupting_animation():
    from hakimi_controls import CompanionControls
    notices = []
    controls = SimpleNamespace(pet=SimpleNamespace(show_critique=lambda *args, **kwargs:
        notices.append((args, kwargs))), hakimi=SimpleNamespace(cancel=lambda *args:
        (_ for _ in ()).throw(AssertionError('提示不能打断互动动画'))))
    CompanionControls.feedback(controls, 'bubble', {'text': '水晶星空', 'tone': 'success'})
    assert notices == [(('水晶星空',), {'tone': 'success'})]


def test_old_claims_do_not_inherit_current_day_from_interaction_store(tmp_path):
    from hakimi_interactions import InteractionStore
    from hakimi_panel_local import LocalPanelState

    store = InteractionStore(tmp_path / 'interactions.json')
    store.update(local_care=dict(store.data['local_care'], dailyDate='2026-12-18',
                                dailyPats=10, dailyFeeds=19, dailySpecial=7, starCoins=1033, exp=1984))
    path = tmp_path / 'panel.json'
    path.write_text(json.dumps({'care': {'dailyDate': '2026-12-16',
        'dailyClaimed': ['q_pat', 'q_spec', 'q_feed'], 'starCoins': 676}}), encoding='utf-8')
    state = LocalPanelState(theme=SimpleNamespace(interactions=SimpleNamespace(store=store), cfg={}),
                            path=path, today=lambda: '2026-12-18')
    before = (path.read_bytes(), store.path.read_bytes())
    for _ in range(5):
        care = state.snapshot()['care']
        assert care['dailyDate'] == '2026-12-18'
        assert care['dailyClaimed'] == []
        assert (care['dailyPats'], care['dailyFeeds'], care['dailySpecial']) == (10, 19, 7)
        assert (care['starCoins'], care['exp']) == (1033, 1984)
    assert before == (path.read_bytes(), store.path.read_bytes()), '只读取面板不能结算或改写个人记录'


def test_midnight_clears_claims_and_counts_but_never_grants_rewards(tmp_path):
    from hakimi_interactions import InteractionStore
    from hakimi_panel_local import LocalPanelState

    day = ['2026-12-18']
    store = InteractionStore(tmp_path / 'interactions.json')
    store.update(local_care=dict(store.data['local_care'], dailyDate=day[0], dailyFeeds=2))
    state = LocalPanelState(theme=SimpleNamespace(interactions=SimpleNamespace(store=store), cfg={}),
                            path=tmp_path / 'panel.json', today=lambda: day[0])
    base = state.snapshot()['care']
    claimed = dict(base, dailyClaimed=['q_feed'], starCoins=base['starCoins'] + 12)
    state.patch({'care': claimed}, care_base=base)
    assert state.snapshot()['care']['dailyClaimed'] == ['q_feed']
    day[0] = '2026-12-19'
    care = state.snapshot()['care']
    assert care['dailyClaimed'] == [] and care['dailyFeeds'] == 0
    assert care['starCoins'] == 52
    before = (state.path.read_bytes(), store.path.read_bytes())
    import pytest
    with pytest.raises(ValueError, match='日期'):
        state.patch({'care': claimed}, care_base=base)
    assert before == (state.path.read_bytes(), store.path.read_bytes()), '跨日迟到请求不得重新领取昨天奖励'
