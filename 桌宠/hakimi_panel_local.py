"""原版六页面板的本地存储；不连接旧桌宠、不保存模型或配对密钥。"""
import copy
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from atomic_json import write_json
from hakimi_economy import (
    ACCESSORY_PRICES,
    BOX_PRICE,
    SLOTS,
    SNACK_CATALOG,
    migrate_care,
    validate_economy,
)

LOG = logging.getLogger(__name__)
PREFS = frozenset(('language', 'sizePx', 'soundEnabled', 'showBubbles', 'boundToAgy',
    'petDockMode', 'themePreset', 'care', 'affinity', 'pats', 'feeds', 'unlockedEggs',
    'lastFortuneDate', 'lastFortuneText', 'textureEnabled', 'specularGlow', 'autoStroll', 'economyMigrated'))
CARE_FIELDS = frozenset(('exp', 'starCoins', 'hunger', 'energy', 'mood', 'equippedAcc',
    'ownedAccs', 'checkInDate', 'checkInStreak', 'dailyDate', 'dailyPats', 'dailyFeeds',
    'dailySpecial', 'dailyClaimed', 'lastCareAt', 'affinity', 'pats', 'feeds', 'unlockedEggs',
    'inventory', 'unlockedAccessories', 'equippedAccessories'))
ECONOMY_FIELDS = frozenset(('inventory', 'unlockedAccessories', 'equippedAccessories', 'equippedAcc', 'ownedAccs'))


class LocalPanelState:
    def __init__(self, theme=None, path=None, today=None):
        self.theme = theme
        self.today = today or (lambda: datetime.now(timezone(timedelta(hours=8))).date().isoformat())
        if path is None and theme is not None:
            path = theme.panel.store.path.parent / 'hakimi_panel_local.json'
        self.path = Path(path) if path is not None else None
        self.data = {'language': 'zh-CN', 'sizePx': 240, 'soundEnabled': True,
                     'showBubbles': True, 'care': {'exp': 0, 'starCoins': 40, 'hunger': 82,
                         'energy': 88, 'mood': 86, 'ownedAccs': ['none'], 'equippedAcc': 'none'},
                     'themePreset': 'crystal'}
        if self.path is not None and self.path.exists():
            try:
                if self.path.stat().st_size > 65536:
                    raise ValueError('互动面板配置过大')
                self.data.update(self._validated(json.loads(self.path.read_text(encoding='utf-8'))))
            except (OSError, ValueError, TypeError) as exc:
                LOG.warning('本地互动面板配置未读取，保留原文件：%s', exc)
        self._migrate_economy()

    def _migrate_economy(self):
        store = self._store()
        if store is None or self.data.get('economyMigrated') is True:
            return
        care = migrate_care(store.data['local_care'])
        legacy = self.data.get('care', {})
        old = legacy.get('equippedAcc', 'none')
        if old == 'none':
            old = getattr(self.theme, 'cfg', {}).get('equipped_acc', 'none')
        for key in [*legacy.get('ownedAccs', []), old]:
            if key in ACCESSORY_PRICES and key not in care['unlockedAccessories']:
                care['unlockedAccessories'].append(key)
        if old in SLOTS and not any(k != 'none' for k in care['equippedAccessories'].values()):
            care['equippedAccessories'][SLOTS[old]] = old
        store.update(local_care=care)
        self.data['economyMigrated'] = True
        if self.path is not None:
            write_json(self.path, self.data)

    @staticmethod
    def _validated(body):
        if not isinstance(body, dict):
            raise TypeError('互动面板配置格式无效')
        data = {k: copy.deepcopy(v) for k, v in body.items() if k in PREFS}
        if len(json.dumps(data, ensure_ascii=False)) > 32768:
            raise ValueError('互动面板配置过大')
        if 'care' in data and not isinstance(data['care'], dict):
            raise ValueError('成长记录格式无效')
        if 'care' in data:
            data['care'] = {k: v for k, v in data['care'].items() if k in CARE_FIELDS}
            validate_economy(data['care'])
        # 只接受原页面可生成的简单值；不接受嵌套任意对象/密钥配置。
        for key, value in data.get('care', {}).items():
            if key in ECONOMY_FIELDS:
                continue
            if (len(key) > 100 or not isinstance(value, (str, bool, int, float, list))
                    or (isinstance(value, list) and (len(value) > 100
                        or any(not isinstance(v, str) or len(v) > 100 for v in value)))):
                raise ValueError('成长记录字段无效')
        return data

    def _store(self):
        interactions = getattr(self.theme, 'interactions', None)
        return getattr(interactions, 'store', None)

    def snapshot(self):
        result = copy.deepcopy(self.data)
        result['economy'] = {'catalog': copy.deepcopy(SNACK_CATALOG), 'boxPrice': BOX_PRICE}
        today = self.today()
        # 领取标记归网页记录的原日期所有，先判断日期再合并本体计数。
        if result['care'].get('dailyDate') != today:
            result['care']['dailyClaimed'] = []
        store = self._store()
        if store is not None:
            result['care'].update(copy.deepcopy(store.data['local_care']))
            result['care']['ownedAccs'] = list(result['care']['unlockedAccessories'])
            for key in ('affinity', 'pats', 'feeds', 'unlockedEggs'):
                result[key] = copy.deepcopy(result['care'].get(key, result.get(key, 0)))
            sound = store.data.get('interaction_sound_enabled')
            if sound is not None:
                result['soundEnabled'] = sound
        if result['care'].get('dailyDate') != today:
            result['care'].update(dailyPats=0, dailyFeeds=0, dailySpecial=0)
        result['care']['dailyDate'] = today
        cfg = getattr(self.theme, 'cfg', {})
        result['themePreset'] = cfg.get('preset', result['themePreset'])
        result['petDockMode'] = 'composer' if cfg.get('perch', False) else 'desktop'
        result['boundToAgy'] = bool(cfg.get('perch', False))
        if store is None and cfg.get('equipped_acc'):
            result['care']['equippedAcc'] = cfg['equipped_acc']
        controls = getattr(self.theme, 'controls', None)
        if controls is not None:
            result['soundEnabled'] = controls.sound_enabled()
        return result

    def patch(self, body, care_base=None):
        patch = self._validated(body)
        today = self.today()
        if 'care' in patch and patch['care'].get('dailyDate', today) != today:
            raise ValueError('互动日期已变化，请刷新面板后操作，旧日期奖励未结算。')
        data = copy.deepcopy(self.data)
        data.update(patch)
        store = self._store()
        if store is not None:
            care = copy.deepcopy(store.data['local_care'])
            if care.get('dailyDate') != today:
                care.update(dailyDate=today, dailyPats=0, dailyFeeds=0, dailySpecial=0)
            for key, value in patch.get('care', {}).items():
                if key in ECONOMY_FIELDS:
                    continue  # 库存和配饰只允许本地原子交易写入，拒绝迟到快照回滚。
                if key not in care:
                    continue  # 签到/任务/配饰等网页独有字段单独持久化。
                if type(care[key]) is int and type(value) is int:
                    # 网页提交增量，避免投喂后迟到的页面快照覆盖本地新奖励。
                    base = care_base.get(key, care[key]) if isinstance(care_base, dict) else care[key]
                    if type(base) is not int:
                        raise ValueError('成长记录基线无效')
                    ceiling = 100 if key in ('hunger', 'energy', 'mood') else 1000000000
                    care[key] = max(0, min(ceiling, care[key] + value - base))
                elif key in ('dailyDate', 'unlockedEggs'):
                    care[key] = copy.deepcopy(value)
            for key in ('affinity', 'pats', 'feeds', 'unlockedEggs'):
                if key in patch:
                    care[key] = copy.deepcopy(patch[key])
            updates = {'local_care': care}
            if type(patch.get('soundEnabled')) is bool:
                updates['interaction_sound_enabled'] = patch['soundEnabled']
            store.update(**updates)
        if self.path is not None:
            write_json(self.path, data)
        self.data = data
        return self.snapshot()
