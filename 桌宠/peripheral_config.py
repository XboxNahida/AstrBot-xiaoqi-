"""外设配置及每轮放电去重；与主配置和密钥存储独立。"""
import copy
import json
import string
from pathlib import Path

from atomic_json import write_json

DEVICE_ID = 'delux_m900_fa65'
KEYBOARD_ID = 'kb_3554_fa09'
HEADSET_ID = 'headset_k02s_bt'
DEVICES = {DEVICE_ID: 'DELUX M900 Pro 8K（2.4G接收器）',
           KEYBOARD_ID: '无线键盘（3554:FA09 · 2.4G）', HEADSET_ID: 'K02S PRO（Windows蓝牙电量）'}
CHARGING_DEVICES = (DEVICE_ID, KEYBOARD_ID)
DEFAULT_TEXT = '{device}电量只剩{battery}%啦，记得充电喵！'
MAX_DISPLAY_DEVICES = 3


def sample_max_age(device):
    return 75 if device in (KEYBOARD_ID, HEADSET_ID) else 20


class PeripheralStore:
    def __init__(self, path):
        self.path = Path(path)

    @staticmethod
    def defaults():
        events = {
                    'started': {'enabled': True, 'mode': 'local', 'text': '{device}开始充电啦！'},
                    'stopped': {'enabled': True, 'mode': 'local', 'text': '{device}停止充电，剩余电量{battery}%。'}}
        return {'enabled': True, 'devices': dict.fromkeys(DEVICES, True), 'display': dict.fromkeys(DEVICES, True),
                'names': {DEVICE_ID: 'M900 Pro', KEYBOARD_ID: '键盘', HEADSET_ID: 'K02S PRO'},
                'charge_events': {key: copy.deepcopy(events) for key in CHARGING_DEVICES}, 'rules': [
            {'id': 'm900-low', 'device': DEVICE_ID, 'enabled': True, 'threshold': 20,
             'mode': 'local', 'text': DEFAULT_TEXT},
            {'id': 'm900-critical', 'device': DEVICE_ID, 'enabled': True, 'threshold': 10,
             'mode': 'local', 'text': '{device}只剩{battery}%了，快给它充电吧！'}] + [
            {'id': key + '-low', 'device': key, 'enabled': True, 'threshold': 20,
             'mode': 'local', 'text': DEFAULT_TEXT} for key in (KEYBOARD_ID, HEADSET_ID)]}

    @staticmethod
    def validate(cfg):
        if not isinstance(cfg, dict) or type(cfg.get('enabled')) is not bool:
            raise ValueError('外设监测开关无效')
        devices = cfg.get('devices')
        if not isinstance(devices, dict) or any(k not in DEVICES or type(v) is not bool for k, v in devices.items()):
            raise ValueError('外设选择无效')
        display = cfg.get('display', {})
        if not isinstance(display, dict) or any(k not in DEVICES or type(v) is not bool for k, v in display.items()):
            raise ValueError('外设显示开关无效')
        if sum(display.values()) > MAX_DISPLAY_DEVICES:
            raise ValueError('最多选择3个设备显示电量，请取消多余设备')
        names = cfg.get('names', {})
        if (not isinstance(names, dict) or any(k not in DEVICES or not isinstance(v, str)
                or not v.strip() or len(v) > 40 or any(c in v for c in '\r\n\t') for k, v in names.items())):
            raise ValueError('设备名称须为1～40字，不能全为空格')
        events = cfg.get('charge_events', {})
        if not isinstance(events, dict) or any(k not in DEVICES for k in events):
            raise ValueError('充电提醒设备无效')
        for pair in events.values():
            if not isinstance(pair, dict) or set(pair) != {'started', 'stopped'}:
                raise ValueError('充电提醒格式无效')
            for event in pair.values():
                if not isinstance(event, dict):
                    raise ValueError('充电提醒格式无效')  # noqa: TRY004 -- 配置错误统一由页面捕获。
                PeripheralStore.validate_message(event)
        rules = cfg.get('rules')
        if not isinstance(rules, list) or len(rules) > 100:
            raise ValueError('提醒规则最多100条')
        identities, thresholds = set(), set()
        for rule in rules:
            if not isinstance(rule, dict):
                raise ValueError('提醒规则格式无效')  # noqa: TRY004 -- 配置验证统一向UI返回ValueError。
            identity = rule.get('id')
            if not isinstance(identity, str) or not identity or len(identity) > 80 or identity in identities:
                raise ValueError('提醒编号重复或无效')
            identities.add(identity)
            device, threshold = rule.get('device'), rule.get('threshold')
            if device not in DEVICES or type(threshold) is not int or not 1 <= threshold <= 100:
                raise ValueError('请选择支持的外设，提醒电量为1～100%')
            key = (device, threshold)
            if key in thresholds:
                raise ValueError('同一外设的提醒电量不能重复')
            thresholds.add(key)
            PeripheralStore.validate_message(rule)

    @staticmethod
    def validate_message(rule):
        if type(rule.get('enabled')) is not bool or rule.get('mode') not in ('local', 'model'):
            raise ValueError('提醒开关或文案来源无效')
        text = rule.get('text')
        if not isinstance(text, str) or not text.strip() or len(text) > 1000:
            raise ValueError('请填写1～1000字本地文案（模型失败时也用于兜底）')
        try:
            for _literal, field, spec, conversion in string.Formatter().parse(text):
                if field is not None and (field not in ('device', 'battery', 'threshold') or spec or conversion):
                    raise ValueError('文案仅支持{device}、{battery}、{threshold}占位符')
        except ValueError as exc:
            raise ValueError('文案占位符无效：' + str(exc)) from exc

    def load(self):
        if not self.path.exists():
            return self.defaults()
        cfg = json.loads(self.path.read_text(encoding='utf-8'))
        self.validate(cfg)
        new_devices = set(self.defaults()['devices']) - set(cfg['devices'])
        for key in ('devices', 'display', 'charge_events', 'names'):
            cfg.setdefault(key, {})
            for device, value in self.defaults()[key].items():
                cfg[key].setdefault(device, value)
        # 只给从未注册的新设备补默认提醒，不恢复用户主动删除的规则。
        used_ids = {rule['id'] for rule in cfg['rules']}
        for rule in self.defaults()['rules']:
            if rule['device'] in new_devices and rule['id'] not in used_ids and len(cfg['rules']) < 100:
                cfg['rules'].append(copy.deepcopy(rule))
        # 只迁移旧内置文案，保留用户自行编写的内容与开关。
        for pair in cfg['charge_events'].values():
            if pair['stopped']['text'] == '{device}取消充电啦！':
                pair['stopped']['text'] = '{device}停止充电，剩余电量{battery}%。'
        return cfg

    def save(self, cfg):
        self.validate(cfg)
        write_json(self.path, cfg)


def render_text(rule, battery, names=None):
    name = (names or {}).get(rule['device'], DEVICES[rule['device']]).strip()
    return rule['text'].format(device=name, battery=battery if battery is not None else '未知',
                               threshold=rule.get('threshold', '不适用'))


class AlertPolicy:
    def __init__(self, path):
        self.path = Path(path)
        self.fired = {}
        self.error = ''
        try:
            if self.path.exists():
                data = json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
                    raise ValueError('提醒状态格式无效')
                self.fired = data
        except (OSError, ValueError):
            # 损坏状态不能悄悄重置导致重启反复请求模型；UI提示后保留原文件。
            self.error = '提醒状态无法读取，已暂停自动提醒；请检查peripheral_alert_state.json。'

    @staticmethod
    def signature(rule):
        return rule['device'] + ':' + str(rule['threshold'])

    def candidate(self, device, sample, cfg):
        if self.error or not cfg['enabled'] or not cfg['devices'].get(device) or not sample.get('available'):
            return None
        battery = sample.get('battery')
        if type(battery) is not int or not 0 <= battery <= 100:
            return None
        rules = [r for r in cfg['rules'] if r['device'] == device]
        rearmed = {r['id'] for r in rules if sample.get('full') or (
            not sample.get('charging') and battery >= r['threshold'] + 3)}
        new = {k: v for k, v in self.fired.items() if k not in rearmed}
        if new != self.fired:
            write_json(self.path, new)
            self.fired = new
        if sample.get('charging') or sample.get('full'):
            return None
        eligible = [r for r in rules if r['enabled'] and battery <= r['threshold']
                    and self.fired.get(r['id']) != self.signature(r)]
        return copy.deepcopy(min(eligible, key=lambda r: r['threshold'])) if eligible else None

    def consume(self, device, rule, cfg):
        # 跳过多档时只输出最紧急一档，避免随后补播较高的提醒。
        fired = dict(self.fired)
        for item in cfg['rules']:
            if item['enabled'] and item['device'] == device and item['threshold'] >= rule['threshold']:
                fired[item['id']] = self.signature(item)
        write_json(self.path, fired)
        self.fired = fired
