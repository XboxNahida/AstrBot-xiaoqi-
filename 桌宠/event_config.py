"""事件互动参数及预设；与旧策略、模型密钥和每日账本分离。"""
import copy

SCENES = {'desktop': '桌面', 'text': '阅读与办公', 'work': '代码与调试',
          'browser': '网页', 'ai': 'AI工具', 'video': '视频与直播', 'game': '游戏', 'general': '其他程序'}
INTERACTIONS = {'click': '点击与摸头', 'drag': '拖动放置', 'fling': '甩飞', 'sling': '弹射'}
CARE_EVENTS = {'egg': '解锁彩蛋', 'level': '养成升级', 'rare_feed': '稀有零食',
               'ide_error': '连续任务报错', 'ide_complete': '任务完成', 'pomo': '番茄专注结束'}
PRESETS = {'balanced': '省心陪伴', 'quiet': '极省调用', 'active': '活跃陪伴'}
BEHAVIOR_KEYS = ('dynamic_probability', 'idle_once', 'scenes', 'probabilities', 'interactions')
NEW_BEHAVIOR_KEYS = ('completion_cooldown_seconds', 'activity_enabled', 'rhythm_enabled', 'activity_samples',
                     'activity_probability', 'quiet_enabled', 'quiet_min_minutes',
                     'quiet_max_minutes', 'quiet_probability', 'care_probabilities')


def defaults():
    return {'preset': 'balanced', 'daily_limit': 150, 'dynamic_probability': True,
            'idle_once': True, 'sync_interactions': True,
            'completion_cooldown_seconds': 5,
            'activity_enabled': True, 'rhythm_enabled': True, 'activity_samples': 20, 'activity_probability': 20,
            'quiet_enabled': True, 'quiet_min_minutes': 12, 'quiet_max_minutes': 20,
            'quiet_probability': 30,
            'scenes': dict.fromkeys(SCENES, True),
            'probabilities': {'ordinary': 20, 'boundary': 45, 'strong': 75},
            'care_probabilities': {'egg': 75, 'level': 75, 'rare_feed': 40,
                                   'ide_error': 45, 'ide_complete': 45, 'pomo': 75},
            'interactions': {key: {'enabled': True, 'window_seconds': 10,
                                   'threshold': threshold, 'probability': probability}
                             for key, threshold, probability in
                             [('click', 3, 40), ('drag', 1, 60), ('fling', 0, 85), ('sling', 0, 85)]},
            'saved_presets': {}}


def merge(base, updates):
    result = copy.deepcopy(base)
    for key, value in updates.items():
        if isinstance(result.get(key), dict) and isinstance(value, dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def preset_snapshot(cfg):
    return {key: copy.deepcopy(cfg[key]) for key in (*BEHAVIOR_KEYS, *NEW_BEHAVIOR_KEYS) if key in cfg}


def apply_preset(cfg, name):
    result = copy.deepcopy(cfg)
    if name in PRESETS:
        behavior = defaults()
        if name == 'quiet':
            behavior['probabilities'] = {'ordinary': 0, 'boundary': 15, 'strong': 45}
            behavior['care_probabilities'] = {key: round(value * .5)
                for key, value in behavior['care_probabilities'].items()}
            for entry in behavior['interactions'].values():
                entry['probability'] = round(entry['probability'] * .5)
        elif name == 'active':
            behavior['probabilities'] = {'ordinary': 35, 'boundary': 65, 'strong': 90}
            behavior['care_probabilities'] = {key: min(100, value + 15)
                for key, value in behavior['care_probabilities'].items()}
            for entry in behavior['interactions'].values():
                entry['probability'] = min(100, entry['probability'] + 15)
    else:
        behavior = result['saved_presets'][name]
    result.update(preset_snapshot(behavior))
    result['preset'] = name
    return result


def validate(cfg):
    if not isinstance(cfg, dict):
        raise ValueError('新版互动配置必须为对象')  # noqa: TRY004 -- 配置校验统一返回ValueError。
    for key in ('dynamic_probability', 'idle_once', 'sync_interactions', 'activity_enabled', 'rhythm_enabled', 'quiet_enabled'):
        if type(cfg.get(key)) is not bool:
            raise ValueError('新版开关无效：' + key)
    if type(cfg.get('daily_limit')) is not int or not 1 <= cfg['daily_limit'] <= 10000:
        raise ValueError('每日成功锐评上限须为1至10000的整数')
    for key, low, high in [('completion_cooldown_seconds', 0, 3600),
                           ('activity_samples', 1, 1000), ('activity_probability', 0, 100),
                           ('quiet_min_minutes', 1, 1440), ('quiet_max_minutes', 1, 1440),
                           ('quiet_probability', 0, 100)]:
        if type(cfg.get(key)) is not int or not low <= cfg[key] <= high:
            raise ValueError('新版互动参数无效：' + key)
    if cfg['quiet_min_minutes'] > cfg['quiet_max_minutes']:
        raise ValueError('安静候选的最短间隔不能大于最长间隔')
    if not isinstance(cfg.get('scenes'), dict) or any(type(cfg['scenes'].get(k)) is not bool for k in SCENES):
        raise ValueError('场景开关无效')
    if not isinstance(cfg.get('probabilities'), dict):
        raise ValueError('场景概率配置无效')  # noqa: TRY004 -- 配置校验统一返回ValueError。
    for key in ('ordinary', 'boundary', 'strong'):
        value = cfg.get('probabilities', {}).get(key)
        if type(value) is not int or not 0 <= value <= 100:
            raise ValueError('场景概率须为0至100')
    care = cfg.get('care_probabilities')
    if (not isinstance(care, dict) or any(type(care.get(key)) is not int
            or not 0 <= care[key] <= 100 for key in CARE_EVENTS)):
        raise ValueError('养成事件概率须为0至100的整数')
    if not isinstance(cfg.get('interactions'), dict):
        raise ValueError('鼠标互动配置无效')  # noqa: TRY004 -- 配置校验统一返回ValueError。
    for key in INTERACTIONS:
        rule = cfg.get('interactions', {}).get(key, {})
        if not isinstance(rule, dict) or type(rule.get('enabled')) is not bool:
            raise ValueError('互动开关无效：' + key)
        for field, low, high in [('window_seconds', 1, 60), ('threshold', 0, 100), ('probability', 0, 100)]:
            value = rule.get(field)
            if type(value) is not int or not low <= value <= high:
                raise ValueError('互动参数无效：' + key + '/' + field)
    saved = cfg.get('saved_presets')
    if not isinstance(saved, dict) or len(saved) > 30:
        raise ValueError('个人预设最多保存30份')
    if not isinstance(cfg.get('preset'), str) or cfg['preset'] not in (*PRESETS, 'custom', *saved):
        raise ValueError('请选择有效的互动预设')
    for name, snapshot in saved.items():
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40 or name in (*PRESETS, 'custom'):
            raise ValueError('个人预设名称须为1至40字，且不能与内置标识重复')
        if (not isinstance(snapshot, dict) or not set(BEHAVIOR_KEYS) <= set(snapshot)
                or set(snapshot) - {*BEHAVIOR_KEYS, *NEW_BEHAVIOR_KEYS}):
            raise ValueError('个人预设内容无效')
        child = defaults()
        child.update(copy.deepcopy(snapshot))
        child['saved_presets'] = {}
        validate(child)
