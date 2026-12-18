"""本地主题与IDE联动配置；不包含模型密钥或云端配对。"""
import json
from pathlib import Path

from atomic_json import write_json
from hakimi_accessories import ACCESSORY_NAMES

PRESETS = {'original': '原有风格', 'crystal': '水晶星空', 'velvet': '丝绒夜色', 'aurora': '极光幻彩'}


class ThemeStore:
    def __init__(self, path):
        self.path = Path(path)

    @staticmethod
    def defaults():
        return {'enabled': False, 'port': 19829, 'preset': 'crystal', 'opacity': 58,
                'follow_theme': True, 'sync_theme': True, 'work_actions': True,
                'perch': True, 'perch_pct': 18, 'equipped_acc': 'none'}

    @staticmethod
    def validate(cfg):
        for key in ('enabled', 'follow_theme', 'sync_theme', 'work_actions', 'perch'):
            if type(cfg.get(key)) is not bool:
                raise ValueError('联动开关无效')
        if cfg.get('preset') not in PRESETS:
            raise ValueError('主题无效')
        if cfg.get('equipped_acc', 'none') not in ACCESSORY_NAMES:
            raise ValueError('星光配饰无效')
        for key, low, high in (('port', 1024, 65535), ('opacity', 25, 100), ('perch_pct', 6, 94)):
            if type(cfg.get(key)) is not int or not low <= cfg[key] <= high:
                raise ValueError('端口、透明度或停靠位置超出范围')

    def load(self):
        cfg = self.defaults()
        if self.path.exists():
            cfg.update(json.loads(self.path.read_text(encoding='utf-8')))
        if cfg.get('equipped_acc') not in ACCESSORY_NAMES:
            cfg['equipped_acc'] = 'none'
        self.validate(cfg)
        return cfg

    def save(self, cfg):
        if 'equipped_acc' not in cfg:
            cfg = dict(cfg, equipped_acc='none')
        self.validate(cfg)
        write_json(self.path, cfg)
