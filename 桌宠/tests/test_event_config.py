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
