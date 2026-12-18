"""损坏的嵌套配置必须给出可处理的中文配置错误。"""
import pytest

import event_config


@pytest.mark.parametrize(('key', 'value'), [
    ('probabilities', None), ('probabilities', []),
    ('interactions', None), ('interactions', []),
])
def test_invalid_nested_container_is_a_configuration_error(key, value):
    cfg = event_config.defaults()
    cfg[key] = value
    with pytest.raises(ValueError):
        event_config.validate(cfg)


def test_invalid_interaction_rule_is_a_configuration_error():
    cfg = event_config.defaults()
    cfg['interactions']['click'] = None
    with pytest.raises(ValueError):
        event_config.validate(cfg)


@pytest.mark.parametrize('value', [None, [], {'egg': 30},
    {**event_config.defaults()['care_probabilities'], 'egg': True},
    {**event_config.defaults()['care_probabilities'], 'egg': 101}])
def test_invalid_care_probability_is_rejected(value):
    cfg = event_config.defaults()
    cfg['care_probabilities'] = value
    with pytest.raises(ValueError):
        event_config.validate(cfg)


def test_old_config_and_named_preset_receive_care_defaults(tmp_path):
    import json

    from smart_config import SmartSettingsStore
    cfg = SmartSettingsStore.defaults()
    cfg['event_settings'].pop('care_probabilities')
    cfg['event_settings']['saved_presets']['旧预设'] = event_config.preset_snapshot(cfg['event_settings'])
    path = tmp_path / 'smart.json'
    path.write_text(json.dumps(cfg), encoding='utf-8')
    restored = SmartSettingsStore(path).load()
    assert restored['event_settings']['care_probabilities'] == event_config.defaults()['care_probabilities']
    selected = event_config.apply_preset(restored['event_settings'], '旧预设')
    event_config.validate(selected)
