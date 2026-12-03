"""请求结束后唯一冷却闸门，不触发网络或桌面输入。"""
import copy

import pytest

from event_config import apply_preset, defaults, validate
from tests.test_event_policy import policy, timestamp


@pytest.mark.parametrize('success', [True, False])
def test_only_completion_starts_cooldown_and_duplicate_does_not_extend(tmp_path, success):
    p = policy(tmp_path)
    now = timestamp()
    token = p.reserve({}, now, kind='manual')
    assert not p.request_gate(now + 100, 'passive')[0]
    with pytest.raises(ValueError, match='接收中'):
        p.reserve({}, now + 100, kind='manual')
    p.complete({'text': '答复', 'usage_known': True}, success, now + 101, reservation=token)
    assert not p.request_gate(now + 105.99, 'manual')[0]
    p.complete({}, success, now + 105, reservation=token)
    assert p.request_gate(now + 106, 'manual')[0]
    assert p.ledger(now)['success'] == int(success)


def test_noncritique_is_independent_and_config_edit_keeps_inflight(tmp_path):
    p = policy(tmp_path)
    now = timestamp()
    token = p.reserve({}, now, kind='manual')
    p.cfg = copy.deepcopy(p.cfg)
    p.cfg['event_settings']['completion_cooldown_seconds'] = 9
    assert p.request_gate(now + 1, 'user')[0]
    assert p.request_gate(now + 1, 'summary')[0]
    chat = p.reserve({}, now + 1, kind='user')
    p.complete({'usage_known': True}, True, now + 2, reservation=chat)
    assert not p.request_gate(now + 3, 'manual')[0]
    p.complete({'usage_known': True}, False, now + 4, reservation=token)
    assert not p.request_gate(now + 12.99, 'passive')[0]
    assert p.request_gate(now + 13, 'passive')[0]


def test_zero_disables_only_completion_cooldown_not_singleflight(tmp_path):
    p = policy(tmp_path)
    p.cfg['event_settings']['completion_cooldown_seconds'] = 0
    now = timestamp()
    token = p.reserve({}, now, kind='passive')
    assert not p.request_gate(now, 'manual')[0]
    p.complete({'usage_known': True}, True, now, reservation=token)
    assert p.request_gate(now, 'manual')[0]


def test_clock_rollback_cannot_extend_cooldown_for_hours(tmp_path):
    p = policy(tmp_path)
    now = timestamp()
    token = p.reserve({}, now, kind='manual')
    p.complete({'usage_known': True}, True, now, reservation=token)
    assert not p.request_gate(now - 3600, 'manual')[0]
    assert p.request_gate(now - 3595, 'manual')[0]


def test_defaults_and_old_saved_preset_remain_compatible():
    cfg = defaults()
    assert cfg['completion_cooldown_seconds'] == 5
    assert cfg['activity_enabled'] and cfg['quiet_enabled']
    old_keys = ('dynamic_probability', 'idle_once', 'scenes', 'probabilities', 'interactions')
    cfg['saved_presets']['旧预设'] = {key: copy.deepcopy(cfg[key]) for key in old_keys}
    validate(cfg)
    result = apply_preset(cfg, '旧预设')
    assert result['completion_cooldown_seconds'] == 5
    assert result['quiet_enabled']


@pytest.mark.parametrize(('key', 'value'), [('completion_cooldown_seconds', -1),
    ('completion_cooldown_seconds', True), ('activity_samples', 0),
    ('quiet_min_minutes', 0), ('quiet_max_minutes', 0), ('quiet_probability', 101)])
def test_invalid_new_parameters_are_rejected(key, value):
    cfg = defaults()
    cfg[key] = value
    with pytest.raises(ValueError):
        validate(cfg)
