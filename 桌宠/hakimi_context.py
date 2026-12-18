"""UI线程发布只读养成摘要，模型线程只读内存，不访问控件或磁盘。"""
import copy
import math
import threading
import time

_lock = threading.RLock()
_snapshot, _owner, _updated = {}, None, 0.


def publish(owner, care, recent=''):
    global _snapshot, _owner, _updated
    with _lock:
        _owner, _updated = owner, time.monotonic()
        _snapshot = {key: copy.deepcopy(care.get(key)) for key in
                     ('hunger', 'energy', 'mood', 'exp', 'equippedAccessories')}
        _snapshot['recent'] = str(recent)[:80]


def clear(owner):
    global _snapshot, _owner
    with _lock:
        if _owner is owner:
            _snapshot, _owner = {}, None


def snapshot():
    with _lock:
        return copy.deepcopy(_snapshot) if time.monotonic() - _updated <= 15 else {}


def prompt_context():
    care = snapshot()
    if not care:
        return ''
    # 等级沿用网页每级累计阈值，具体成长称号仍由原页面负责。
    stats = '；'.join(f'{label}{care.get(key, 0)}' for key, label in
                     (('hunger', '饱食'), ('energy', '活力'), ('mood', '心情'), ('exp', '经验')))
    from hakimi_accessories import ACCESSORY_NAMES
    slots = care.get('equippedAccessories') or {}
    equipped = '、'.join(ACCESSORY_NAMES.get(key, '') for key in slots.values() if key != 'none') or '原初星姿'
    level = int(math.sqrt(max(0, care.get('exp') or 0) / 15)) + 1
    return (f'\n【桌宠当前养成状态】等级{level}；{stats}；配饰：{equipped}；最近：{care["recent"] or "安静陪伴"}。'
            '仅自然体现状态，饱食低于30可轻声讨食，心情高时语气轻快；保留当前人格，不机械报数，'
            '不将养成状态当作真实桌面观察或执行结果。')
