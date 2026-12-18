"""星光小卖部的纯数据规则；交易只在本地存储成功后生效。"""
import copy
import random

LIMIT = 1000000000
SLOTS = {'halo': 'head', 'crown': 'head', 'glasses': 'face', 'wings': 'back', 'orbit': 'back'}
ACCESSORY_PRICES = {'none': 0, 'halo': 30, 'glasses': 45, 'crown': 60, 'orbit': 80, 'wings': 100}
SNACK_CATALOG = {
    'token': {'name': '星光 Token', 'price': 0, 'affinity': 2, 'hunger': 18, 'energy': 4, 'mood': 10},
    'matcha': {'name': '抹茶小鱼干', 'price': 12, 'affinity': 4, 'hunger': 26, 'energy': 4, 'mood': 10},
    'espresso': {'name': '星云特浓', 'price': 15, 'affinity': 3, 'hunger': 12, 'energy': 35, 'mood': 10},
    'marshmallow': {'name': '反重力软糖', 'price': 15, 'affinity': 3, 'hunger': 22, 'energy': 4, 'mood': 20},
    'star_soda': {'name': '星海气泡水', 'price': 24, 'affinity': 4, 'hunger': 16, 'energy': 16, 'mood': 16},
    'idea_candy': {'name': 'AI 灵感糖果', 'price': 35, 'affinity': 4, 'hunger': 8, 'energy': 12, 'mood': 20},
}
BOX_PRICE = 40


def migrate_care(care):
    """只补齐新字段，兼容旧单选字段，不丢弃原成长和解锁记录。"""
    if not isinstance(care, dict):
        raise ValueError('本地互动成长记录无效')  # noqa: TRY004 -- 与既有存档校验统一错误类型。
    care = copy.deepcopy(care)
    old = care.get('equippedAcc', care.get('equipped_accessory', 'none'))
    owned = care.get('ownedAccs', ['none'])
    if (not isinstance(old, str) or not isinstance(owned, list) or len(owned) > 100
            or any(not isinstance(key, str) for key in owned)):
        raise ValueError('旧版配饰记录无效')
    if 'inventory' not in care:
        care['inventory'] = {key: 0 for key in SNACK_CATALOG if key != 'token'}
    if 'unlockedAccessories' not in care:
        care['unlockedAccessories'] = list(dict.fromkeys(
            ['none'] + [key for key in owned if key in ACCESSORY_PRICES]
            + ([old] if old in ACCESSORY_PRICES else [])))
    if 'equippedAccessories' not in care:
        care['equippedAccessories'] = {slot: old if SLOTS.get(old) == slot else 'none'
                                       for slot in ('head', 'face', 'back')}
    return care


def validate_economy(care):
    for key in ('equippedAcc', 'equipped_accessory'):
        if key in care and (not isinstance(care[key], str) or care[key] not in ACCESSORY_PRICES):
            raise ValueError('旧版配饰记录无效')
    owned = care.get('ownedAccs', [])
    if (not isinstance(owned, list) or len(owned) > 100
            or any(not isinstance(key, str) or key not in ACCESSORY_PRICES for key in owned)):
        raise ValueError('旧版配饰解锁记录无效')
    inventory = care.get('inventory', {})
    if (not isinstance(inventory, dict) or inventory.keys() - (SNACK_CATALOG.keys() - {'token'})
            or any(type(v) is not int or not 0 <= v <= 9999 for v in inventory.values())):
        raise ValueError('零食库存无效')
    unlocked = care.get('unlockedAccessories', ['none'])
    if (not isinstance(unlocked, list) or len(unlocked) > len(ACCESSORY_PRICES)
            or any(not isinstance(k, str) or k not in ACCESSORY_PRICES for k in unlocked)
            or len(set(unlocked)) != len(unlocked) or 'none' not in unlocked):
        raise ValueError('配饰解锁记录无效')
    equipped = care.get('equippedAccessories', {})
    if (not isinstance(equipped, dict) or equipped.keys() - {'head', 'face', 'back'}
            or any(not isinstance(key, str) or key not in unlocked
                   or (key != 'none' and SLOTS.get(key) != slot) for slot, key in equipped.items())):
        raise ValueError('配饰槽位无效')


def transact(store, action, item=None, quantity=1, choose=random.choice, *, settle_feed=False, today=''):
    """在同一原子写入中结算余额/库存/解锁；不接受网页提供价格。"""
    care = migrate_care(store.data['local_care'])
    validate_economy(care)
    if type(quantity) is not int or not 1 <= quantity <= 99:
        raise ValueError('数量须为 1～99 的整数')
    if not isinstance(item, (str, type(None))):
        raise ValueError('商品编号无效')  # noqa: TRY004 -- 本地界面统一展示交易错误。
    cost, result = 0, {'action': action}
    if action in ('buy', 'feed'):
        if item not in SNACK_CATALOG:
            raise ValueError('零食不存在')
        if action == 'buy':
            if item == 'token':
                raise ValueError('基础 Token 可直接免费投喂')
            count = care['inventory'].get(item, 0) + quantity
            if count > 9999:
                raise ValueError('背包已满')
            cost = SNACK_CATALOG[item]['price'] * quantity
            care['inventory'][item] = count
        else:
            if settle_feed and (not isinstance(today, str) or len(today) != 10):
                raise ValueError('投喂结算日期无效')
            if quantity != 1:
                raise ValueError('每次只能投喂一份')
            if item != 'token':
                count = care['inventory'].get(item, 0)
                if count:
                    care['inventory'][item] = count - 1
                else:
                    cost = SNACK_CATALOG[item]['price']
        result['item'] = item
    elif action == 'accessory':
        if item not in ACCESSORY_PRICES:
            raise ValueError('配饰不存在')
        if item not in care['unlockedAccessories']:
            cost = ACCESSORY_PRICES[item]
            care['unlockedAccessories'].append(item)
        slots = care['equippedAccessories']
        if item == 'none':
            slots.update(head='none', face='none', back='none')
        else:
            slot = SLOTS[item]
            slots[slot] = 'none' if slots.get(slot) == item else item
        care['equippedAcc'] = item  # 保留旧版读取入口。
        result['item'] = item
    elif action == 'blind_box':
        cost = BOX_PRICE
        prize = choose(list(SLOTS))
        duplicate = prize in care['unlockedAccessories']
        if duplicate:
            cost -= BOX_PRICE // 2
        else:
            care['unlockedAccessories'].append(prize)
        result.update(item=prize, duplicate=duplicate, refund=BOX_PRICE // 2 if duplicate else 0)
        # 即使重复返还，也必须先有足额开盒资金。
        if care['starCoins'] < BOX_PRICE:
            raise ValueError(f'星尘币不足，盲盒需要 {BOX_PRICE} 币')
    else:
        raise ValueError('交易类型无效')
    if care['starCoins'] < cost:
        raise ValueError(f'星尘币不足，还需要 {cost - care["starCoins"]} 币')
    care['starCoins'] -= cost
    if action == 'feed' and settle_feed:
        if care['dailyDate'] != today:
            care.update(dailyDate=today, dailyPats=0, dailyFeeds=0, dailySpecial=0)
        snack = SNACK_CATALOG[item]
        for key, amount in {'feeds': 1, 'affinity': snack['affinity'], 'exp': 8,
                            'starCoins': 3, 'hunger': snack['hunger'], 'energy': snack['energy'],
                            'mood': snack['mood'], 'dailyFeeds': 1}.items():
            care[key] = min(100 if key in ('hunger', 'energy', 'mood') else LIMIT, care[key] + amount)
    store.update(local_care=care)
    return result
